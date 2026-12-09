from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q

from .models import (
    DisputedFact,
    EntityCitation,
    EventImage,
    EventParticipant,
    Location,
    LocationAlias,
    MapAnnotation,
    MapOverlay,
    MergeAuditLog,
    Person,
    PersonAlias,
    PersonRelationship,
    ResearchQuestion,
    Source,
    SourcedNote,
    StoryEvent,
    Tag,
    TimelineEvent,
)
from .permissions import can_edit_entity, can_use_workspace_editor

ENTITY_MODEL_MAP = {
    'person': Person,
    'location': Location,
    'event': TimelineEvent,
    'source': Source,
    'tag': Tag,
}


def _entity_label(entity_type, obj):
    if entity_type in ('source', 'event'):
        return obj.title
    return obj.name


def _validate_merge_inputs(entity_type, survivor, absorbed, user=None):
    etype = (entity_type or '').strip().lower()
    if etype not in ENTITY_MODEL_MAP:
        raise ValueError(f"Unsupported merge entity type: {entity_type!r}")
    model_cls = ENTITY_MODEL_MAP[etype]
    if not isinstance(survivor, model_cls) or not isinstance(absorbed, model_cls):
        raise ValueError(f"Both survivor and absorbed must be {model_cls.__name__} instances.")
    if survivor.pk is None or absorbed.pk is None:
        raise ValueError("Both survivor and absorbed must be saved in the database.")
    if survivor.pk == absorbed.pk:
        raise ValueError("Cannot merge a record into itself.")

    if user is not None:
        if etype == 'tag':
            if not can_use_workspace_editor(user):
                raise PermissionError("You do not have permission to merge tags.")
        else:
            if not (can_edit_entity(user, survivor) and can_edit_entity(user, absorbed)):
                raise PermissionError("You do not have edit permissions on both records.")

    return etype, model_cls


def _is_ancestor(candidate_ancestor_id, node, model_cls):
    """Cycle-safe check whether `candidate_ancestor_id` is in `node`'s parent chain."""
    seen = set()
    curr = node
    while curr is not None and curr.pk is not None and curr.pk not in seen:
        if curr.pk == candidate_ancestor_id:
            return True
        seen.add(curr.pk)
        curr = curr.parent
    return False


def _repoint_hierarchy_children(model_cls, survivor, absorbed):
    """Re-points children (and survivor's parent if needed) without creating cycles."""
    if survivor.parent_id == absorbed.id:
        if absorbed.parent_id and absorbed.parent_id != survivor.id and not _is_ancestor(survivor.id, absorbed.parent, model_cls):
            survivor.parent_id = absorbed.parent_id
        else:
            survivor.parent_id = None

    for child in model_cls.objects.filter(parent=absorbed).select_related('parent'):
        if child.id == survivor.id:
            continue
        if _is_ancestor(child.id, survivor, model_cls):
            child.parent = None
        else:
            child.parent = survivor
        child.save(update_fields=['parent'])

    if survivor.parent_id is None and absorbed.parent_id is not None and absorbed.parent_id != survivor.id:
        if not _is_ancestor(survivor.id, absorbed.parent, model_cls):
            survivor.parent_id = absorbed.parent_id


def _copy_historical_date_if_blank(survivor, absorbed, field_name):
    """Copies a historical date (JDN + DateField + precision + granularity) if blank on survivor."""
    surv_jdn = survivor.get_historical_jdn(field_name)
    surv_d = getattr(survivor, field_name, None)
    if surv_jdn is not None or surv_d is not None:
        return False
    abs_jdn = absorbed.get_historical_jdn(field_name)
    if abs_jdn is None:
        return False
    survivor.set_historical_date(field_name, abs_jdn)
    for suffix in ('precision', 'granularity'):
        attr = f'{field_name}_{suffix}'
        if hasattr(survivor, attr) and hasattr(absorbed, attr):
            val = getattr(absorbed, attr, None)
            if val:
                setattr(survivor, attr, val)
    return True


def _copy_scalar_if_blank(survivor, absorbed, field_name, blank_values=(None, '')):
    cur = getattr(survivor, field_name, None)
    if cur not in blank_values:
        return False
    val = getattr(absorbed, field_name, None)
    if val in blank_values:
        return False
    setattr(survivor, field_name, val)
    return True


