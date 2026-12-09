"""
Authoritative Full-Fidelity JSON Export (schema_version "2.0") for TimeWrit.

Provides `export_workspace_bundle(user, timeline_ids=None)` which produces a
lossless, dependency-ordered JSON interchange bundle with stable `export_uid`
cross-references, full Batch 1 & Cleanup PR A/B field parity, strict privacy
enforcement for non-editors, and bulk-prefetched queries.
"""

import json
from collections import defaultdict
from datetime import datetime, timezone

from django.contrib.contenttypes.models import ContentType
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Q

from .dates import jdn_to_iso, normalize_coarse_date_fields
from .models import (
    DisputedFact,
    EntityCitation,
    Location,
    MapAnnotation,
    MapOverlay,
    MergeAuditLog,
    Person,
    PersonRelationship,
    ResearchQuestion,
    Source,
    SourcedNote,
    Story,
    StoryEvent,
    Tag,
    Timeline,
    TimelineCollaborator,
    TimelineEvent,
)
from .permissions import (
    can_edit_entity,
    can_edit_timeline,
    can_use_workspace_editor,
    can_view_private_record,
    get_viewable_private_timeline_ids,
    is_global_researcher,
)
from .serializers import _safe_image_url, serialize_merge_audit_log


SCHEMA_VERSION = "2.0"


def export_uid(kind: str, obj_id: int) -> str:
    return f"{kind}:{obj_id}"


def _export_date_meta(obj, field_name):
    """
    Returns `(iso, jdn, precision, granularity)` for an entity date field.
    Null dates emit `(None, None, None, None)` instead of `'exact'`/`'day'`.
    Coarse year/month dates are anchored and never emit `'exact'` precision.
    """
    jdn = obj.get_historical_jdn(field_name)
    iso = obj.get_historical_iso(field_name)
    if jdn is None and iso is None:
        return None, None, None, None
    raw_prec = getattr(obj, f"{field_name}_precision", None)
    raw_gran = getattr(obj, f"{field_name}_granularity", None)
    if jdn is not None:
        norm_jdn, eff_gran, eff_prec = normalize_coarse_date_fields(jdn, raw_gran, raw_prec)
        return jdn_to_iso(norm_jdn), norm_jdn, eff_prec, eff_gran
    return iso, None, raw_prec or None, raw_gran or None


def _parse_timeline_ids(raw_ids):
    if not raw_ids:
        return []
    out = []
    seen = set()
    for val in raw_ids:
        for part in str(val).split(","):
            part = part.strip()
            if part.isdigit():
                tid = int(part)
                if tid not in seen:
                    seen.add(tid)
                    out.append(tid)
    return out


def _determine_is_editor(user, selected_timelines):
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if is_global_researcher(user) or getattr(user, "is_staff", False):
        return True
    if selected_timelines:
        return all(can_edit_timeline(user, tl) for tl in selected_timelines)
    return can_use_workspace_editor(user)


def _is_visible_entity(obj, user, is_editor):
    if obj is None:
        return False
    if not getattr(obj, "is_private", False):
        return True
    if not is_editor:
        return False
    return can_view_private_record(obj, user)


def _pull_missing_ancestors(entity_map, model_cls, user, is_editor, select_fields=(), prefetch_fields=()):
    """
    Iteratively bulk-loads missing ancestor (`parent`) records into `entity_map`
    with `select_related` and `prefetch_related` to avoid N+1 queries.
    """
    visited_missing = set()
    while True:
        missing_ids = {
            obj.parent_id
            for obj in entity_map.values()
            if getattr(obj, "parent_id", None)
            and obj.parent_id not in entity_map
            and obj.parent_id not in visited_missing
        }
        if not missing_ids:
            break
        visited_missing.update(missing_ids)
        qs = model_cls.objects.filter(id__in=missing_ids)
        if select_fields:
            qs = qs.select_related(*select_fields)
        if prefetch_fields:
            qs = qs.prefetch_related(*prefetch_fields)
        added = False
        for parent_obj in qs:
            if _is_visible_entity(parent_obj, user, is_editor):
                entity_map[parent_obj.id] = parent_obj
                added = True
        if not added:
            break


def _bulk_fetch_generic_records(model_cls, obj_ids):
    """
    Bulk-fetches SourcedNote, EntityCitation, DisputedFact, and ResearchQuestion
    for a given model class and list of object IDs to avoid N+1 queries.
    """
    if not obj_ids:
        return {}, {}, {}, {}

    ct = ContentType.objects.get_for_model(model_cls)
    notes_by_id = defaultdict(list)
    citations_by_id = defaultdict(list)
    disputes_by_id = defaultdict(list)
    rqs_by_id = defaultdict(list)

    for note in (
        SourcedNote.objects.filter(content_type=ct, object_id__in=obj_ids)
        .select_related("source", "owner")
        .order_by("sequence", "id")
    ):
        notes_by_id[note.object_id].append(note)

    for cit in (
        EntityCitation.objects.filter(content_type=ct, object_id__in=obj_ids)
        .select_related("source")
        .order_by("field_name", "id")
    ):
        citations_by_id[cit.object_id].append(cit)

    for df in (
        DisputedFact.objects.filter(content_type=ct, object_id__in=obj_ids)
        .select_related("source", "disputed_note")
        .order_by("-created_at", "id")
    ):
        disputes_by_id[df.object_id].append(df)

    for rq in (
        ResearchQuestion.objects.filter(content_type=ct, object_id__in=obj_ids)
        .select_related("owner")
        .order_by("-created_at", "id")
    ):
        rqs_by_id[rq.object_id].append(rq)

    return notes_by_id, citations_by_id, disputes_by_id, rqs_by_id