def _transfer_generic_relations(model_cls, survivor, absorbed):
    """
    Re-points EntityCitation, SourcedNote, DisputedFact, and ResearchQuestion
    from `absorbed` to `survivor` before `absorbed` is deleted.
    """
    ct = ContentType.objects.get_for_model(model_cls)

    existing_cits = {
        (c.field_name, c.source_id): c
        for c in EntityCitation.objects.filter(content_type=ct, object_id=survivor.pk)
    }
    cit_transferred = 0
    cit_merged = 0
    cit_ids = []
    for cit in EntityCitation.objects.filter(content_type=ct, object_id=absorbed.pk):
        cit_ids.append(cit.id)
        key = (cit.field_name, cit.source_id)
        if key in existing_cits:
            surv_cit = existing_cits[key]
            if not (surv_cit.citation_detail or '').strip() and (cit.citation_detail or '').strip():
                surv_cit.citation_detail = cit.citation_detail
                surv_cit.save(update_fields=['citation_detail'])
            cit.delete()
            cit_merged += 1
        else:
            cit.object_id = survivor.pk
            cit.save(update_fields=['object_id'])
            existing_cits[key] = cit
            cit_transferred += 1

    note_qs = SourcedNote.objects.filter(content_type=ct, object_id=absorbed.pk)
    note_ids = list(note_qs.values_list('id', flat=True))
    notes_count = note_qs.update(object_id=survivor.pk)

    dispute_qs = DisputedFact.objects.filter(content_type=ct, object_id=absorbed.pk)
    dispute_ids = list(dispute_qs.values_list('id', flat=True))
    disputes_count = dispute_qs.update(object_id=survivor.pk)

    rq_qs = ResearchQuestion.objects.filter(content_type=ct, object_id=absorbed.pk)
    rq_ids = list(rq_qs.values_list('id', flat=True))
    rqs_count = rq_qs.update(object_id=survivor.pk)

    return {
        'counts': {
            'citations': cit_transferred + cit_merged,
            'citations_repointed': cit_transferred,
            'citations_deduplicated': cit_merged,
            'notes': notes_count,
            'disputes': disputes_count,
            'research_questions': rqs_count,
        },
        'ids': {
            'citation_ids': cit_ids,
            'note_ids': note_ids,
            'dispute_ids': dispute_ids,
            'research_question_ids': rq_ids,
        },
    }


def _generic_relation_preview(model_cls, survivor, absorbed):
    ct = ContentType.objects.get_for_model(model_cls)
    surv_cit_keys = set(
        EntityCitation.objects.filter(content_type=ct, object_id=survivor.pk).values_list('field_name', 'source_id')
    )
    abs_cits = list(EntityCitation.objects.filter(content_type=ct, object_id=absorbed.pk).values_list('field_name', 'source_id'))
    cit_dups = sum(1 for k in abs_cits if k in surv_cit_keys)
    notes_count = SourcedNote.objects.filter(content_type=ct, object_id=absorbed.pk).count()
    disputes_count = DisputedFact.objects.filter(content_type=ct, object_id=absorbed.pk).count()
    rqs_count = ResearchQuestion.objects.filter(content_type=ct, object_id=absorbed.pk).count()
    return {
        'citations': len(abs_cits),
        'citations_deduplicated': cit_dups,
        'notes': notes_count,
        'disputes': disputes_count,
        'research_questions': rqs_count,
    }