def export_workspace_bundle(user=None, timeline_ids=None):
    """
    Builds the authoritative schema_version "2.0" JSON bundle for either
    selected timeline(s) (`timeline_ids`) or the full accessible workspace.
    """
    parsed_tl_ids = _parse_timeline_ids(timeline_ids)

    selected_timelines = []
    if parsed_tl_ids:
        selected_timelines = list(
            Timeline.objects.select_related("parent", "owner").filter(id__in=parsed_tl_ids)
        )

    is_editor = _determine_is_editor(user, selected_timelines)

    # ------------------------------------------------------------------
    # 1. Collect scoped & visible Timelines
    # ------------------------------------------------------------------
    if parsed_tl_ids:
        tl_map = {}
        queue = [tl for tl in selected_timelines if _is_visible_entity(tl, user, is_editor)]
        while queue:
            tl = queue.pop(0)
            if tl.id in tl_map:
                continue
            tl_map[tl.id] = tl
            for child in tl.children.select_related("parent", "owner").all():
                if child.id not in tl_map and _is_visible_entity(child, user, is_editor):
                    queue.append(child)

        # Also preserve ancestor parent links without pulling in sibling branches
        _pull_missing_ancestors(
            tl_map,
            Timeline,
            user,
            is_editor,
            select_fields=("parent", "owner"),
        )

        scoped_tl_ids = set(tl_map.keys())
    else:
        all_tls = Timeline.objects.select_related("parent", "owner").all()
        tl_map = {tl.id: tl for tl in all_tls if _is_visible_entity(tl, user, is_editor)}
        scoped_tl_ids = None

    # ------------------------------------------------------------------
    # 2. Collect Events, Stories, MapOverlays, MapAnnotations
    # ------------------------------------------------------------------
    events_qs = (
        TimelineEvent.objects.select_related("parent", "location", "end_location", "owner")
        .prefetch_related(
            "timelines",
            "tags",
            "attachments",
            "additional_images",
            "participants__person",
            "participants__source",
        )
        .all()
    )
    if scoped_tl_ids is not None:
        if scoped_tl_ids:
            events_qs = events_qs.filter(timelines__id__in=scoped_tl_ids).distinct()
        else:
            events_qs = events_qs.none()

    event_map = {e.id: e for e in events_qs if _is_visible_entity(e, user, is_editor)}

    # Include visible parent events so hierarchies stay intact
    if scoped_tl_ids is not None:
        _pull_missing_ancestors(
            event_map,
            TimelineEvent,
            user,
            is_editor,
            select_fields=("parent", "location", "end_location", "owner"),
            prefetch_fields=(
                "timelines",
                "tags",
                "attachments",
                "additional_images",
                "participants__person",
                "participants__source",
            ),
        )

    # Stories
    stories_qs = Story.objects.select_related("timeline", "owner").prefetch_related("tags").all()
    if scoped_tl_ids is not None:
        if scoped_tl_ids or event_map:
            stories_qs = stories_qs.filter(
                Q(timeline_id__in=scoped_tl_ids) | Q(storyevent__event_id__in=event_map.keys())
            ).distinct()
        else:
            stories_qs = stories_qs.none()
    story_map = {s.id: s for s in stories_qs if _is_visible_entity(s, user, is_editor)}

    story_stops_by_story = defaultdict(list)
    overlay_ids_from_stories = set()
    extra_story_event_ids = set()
    if story_map:
        for se in (
            StoryEvent.objects.filter(story_id__in=story_map.keys())
            .select_related("event", "map_overlay")
            .order_by("sequence", "id")
        ):
            if se.event_id and se.event_id not in event_map:
                # If story belongs to scoped timeline and references an extra visible event
                if _is_visible_entity(se.event, user, is_editor):
                    extra_story_event_ids.add(se.event_id)
                else:
                    continue
            story_stops_by_story[se.story_id].append(se)
            if se.map_overlay_id:
                overlay_ids_from_stories.add(se.map_overlay_id)

        if extra_story_event_ids:
            for extra_ev in (
                TimelineEvent.objects.select_related("parent", "location", "end_location", "owner")
                .prefetch_related(
                    "timelines",
                    "tags",
                    "attachments",
                    "additional_images",
                    "participants__person",
                    "participants__source",
                )
                .filter(id__in=extra_story_event_ids)
            ):
                if _is_visible_entity(extra_ev, user, is_editor):
                    event_map[extra_ev.id] = extra_ev
            _pull_missing_ancestors(
                event_map,
                TimelineEvent,
                user,
                is_editor,
                select_fields=("parent", "location", "end_location", "owner"),
                prefetch_fields=(
                    "timelines",
                    "tags",
                    "attachments",
                    "additional_images",
                    "participants__person",
                    "participants__source",
                ),
            )

    # MapOverlays
    overlays_qs = MapOverlay.objects.select_related("timeline", "source", "owner").all()
    if scoped_tl_ids is not None:
        if scoped_tl_ids or overlay_ids_from_stories:
            overlays_qs = overlays_qs.filter(
                Q(timeline_id__in=scoped_tl_ids) | Q(id__in=overlay_ids_from_stories)
            ).distinct()
        else:
            overlays_qs = overlays_qs.none()
    overlay_map = {ov.id: ov for ov in overlays_qs if _is_visible_entity(ov, user, is_editor)}

    # MapAnnotations
    annotations_qs = (
        MapAnnotation.objects.select_related("timeline", "overlay", "event", "location", "source", "owner")
        .prefetch_related("people", "map_overlays")
        .all()
    )
    if scoped_tl_ids is not None:
        if scoped_tl_ids or overlay_map:
            annotations_qs = annotations_qs.filter(
                Q(timeline_id__in=scoped_tl_ids)
                | Q(overlay_id__in=overlay_map.keys())
                | Q(map_overlays__id__in=overlay_map.keys())
            ).distinct()
        else:
            annotations_qs = annotations_qs.none()
    annotation_map = {ann.id: ann for ann in annotations_qs if _is_visible_entity(ann, user, is_editor)}

    # ------------------------------------------------------------------
    # 3. Collect People, Locations, Sources (Transitive closure or full)
    # ------------------------------------------------------------------
    if scoped_tl_ids is None:
        people_qs = Person.objects.select_related("birth_location", "death_location", "owner").prefetch_related(
            "timelines", "aliases", "tags", "attachments"
        )
        person_map = {p.id: p for p in people_qs if _is_visible_entity(p, user, is_editor)}
    else:
        seed_person_ids = set(
            Person.objects.filter(timelines__id__in=scoped_tl_ids).values_list("id", flat=True)
        )
        for ev in event_map.values():
            for ep in ev.participants.all():
                seed_person_ids.add(ep.person_id)
        for ann in annotation_map.values():
            for p in ann.people.all():
                seed_person_ids.add(p.id)
        person_map = {}
        if seed_person_ids:
            for p in Person.objects.select_related("birth_location", "death_location", "owner").prefetch_related(
                "timelines", "aliases", "tags", "attachments"
            ).filter(id__in=seed_person_ids):
                if _is_visible_entity(p, user, is_editor):
                    person_map[p.id] = p

    # Explicit PersonRelationships (from_person in person_map)
    rels_by_person = defaultdict(list)
    if person_map:
        rels_qs = PersonRelationship.objects.select_related("from_person", "to_person", "source").filter(
            from_person_id__in=person_map.keys()
        )
        extra_person_ids = set()
        rel_list = []
        for rel in rels_qs:
            if _is_visible_entity(rel.to_person, user, is_editor):
                rel_list.append(rel)
                if rel.to_person_id not in person_map:
                    extra_person_ids.add(rel.to_person_id)
        if extra_person_ids:
            for p in Person.objects.select_related("birth_location", "death_location", "owner").prefetch_related(
                "timelines", "aliases", "tags", "attachments"
            ).filter(id__in=extra_person_ids):
                if _is_visible_entity(p, user, is_editor):
                    person_map[p.id] = p
        for rel in rel_list:
            if rel.to_person_id in person_map:
                rels_by_person[rel.from_person_id].append(rel)

    # Locations
    if scoped_tl_ids is None:
        locs_qs = Location.objects.select_related("parent", "owner").prefetch_related("timelines", "aliases", "tags", "attachments")
        location_map = {loc.id: loc for loc in locs_qs if _is_visible_entity(loc, user, is_editor)}
    else:
        seed_loc_ids = set(
            Location.objects.filter(timelines__id__in=scoped_tl_ids).values_list("id", flat=True)
        )
        for ev in event_map.values():
            if ev.location_id:
                seed_loc_ids.add(ev.location_id)
            if ev.end_location_id:
                seed_loc_ids.add(ev.end_location_id)
        for p in person_map.values():
            if p.birth_location_id:
                seed_loc_ids.add(p.birth_location_id)
            if p.death_location_id:
                seed_loc_ids.add(p.death_location_id)
        for ann in annotation_map.values():
            if ann.location_id:
                seed_loc_ids.add(ann.location_id)
        location_map = {}
        if seed_loc_ids:
            for loc in Location.objects.select_related("parent", "owner").prefetch_related(
                "timelines", "aliases", "tags", "attachments"
            ).filter(id__in=seed_loc_ids):
                if _is_visible_entity(loc, user, is_editor):
                    location_map[loc.id] = loc
            # Pull visible ancestor locations in bulk
            _pull_missing_ancestors(
                location_map,
                Location,
                user,
                is_editor,
                select_fields=("parent", "owner"),
                prefetch_fields=("timelines", "aliases", "tags", "attachments"),
            )

    # Bulk-fetch GenericRelations for Timelines, Locations, People, Events, Stories
    tl_notes, _, _, tl_rqs = _bulk_fetch_generic_records(Timeline, list(tl_map.keys()))
    loc_notes, loc_cits, loc_dfs, loc_rqs = _bulk_fetch_generic_records(Location, list(location_map.keys()))
    per_notes, per_cits, per_dfs, per_rqs = _bulk_fetch_generic_records(Person, list(person_map.keys()))
    ev_notes, ev_cits, ev_dfs, ev_rqs = _bulk_fetch_generic_records(TimelineEvent, list(event_map.keys()))
    st_notes, _, _, st_rqs = _bulk_fetch_generic_records(Story, list(story_map.keys()))

    # Sources
    if scoped_tl_ids is None:
        src_qs = Source.objects.select_related("parent", "owner").prefetch_related("tags", "attachments")
        source_map = {s.id: s for s in src_qs if _is_visible_entity(s, user, is_editor)}
    else:
        seed_src_ids = set()
        for ev in event_map.values():
            for ep in ev.participants.all():
                if ep.source_id:
                    seed_src_ids.add(ep.source_id)
        for rels in rels_by_person.values():
            for rel in rels:
                if rel.source_id:
                    seed_src_ids.add(rel.source_id)
        for ov in overlay_map.values():
            if ov.source_id:
                seed_src_ids.add(ov.source_id)
        for ann in annotation_map.values():
            if ann.source_id:
                seed_src_ids.add(ann.source_id)
        for mapping in (tl_notes, loc_notes, per_notes, ev_notes, st_notes):
            for notes in mapping.values():
                for n in notes:
                    if n.source_id:
                        seed_src_ids.add(n.source_id)
        for mapping in (loc_cits, per_cits, ev_cits):
            for cits in mapping.values():
                for c in cits:
                    if c.source_id:
                        seed_src_ids.add(c.source_id)
        for mapping in (loc_dfs, per_dfs, ev_dfs):
            for dfs in mapping.values():
                for d in dfs:
                    if d.source_id:
                        seed_src_ids.add(d.source_id)
        source_map = {}
        if seed_src_ids:
            for s in Source.objects.select_related("parent", "owner").prefetch_related(
                "tags", "attachments"
            ).filter(id__in=seed_src_ids):
                if _is_visible_entity(s, user, is_editor):
                    source_map[s.id] = s
            _pull_missing_ancestors(
                source_map,
                Source,
                user,
                is_editor,
                select_fields=("parent", "owner"),
                prefetch_fields=("tags", "attachments"),
            )

    src_notes, _, _, src_rqs = _bulk_fetch_generic_records(Source, list(source_map.keys()))

    # Tags
    if scoped_tl_ids is None:
        tag_map = {t.id: t for t in Tag.objects.all()}
    else:
        tag_map = {}
        for col in (source_map, location_map, person_map, event_map, story_map):
            for obj in col.values():
                for t in obj.tags.all():
                    tag_map[t.id] = t

    # ------------------------------------------------------------------
    # 4. Helper formatters for nested records
    # ------------------------------------------------------------------
    def _fmt_tags(obj):
        return [{"export_uid": export_uid("tag", t.id), "id": t.id, "name": t.name, "color": t.color} for t in obj.tags.all()]

    def _fmt_attachments(obj):
        items = []
        for att in obj.attachments.all():
            items.append({
                "id": att.id,
                "title": att.title,
                "relative_path": _safe_image_url(att.file, relative=True),
                "type": att.file_type,
                "description": att.description or "",
                "image_attribution": att.image_attribution or "",
                "image_source_url": att.image_source_url or "",
                "image_license": att.image_license or "",
            })
        return items

    def _fmt_notes(obj, notes_list):
        items = []
        can_see_entity_private = is_editor and (
            is_global_researcher(user) or getattr(user, "is_staff", False) or can_edit_entity(user, obj)
        )
        for note in notes_list:
            if note.is_private:
                if not is_editor:
                    continue
                if not (can_see_entity_private or note.owner_id == getattr(user, "id", None)):
                    continue
            src = note.source if (note.source_id and note.source_id in source_map) else None
            items.append({
                "export_uid": export_uid("sourced_note", note.id),
                "id": note.id,
                "note_type": note.note_type or "fact",
                "label": note.label or "",
                "date_context": note.date_context or "",
                "text": note.text or "",
                "source_export_uid": export_uid("source", src.id) if src else None,
                "source_title": src.title if src else None,
                "citation_detail": note.citation_detail or "",
                "dispute_group": note.dispute_group or "",
                "sequence": note.sequence,
                "is_private": bool(note.is_private),
                "passage_meta": note.passage_meta if isinstance(getattr(note, "passage_meta", None), dict) else {},
            })
        return items

    def _fmt_citations(cits_list):
        items = []
        for cit in cits_list:
            if cit.source_id not in source_map:
                continue
            src = source_map[cit.source_id]
            items.append({
                "id": cit.id,
                "field_name": cit.field_name,
                "source_export_uid": export_uid("source", src.id),
                "source_title": src.title,
                "citation_detail": cit.citation_detail or "",
            })
        return items

    def _fmt_disputes(dfs_list, visible_note_ids):
        items = []
        for df in dfs_list:
            src = df.source if (df.source_id and df.source_id in source_map) else None
            d_note = df.disputed_note if (df.disputed_note_id and df.disputed_note_id in visible_note_ids) else None
            items.append({
                "id": df.id,
                "field_name": df.field_name,
                "claim_label": df.claim_label or "",
                "disputed_note_export_uid": export_uid("sourced_note", d_note.id) if d_note else None,
                "disputed_note_text": (d_note.text or "") if d_note else "",
                "alternative_value": df.alternative_value,
                "source_export_uid": export_uid("source", src.id) if src else None,
                "source_title": src.title if src else None,
                "citation_detail": df.citation_detail or "",
                "notes": df.notes or "",
                "is_resolved": bool(df.is_resolved),
            })
        return items

    flat_research_questions = []

    def _fmt_rqs(target_kind, target_obj, rqs_list):
        if not is_editor:
            return []
        items = []
        for rq in rqs_list:
            entry = {
                "export_uid": export_uid("research_question", rq.id),
                "id": rq.id,
                "question": rq.question,
                "answer": rq.answer or "",
                "status": rq.status,
                "priority": rq.priority,
                "owner": rq.owner.username if rq.owner else None,
                "created_at": rq.created_at.isoformat() if rq.created_at else None,
            }
            items.append(entry)
            flat_research_questions.append({
                **entry,
                "target_type": target_kind,
                "target_export_uid": export_uid(target_kind, target_obj.id),
            })
        return items

    # ------------------------------------------------------------------
    # 5. Serialize top-level collections
    # ------------------------------------------------------------------
    tags_out = []
    for t in sorted(tag_map.values(), key=lambda x: (x.name.lower(), x.id)):
        t_data = {
            "export_uid": export_uid("tag", t.id),
            "id": t.id,
            "name": t.name,
            "color": t.color,
        }
        if is_editor:
            t_data["researcher_notes"] = t.researcher_notes or ""
            t_data["needs_research"] = bool(t.needs_research)
        tags_out.append(t_data)

    collabs_by_tl = defaultdict(list)
    if is_editor and tl_map:
        for collab in (
            TimelineCollaborator.objects.select_related("user")
            .filter(timeline_id__in=tl_map.keys())
            .order_by("user__username", "id")
        ):
            collabs_by_tl[collab.timeline_id].append(collab)

    timelines_out = []
    for tl in sorted(tl_map.values(), key=lambda x: (x.name.lower(), x.id)):
        parent_ok = tl.parent_id and tl.parent_id in tl_map
        timelines_out.append({
            "export_uid": export_uid("timeline", tl.id),
            "id": tl.id,
            "name": tl.name,
            "parent_export_uid": export_uid("timeline", tl.parent_id) if parent_ok else None,
            "parent_name": tl.parent.name if parent_ok else None,
            "description": tl.description or "",
            "map_basemap": tl.map_basemap or "default",
            "calendar_config": tl.calendar_config or {},
            "default_window_start": tl.default_window_start or "",
            "default_window_end": tl.default_window_end or "",
            "is_default": bool(tl.is_default),
            "needs_research": bool(tl.needs_research) if is_editor else False,
            "is_private": bool(tl.is_private),
            "owner": tl.owner.username if tl.owner else None,
            "collaborators": [
                {"username": c.user.username, "role": c.role}
                for c in collabs_by_tl.get(tl.id, [])
            ] if is_editor else [],
            "sourced_notes": _fmt_notes(tl, tl_notes.get(tl.id, [])),
            "research_questions": _fmt_rqs("timeline", tl, tl_rqs.get(tl.id, [])),
        })

    sources_out = []
    for s in sorted(source_map.values(), key=lambda x: (x.title.lower(), x.id)):
        parent_ok = s.parent_id and s.parent_id in source_map
        orig_iso, orig_jdn, orig_prec, orig_gran = _export_date_meta(s, "original_date")
        sources_out.append({
            "export_uid": export_uid("source", s.id),
            "id": s.id,
            "title": s.title,
            "parent_export_uid": export_uid("source", s.parent_id) if parent_ok else None,
            "parent_title": s.parent.title if parent_ok else None,
            "source_tier": s.source_tier or "unspecified",
            "author": s.author or "",
            "url": s.url or "",
            "publication_date": s.publication_date or "",
            "archive_reference": s.archive_reference or "",
            "original_date": orig_iso,
            "original_date_jdn": orig_jdn,
            "original_date_precision": orig_prec,
            "original_date_granularity": orig_gran,
            "needs_research": bool(s.needs_research) if is_editor else False,
            "is_private": bool(s.is_private),
            "owner": s.owner.username if s.owner else None,
            "tags": _fmt_tags(s),
            "attachments": _fmt_attachments(s),
            "sourced_notes": _fmt_notes(s, src_notes.get(s.id, [])),
            "research_questions": _fmt_rqs("source", s, src_rqs.get(s.id, [])),
        })

    locations_out = []
    for loc in sorted(location_map.values(), key=lambda x: (x.name.lower(), x.id)):
        parent_ok = loc.parent_id and loc.parent_id in location_map
        loc_notes_fmt = _fmt_notes(loc, loc_notes.get(loc.id, []))
        vis_note_ids = {n["id"] for n in loc_notes_fmt}
        est_iso, est_jdn, est_prec, est_gran = _export_date_meta(loc, "established_date")
        ceased_iso, ceased_jdn, ceased_prec, ceased_gran = _export_date_meta(loc, "ceased_date")
        locations_out.append({
            "export_uid": export_uid("location", loc.id),
            "id": loc.id,
            "name": loc.name,
            "parent_export_uid": export_uid("location", loc.parent_id) if parent_ok else None,
            "parent_name": loc.parent.name if parent_ok else None,
            "coordinates": loc.coordinates or "",
            "description": loc.description or "",
            "image_path": _safe_image_url(loc.image, relative=True),
            "image_attribution": loc.image_attribution or "",
            "image_source_url": loc.image_source_url or "",
            "image_license": loc.image_license or "",
            "link": loc.link or "",
            "wikipedia_url": loc.wikipedia_url or "",
            "established_date": est_iso,
            "established_date_jdn": est_jdn,
            "established_date_precision": est_prec,
            "established_date_granularity": est_gran,
            "ceased_date": ceased_iso,
            "ceased_date_jdn": ceased_jdn,
            "ceased_date_precision": ceased_prec,
            "ceased_date_granularity": ceased_gran,
            "needs_research": bool(loc.needs_research) if is_editor else False,
            "is_private": bool(loc.is_private),
            "owner": loc.owner.username if loc.owner else None,
            "timeline_uids": [export_uid("timeline", t.id) for t in loc.timelines.all() if t.id in tl_map],
            "tags": _fmt_tags(loc),
            "attachments": _fmt_attachments(loc),
            "aliases": [
                {
                    "name": a.name,
                    "valid_from": a.get_historical_iso("valid_from"),
                    "valid_from_jdn": a.get_historical_jdn("valid_from"),
                    "valid_to": a.get_historical_iso("valid_to"),
                    "valid_to_jdn": a.get_historical_jdn("valid_to"),
                }
                for a in loc.aliases.all()
            ],
            "sourced_notes": loc_notes_fmt,
            "citations": _fmt_citations(loc_cits.get(loc.id, [])),
            "disputed_facts": _fmt_disputes(loc_dfs.get(loc.id, []), vis_note_ids),
            "research_questions": _fmt_rqs("location", loc, loc_rqs.get(loc.id, [])),
        })

    people_out = []
    for p in sorted(person_map.values(), key=lambda x: (x.name.lower(), x.id)):
        b_loc_ok = p.birth_location_id and p.birth_location_id in location_map
        d_loc_ok = p.death_location_id and p.death_location_id in location_map
        p_notes_fmt = _fmt_notes(p, per_notes.get(p.id, []))
        vis_note_ids = {n["id"] for n in p_notes_fmt}
        rels_out = []
        seen_rel_keys = set()
        for rel in rels_by_person.get(p.id, []):
            src_ok = rel.source_id and rel.source_id in source_map
            rs_iso, rs_jdn, rs_prec, rs_gran = _export_date_meta(rel, "start_date")
            re_iso, re_jdn, re_prec, re_gran = _export_date_meta(rel, "end_date")
            r_key = (rel.to_person_id, rel.relationship_type, rs_jdn, re_jdn, rel.source_id if src_ok else None)
            if r_key in seen_rel_keys:
                continue
            seen_rel_keys.add(r_key)
            rels_out.append({
                "export_uid": export_uid("relationship", rel.id),
                "to_person_export_uid": export_uid("person", rel.to_person_id),
                "to_person_name": rel.to_person.name,
                "relationship_type": rel.relationship_type,
                "start_date": rs_iso,
                "start_date_jdn": rs_jdn,
                "start_date_precision": rs_prec,
                "start_date_granularity": rs_gran,
                "end_date": re_iso,
                "end_date_jdn": re_jdn,
                "end_date_precision": re_prec,
                "end_date_granularity": re_gran,
                "notes": rel.notes or "",
                "source_export_uid": export_uid("source", rel.source_id) if src_ok else None,
                "source_title": rel.source.title if src_ok else None,
                "citation_detail": rel.citation_detail or "",
            })

        b_iso, b_jdn, b_prec, b_gran = _export_date_meta(p, "birth_date")
        d_iso, d_jdn, d_prec, d_gran = _export_date_meta(p, "death_date")
        aliases_out = []
        for a in p.aliases.all():
            vf_iso, vf_jdn, vf_prec, vf_gran = _export_date_meta(a, "valid_from")
            vt_iso, vt_jdn, vt_prec, vt_gran = _export_date_meta(a, "valid_to")
            aliases_out.append({
                "name": a.name,
                "alias_type": a.alias_type or "other",
                "valid_from": vf_iso,
                "valid_from_jdn": vf_jdn,
                "valid_from_precision": vf_prec,
                "valid_from_granularity": vf_gran,
                "valid_to": vt_iso,
                "valid_to_jdn": vt_jdn,
                "valid_to_precision": vt_prec,
                "valid_to_granularity": vt_gran,
            })

        people_out.append({
            "export_uid": export_uid("person", p.id),
            "id": p.id,
            "name": p.name,
            "disambiguation": p.disambiguation or "",
            "gender": p.gender or "unknown",
            "gender_custom": p.gender_custom or "",
            "description": p.description or "",
            "image_path": _safe_image_url(p.image, relative=True),
            "image_attribution": p.image_attribution or "",
            "image_source_url": p.image_source_url or "",
            "image_license": p.image_license or "",
            "link": p.link or "",
            "wikipedia_url": p.wikipedia_url or "",
            "birth_date": b_iso,
            "birth_date_jdn": b_jdn,
            "birth_date_precision": b_prec,
            "birth_date_granularity": b_gran,
            "birth_location_export_uid": export_uid("location", p.birth_location_id) if b_loc_ok else None,
            "birth_location_name": p.birth_location.name if b_loc_ok else None,
            "death_date": d_iso,
            "death_date_jdn": d_jdn,
            "death_date_precision": d_prec,
            "death_date_granularity": d_gran,
            "death_location_export_uid": export_uid("location", p.death_location_id) if d_loc_ok else None,
            "death_location_name": p.death_location.name if d_loc_ok else None,
            "burial_location": p.burial_location or "",
            "needs_research": bool(p.needs_research) if is_editor else False,
            "is_private": bool(p.is_private),
            "owner": p.owner.username if p.owner else None,
            "timeline_uids": [export_uid("timeline", t.id) for t in p.timelines.all() if t.id in tl_map],
            "tags": _fmt_tags(p),
            "attachments": _fmt_attachments(p),
            "aliases": aliases_out,
            "relationships": rels_out,
            "sourced_notes": p_notes_fmt,
            "citations": _fmt_citations(per_cits.get(p.id, [])),
            "disputed_facts": _fmt_disputes(per_dfs.get(p.id, []), vis_note_ids),
            "research_questions": _fmt_rqs("person", p, per_rqs.get(p.id, [])),
        })

    events_out = []
    for ev in sorted(event_map.values(), key=lambda x: (x.get_historical_jdn("start_date") or 0, x.id)):
        parent_ok = ev.parent_id and ev.parent_id in event_map
        loc_ok = ev.location_id and ev.location_id in location_map
        end_loc_ok = ev.end_location_id and ev.end_location_id in location_map
        ev_notes_fmt = _fmt_notes(ev, ev_notes.get(ev.id, []))
        vis_note_ids = {n["id"] for n in ev_notes_fmt}

        participants_out = []
        for ep in ev.participants.all():
            if ep.person_id not in person_map:
                continue
            src_ok = ep.source_id and ep.source_id in source_map
            participants_out.append({
                "person_export_uid": export_uid("person", ep.person_id),
                "person_name": ep.person.name,
                "role": ep.role or "",
                "source_export_uid": export_uid("source", ep.source_id) if src_ok else None,
                "source_title": ep.source.title if src_ok else None,
            })

        vis_timelines = [tl for tl in ev.timelines.all() if tl.id in tl_map]
        images_out = [
            {
                "path": _safe_image_url(img.image, relative=True),
                "caption": img.caption or "",
                "image_attribution": img.image_attribution or "",
                "image_source_url": img.image_source_url or "",
                "image_license": img.image_license or "",
            }
            for img in ev.additional_images.all()
            if img.image
        ]

        s_iso, s_jdn, s_prec, s_gran = _export_date_meta(ev, "start_date")
        e_iso, e_jdn, e_prec, e_gran = _export_date_meta(ev, "end_date")
        events_out.append({
            "export_uid": export_uid("event", ev.id),
            "id": ev.id,
            "title": ev.title,
            "parent_export_uid": export_uid("event", ev.parent_id) if parent_ok else None,
            "parent_title": ev.parent.title if parent_ok else None,
            "description": ev.description or "",
            "start_date": s_iso,
            "start_date_jdn": s_jdn,
            "start_date_precision": s_prec,
            "start_date_granularity": s_gran,
            "start_time": ev.start_time.strftime("%H:%M:%S") if ev.start_time else None,
            "end_date": e_iso,
            "end_date_jdn": e_jdn,
            "end_date_precision": e_prec,
            "end_date_granularity": e_gran,
            "end_time": ev.end_time.strftime("%H:%M:%S") if ev.end_time else None,
            "day_order": ev.day_order,
            "is_era_band": bool(ev.is_era_band),
            "location_export_uid": export_uid("location", ev.location_id) if loc_ok else None,
            "location_name": ev.location.name if loc_ok else None,
            "end_location_export_uid": export_uid("location", ev.end_location_id) if end_loc_ok else None,
            "end_location_name": ev.end_location.name if end_loc_ok else None,
            "is_approximate_route": bool(ev.is_approximate_route),
            "timeline_export_uids": [export_uid("timeline", tl.id) for tl in vis_timelines],
            "timelines": [tl.name for tl in vis_timelines],
            "participants": participants_out,
            "tags": _fmt_tags(ev),
            "attachments": _fmt_attachments(ev),
            "images": images_out,
            "link": ev.link or "",
            "wikipedia_url": ev.wikipedia_url or "",
            "image_path": _safe_image_url(ev.image, relative=True),
            "needs_research": bool(ev.needs_research) if is_editor else False,
            "is_private": bool(ev.is_private),
            "owner": ev.owner.username if ev.owner else None,
            "sourced_notes": ev_notes_fmt,
            "citations": _fmt_citations(ev_cits.get(ev.id, [])),
            "disputed_facts": _fmt_disputes(ev_dfs.get(ev.id, []), vis_note_ids),
            "research_questions": _fmt_rqs("event", ev, ev_rqs.get(ev.id, [])),
        })

    stories_out = []
    for st in sorted(story_map.values(), key=lambda x: (x.title.lower(), x.id)):
        tl_ok = st.timeline_id and st.timeline_id in tl_map
        stops_out = []
        for se in story_stops_by_story.get(st.id, []):
            ev_ok = se.event_id and se.event_id in event_map
            ov_ok = se.map_overlay_id and se.map_overlay_id in overlay_map
            stops_out.append({
                "sequence": se.sequence,
                "event_export_uid": export_uid("event", se.event_id) if ev_ok else None,
                "event_title": se.event.title if ev_ok else None,
                "heading": se.heading or "",
                "narrative": se.narrative or "",
                "replace_event_description": bool(se.replace_event_description),
                "image_path": _safe_image_url(se.image, relative=True),
                "image_caption": se.image_caption or "",
                "map_overlay_export_uid": export_uid("map_overlay", se.map_overlay_id) if ov_ok else None,
                "map_overlay_title": se.map_overlay.title if ov_ok else None,
                "map_zoom": se.map_zoom,
            })

        stories_out.append({
            "export_uid": export_uid("story", st.id),
            "id": st.id,
            "title": st.title,
            "subtitle": st.subtitle or "",
            "description": st.description or "",
            "conclusion": st.conclusion or "",
            "color": st.color or "#8B5CF6",
            "cover_image_path": _safe_image_url(st.cover_image, relative=True),
            "timeline_export_uid": export_uid("timeline", st.timeline_id) if tl_ok else None,
            "timeline_name": st.timeline.name if tl_ok else None,
            "tags": _fmt_tags(st),
            "needs_research": bool(st.needs_research) if is_editor else False,
            "is_private": bool(st.is_private),
            "owner": st.owner.username if st.owner else None,
            "sourced_notes": _fmt_notes(st, st_notes.get(st.id, [])),
            "research_questions": _fmt_rqs("story", st, st_rqs.get(st.id, [])),
            "stops": stops_out,
        })

    overlays_out = []
    for ov in sorted(overlay_map.values(), key=lambda x: (x.z_order, x.id)):
        tl_ok = ov.timeline_id and ov.timeline_id in tl_map
        src_ok = ov.source_id and ov.source_id in source_map
        overlays_out.append({
            "export_uid": export_uid("map_overlay", ov.id),
            "id": ov.id,
            "title": ov.title,
            "description": ov.description or "",
            "map_type": ov.map_type,
            "timeline_export_uid": export_uid("timeline", ov.timeline_id) if tl_ok else None,
            "timeline_name": ov.timeline.name if tl_ok else None,
            "source_export_uid": export_uid("source", ov.source_id) if src_ok else None,
            "source_title": ov.source.title if src_ok else None,
            "map_date": ov.get_historical_iso("map_date"),
            "map_date_jdn": ov.get_historical_jdn("map_date"),
            "map_date_granularity": ov.map_date_granularity or "year",
            "image_path": _safe_image_url(ov.image, relative=True),
            "corners": ov.corners or {},
            "default_opacity": ov.default_opacity,
            "z_order": ov.z_order,
            "folder_path": ov.folder_path or "",
            "is_private": bool(ov.is_private),
            "owner": ov.owner.username if ov.owner else None,
        })

    annotations_out = []
    for ann in sorted(annotation_map.values(), key=lambda x: x.id):
        tl_ok = ann.timeline_id and ann.timeline_id in tl_map
        ov_ok = ann.overlay_id and ann.overlay_id in overlay_map
        ev_ok = ann.event_id and ann.event_id in event_map
        loc_ok = ann.location_id and ann.location_id in location_map
        src_ok = ann.source_id and ann.source_id in source_map
        m2m_ov_uids = []
        seen_ov_uids = set()
        for mo in ann.map_overlays.all():
            if mo.id in overlay_map:
                uid = export_uid("map_overlay", mo.id)
                if uid not in seen_ov_uids:
                    seen_ov_uids.add(uid)
                    m2m_ov_uids.append(uid)
        if ov_ok:
            legacy_uid = export_uid("map_overlay", ann.overlay_id)
            if legacy_uid not in seen_ov_uids:
                seen_ov_uids.add(legacy_uid)
                m2m_ov_uids.insert(0, legacy_uid)
        annotations_out.append({
            "export_uid": export_uid("map_annotation", ann.id),
            "id": ann.id,
            "timeline_export_uid": export_uid("timeline", ann.timeline_id) if tl_ok else None,
            "overlay_export_uid": export_uid("map_overlay", ann.overlay_id) if ov_ok else None,
            "map_overlay_export_uids": m2m_ov_uids,
            "folder_path": ann.folder_path or "",
            "kind": ann.kind,
            "label": ann.label,
            "notes": ann.notes or "",
            "image_path": _safe_image_url(ann.image, relative=True),
            "image_attribution": ann.image_attribution or "",
            "image_source_url": ann.image_source_url or "",
            "image_license": ann.image_license or "",
            "color": ann.color or "#2563eb",
            "style": ann.style or {},
            "geometry": ann.geometry or {},
            "people_export_uids": [
                export_uid("person", p.id) for p in ann.people.all() if p.id in person_map
            ],
            "event_export_uid": export_uid("event", ann.event_id) if ev_ok else None,
            "location_export_uid": export_uid("location", ann.location_id) if loc_ok else None,
            "source_export_uid": export_uid("source", ann.source_id) if src_ok else None,
            "is_private": bool(ann.is_private),
            "owner": ann.owner.username if ann.owner else None,
        })

    merge_audit_logs_out = []
    if is_editor:
        logs_qs = MergeAuditLog.objects.select_related("merged_by").all()
        merge_audit_logs_out = [serialize_merge_audit_log(m) for m in logs_qs]

    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "scope": {"timeline_ids": parsed_tl_ids if parsed_tl_ids else None},
        "tags": tags_out,
        "timelines": timelines_out,
        "sources": sources_out,
        "locations": locations_out,
        "people": people_out,
        "events": events_out,
        "stories": stories_out,
        "map_overlays": overlays_out,
        "map_annotations": annotations_out,
        "research_questions": flat_research_questions if is_editor else [],
        "merge_audit_logs": merge_audit_logs_out,
    }


def serialize_workspace_bundle_bytes(user=None, timeline_ids=None, compact=False) -> bytes:
    """
    Serializes `export_workspace_bundle` into validated UTF-8 JSON bytes.
    Raises ValueError if serialization produces empty or incomplete JSON.
    """
    bundle = export_workspace_bundle(user=user, timeline_ids=timeline_ids)
    if compact:
        raw_text = json.dumps(bundle, cls=DjangoJSONEncoder, ensure_ascii=False, separators=(",", ":"))
    else:
        raw_text = json.dumps(bundle, cls=DjangoJSONEncoder, ensure_ascii=False, indent=2)
    payload_bytes = raw_text.encode("utf-8")
    stripped = payload_bytes.strip()
    if not stripped.startswith(b"{") or not stripped.endswith(b"}"):
        raise ValueError("Serialized JSON export failed completeness validation.")
    return payload_bytes