def preview_merge(entity_type, survivor, absorbed, user=None):
    """
    Read-only dry-run of merging `absorbed` into `survivor`.
    Returns transfer counts, blank fields that will be filled, and warnings.
    """
    etype, model_cls = _validate_merge_inputs(entity_type, survivor, absorbed, user=user)
    gen = _generic_relation_preview(model_cls, survivor, absorbed)

    summary = {
        'events': 0,
        'relationships': 0,
        'citations': gen['citations'],
        'notes': gen['notes'],
        'disputes': gen['disputes'],
        'aliases': 0,
        'research_questions': gen['research_questions'],
    }
    fields_to_fill = []
    warnings = []

    if gen['citations_deduplicated']:
        warnings.append(
            f"{gen['citations_deduplicated']} duplicate field citation(s) will be merged into existing survivor citations."
        )

    if etype == 'person':
        surv_ep_events = set(EventParticipant.objects.filter(person=survivor).values_list('event_id', flat=True))
        abs_ep_events = list(EventParticipant.objects.filter(person=absorbed).values_list('event_id', flat=True))
        ep_dups = sum(1 for eid in abs_ep_events if eid in surv_ep_events)
        summary['events'] = len(abs_ep_events)
        if ep_dups:
            warnings.append(f"{ep_dups} shared event participation(s) will merge roles/sources cleanly.")

        abs_rels = list(
            PersonRelationship.objects.filter(Q(from_person=absorbed) | Q(to_person=absorbed))
        )
        surv_rel_keys = set(
            PersonRelationship.objects.filter(Q(from_person=survivor) | Q(to_person=survivor)).values_list(
                'from_person_id', 'to_person_id', 'relationship_type', 'start_date_jdn', 'end_date_jdn'
            )
        )
        self_loops = 0
        dup_rels = 0
        kept_rels = 0
        for rel in abs_rels:
            nf = survivor.id if rel.from_person_id == absorbed.id else rel.from_person_id
            nt = survivor.id if rel.to_person_id == absorbed.id else rel.to_person_id
            if nf == nt:
                self_loops += 1
            elif (nf, nt, rel.relationship_type, rel.start_date_jdn, rel.end_date_jdn) in surv_rel_keys:
                dup_rels += 1
            else:
                kept_rels += 1
        summary['relationships'] = kept_rels
        if self_loops:
            warnings.append(f"{self_loops} self-loop relationship(s) between these two records will be dropped.")
        if dup_rels:
            warnings.append(f"{dup_rels} duplicate relationship edge(s) will be deduplicated.")

        surv_alias_names = {a.name.strip().lower() for a in survivor.aliases.all()}
        surv_alias_names.add(survivor.name.strip().lower())
        new_aliases = 0
        if absorbed.name.strip().lower() not in surv_alias_names:
            new_aliases += 1
            surv_alias_names.add(absorbed.name.strip().lower())
        for al in absorbed.aliases.all():
            if al.name.strip().lower() not in surv_alias_names:
                new_aliases += 1
                surv_alias_names.add(al.name.strip().lower())
        summary['aliases'] = new_aliases
        summary['map_annotations'] = absorbed.map_annotations.count()
        summary['attachments'] = absorbed.attachments.count()

        for fname in ('description', 'disambiguation', 'burial_location', 'wikipedia_url', 'link'):
            if not getattr(survivor, fname, None) and getattr(absorbed, fname, None):
                fields_to_fill.append(fname)
        if survivor.get_historical_jdn('birth_date') is None and absorbed.get_historical_jdn('birth_date') is not None:
            fields_to_fill.append('birth_date')
        if survivor.get_historical_jdn('death_date') is None and absorbed.get_historical_jdn('death_date') is not None:
            fields_to_fill.append('death_date')
        if survivor.birth_location_id is None and absorbed.birth_location_id is not None:
            fields_to_fill.append('birth_location')
        if survivor.death_location_id is None and absorbed.death_location_id is not None:
            fields_to_fill.append('death_location')
        if not survivor.image and absorbed.image:
            fields_to_fill.append('image')

    elif etype == 'location':
        ev_count = TimelineEvent.objects.filter(Q(location=absorbed) | Q(end_location=absorbed)).count()
        summary['events'] = ev_count
        summary['children'] = Location.objects.filter(parent=absorbed).exclude(id=survivor.id).count()
        summary['map_annotations'] = MapAnnotation.objects.filter(location=absorbed).count()
        summary['births_deaths'] = Person.objects.filter(Q(birth_location=absorbed) | Q(death_location=absorbed)).count()
        summary['attachments'] = absorbed.attachments.count()

        surv_alias_names = {a.name.strip().lower() for a in survivor.aliases.all()}
        surv_alias_names.add(survivor.name.strip().lower())
        new_aliases = 0
        if absorbed.name.strip().lower() not in surv_alias_names:
            new_aliases += 1
            surv_alias_names.add(absorbed.name.strip().lower())
        for al in absorbed.aliases.all():
            if al.name.strip().lower() not in surv_alias_names:
                new_aliases += 1
                surv_alias_names.add(al.name.strip().lower())
        summary['aliases'] = new_aliases

        for fname in ('coordinates', 'description', 'wikipedia_url', 'link'):
            if not getattr(survivor, fname, None) and getattr(absorbed, fname, None):
                fields_to_fill.append(fname)
        if survivor.get_historical_jdn('established_date') is None and absorbed.get_historical_jdn('established_date') is not None:
            fields_to_fill.append('established_date')
        if survivor.get_historical_jdn('ceased_date') is None and absorbed.get_historical_jdn('ceased_date') is not None:
            fields_to_fill.append('ceased_date')
        if not survivor.image and absorbed.image:
            fields_to_fill.append('image')

    elif etype == 'event':
        surv_ep_pids = set(EventParticipant.objects.filter(event=survivor).values_list('person_id', flat=True))
        abs_ep_pids = list(EventParticipant.objects.filter(event=absorbed).values_list('person_id', flat=True))
        ep_dups = sum(1 for pid in abs_ep_pids if pid in surv_ep_pids)
        summary['participants'] = len(abs_ep_pids)
        if ep_dups:
            warnings.append(f"{ep_dups} shared participant(s) will merge roles/sources cleanly.")

        summary['children'] = TimelineEvent.objects.filter(parent=absorbed).exclude(id=survivor.id).count()
        summary['map_annotations'] = MapAnnotation.objects.filter(event=absorbed).count()
        summary['attachments'] = absorbed.attachments.count()
        extra_img = 1 if (survivor.image and absorbed.image and survivor.image.name != absorbed.image.name) else 0
        summary['images'] = EventImage.objects.filter(event=absorbed).count() + extra_img

        surv_story_ids = set(StoryEvent.objects.filter(event=survivor).values_list('story_id', flat=True))
        abs_story_ids = list(StoryEvent.objects.filter(event=absorbed).values_list('story_id', flat=True))
        story_dups = sum(1 for sid in abs_story_ids if sid in surv_story_ids)
        summary['stories'] = len(abs_story_ids)
        if story_dups:
            warnings.append(f"{story_dups} shared story stop(s) will be deduplicated cleanly.")

        summary['tags'] = absorbed.tags.exclude(id__in=survivor.tags.values_list('id', flat=True)).count()
        summary['timelines'] = absorbed.timelines.exclude(id__in=survivor.timelines.values_list('id', flat=True)).count()

        for fname in ('description', 'link', 'wikipedia_url', 'start_time', 'end_time', 'day_order'):
            if getattr(survivor, fname, None) in (None, '') and getattr(absorbed, fname, None) not in (None, ''):
                fields_to_fill.append(fname)
        if survivor.location_id is None and absorbed.location_id is not None:
            fields_to_fill.append('location')
        if survivor.end_location_id is None and absorbed.end_location_id is not None:
            fields_to_fill.append('end_location')
        if survivor.get_historical_jdn('start_date') is None and absorbed.get_historical_jdn('start_date') is not None:
            fields_to_fill.append('start_date')
        if survivor.get_historical_jdn('end_date') is None and absorbed.get_historical_jdn('end_date') is not None:
            fields_to_fill.append('end_date')
        if not survivor.image and absorbed.image:
            fields_to_fill.append('image')

        abs_title_clean = (absorbed.title or '').strip()
        surv_title_clean = (survivor.title or '').strip()
        abs_desc_clean = (absorbed.description or '').strip()
        surv_desc_clean = (survivor.description or '').strip()
        if (abs_title_clean and abs_title_clean.lower() != surv_title_clean.lower()) or (
            abs_desc_clean and surv_desc_clean and abs_desc_clean != surv_desc_clean
        ):
            warnings.append(
                "Distinct absorbed title/description will be preserved as a private note on the surviving event."
            )

    elif etype == 'source':
        surv_keys = set(
            EntityCitation.objects.filter(source=survivor).values_list('content_type_id', 'object_id', 'field_name')
        )
        abs_cits = list(
            EntityCitation.objects.filter(source=absorbed).values_list('content_type_id', 'object_id', 'field_name')
        )
        cit_dups = sum(1 for k in abs_cits if k in surv_keys)
        summary['citations'] += len(abs_cits)
        if cit_dups:
            warnings.append(f"{cit_dups} duplicate EntityCitation row(s) referencing this source will be deduplicated.")
        summary['notes'] += SourcedNote.objects.filter(source=absorbed).count()
        summary['disputes'] += DisputedFact.objects.filter(source=absorbed).count()
        summary['relationships'] = PersonRelationship.objects.filter(source=absorbed).count()
        summary['events'] = EventParticipant.objects.filter(source=absorbed).count()
        summary['children'] = Source.objects.filter(parent=absorbed).exclude(id=survivor.id).count()
        summary['map_overlays'] = MapOverlay.objects.filter(source=absorbed).count()
        summary['map_annotations'] = MapAnnotation.objects.filter(source=absorbed).count()
        summary['attachments'] = absorbed.attachments.count()

        for fname in ('author', 'publication_date', 'archive_reference', 'url'):
            if not getattr(survivor, fname, None) and getattr(absorbed, fname, None):
                fields_to_fill.append(fname)
        if survivor.get_historical_jdn('original_date') is None and absorbed.get_historical_jdn('original_date') is not None:
            fields_to_fill.append('original_date')
        if survivor.source_tier in ('unspecified', '', None) and absorbed.source_tier not in ('unspecified', '', None):
            fields_to_fill.append('source_tier')

    elif etype == 'tag':
        summary['events'] = absorbed.tagged_events.count()
        summary['people'] = absorbed.people.count()
        summary['locations'] = absorbed.locations.count()
        summary['sources'] = absorbed.sources.count()
        summary['stories'] = absorbed.stories.count()
        if not survivor.researcher_notes and absorbed.researcher_notes:
            fields_to_fill.append('researcher_notes')

    return {
        'entity_type': etype,
        'survivor': {'id': survivor.id, 'label': _entity_label(etype, survivor)},
        'absorbed': {'id': absorbed.id, 'label': _entity_label(etype, absorbed)},
        'summary': summary,
        'fields_to_fill': fields_to_fill,
        'warnings': warnings,
    }


def _snapshot_absorbed(etype, absorbed):
    if etype == 'person':
        return {
            'id': absorbed.id,
            'name': absorbed.name,
            'disambiguation': absorbed.disambiguation or '',
            'description': absorbed.description or '',
            'birth_date': absorbed.get_historical_iso('birth_date'),
            'death_date': absorbed.get_historical_iso('death_date'),
            'birth_location_id': absorbed.birth_location_id,
            'death_location_id': absorbed.death_location_id,
            'burial_location': absorbed.burial_location or '',
            'gender': absorbed.gender or '',
            'wikipedia_url': absorbed.wikipedia_url or '',
            'link': absorbed.link or '',
            'is_private': bool(absorbed.is_private),
            'alias_names': list(absorbed.aliases.values_list('name', flat=True)),
            'tag_ids': list(absorbed.tags.values_list('id', flat=True)),
        }
    if etype == 'location':
        return {
            'id': absorbed.id,
            'name': absorbed.name,
            'parent_id': absorbed.parent_id,
            'coordinates': absorbed.coordinates or '',
            'description': absorbed.description or '',
            'established_date': absorbed.get_historical_iso('established_date'),
            'ceased_date': absorbed.get_historical_iso('ceased_date'),
            'wikipedia_url': absorbed.wikipedia_url or '',
            'link': absorbed.link or '',
            'is_private': bool(absorbed.is_private),
            'alias_names': list(absorbed.aliases.values_list('name', flat=True)),
            'tag_ids': list(absorbed.tags.values_list('id', flat=True)),
        }
    if etype == 'event':
        return {
            'id': absorbed.id,
            'title': absorbed.title,
            'parent_id': absorbed.parent_id,
            'description': absorbed.description or '',
            'start_date': absorbed.get_historical_iso('start_date'),
            'end_date': absorbed.get_historical_iso('end_date'),
            'location_id': absorbed.location_id,
            'end_location_id': absorbed.end_location_id,
            'link': absorbed.link or '',
            'wikipedia_url': absorbed.wikipedia_url or '',
            'is_private': bool(absorbed.is_private),
            'is_era_band': bool(absorbed.is_era_band),
            'participant_person_ids': list(EventParticipant.objects.filter(event=absorbed).values_list('person_id', flat=True)),
            'timeline_ids': list(absorbed.timelines.values_list('id', flat=True)),
            'tag_ids': list(absorbed.tags.values_list('id', flat=True)),
        }
    if etype == 'source':
        return {
            'id': absorbed.id,
            'title': absorbed.title,
            'parent_id': absorbed.parent_id,
            'source_tier': absorbed.source_tier,
            'author': absorbed.author or '',
            'publication_date': absorbed.publication_date or '',
            'archive_reference': absorbed.archive_reference or '',
            'original_date': absorbed.get_historical_iso('original_date'),
            'url': absorbed.url or '',
            'is_private': bool(absorbed.is_private),
            'tag_ids': list(absorbed.tags.values_list('id', flat=True)),
        }
    return {
        'id': absorbed.id,
        'name': absorbed.name,
        'color': absorbed.color,
        'researcher_notes': absorbed.researcher_notes or '',
        'needs_research': bool(absorbed.needs_research),
    }


@transaction.atomic
def execute_merge(entity_type, survivor, absorbed, user=None):
    """
    Atomically merges `absorbed` into `survivor`, writes a `MergeAuditLog`,
    and deletes `absorbed`. Returns `(survivor, audit_log)`.
    """
    etype, model_cls = _validate_merge_inputs(entity_type, survivor, absorbed, user=user)
    survivor_label = _entity_label(etype, survivor)
    absorbed_label = _entity_label(etype, absorbed)

    snapshot = _snapshot_absorbed(etype, absorbed)
    snapshot['before'] = _snapshot_absorbed(etype, survivor)
    summary = {
        'events': 0,
        'relationships': 0,
        'citations': 0,
        'notes': 0,
        'disputes': 0,
        'aliases': 0,
        'research_questions': 0,
    }

    gen = _transfer_generic_relations(model_cls, survivor, absorbed)
    summary['citations'] = gen['counts']['citations']
    summary['notes'] = gen['counts']['notes']
    summary['disputes'] = gen['counts']['disputes']
    summary['research_questions'] = gen['counts']['research_questions']
    snapshot['transferred_ids'] = gen['ids']

    if etype == 'person':
        # 1. Aliases (preserve absorbed.name + transfer non-duplicate aliases)
        seen_names = {a.name.strip().lower() for a in survivor.aliases.all()}
        seen_names.add(survivor.name.strip().lower())
        aliases_created = 0
        abs_name_clean = absorbed.name.strip()
        if abs_name_clean and abs_name_clean.lower() not in seen_names:
            PersonAlias.objects.create(person=survivor, name=abs_name_clean, alias_type='variant')
            seen_names.add(abs_name_clean.lower())
            aliases_created += 1
        for al in absorbed.aliases.all():
            al_key = al.name.strip().lower()
            if al_key and al_key not in seen_names:
                al.person = survivor
                al.save(update_fields=['person'])
                seen_names.add(al_key)
                aliases_created += 1
            else:
                al.delete()
        summary['aliases'] = aliases_created

        # 2. EventParticipant (handle unique_event_participant collisions)
        surv_eps = {ep.event_id: ep for ep in EventParticipant.objects.filter(person=survivor)}
        ep_count = 0
        ep_event_ids = []
        for ep in EventParticipant.objects.filter(person=absorbed):
            ep_event_ids.append(ep.event_id)
            if ep.event_id in surv_eps:
                surv_ep = surv_eps[ep.event_id]
                changed = []
                if not (surv_ep.role or '').strip() and (ep.role or '').strip():
                    surv_ep.role = ep.role
                    changed.append('role')
                if surv_ep.source_id is None and ep.source_id is not None:
                    surv_ep.source_id = ep.source_id
                    changed.append('source')
                if changed:
                    surv_ep.save(update_fields=changed)
                ep.delete()
            else:
                ep.person = survivor
                ep.save(update_fields=['person'])
                surv_eps[ep.event_id] = ep
            ep_count += 1
        summary['events'] = ep_count
        snapshot['transferred_ids']['event_ids'] = ep_event_ids

        # 3. PersonRelationship (drop self-loops & deduplicate)
        surv_rel_keys = set(
            PersonRelationship.objects.filter(Q(from_person=survivor) | Q(to_person=survivor)).values_list(
                'from_person_id', 'to_person_id', 'relationship_type', 'start_date_jdn', 'end_date_jdn'
            )
        )
        rel_count = 0
        for rel in PersonRelationship.objects.filter(Q(from_person=absorbed) | Q(to_person=absorbed)):
            new_from = survivor.id if rel.from_person_id == absorbed.id else rel.from_person_id
            new_to = survivor.id if rel.to_person_id == absorbed.id else rel.to_person_id
            key = (new_from, new_to, rel.relationship_type, rel.start_date_jdn, rel.end_date_jdn)
            if new_from == new_to or key in surv_rel_keys:
                rel.delete(sync_inverse=False)
            else:
                rel.from_person_id = new_from
                rel.to_person_id = new_to
                rel.save(update_fields=['from_person', 'to_person'], sync_inverse=False)
                surv_rel_keys.add(key)
                rel_count += 1
        for rel in PersonRelationship.objects.filter(Q(from_person=survivor) | Q(to_person=survivor)):
            if rel.from_person_id != rel.to_person_id:
                rel.save(sync_inverse=True)
        summary['relationships'] = rel_count

        # 4. M2Ms
        for ann in absorbed.map_annotations.all():
            ann.people.add(survivor)
            ann.people.remove(absorbed)
        for att in absorbed.attachments.all():
            att.people.add(survivor)
            att.people.remove(absorbed)
        survivor.tags.add(*absorbed.tags.all())

        # 5. Fill blank scalar fields
        for fname in ('description', 'disambiguation', 'burial_location', 'wikipedia_url', 'link'):
            _copy_scalar_if_blank(survivor, absorbed, fname)
        _copy_historical_date_if_blank(survivor, absorbed, 'birth_date')
        _copy_historical_date_if_blank(survivor, absorbed, 'death_date')
        if survivor.birth_location_id is None and absorbed.birth_location_id is not None:
            survivor.birth_location_id = absorbed.birth_location_id
        if survivor.death_location_id is None and absorbed.death_location_id is not None:
            survivor.death_location_id = absorbed.death_location_id
        if not survivor.image and absorbed.image:
            survivor.image = absorbed.image
        if survivor.gender in ('unknown', '', None) and absorbed.gender not in ('unknown', '', None):
            survivor.gender = absorbed.gender
            if absorbed.gender == 'other' and not survivor.gender_custom and absorbed.gender_custom:
                survivor.gender_custom = absorbed.gender_custom
        survivor.save()

    elif etype == 'location':
        # 1. Aliases
        seen_names = {a.name.strip().lower() for a in survivor.aliases.all()}
        seen_names.add(survivor.name.strip().lower())
        aliases_created = 0
        abs_name_clean = absorbed.name.strip()
        if abs_name_clean and abs_name_clean.lower() not in seen_names:
            LocationAlias.objects.create(location=survivor, name=abs_name_clean)
            seen_names.add(abs_name_clean.lower())
            aliases_created += 1
        for al in absorbed.aliases.all():
            al_key = al.name.strip().lower()
            if al_key and al_key not in seen_names:
                al.location = survivor
                al.save(update_fields=['location'])
                seen_names.add(al_key)
                aliases_created += 1
            else:
                al.delete()
        summary['aliases'] = aliases_created

        # 2. Hierarchy
        _repoint_hierarchy_children(Location, survivor, absorbed)

        # 3. Foreign keys
        ev_start_count = TimelineEvent.objects.filter(location=absorbed).update(location=survivor)
        ev_end_count = TimelineEvent.objects.filter(end_location=absorbed).update(end_location=survivor)
        summary['events'] = ev_start_count + ev_end_count
        Person.objects.filter(birth_location=absorbed).update(birth_location=survivor)
        Person.objects.filter(death_location=absorbed).update(death_location=survivor)
        MapAnnotation.objects.filter(location=absorbed).update(location=survivor)

        # 4. M2Ms
        for att in absorbed.attachments.all():
            att.locations.add(survivor)
            att.locations.remove(absorbed)
        survivor.tags.add(*absorbed.tags.all())

        # 5. Blank scalar fields
        for fname in ('coordinates', 'description', 'wikipedia_url', 'link'):
            _copy_scalar_if_blank(survivor, absorbed, fname)
        _copy_historical_date_if_blank(survivor, absorbed, 'established_date')
        _copy_historical_date_if_blank(survivor, absorbed, 'ceased_date')
        if not survivor.image and absorbed.image:
            survivor.image = absorbed.image
        survivor.save()

    elif etype == 'event':
        # 1. EventParticipant (handle unique_event_participant collisions)
        surv_eps = {ep.person_id: ep for ep in EventParticipant.objects.filter(event=survivor)}
        ep_count = 0
        ep_person_ids = []
        for ep in EventParticipant.objects.filter(event=absorbed):
            ep_person_ids.append(ep.person_id)
            if ep.person_id in surv_eps:
                surv_ep = surv_eps[ep.person_id]
                changed = []
                abs_role = (ep.role or '').strip()
                surv_role = (surv_ep.role or '').strip()
                if not surv_role and abs_role:
                    surv_ep.role = abs_role[:100]
                    changed.append('role')
                elif surv_role and abs_role and abs_role.lower() not in surv_role.lower():
                    surv_ep.role = f"{surv_role}; {abs_role}"[:100]
                    changed.append('role')
                if surv_ep.source_id is None and ep.source_id is not None:
                    surv_ep.source_id = ep.source_id
                    changed.append('source')
                if changed:
                    surv_ep.save(update_fields=changed)
                ep.delete()
            else:
                ep.event = survivor
                ep.save(update_fields=['event'])
                surv_eps[ep.person_id] = ep
            ep_count += 1
        summary['participants'] = ep_count
        snapshot['transferred_ids']['participant_person_ids'] = ep_person_ids

        # 2. Hierarchy (re-parent child events without cycles)
        summary['children'] = TimelineEvent.objects.filter(parent=absorbed).exclude(id=survivor.id).count()
        _repoint_hierarchy_children(TimelineEvent, survivor, absorbed)

        # 3. Map annotations
        summary['map_annotations'] = MapAnnotation.objects.filter(event=absorbed).update(event=survivor)

        # 4. EventImage gallery + primary image
        img_count = EventImage.objects.filter(event=absorbed).update(event=survivor)
        if not survivor.image and absorbed.image:
            survivor.image = absorbed.image
        elif survivor.image and absorbed.image and survivor.image.name != absorbed.image.name:
            EventImage.objects.create(
                event=survivor,
                image=absorbed.image,
                caption=(absorbed.title or '')[:255],
            )
            img_count += 1
        summary['images'] = img_count

        # 5. StoryEvent stops (handle unique_story_event_when_linked)
        surv_stories = {se.story_id: se for se in StoryEvent.objects.filter(event=survivor)}
        story_count = 0
        for se in StoryEvent.objects.filter(event=absorbed):
            if se.story_id in surv_stories:
                surv_se = surv_stories[se.story_id]
                changed = []
                if not (surv_se.heading or '').strip() and (se.heading or '').strip():
                    surv_se.heading = se.heading
                    changed.append('heading')
                if not (surv_se.narrative or '').strip() and (se.narrative or '').strip():
                    surv_se.narrative = se.narrative
                    changed.append('narrative')
                if changed:
                    surv_se.save(update_fields=changed)
                se.delete()
            else:
                se.event = survivor
                se.save(update_fields=['event'])
                surv_stories[se.story_id] = se
            story_count += 1
        summary['stories'] = story_count

        # 6. M2Ms (Attachments, Tags, Timelines)
        att_count = 0
        for att in absorbed.attachments.all():
            att.events.add(survivor)
            att.events.remove(absorbed)
            att_count += 1
        summary['attachments'] = att_count

        new_tags = list(absorbed.tags.exclude(id__in=survivor.tags.values_list('id', flat=True)))
        if new_tags:
            survivor.tags.add(*new_tags)
        summary['tags'] = len(new_tags)

        new_timelines = list(absorbed.timelines.exclude(id__in=survivor.timelines.values_list('id', flat=True)))
        if new_timelines:
            survivor.timelines.add(*new_timelines)
        summary['timelines'] = len(new_timelines)

        # 7. Fill blank scalar & historical date fields
        surv_desc_before = (survivor.description or '').strip()
        for fname in ('description', 'link', 'wikipedia_url', 'start_time', 'end_time', 'day_order'):
            _copy_scalar_if_blank(survivor, absorbed, fname)
        _copy_historical_date_if_blank(survivor, absorbed, 'start_date')
        _copy_historical_date_if_blank(survivor, absorbed, 'end_date')
        if survivor.location_id is None and absorbed.location_id is not None:
            survivor.location_id = absorbed.location_id
        if survivor.end_location_id is None and absorbed.end_location_id is not None:
            survivor.end_location_id = absorbed.end_location_id
        survivor.save()

        # 8. Preserve distinct absorbed title/description as a private SourcedNote
        abs_title = (absorbed.title or '').strip()
        surv_title = (survivor.title or '').strip()
        abs_desc = (absorbed.description or '').strip()
        note_lines = []
        if abs_title and abs_title.lower() != surv_title.lower():
            note_lines.append(f"**Merged Event Title:** {abs_title}")
        if abs_desc and surv_desc_before and abs_desc != surv_desc_before:
            note_lines.append(f"**Merged Event Description:**\n{abs_desc}")
        if note_lines:
            SourcedNote.objects.create(
                content_type=ContentType.objects.get_for_model(TimelineEvent),
                object_id=survivor.pk,
                note_type='note',
                label='Merged Event Record',
                text='\n\n'.join(note_lines),
                is_private=True,
                owner=user if (user and getattr(user, 'is_authenticated', False)) else survivor.owner,
            )
            summary['notes'] += 1

    elif etype == 'source':
        # 1. Hierarchy
        _repoint_hierarchy_children(Source, survivor, absorbed)

        # 2. EntityCitation rows citing `absorbed` as their source
        existing_src_cits = {
            (c.content_type_id, c.object_id, c.field_name): c
            for c in EntityCitation.objects.filter(source=survivor)
        }
        src_cit_count = 0
        for cit in EntityCitation.objects.filter(source=absorbed):
            key = (cit.content_type_id, cit.object_id, cit.field_name)
            if key in existing_src_cits:
                surv_cit = existing_src_cits[key]
                if not (surv_cit.citation_detail or '').strip() and (cit.citation_detail or '').strip():
                    surv_cit.citation_detail = cit.citation_detail
                    surv_cit.save(update_fields=['citation_detail'])
                cit.delete()
            else:
                cit.source = survivor
                cit.save(update_fields=['source'])
                existing_src_cits[key] = cit
            src_cit_count += 1
        summary['citations'] += src_cit_count

        # 3. Direct FKs referencing Source
        summary['notes'] += SourcedNote.objects.filter(source=absorbed).update(source=survivor)
        summary['disputes'] += DisputedFact.objects.filter(source=absorbed).update(source=survivor)
        summary['relationships'] = PersonRelationship.objects.filter(source=absorbed).update(source=survivor)
        summary['events'] = EventParticipant.objects.filter(source=absorbed).update(source=survivor)
        summary['map_overlays'] = MapOverlay.objects.filter(source=absorbed).update(source=survivor)
        summary['map_annotations'] = MapAnnotation.objects.filter(source=absorbed).update(source=survivor)

        # 4. M2Ms
        for att in absorbed.attachments.all():
            att.sources.add(survivor)
            att.sources.remove(absorbed)
        survivor.tags.add(*absorbed.tags.all())

        # 5. Blank scalar fields
        for fname in ('author', 'publication_date', 'archive_reference', 'url'):
            _copy_scalar_if_blank(survivor, absorbed, fname)
        _copy_historical_date_if_blank(survivor, absorbed, 'original_date')
        if survivor.source_tier in ('unspecified', '', None) and absorbed.source_tier not in ('unspecified', '', None):
            survivor.source_tier = absorbed.source_tier
        survivor.save()

    elif etype == 'tag':
        events_list = list(absorbed.tagged_events.all())
        people_list = list(absorbed.people.all())
        locs_list = list(absorbed.locations.all())
        srcs_list = list(absorbed.sources.all())
        stories_list = list(absorbed.stories.all())

        survivor.tagged_events.add(*events_list)
        survivor.people.add(*people_list)
        survivor.locations.add(*locs_list)
        survivor.sources.add(*srcs_list)
        survivor.stories.add(*stories_list)

        summary['events'] = len(events_list)
        summary['people'] = len(people_list)
        summary['locations'] = len(locs_list)
        summary['sources'] = len(srcs_list)
        summary['stories'] = len(stories_list)

        _copy_scalar_if_blank(survivor, absorbed, 'researcher_notes')
        survivor.save()

    snapshot['after'] = _snapshot_absorbed(etype, survivor)
    audit_log = MergeAuditLog.objects.create(
        entity_type=etype,
        survivor_id=survivor.id,
        survivor_label=survivor_label[:255],
        absorbed_id=absorbed.id,
        absorbed_label=absorbed_label[:255],
        snapshot_json=snapshot,
        summary=summary,
        merged_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
    )

    absorbed.delete()
    cache.clear()
    return survivor, audit_log
