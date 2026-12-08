import json
import re

from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db.models import Q

from .dates import (
    astro_to_jdn,
    date_to_jdn,
    days_in_astro_month,
    format_historical_date,
    jdn_to_astro,
    jdn_to_date_or_none,
    jdn_to_iso,
    parse_historical_date,
)
from .models import (
    DATE_GRANULARITY_CHOICES,
    DATE_PRECISION_CHOICES,
    DisputedFact,
    Location,
    MapAnnotation,
    Person,
    PersonRelationship,
    ResearchQuestion,
    Source,
    SourcedNote,
    Story,
    StoryEvent,
    Timeline,
    TimelineEvent,
)
from .permissions import (
    ViewerAccess,
    can_edit_entity,
    can_use_workspace_editor,
    get_descendant_timeline_ids,
    get_editable_timeline_ids,
    is_global_researcher,
)
from .staging import _call_gemini_json, _clean_str, _resolve_llm_credentials

DEFAULT_HISTORIAN_REVIEW_INSTRUCTIONS = (
    "Perform a standard scoped historical quality review of the active timeline: "
    "check date and chronology anomalies, naming and location hierarchy consistency, "
    "possible duplicate or conflated entities, biographical plausibility, and "
    "citation/provenance gaps."
)

REVIEW_INSTRUCTION_PRESETS = [
    {
        'id': 'people_relationships',
        'label': 'People & Relationships',
        'instructions': 'Review the people and relationships only, including birth and death dates',
    },
    {
        'id': 'locations_consistency',
        'label': 'Locations & Naming',
        'instructions': 'Review location consistency, naming, and dates',
    },
    {
        'id': 'tombstone_events',
        'label': 'Tombstone 1881–1883',
        'instructions': 'Review the events in Tombstone between 1881-1883',
    },
    {
        'id': 'wyatt_earp',
        'label': 'Wyatt Earp',
        'instructions': 'Review Wyatt Earp',
    },
    {
        'id': 'citations_audit',
        'label': 'Citations & Provenance',
        'instructions': 'Audit missing citations, unverified claims, and conflicting accounts across the active timeline',
    },
]

AI_HISTORIAN_REVIEW_PROMPT = """You are an expert AI Historian and archival quality reviewer for TimeWrit.
Review ONLY the supplied scoped JSON payload (`timeline_scope`, `review_instructions`, `deterministic_checks`, `people`, `locations`, `events`, `relationships`, `existing_research_questions`, `existing_disputes`, and `recent_notes`) while strictly following `review_instructions`.

RULES:
1. Ground EVERY finding strictly in the supplied records. Do NOT invent facts, dates, or external IDs, and do NOT mutate any records.
2. Focus directly on what `review_instructions` asks for (e.g., if asked to review only people and relationships, or a specific place/date range, or a specific person, keep findings tightly scoped to that focus).
3. Cite exact `entity_type` (`"person"`, `"location"`, `"event"`, or `"timeline"`) and `entity_id` values present in the supplied payload.
4. Avoid repeating issues already captured in `existing_research_questions` or `existing_disputes`.
5. Keep findings concise, concrete, and actionable so a researcher can verify and optionally log them as a Research Question, Researcher Note, or Disputed Fact.
6. Return ONLY valid JSON (no markdown fences, no commentary):
{
  "review_summary": "1-3 sentence synthesis of the review pass.",
  "findings": [
    {
      "entity_type": "person | location | event | timeline",
      "entity_id": 123,
      "category": "date_consistency | window_bounds | citations | hierarchy | chronology | naming | duplicate | biography | general",
      "severity": "error | warning | info",
      "title": "Short finding headline",
      "detail": "1-2 sentence explanation grounded in the supplied data.",
      "suggested_record_kind": "research_question | researcher_note | disputed_fact",
      "suggested_priority": "high | medium | low",
      "suggested_question": "Optional actionable follow-up question for ResearchQuestion.",
      "suggested_note_label": "Optional short label for SourcedNote.",
      "suggested_note_text": "Optional concise analytical note.",
      "suggested_dispute_field": "start_date | end_date | established_date | ceased_date | birth_date | death_date | description | location | end_location | name | title | claim",
      "suggested_dispute_value": "Optional alternative value if disputed."
    }
  ]
}
"""

_PERSON_HAS_TIMELINES = any(f.name == 'timelines' for f in Person._meta.get_fields())
_LOCATION_HAS_TIMELINES = any(f.name == 'timelines' for f in Location._meta.get_fields())

_VALID_PRECISIONS = {c[0] for c in DATE_PRECISION_CHOICES}
_VALID_GRANULARITIES = {c[0] for c in DATE_GRANULARITY_CHOICES}
_VALID_DISPUTE_FIELDS = {c[0] for c in DisputedFact.DISPUTED_FIELD_CHOICES}
_VALID_PRIORITIES = {c[0] for c in ResearchQuestion.PRIORITY_CHOICES}
_PRIORITY_RANK = {'high': 0, 'medium': 1, 'low': 2}
_SEVERITY_RANK = {'error': 0, 'warning': 1, 'info': 2}
_COCHISE_CREATION_JDN = astro_to_jdn(1881, 2, 1)
_YEAR_RANGE_RE = re.compile(r'\b(1\d{3}|20\d{2})\s*[-–—to]+\s*(1\d{3}|20\d{2})\b', re.IGNORECASE)
_YEAR_TOKEN_RE = re.compile(r'\b(1\d{3}|20\d{2})\b')

_MODEL_MAP = {
    'event': TimelineEvent,
    'timelineevent': TimelineEvent,
    'person': Person,
    'location': Location,
    'timeline': Timeline,
    'source': Source,
    'story': Story,
}


class MissingApiKeyError(ValueError):
    """Raised when AI Historian review is requested without a Gemini API key."""

    def __init__(self, message, deterministic_findings=None, deterministic_summary=None):
        super().__init__(message)
        self.deterministic_findings = deterministic_findings or []
        self.deterministic_summary = deterministic_summary or {}


def _entity_label(obj):
    if obj is None:
        return ''
    if isinstance(obj, TimelineEvent):
        return obj.title or f"Event #{obj.pk}"
    if isinstance(obj, Person):
        return f"{obj.name} ({obj.disambiguation})" if obj.disambiguation else obj.name
    if isinstance(obj, Story):
        return obj.title or f"Story #{obj.pk}"
    if isinstance(obj, Source):
        return obj.title or f"Source #{obj.pk}"
    return getattr(obj, 'name', None) or getattr(obj, 'title', None) or str(obj)


def _model_type_for(obj):
    if isinstance(obj, TimelineEvent):
        return 'timelineevent'
    if isinstance(obj, Person):
        return 'person'
    if isinstance(obj, Location):
        return 'location'
    if isinstance(obj, Timeline):
        return 'timeline'
    if isinstance(obj, Source):
        return 'source'
    if isinstance(obj, Story):
        return 'story'
    return obj._meta.model_name


def _ui_entity_type_for(obj):
    if isinstance(obj, TimelineEvent):
        return 'event'
    return _model_type_for(obj)


def _parse_window_bounds_jdn(tl):
    """Parses a Timeline's default_window_start / default_window_end to (start_jdn, end_jdn)."""
    s_raw = (tl.default_window_start or '').strip()
    e_raw = (tl.default_window_end or '').strip()
    if not s_raw or not e_raw:
        return None, None
    cal_cfg = tl.calendar_config or None
    s_jdn, _ = parse_historical_date(s_raw, calendar_config=cal_cfg)
    e_jdn, e_gran = parse_historical_date(e_raw, calendar_config=cal_cfg)
    if s_jdn is None or e_jdn is None:
        return None, None
    ey, em, _ = jdn_to_astro(e_jdn)
    if e_gran == 'year':
        e_jdn = astro_to_jdn(ey, 12, 31)
    elif e_gran == 'month':
        e_jdn = astro_to_jdn(ey, em, days_in_astro_month(ey, em))
    return s_jdn, e_jdn


def _parse_timeline_ids(raw_ids):
    if raw_ids is None:
        return []
    if isinstance(raw_ids, (int, str)):
        raw_list = str(raw_ids).split(',')
    else:
        raw_list = []
        for item in raw_ids:
            raw_list.extend(str(item).split(','))
    out = []
    seen = set()
    for token in raw_list:
        t = token.strip()
        if not t:
            continue
        try:
            tid = int(t)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid timeline ID: {t!r}") from exc
        if tid not in seen:
            seen.add(tid)
            out.append(tid)
    return out


def resolve_dashboard_scope(user, timeline_ids=None, include_children=True, scope='timeline'):
    """
    Resolves permission-filtered timelines, entities, relationships, and active window
    bounds for the Researcher Dashboard.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        raise PermissionError("Authentication required.")

    access = ViewerAccess(user)
    is_global = access.is_global
    req_scope = 'workspace' if str(scope or '').strip().lower() == 'workspace' else 'timeline'
    parsed_tl_ids = _parse_timeline_ids(timeline_ids)

    all_viewable_tls = access.filter_timelines(
        Timeline.objects.select_related('parent', 'owner').order_by('name')
    )
    if not is_global and req_scope == 'workspace':
        all_viewable_tls = all_viewable_tls.filter(Q(owner=user) | Q(id__in=access.viewable_tl_ids))

    viewable_tl_map = {tl.id: tl for tl in all_viewable_tls}

    selected_timelines = []
    if req_scope != 'workspace' and parsed_tl_ids:
        for tid in parsed_tl_ids:
            tl = Timeline.objects.select_related('parent', 'owner').filter(pk=tid).first()
            if not tl:
                raise LookupError(f"Timeline #{tid} not found.")
            if not access.can_view(tl):
                raise PermissionError("You do not have permission to view this timeline.")
            selected_timelines.append(tl)
            viewable_tl_map.setdefault(tl.id, tl)

        if include_children:
            expanded = get_descendant_timeline_ids(parsed_tl_ids)
            scoped_tl_ids = {tid for tid in expanded if tid in viewable_tl_map} | set(parsed_tl_ids)
        else:
            scoped_tl_ids = set(parsed_tl_ids)
    else:
        req_scope = 'workspace'
        scoped_tl_ids = set(viewable_tl_map.keys())
        selected_timelines = list(viewable_tl_map.values())

    scoped_timelines = [viewable_tl_map[tid] for tid in sorted(scoped_tl_ids) if tid in viewable_tl_map]

    # Compute active window bounds from selected timelines (or nearest ancestor with bounds)
    window_start_jdn = None
    window_end_jdn = None
    window_start_iso = ''
    window_end_iso = ''
    window_source_name = ''
    for tl in selected_timelines:
        curr = tl
        seen_w = set()
        while curr is not None and curr.pk not in seen_w:
            seen_w.add(curr.pk)
            ws, we = _parse_window_bounds_jdn(curr)
            if ws is not None and we is not None:
                if window_start_jdn is None or ws < window_start_jdn:
                    window_start_jdn = ws
                if window_end_jdn is None or we > window_end_jdn:
                    window_end_jdn = we
                if not window_source_name:
                    window_source_name = curr.name
                break
            curr = curr.parent
    if window_start_jdn is not None and window_end_jdn is not None:
        window_start_iso = jdn_to_iso(window_start_jdn) or ''
        window_end_iso = jdn_to_iso(window_end_jdn) or ''

    # Load scoped events
    events_base = access.filter_events(
        TimelineEvent.objects.select_related('location', 'location__parent', 'end_location', 'parent', 'owner')
        .prefetch_related(
            'timelines',
            'participants__person',
            'citations__source',
            'sourced_notes__source',
            'disputed_facts__source',
            'research_questions',
        )
        .order_by('start_date_jdn', 'id')
    )
    if scoped_tl_ids:
        if req_scope == 'workspace' and is_global:
            events_qs = events_base
        elif req_scope == 'workspace':
            events_qs = events_base.filter(Q(owner=user) | Q(timelines__id__in=scoped_tl_ids)).distinct()
        else:
            events_qs = events_base.filter(timelines__id__in=scoped_tl_ids).distinct()
    else:
        events_qs = events_base.filter(owner=user).distinct() if not is_global else events_base.none()
    events = list(events_qs)
    event_ids = [ev.id for ev in events]

    # Collect linked person/location IDs from scoped events & map annotations
    linked_person_ids = set()
    linked_location_ids = set()
    for ev in events:
        if ev.location_id:
            linked_location_ids.add(ev.location_id)
        if ev.end_location_id:
            linked_location_ids.add(ev.end_location_id)
        for ep in ev.participants.all():
            if ep.person_id:
                linked_person_ids.add(ep.person_id)

    if scoped_tl_ids:
        ann_qs = access.filter_annotations(MapAnnotation.objects.filter(timeline_id__in=scoped_tl_ids))
        for lid in ann_qs.filter(location_id__isnull=False).values_list('location_id', flat=True):
            if lid:
                linked_location_ids.add(lid)
        for pid in ann_qs.values_list('people__id', flat=True):
            if pid:
                linked_person_ids.add(pid)

    people_base = access.filter_people(
        Person.objects.select_related('birth_location', 'death_location', 'owner')
        .prefetch_related(
            'aliases',
            'citations__source',
            'sourced_notes__source',
            'disputed_facts__source',
            'research_questions',
        )
        .order_by('name', 'id')
    )
    if req_scope == 'workspace' and is_global:
        people_qs = people_base
    else:
        p_filter = Q(id__in=linked_person_ids)
        if _PERSON_HAS_TIMELINES and scoped_tl_ids:
            p_filter |= Q(timelines__id__in=scoped_tl_ids)
        if req_scope == 'workspace':
            p_filter |= Q(owner=user)
        people_qs = people_base.filter(p_filter).distinct()
    people = list(people_qs)
    person_ids = {p.id for p in people}

    for p in people:
        if p.birth_location_id:
            linked_location_ids.add(p.birth_location_id)
        if p.death_location_id:
            linked_location_ids.add(p.death_location_id)

    locations_base = access.filter_locations(
        Location.objects.select_related('parent', 'owner')
        .prefetch_related(
            'aliases',
            'children',
            'citations__source',
            'sourced_notes__source',
            'disputed_facts__source',
            'research_questions',
        )
        .order_by('name', 'id')
    )
    if req_scope == 'workspace' and is_global:
        locations_qs = locations_base
    else:
        l_filter = Q(id__in=linked_location_ids)
        if _LOCATION_HAS_TIMELINES and scoped_tl_ids:
            l_filter |= Q(timelines__id__in=scoped_tl_ids)
        if req_scope == 'workspace':
            l_filter |= Q(owner=user)
        locations_qs = locations_base.filter(l_filter).distinct()
    locations = list(locations_qs)

    relationships = []
    if person_ids:
        relationships = list(
            PersonRelationship.objects.select_related('from_person', 'to_person', 'source')
            .filter(from_person_id__in=person_ids, to_person_id__in=person_ids)
            .order_by('id')
        )

    sources_base = access.filter_sources(
        Source.objects.select_related('parent', 'owner').prefetch_related('sourced_notes__source').order_by('title', 'id')
    )
    if req_scope == 'workspace' and is_global:
        sources = list(sources_base)
    else:
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        src_ids = set()
        if event_ids:
            src_ids.update(
                SourcedNote.objects.filter(content_type=ev_ct, object_id__in=event_ids, source_id__isnull=False)
                .values_list('source_id', flat=True)
            )
        for ev in events:
            for c in ev.citations.all():
                if c.source_id:
                    src_ids.add(c.source_id)
        s_filter = Q(id__in=src_ids)
        if req_scope == 'workspace':
            s_filter |= Q(owner=user)
        sources = list(sources_base.filter(s_filter).distinct())

    stories_base = access.filter_stories(
        Story.objects.select_related('timeline', 'owner')
        .prefetch_related('sourced_notes__source', 'research_questions')
        .order_by('title', 'id')
    )
    if req_scope == 'workspace' and is_global:
        stories = list(stories_base)
    elif scoped_tl_ids:
        st_ids_via_ev = set(
            StoryEvent.objects.filter(event_id__in=event_ids).values_list('story_id', flat=True)
        ) if event_ids else set()
        st_filter = Q(timeline_id__in=scoped_tl_ids) | Q(id__in=st_ids_via_ev)
        if req_scope == 'workspace':
            st_filter |= Q(owner=user)
        stories = list(stories_base.filter(st_filter).distinct())
    else:
        stories = list(stories_base.filter(owner=user))

    can_edit_map = {}
    for obj in [*scoped_timelines, *events, *people, *locations, *sources, *stories]:
        can_edit_map[(_model_type_for(obj), obj.id)] = can_edit_entity(user, obj)

    return {
        'user': user,
        'access': access,
        'scope': req_scope,
        'include_children': bool(include_children),
        'selected_timelines': selected_timelines,
        'scoped_timelines': scoped_timelines,
        'scoped_tl_ids': scoped_tl_ids,
        'events': events,
        'people': people,
        'locations': locations,
        'relationships': relationships,
        'sources': sources,
        'stories': stories,
        'window_start_jdn': window_start_jdn,
        'window_end_jdn': window_end_jdn,
        'window_start_iso': window_start_iso,
        'window_end_iso': window_end_iso,
        'window_source_name': window_source_name,
        'can_edit_map': can_edit_map,
    }


def _make_det_finding(
    *,
    finding_id,
    check_code,
    category,
    severity,
    obj,
    title,
    detail,
    suggested_question='',
    suggested_note_label='',
    suggested_note_text='',
    suggested_dispute_field='',
    can_edit=False,
):
    return {
        'id': finding_id,
        'source': 'deterministic',
        'check_code': check_code,
        'category': category,
        'severity': severity,
        'entity_type': _ui_entity_type_for(obj),
        'model_type': _model_type_for(obj),
        'entity_id': obj.id,
        'entity_label': _entity_label(obj),
        'title': title,
        'detail': detail,
        'suggested_question': suggested_question,
        'suggested_note_label': suggested_note_label,
        'suggested_note_text': suggested_note_text,
        'suggested_dispute_field': suggested_dispute_field,
        'can_edit': bool(can_edit),
    }


def _check_date_field_pair(obj, field_name, can_edit, findings):
    """Checks DateField <-> *_jdn sync and precision/granularity alignment."""
    raw_d = obj.__dict__.get(field_name)
    raw_jdn = obj.__dict__.get(f'{field_name}_jdn')
    precision = getattr(obj, f'{field_name}_precision', None) or ''
    granularity = getattr(obj, f'{field_name}_granularity', None) or ''
    mtype = _model_type_for(obj)
    label = _entity_label(obj)

    if raw_d is not None and raw_jdn is None:
        findings.append(_make_det_finding(
            finding_id=f"det:jdn_missing:{mtype}:{obj.id}:{field_name}",
            check_code='date_jdn_mismatch',
            category='date_consistency',
            severity='error',
            obj=obj,
            title=f"Missing {field_name}_jdn sort key",
            detail=f"{label} has {field_name}={raw_d.isoformat()} but {field_name}_jdn is empty.",
            suggested_question=f"Verify and re-save {field_name} on '{label}' to restore {field_name}_jdn.",
            suggested_dispute_field=field_name if field_name in _VALID_DISPUTE_FIELDS else 'claim',
            can_edit=can_edit,
        ))
    elif raw_d is not None and raw_jdn is not None:
        expected_jdn = date_to_jdn(raw_d)
        if expected_jdn != int(raw_jdn):
            findings.append(_make_det_finding(
                finding_id=f"det:jdn_mismatch:{mtype}:{obj.id}:{field_name}",
                check_code='date_jdn_mismatch',
                category='date_consistency',
                severity='error',
                obj=obj,
                title=f"Mismatched {field_name} and {field_name}_jdn",
                detail=(
                    f"{label} has {field_name}={raw_d.isoformat()} (expected JDN {expected_jdn}) "
                    f"but {field_name}_jdn={raw_jdn} ({jdn_to_iso(raw_jdn) or 'unknown'})."
                ),
                suggested_question=f"Confirm the intended {field_name} for '{label}' and resync its JDN.",
                suggested_dispute_field=field_name if field_name in _VALID_DISPUTE_FIELDS else 'claim',
                can_edit=can_edit,
            ))
    elif raw_d is None and raw_jdn is not None:
        ce_date = jdn_to_date_or_none(raw_jdn)
        if ce_date is not None:
            findings.append(_make_det_finding(
                finding_id=f"det:ce_date_missing:{mtype}:{obj.id}:{field_name}",
                check_code='date_jdn_mismatch',
                category='date_consistency',
                severity='error',
                obj=obj,
                title=f"Missing CE DateField for {field_name}_jdn",
                detail=f"{label} has {field_name}_jdn={raw_jdn} ({ce_date.isoformat()}) but {field_name} is null.",
                suggested_question=f"Re-save {field_name} on '{label}' so {field_name} matches {ce_date.isoformat()}.",
                suggested_dispute_field=field_name if field_name in _VALID_DISPUTE_FIELDS else 'claim',
                can_edit=can_edit,
            ))

    if raw_d is not None or raw_jdn is not None:
        if precision and precision not in _VALID_PRECISIONS:
            findings.append(_make_det_finding(
                finding_id=f"det:bad_prec:{mtype}:{obj.id}:{field_name}",
                check_code='date_precision_granularity',
                category='date_consistency',
                severity='warning',
                obj=obj,
                title=f"Invalid {field_name}_precision ({precision})",
                detail=f"{label} uses unsupported precision '{precision}'.",
                suggested_question=f"Normalize {field_name}_precision on '{label}'.",
                can_edit=can_edit,
            ))
        if granularity and granularity not in _VALID_GRANULARITIES:
            findings.append(_make_det_finding(
                finding_id=f"det:bad_gran:{mtype}:{obj.id}:{field_name}",
                check_code='date_precision_granularity',
                category='date_consistency',
                severity='warning',
                obj=obj,
                title=f"Invalid {field_name}_granularity ({granularity})",
                detail=f"{label} uses unsupported granularity '{granularity}'.",
                suggested_question=f"Normalize {field_name}_granularity on '{label}'.",
                can_edit=can_edit,
            ))
        if precision == 'exact' and granularity in ('year', 'decade', 'century'):
            findings.append(_make_det_finding(
                finding_id=f"det:prec_gran:{mtype}:{obj.id}:{field_name}",
                check_code='date_precision_granularity',
                category='date_consistency',
                severity='warning',
                obj=obj,
                title=f"Exact precision with {granularity}-level {field_name}",
                detail=(
                    f"{label} marks {field_name} as 'exact' while granularity is '{granularity}'. "
                    f"Use 'circa'/'before'/'after' or verify the exact day."
                ),
                suggested_question=f"Confirm whether '{label}' has an exact day for {field_name} or should use 'circa'.",
                suggested_note_label='Date Precision',
                suggested_note_text=f"{field_name} has exact precision paired with {granularity} granularity.",
                can_edit=can_edit,
            ))
        elif precision == 'decade' and granularity != 'decade':
            findings.append(_make_det_finding(
                finding_id=f"det:decade_gran:{mtype}:{obj.id}:{field_name}",
                check_code='date_precision_granularity',
                category='date_consistency',
                severity='warning',
                obj=obj,
                title=f"Decade precision with {granularity} granularity on {field_name}",
                detail=f"{label} has {field_name}_precision='decade' but granularity='{granularity or 'unset'}'.",
                suggested_question=f"Align {field_name} granularity with decade precision on '{label}'.",
                can_edit=can_edit,
            ))


def _has_parent_cycle(obj, obj_by_id):
    if not getattr(obj, 'parent_id', None):
        return False
    if obj.pk and obj.parent_id == obj.pk:
        return True
    seen = {obj.pk} if obj.pk else set()
    curr_id = obj.parent_id
    while curr_id is not None:
        if curr_id in seen:
            return True
        seen.add(curr_id)
        parent_obj = obj_by_id.get(curr_id)
        if parent_obj is None:
            parent_obj = type(obj).objects.filter(pk=curr_id).only('id', 'parent_id').first()
            if parent_obj is None:
                break
        curr_id = parent_obj.parent_id
    return False


def _location_mentions_cochise(loc):
    seen = set()
    curr = loc
    while curr is not None and curr.pk not in seen:
        seen.add(curr.pk)
        if 'cochise county' in (curr.name or '').lower():
            return True
        curr = curr.parent
    return False


def _location_has_effective_coords(loc):
    seen = set()
    curr = loc
    while curr is not None and curr.pk not in seen:
        seen.add(curr.pk)
        if (curr.coordinates or '').strip():
            return True
        curr = curr.parent
    return False


def run_deterministic_checks(scope_data):
    """
    Runs deterministic data-hygiene checks across scoped entities with zero DB writes:
    1. Date / precision / *_jdn consistency & chronological order
    2. Timeline window bounds
    3. Missing quotes / citations
    4. Parent / hierarchy links & anachronisms
    """
    findings = []
    can_edit_map = scope_data.get('can_edit_map') or {}
    events = scope_data.get('events') or []
    people = scope_data.get('people') or []
    locations = scope_data.get('locations') or []
    relationships = scope_data.get('relationships') or []
    timelines = scope_data.get('scoped_timelines') or []

    win_start = scope_data.get('window_start_jdn')
    win_end = scope_data.get('window_end_jdn')
    win_start_iso = scope_data.get('window_start_iso') or ''
    win_end_iso = scope_data.get('window_end_iso') or ''

    person_by_id = {p.id: p for p in people}
    loc_by_id = {l.id: l for l in locations}
    ev_by_id = {e.id: e for e in events}
    tl_by_id = {t.id: t for t in timelines}

    # 1. Timeline-level window & hierarchy checks
    for tl in timelines:
        can_edit = can_edit_map.get(('timeline', tl.id), False)
        has_s = bool((tl.default_window_start or '').strip())
        has_e = bool((tl.default_window_end or '').strip())
        if has_s != has_e:
            findings.append(_make_det_finding(
                finding_id=f"det:tl_incomplete_win:{tl.id}",
                check_code='incomplete_timeline_window',
                category='window_bounds',
                severity='warning',
                obj=tl,
                title="Incomplete timeline default window bounds",
                detail=f"Timeline '{tl.name}' sets only one bound ({tl.default_window_start or '—'} to {tl.default_window_end or '—'}).",
                suggested_question=f"Set both default_window_start and default_window_end on timeline '{tl.name}'.",
                can_edit=can_edit,
            ))
        if _has_parent_cycle(tl, tl_by_id):
            findings.append(_make_det_finding(
                finding_id=f"det:tl_cycle:{tl.id}",
                check_code='hierarchy_cycle',
                category='hierarchy',
                severity='error',
                obj=tl,
                title="Circular parent timeline hierarchy",
                detail=f"Timeline '{tl.name}' has a self-referential or cyclic parent chain.",
                suggested_question=f"Break the parent timeline cycle on '{tl.name}'.",
                can_edit=can_edit,
            ))

    # 2. People checks
    for p in people:
        can_edit = can_edit_map.get(('person', p.id), False)
        _check_date_field_pair(p, 'birth_date', can_edit, findings)
        _check_date_field_pair(p, 'death_date', can_edit, findings)

        b_jdn = p.get_historical_jdn('birth_date')
        d_jdn = p.get_historical_jdn('death_date')
        if b_jdn is not None and d_jdn is not None and d_jdn < b_jdn:
            findings.append(_make_det_finding(
                finding_id=f"det:person_inv_dates:{p.id}",
                check_code='date_order_inverted',
                category='date_consistency',
                severity='error',
                obj=p,
                title="Death date precedes birth date",
                detail=(
                    f"{_entity_label(p)} has death_date ({jdn_to_iso(d_jdn)}) "
                    f"earlier than birth_date ({jdn_to_iso(b_jdn)})."
                ),
                suggested_question=f"Verify birth and death dates for '{_entity_label(p)}'.",
                suggested_dispute_field='death_date',
                can_edit=can_edit,
            ))

        cits = list(p.citations.all())
        notes = list(p.sourced_notes.all())
        if not cits and not notes and (b_jdn is not None or d_jdn is not None or (p.description or '').strip()):
            findings.append(_make_det_finding(
                finding_id=f"det:person_uncited:{p.id}",
                check_code='entity_uncited',
                category='citations',
                severity='info',
                obj=p,
                title="Person profile lacks citations or sourced notes",
                detail=f"{_entity_label(p)} has biographical dates or description without supporting citations or sourced quotes.",
                suggested_question=f"Add primary source citations for '{_entity_label(p)}' biographical details.",
                can_edit=can_edit,
            ))

        for note in notes:
            if not note.is_private and note.note_type in ('fact', 'quote') and not note.source_id:
                findings.append(_make_det_finding(
                    finding_id=f"det:unsourced_note:{note.id}",
                    check_code='unsourced_public_note',
                    category='citations',
                    severity='warning',
                    obj=p,
                    title="Public statement/quote missing source",
                    detail=f"Public {note.note_type} on {_entity_label(p)} ('{_clean_str(note.text, 70)}') has no linked Source.",
                    suggested_question=f"Attach a Source to the {note.note_type} on '{_entity_label(p)}'.",
                    can_edit=can_edit,
                ))

        for df in p.disputed_facts.all():
            if not df.is_resolved and not df.source_id:
                findings.append(_make_det_finding(
                    finding_id=f"det:unsourced_dispute:{df.id}",
                    check_code='dispute_unsourced',
                    category='citations',
                    severity='info',
                    obj=p,
                    title="Unresolved dispute lacks source citation",
                    detail=f"Disputed {df.field_name} on {_entity_label(p)} ('{_clean_str(df.alternative_value, 60)}') has no Source.",
                    suggested_question=f"Cite the source asserting the alternative {df.field_name} on '{_entity_label(p)}'.",
                    can_edit=can_edit,
                ))

    # 3. Relationship date checks
    for rel in relationships:
        p_from = person_by_id.get(rel.from_person_id) or rel.from_person
        can_edit = can_edit_map.get(('person', p_from.id), False)
        _check_date_field_pair(rel, 'start_date', can_edit, findings)
        _check_date_field_pair(rel, 'end_date', can_edit, findings)
        rs = rel.get_historical_jdn('start_date')
        re_jdn = rel.get_historical_jdn('end_date')
        if rs is not None and re_jdn is not None and re_jdn < rs:
            findings.append(_make_det_finding(
                finding_id=f"det:rel_inv_dates:{rel.id}",
                check_code='date_order_inverted',
                category='date_consistency',
                severity='error',
                obj=p_from,
                title="Relationship end date precedes start date",
                detail=(
                    f"{rel.from_person.name} -> {rel.to_person.name} ({rel.relationship_type}) "
                    f"ends {jdn_to_iso(re_jdn)} before start {jdn_to_iso(rs)}."
                ),
                suggested_question=f"Verify dates on relationship {rel.from_person.name} -> {rel.to_person.name}.",
                can_edit=can_edit,
            ))

    # 4. Location checks
    for loc in locations:
        can_edit = can_edit_map.get(('location', loc.id), False)
        _check_date_field_pair(loc, 'established_date', can_edit, findings)
        _check_date_field_pair(loc, 'ceased_date', can_edit, findings)

        est_jdn = loc.get_historical_jdn('established_date')
        cea_jdn = loc.get_historical_jdn('ceased_date')
        if est_jdn is not None and cea_jdn is not None and cea_jdn < est_jdn:
            findings.append(_make_det_finding(
                finding_id=f"det:loc_inv_dates:{loc.id}",
                check_code='date_order_inverted',
                category='date_consistency',
                severity='error',
                obj=loc,
                title="Location ceased date precedes established date",
                detail=f"{loc.name} ceased {jdn_to_iso(cea_jdn)} before established {jdn_to_iso(est_jdn)}.",
                suggested_question=f"Verify established and ceased dates for '{loc.name}'.",
                suggested_dispute_field='ceased_date',
                can_edit=can_edit,
            ))

        if _has_parent_cycle(loc, loc_by_id):
            findings.append(_make_det_finding(
                finding_id=f"det:loc_cycle:{loc.id}",
                check_code='hierarchy_cycle',
                category='hierarchy',
                severity='error',
                obj=loc,
                title="Circular parent location hierarchy",
                detail=f"Location '{loc.name}' has a self-referential or cyclic parent chain.",
                suggested_question=f"Fix the circular parent link on location '{loc.name}'.",
                can_edit=can_edit,
            ))
        elif loc.parent_id is None and ',' not in (loc.name or '') and not list(loc.children.all()):
            findings.append(_make_det_finding(
                finding_id=f"det:loc_no_parent:{loc.id}",
                check_code='location_missing_parent',
                category='hierarchy',
                severity='info',
                obj=loc,
                title="Unparented standalone location",
                detail=f"Location '{loc.name}' has no parent municipality/county and no state/territory qualifier.",
                suggested_question=f"Should '{loc.name}' be linked under a parent municipality or region?",
                can_edit=can_edit,
            ))

        if not _location_has_effective_coords(loc):
            findings.append(_make_det_finding(
                finding_id=f"det:loc_unmapped:{loc.id}",
                check_code='location_unmapped',
                category='hierarchy',
                severity='info',
                obj=loc,
                title="Location missing coordinates",
                detail=f"Location '{loc.name}' has no coordinates and no geocoded parent.",
                suggested_question=f"Locate coordinates for '{loc.name}' so events render on the map.",
                can_edit=can_edit,
            ))

        if est_jdn is not None and est_jdn < _COCHISE_CREATION_JDN and _location_mentions_cochise(loc):
            findings.append(_make_det_finding(
                finding_id=f"det:loc_cochise:{loc.id}",
                check_code='anachronistic_cochise_county',
                category='hierarchy',
                severity='warning',
                obj=loc,
                title="Pre-1881 date under Cochise County hierarchy",
                detail=(
                    f"Location '{loc.name}' has established_date {jdn_to_iso(est_jdn)} prior to "
                    f"Cochise County's creation on 1881-02-01 (formerly Pima County)."
                ),
                suggested_question=f"Verify county/era context for '{loc.name}' before 1881-02-01 (Pima County vs. Cochise County).",
                can_edit=can_edit,
            ))

        cits = list(loc.citations.all())
        notes = list(loc.sourced_notes.all())
        if not cits and not notes and (est_jdn is not None or cea_jdn is not None or (loc.description or '').strip()):
            findings.append(_make_det_finding(
                finding_id=f"det:loc_uncited:{loc.id}",
                check_code='entity_uncited',
                category='citations',
                severity='info',
                obj=loc,
                title="Location lacks citations or sourced notes",
                detail=f"Location '{loc.name}' has description or dates without supporting citations.",
                suggested_question=f"Add source citations for '{loc.name}'.",
                can_edit=can_edit,
            ))

    # 5. Event checks
    for ev in events:
        can_edit = can_edit_map.get(('timelineevent', ev.id), False)
        _check_date_field_pair(ev, 'start_date', can_edit, findings)
        _check_date_field_pair(ev, 'end_date', can_edit, findings)

        s_jdn = ev.get_historical_jdn('start_date')
        e_jdn = ev.get_historical_jdn('end_date')

        if s_jdn is None and ev.__dict__.get('start_date') is None:
            findings.append(_make_det_finding(
                finding_id=f"det:ev_no_start:{ev.id}",
                check_code='event_missing_start_date',
                category='date_consistency',
                severity='warning',
                obj=ev,
                title="Event missing start date",
                detail=f"Event '{ev.title}' has neither start_date nor start_date_jdn.",
                suggested_question=f"Determine the start date for event '{ev.title}'.",
                can_edit=can_edit,
            ))

        if e_jdn is not None and s_jdn is None:
            findings.append(_make_det_finding(
                finding_id=f"det:ev_end_only:{ev.id}",
                check_code='date_order_inverted',
                category='date_consistency',
                severity='error',
                obj=ev,
                title="Event has end date without start date",
                detail=f"Event '{ev.title}' has end_date {jdn_to_iso(e_jdn)} but no start_date.",
                suggested_question=f"Move or pair start_date on event '{ev.title}'.",
                can_edit=can_edit,
            ))
        elif s_jdn is not None and e_jdn is not None:
            if e_jdn < s_jdn:
                findings.append(_make_det_finding(
                    finding_id=f"det:ev_inv_dates:{ev.id}",
                    check_code='date_order_inverted',
                    category='date_consistency',
                    severity='error',
                    obj=ev,
                    title="Event end date precedes start date",
                    detail=f"Event '{ev.title}' ends {jdn_to_iso(e_jdn)} before start {jdn_to_iso(s_jdn)}.",
                    suggested_question=f"Correct inverted start/end dates on '{ev.title}'.",
                    suggested_dispute_field='end_date',
                    can_edit=can_edit,
                ))
            elif (
                e_jdn == s_jdn
                and not ev.is_era_band
                and ev.start_time is None
                and ev.end_time is None
            ):
                findings.append(_make_det_finding(
                    finding_id=f"det:ev_same_end:{ev.id}",
                    check_code='event_redundant_end_date',
                    category='date_consistency',
                    severity='info',
                    obj=ev,
                    title="Point event duplicates start_date into end_date",
                    detail=f"Event '{ev.title}' sets end_date equal to start_date ({jdn_to_iso(s_jdn)}) without times or era-band flag.",
                    suggested_question=f"Clear redundant end_date on point event '{ev.title}' if it is a single occurrence.",
                    can_edit=can_edit,
                ))

        # Timeline window bounds
        if win_start is not None and win_end is not None and s_jdn is not None:
            span_end = e_jdn if e_jdn is not None else s_jdn
            if span_end < win_start or s_jdn > win_end:
                ev_date_str = format_historical_date(
                    s_jdn,
                    ev.start_date_precision or 'exact',
                    ev.start_date_granularity or 'day',
                )
                findings.append(_make_det_finding(
                    finding_id=f"det:ev_out_win:{ev.id}",
                    check_code='event_outside_window',
                    category='window_bounds',
                    severity='warning',
                    obj=ev,
                    title="Event falls outside active timeline window",
                    detail=(
                        f"Event '{ev.title}' ({ev_date_str or jdn_to_iso(s_jdn)}) falls outside "
                        f"the timeline window ({win_start_iso} to {win_end_iso})."
                    ),
                    suggested_question=f"Confirm whether '{ev.title}' belongs in this timeline's {win_start_iso}–{win_end_iso} window.",
                    suggested_note_label='Window Bounds',
                    suggested_note_text=f"Occurs outside active window ({win_start_iso} to {win_end_iso}).",
                    can_edit=can_edit,
                ))

        # Self-loop route
        if ev.location_id and ev.end_location_id and ev.location_id == ev.end_location_id:
            findings.append(_make_det_finding(
                finding_id=f"det:ev_self_route:{ev.id}",
                check_code='event_self_loop_route',
                category='hierarchy',
                severity='warning',
                obj=ev,
                title="Event origin and destination locations are identical",
                detail=f"Event '{ev.title}' sets both location and end_location to '{ev.location.name}'.",
                suggested_question=f"Clear redundant end_location on stationary event '{ev.title}'.",
                can_edit=can_edit,
            ))

        # Pre-1881 Cochise County check
        if s_jdn is not None and s_jdn < _COCHISE_CREATION_JDN:
            if (ev.location and _location_mentions_cochise(ev.location)) or (ev.end_location and _location_mentions_cochise(ev.end_location)):
                findings.append(_make_det_finding(
                    finding_id=f"det:ev_cochise:{ev.id}",
                    check_code='anachronistic_cochise_county',
                    category='hierarchy',
                    severity='warning',
                    obj=ev,
                    title="Pre-1881 event linked to Cochise County location",
                    detail=(
                        f"Event '{ev.title}' ({jdn_to_iso(s_jdn)}) predates Cochise County's "
                        f"creation on 1881-02-01 (area was Pima County)."
                    ),
                    suggested_question=f"Verify county attribution for '{ev.title}' prior to 1881-02-01.",
                    can_edit=can_edit,
                ))

        # Hierarchy cycle & sub-event parent span
        if _has_parent_cycle(ev, ev_by_id):
            findings.append(_make_det_finding(
                finding_id=f"det:ev_cycle:{ev.id}",
                check_code='hierarchy_cycle',
                category='hierarchy',
                severity='error',
                obj=ev,
                title="Circular parent event hierarchy",
                detail=f"Event '{ev.title}' has a self-referential or cyclic parent link.",
                suggested_question=f"Break the parent event cycle on '{ev.title}'.",
                can_edit=can_edit,
            ))
        elif ev.parent_id and ev.parent and s_jdn is not None:
            p_start = ev.parent.get_historical_jdn('start_date')
            p_end = ev.parent.get_historical_jdn('end_date')
            if p_start is not None and p_end is not None:
                ev_end_eff = e_jdn if e_jdn is not None else s_jdn
                if s_jdn < p_start or ev_end_eff > p_end:
                    findings.append(_make_det_finding(
                        finding_id=f"det:ev_sub_bounds:{ev.id}",
                        check_code='subevent_outside_parent_dates',
                        category='hierarchy',
                        severity='warning',
                        obj=ev,
                        title="Sub-event dates fall outside parent event span",
                        detail=(
                            f"Sub-event '{ev.title}' ({jdn_to_iso(s_jdn)}) falls outside parent "
                            f"'{ev.parent.title}' ({jdn_to_iso(p_start)} to {jdn_to_iso(p_end)})."
                        ),
                        suggested_question=f"Reconcile dates between '{ev.title}' and parent '{ev.parent.title}'.",
                        can_edit=can_edit,
                    ))

        # Participant lifespan checks
        if s_jdn is not None:
            ev_yr = jdn_to_astro(s_jdn)[0]
            ev_gran = ev.start_date_granularity or 'day'
            for ep in ev.participants.all():
                person = person_by_id.get(ep.person_id) or ep.person
                if not person:
                    continue
                pb = person.get_historical_jdn('birth_date')
                pd = person.get_historical_jdn('death_date')
                if pb is not None:
                    b_yr = jdn_to_astro(pb)[0]
                    b_gran = person.birth_date_granularity or 'day'
                    before_birth = (ev_yr < b_yr) if ('year' in (ev_gran, b_gran) or 'decade' in (ev_gran, b_gran)) else (s_jdn < pb)
                    if before_birth:
                        findings.append(_make_det_finding(
                            finding_id=f"det:ev_before_birth:{ev.id}:{person.id}",
                            check_code='person_event_outside_lifespan',
                            category='date_consistency',
                            severity='warning',
                            obj=ev,
                            title="Participant event predates birth date",
                            detail=(
                                f"{person.name} is a participant on '{ev.title}' ({jdn_to_iso(s_jdn)}), "
                                f"which precedes their birth date ({jdn_to_iso(pb)})."
                            ),
                            suggested_question=f"Verify {person.name}'s birth date or participation in '{ev.title}'.",
                            can_edit=can_edit,
                        ))
                if pd is not None:
                    d_yr = jdn_to_astro(pd)[0]
                    d_gran = person.death_date_granularity or 'day'
                    after_death = (ev_yr > d_yr) if ('year' in (ev_gran, d_gran) or 'decade' in (ev_gran, d_gran)) else (s_jdn > pd)
                    if after_death:
                        findings.append(_make_det_finding(
                            finding_id=f"det:ev_after_death:{ev.id}:{person.id}",
                            check_code='person_event_outside_lifespan',
                            category='date_consistency',
                            severity='warning',
                            obj=ev,
                            title="Participant event postdates death date",
                            detail=(
                                f"{person.name} is a participant on '{ev.title}' ({jdn_to_iso(s_jdn)}), "
                                f"which is after their death date ({jdn_to_iso(pd)})."
                            ),
                            suggested_question=f"Verify {person.name}'s death date or role in '{ev.title}'.",
                            can_edit=can_edit,
                        ))

        # Citations & quotes completeness
        cits = list(ev.citations.all())
        notes = list(ev.sourced_notes.all())
        sourced_notes_with_src = [n for n in notes if n.source_id]
        quote_notes = [n for n in notes if n.note_type == 'quote']

        if not cits and not sourced_notes_with_src and not quote_notes:
            findings.append(_make_det_finding(
                finding_id=f"det:ev_uncited:{ev.id}",
                check_code='event_uncited',
                category='citations',
                severity='warning',
                obj=ev,
                title="Event has no citations or sourced quotes",
                detail=f"Event '{ev.title}' lacks any EntityCitation or SourcedNote provenance.",
                suggested_question=f"Attach primary source citations or verbatim quotes to '{ev.title}'.",
                can_edit=can_edit,
            ))
        elif not quote_notes and (cits or sourced_notes_with_src or (ev.description or '').strip()):
            findings.append(_make_det_finding(
                finding_id=f"det:ev_no_quote:{ev.id}",
                check_code='event_missing_quote',
                category='citations',
                severity='info',
                obj=ev,
                title="Event has no verbatim quote note",
                detail=f"Event '{ev.title}' has citations or narrative text but no verbatim primary-source quote.",
                suggested_question=f"Add a verbatim source quote to corroborate '{ev.title}'.",
                can_edit=can_edit,
            ))

        for note in notes:
            if not note.is_private and note.note_type in ('fact', 'quote') and not note.source_id:
                findings.append(_make_det_finding(
                    finding_id=f"det:unsourced_note:{note.id}",
                    check_code='unsourced_public_note',
                    category='citations',
                    severity='warning',
                    obj=ev,
                    title="Public event note/quote missing source",
                    detail=f"Public {note.note_type} on '{ev.title}' ('{_clean_str(note.text, 70)}') has no linked Source.",
                    suggested_question=f"Attach a Source to the {note.note_type} on '{ev.title}'.",
                    can_edit=can_edit,
                ))

        for df in ev.disputed_facts.all():
            if not df.is_resolved and not df.source_id:
                findings.append(_make_det_finding(
                    finding_id=f"det:unsourced_dispute:{df.id}",
                    check_code='dispute_unsourced',
                    category='citations',
                    severity='info',
                    obj=ev,
                    title="Unresolved event dispute lacks source citation",
                    detail=f"Disputed {df.field_name} on '{ev.title}' ('{_clean_str(df.alternative_value, 60)}') has no Source.",
                    suggested_question=f"Cite the source asserting the alternative {df.field_name} on '{ev.title}'.",
                    can_edit=can_edit,
                ))

    findings.sort(key=lambda f: (_SEVERITY_RANK.get(f['severity'], 9), f['category'], f['entity_label']))

    by_severity = {'error': 0, 'warning': 0, 'info': 0}
    by_category = {'date_consistency': 0, 'window_bounds': 0, 'citations': 0, 'hierarchy': 0}
    for f in findings:
        by_severity[f['severity']] = by_severity.get(f['severity'], 0) + 1
        by_category[f['category']] = by_category.get(f['category'], 0) + 1

    summary = {
        'total': len(findings),
        'errors': by_severity['error'],
        'warnings': by_severity['warning'],
        'info': by_severity['info'],
        'by_category': by_category,
    }
    return findings, summary


def _can_view_research_question(rq, parent_obj, user, access, can_edit_parent):
    if access.is_global:
        return True
    if rq.owner_id and rq.owner_id == user.id:
        return True
    if can_edit_parent:
        return True
    if parent_obj is not None and access.can_view(parent_obj):
        if rq.owner_id is None or rq.owner_id in access.team_user_ids:
            return True
    return False


def _matches_dashboard_filters(item, *, status_filter='', category_filter='', entity_type_filter='', search_query=''):
    if category_filter and category_filter != 'all' and item.get('category') != category_filter:
        return False
    if entity_type_filter and entity_type_filter != 'all':
        etype = item.get('entity_type')
        if entity_type_filter == 'other':
            if etype in ('event', 'person', 'location'):
                return False
        elif etype != entity_type_filter:
            return False

    st = item.get('status') or ''
    if status_filter == 'actionable':
        if st in ('answered', 'resolved'):
            return False
    elif status_filter == 'open':
        if st not in ('open', 'flagged'):
            return False
    elif status_filter == 'deferred':
        if st != 'deferred':
            return False
    elif status_filter == 'resolved':
        if st not in ('answered', 'resolved'):
            return False

    if search_query:
        q = search_query.lower()
        haystack = ' '.join([
            str(item.get('title') or ''),
            str(item.get('detail') or ''),
            str(item.get('answer') or ''),
            str(item.get('entity_label') or ''),
            str(item.get('source_title') or ''),
            str(item.get('label') or ''),
        ]).lower()
        if q not in haystack:
            return False

    return True


def build_notes_summary(dashboard_payload, status_filter='', category_filter='', search_query='', include_private=True):
    """Builds a clean, exportable Markdown + plain-text summary of flagged research items."""
    scope_info = dashboard_payload.get('scope_info') or {}
    lines = [
        f"# TimeWrit Researcher Summary — {scope_info.get('label') or 'Workspace'}",
    ]
    if scope_info.get('window_start_iso') and scope_info.get('window_end_iso'):
        lines.append(f"Window: {scope_info['window_start_iso']} to {scope_info['window_end_iso']}")
    lines.append("")

    questions = [
        q for q in (dashboard_payload.get('research_questions') or [])
        if _matches_dashboard_filters(
            {
                'category': 'question',
                'entity_type': q['entity_type'],
                'status': q['status'],
                'title': q['question'],
                'detail': q.get('answer') or '',
                'entity_label': q['entity_label'],
            },
            status_filter=status_filter,
            category_filter=category_filter,
            search_query=search_query,
        )
    ]

    disputes = [
        d for d in (dashboard_payload.get('disputed_facts') or [])
        if _matches_dashboard_filters(
            {
                'category': 'dispute',
                'entity_type': d['entity_type'],
                'status': 'resolved' if d['is_resolved'] else 'open',
                'title': f"{d['field_label']}: {d['alternative_value']}",
                'detail': d.get('notes') or '',
                'entity_label': d['entity_label'],
                'source_title': d.get('source_title') or '',
            },
            status_filter=status_filter,
            category_filter=category_filter,
            search_query=search_query,
        )
    ]

    notes = []
    for n in (dashboard_payload.get('researcher_notes') or []):
        if not include_private and n.get('is_private'):
            continue
        if _matches_dashboard_filters(
            {
                'category': 'note',
                'entity_type': n['entity_type'],
                'status': 'open',
                'title': n.get('label') or n.get('note_type') or '',
                'detail': n.get('text') or '',
                'entity_label': n['entity_label'],
                'source_title': n.get('source_title') or '',
                'label': n.get('label') or '',
            },
            status_filter=status_filter,
            category_filter=category_filter,
            search_query=search_query,
        ):
            notes.append(n)

    flagged = [
        f for f in (dashboard_payload.get('flagged_entities') or [])
        if _matches_dashboard_filters(
            {
                'category': 'flagged',
                'entity_type': f['entity_type'],
                'status': 'flagged',
                'title': f['entity_label'],
                'detail': 'Needs research',
                'entity_label': f['entity_label'],
            },
            status_filter=status_filter,
            category_filter=category_filter,
            search_query=search_query,
        )
    ]

    anomalies = [
        a for a in (dashboard_payload.get('deterministic_findings') or [])
        if a.get('severity') in ('error', 'warning') and _matches_dashboard_filters(
            {
                'category': 'anomaly',
                'entity_type': a['entity_type'],
                'status': 'open',
                'title': a['title'],
                'detail': a['detail'],
                'entity_label': a['entity_label'],
            },
            status_filter=status_filter,
            category_filter=category_filter,
            search_query=search_query,
        )
    ]

    item_count = len(questions) + len(disputes) + len(notes) + len(flagged) + len(anomalies)

    if questions:
        lines.append(f"## Research Questions ({len(questions)})")
        for q in questions:
            ans = f" — Answer: {q['answer']}" if q.get('answer') else ""
            lines.append(
                f"- [{q['priority'].upper()} / {q['status']}] ({q['entity_type']} #{q['entity_id']}: {q['entity_label']}) {q['question']}{ans}"
            )
        lines.append("")

    if disputes:
        lines.append(f"## Disputed Facts ({len(disputes)})")
        for d in disputes:
            st = "Resolved" if d['is_resolved'] else "Unresolved"
            src = f" (Source: {d['source_title']})" if d.get('source_title') else ""
            lines.append(
                f"- [{st}] ({d['entity_type']} #{d['entity_id']}: {d['entity_label']}) {d['field_label']}: {d['alternative_value']}{src}"
            )
        lines.append("")

    if notes:
        lines.append(f"## Researcher & Unsourced Notes ({len(notes)})")
        for n in notes:
            priv = "Private" if n.get('is_private') else "Public"
            lbl = f"[{n['label']}] " if n.get('label') else ""
            lines.append(
                f"- [{priv}] ({n['entity_type']} #{n['entity_id']}: {n['entity_label']}) {lbl}{n['text']}"
            )
        lines.append("")

    if flagged:
        lines.append(f"## Flagged Needs Research ({len(flagged)})")
        for f in flagged:
            lines.append(f"- ({f['entity_type']} #{f['entity_id']}) {f['entity_label']}")
        lines.append("")

    if anomalies:
        lines.append(f"## Deterministic Anomalies ({len(anomalies)})")
        for a in anomalies[:40]:
            lines.append(
                f"- [{a['severity'].upper()}] ({a['entity_type']} #{a['entity_id']}: {a['entity_label']}) {a['title']}: {a['detail']}"
            )
        lines.append("")

    if item_count == 0:
        lines.append("_No flagged research items match the current scope and filters._")

    md = "\n".join(lines).strip()
    return {
        'summary_markdown': md,
        'summary_text': md,
        'item_count': item_count,
    }


def build_dashboard_payload(
    user,
    timeline_ids=None,
    include_children=True,
    scope='timeline',
    status_filter='',
    category_filter='',
    entity_type_filter='',
    search_query='',
):
    """Assembles the Researcher Dashboard payload (follow-ups, disputes, notes, flags, deterministic checks)."""
    scope_data = resolve_dashboard_scope(
        user,
        timeline_ids=timeline_ids,
        include_children=include_children,
        scope=scope,
    )
    access = scope_data['access']
    can_edit_map = scope_data['can_edit_map']

    scoped_objects = (
        scope_data['events']
        + scope_data['people']
        + scope_data['locations']
        + scope_data['scoped_timelines']
        + scope_data['sources']
        + scope_data['stories']
    )

    ct_to_ids = {}
    obj_lookup = {}
    for obj in scoped_objects:
        ct = ContentType.objects.get_for_model(type(obj))
        ct_to_ids.setdefault(ct.id, []).append(obj.id)
        obj_lookup[(ct.id, obj.id)] = obj

    # 1. Research Questions
    research_questions = []
    rq_q = Q()
    for ct_id, ids in ct_to_ids.items():
        if ids:
            rq_q |= Q(content_type_id=ct_id, object_id__in=ids)
    if rq_q:
        for rq in ResearchQuestion.objects.select_related('content_type', 'owner').filter(rq_q).order_by('-created_at'):
            parent_obj = obj_lookup.get((rq.content_type_id, rq.object_id))
            if parent_obj is None:
                continue
            can_edit_parent = can_edit_map.get((_model_type_for(parent_obj), parent_obj.id), False)
            if not _can_view_research_question(rq, parent_obj, user, access, can_edit_parent):
                continue
            research_questions.append({
                'id': rq.id,
                'entity_type': _ui_entity_type_for(parent_obj),
                'model_type': _model_type_for(parent_obj),
                'entity_id': parent_obj.id,
                'entity_label': _entity_label(parent_obj),
                'question': rq.question,
                'answer': rq.answer or '',
                'status': rq.status,
                'status_label': rq.get_status_display(),
                'priority': rq.priority,
                'priority_label': rq.get_priority_display(),
                'created_at': rq.created_at.isoformat() if rq.created_at else '',
                'can_edit': bool(can_edit_parent or rq.owner_id == user.id or access.is_global),
            })

    research_questions.sort(
        key=lambda r: (
            1 if r['status'] == 'answered' else 0,
            _PRIORITY_RANK.get(r['priority'], 9),
            r['created_at'],
        )
    )

    # 2. Disputed Facts
    disputed_facts = []
    df_q = Q()
    for cls in (TimelineEvent, Person, Location):
        ct = ContentType.objects.get_for_model(cls)
        ids = ct_to_ids.get(ct.id)
        if ids:
            df_q |= Q(content_type_id=ct.id, object_id__in=ids)
    if df_q:
        for df in DisputedFact.objects.select_related('content_type', 'source', 'owner').filter(df_q).order_by('-created_at'):
            parent_obj = obj_lookup.get((df.content_type_id, df.object_id))
            if parent_obj is None or not access.can_view(parent_obj):
                continue
            can_edit_parent = can_edit_map.get((_model_type_for(parent_obj), parent_obj.id), False)
            src_visible = df.source if (df.source_id and df.source and access.can_view(df.source)) else None
            disputed_facts.append({
                'id': df.id,
                'entity_type': _ui_entity_type_for(parent_obj),
                'model_type': _model_type_for(parent_obj),
                'entity_id': parent_obj.id,
                'entity_label': _entity_label(parent_obj),
                'field_name': df.field_name,
                'field_label': df.get_field_name_display(),
                'claim_label': df.claim_label or '',
                'alternative_value': df.alternative_value,
                'notes': df.notes or '',
                'source_id': src_visible.id if src_visible else None,
                'source_title': src_visible.title if src_visible else '',
                'citation_detail': df.citation_detail or '',
                'is_resolved': bool(df.is_resolved),
                'created_at': df.created_at.isoformat() if df.created_at else '',
                'can_edit': bool(can_edit_parent or df.owner_id == user.id or access.is_global),
            })

    disputed_facts.sort(key=lambda d: (1 if d['is_resolved'] else 0, d['created_at']))

    # 3. Researcher Notes & Unsourced Notes (strictly privacy-filtered)
    researcher_notes = []
    sn_q = Q()
    for ct_id, ids in ct_to_ids.items():
        if ids:
            sn_q |= Q(content_type_id=ct_id, object_id__in=ids)
    if sn_q:
        notes_qs = (
            SourcedNote.objects.select_related('content_type', 'source', 'owner')
            .filter(sn_q)
            .filter(Q(note_type='note') | Q(is_private=True) | Q(source__isnull=True))
            .order_by('-updated_at', '-id')
        )
        for note in notes_qs:
            parent_obj = obj_lookup.get((note.content_type_id, note.object_id))
            if parent_obj is None or not access.can_view_note(note, parent=parent_obj):
                continue
            can_edit_parent = can_edit_map.get((_model_type_for(parent_obj), parent_obj.id), False)
            src_visible = note.source if (note.source_id and note.source and access.can_view(note.source)) else None
            researcher_notes.append({
                'id': note.id,
                'entity_type': _ui_entity_type_for(parent_obj),
                'model_type': _model_type_for(parent_obj),
                'entity_id': parent_obj.id,
                'entity_label': _entity_label(parent_obj),
                'note_type': note.note_type,
                'label': note.label or '',
                'date_context': note.date_context or '',
                'text': note.text,
                'source_id': src_visible.id if src_visible else None,
                'source_title': src_visible.title if src_visible else '',
                'citation_detail': note.citation_detail or '',
                'is_private': bool(note.is_private),
                'updated_at': note.updated_at.isoformat() if note.updated_at else '',
                'can_edit': bool(can_edit_parent or note.owner_id == user.id or access.is_global),
            })

    # 4. Entities flagged `needs_research=True`
    flagged_entities = []
    for obj in scoped_objects:
        if not getattr(obj, 'needs_research', False):
            continue
        mtype = _model_type_for(obj)
        can_edit_obj = can_edit_map.get((mtype, obj.id), False)
        if not (can_edit_obj or access.is_global or obj.owner_id == user.id):
            # Only show workflow flags to users who can edit or collaborate on that entity
            if not (isinstance(obj, (TimelineEvent, Person, Location)) and access.viewable_tl_ids):
                continue
        flagged_entities.append({
            'entity_type': _ui_entity_type_for(obj),
            'model_type': mtype,
            'entity_id': obj.id,
            'entity_label': _entity_label(obj),
            'is_private': bool(getattr(obj, 'is_private', False)),
            'can_edit': bool(can_edit_obj),
        })

    # 5. Deterministic pre-checks
    det_findings, det_summary = run_deterministic_checks(scope_data)

    # Scope metadata
    sel_tls = scope_data['selected_timelines']
    if scope_data['scope'] == 'workspace':
        scope_label = 'Entire Accessible Workspace'
    elif len(sel_tls) == 1:
        scope_label = sel_tls[0].name
    elif sel_tls:
        scope_label = f"{len(sel_tls)} Active Timelines"
    else:
        scope_label = 'Active Scope'

    can_edit_scope = can_use_workspace_editor(user) and (
        access.is_global or any(can_edit_map.values()) or not sel_tls
    )

    scope_entities = {
        'events': [
            {'id': e.id, 'label': _entity_label(e), 'model_type': 'timelineevent', 'entity_type': 'event'}
            for e in scope_data['events'][:250]
            if can_edit_map.get(('timelineevent', e.id), False)
        ],
        'people': [
            {'id': p.id, 'label': _entity_label(p), 'model_type': 'person', 'entity_type': 'person'}
            for p in scope_data['people'][:250]
            if can_edit_map.get(('person', p.id), False)
        ],
        'locations': [
            {'id': l.id, 'label': _entity_label(l), 'model_type': 'location', 'entity_type': 'location'}
            for l in scope_data['locations'][:250]
            if can_edit_map.get(('location', l.id), False)
        ],
        'timelines': [
            {'id': t.id, 'label': _entity_label(t), 'model_type': 'timeline', 'entity_type': 'timeline'}
            for t in scope_data['scoped_timelines'][:100]
            if can_edit_map.get(('timeline', t.id), False)
        ],
    }

    payload = {
        'scope_info': {
            'scope': scope_data['scope'],
            'label': scope_label,
            'timeline_ids': [t.id for t in sel_tls],
            'include_children': scope_data['include_children'],
            'window_start_iso': scope_data['window_start_iso'],
            'window_end_iso': scope_data['window_end_iso'],
            'window_source_name': scope_data['window_source_name'],
            'counts': {
                'events': len(scope_data['events']),
                'people': len(scope_data['people']),
                'locations': len(scope_data['locations']),
                'relationships': len(scope_data['relationships']),
            },
        },
        'can_edit_scope': bool(can_edit_scope),
        'presets': REVIEW_INSTRUCTION_PRESETS,
        'summary_counts': {
            'open_questions': sum(1 for q in research_questions if q['status'] == 'open'),
            'deferred_questions': sum(1 for q in research_questions if q['status'] == 'deferred'),
            'answered_questions': sum(1 for q in research_questions if q['status'] == 'answered'),
            'unresolved_disputes': sum(1 for d in disputed_facts if not d['is_resolved']),
            'resolved_disputes': sum(1 for d in disputed_facts if d['is_resolved']),
            'researcher_notes': len(researcher_notes),
            'flagged_entities': len(flagged_entities),
            'deterministic_errors': det_summary['errors'],
            'deterministic_warnings': det_summary['warnings'],
            'deterministic_info': det_summary['info'],
            'deterministic_total': det_summary['total'],
        },
        'deterministic_summary': det_summary,
        'deterministic_findings': det_findings,
        'research_questions': research_questions,
        'disputed_facts': disputed_facts,
        'researcher_notes': researcher_notes,
        'flagged_entities': flagged_entities,
        'scope_entities': scope_entities,
    }

    summary_bundle = build_notes_summary(
        payload,
        status_filter=status_filter,
        category_filter=category_filter,
        search_query=search_query,
        include_private=True,
    )
    payload['notes_summary_markdown'] = summary_bundle['summary_markdown']
    return payload


def _build_historian_review_context(scope_data, det_findings, instructions):
    """Builds a compact, instruction-focused JSON context for the AI Historian review pass."""
    user = scope_data['user']
    access = scope_data['access']
    can_edit_map = scope_data['can_edit_map']

    instr_lower = (instructions or '').lower()
    focus_people_rels = any(kw in instr_lower for kw in ('people and relationship', 'people & relationship', 'people only', 'birth and death'))
    focus_locations = any(kw in instr_lower for kw in ('location consistency', 'locations only', 'naming, and dates'))

    target_years = set()
    for m in _YEAR_RANGE_RE.finditer(instr_lower):
        y1, y2 = int(m.group(1)), int(m.group(2))
        lo, hi = min(y1, y2), max(y1, y2)
        if hi - lo <= 50:
            target_years.update(range(lo, hi + 1))
    for m in _YEAR_TOKEN_RE.finditer(instr_lower):
        target_years.add(int(m.group(1)))

    editable_events = [
        e for e in scope_data['events']
        if access.can_view(e) and can_edit_map.get(('timelineevent', e.id), False)
    ]
    editable_people = [
        p for p in scope_data['people']
        if access.can_view(p) and can_edit_map.get(('person', p.id), False)
    ]
    editable_locations = [
        l for l in scope_data['locations']
        if access.can_view(l) and can_edit_map.get(('location', l.id), False)
    ]

    # Prioritize records matching terms or years in custom instructions
    instr_terms = [tok for tok in re.findall(r"[a-z0-9']{3,}", instr_lower) if tok not in {'the', 'and', 'for', 'only', 'with', 'between', 'review', 'check', 'including', 'dates'}]

    def _matches_instr(text):
        t = (text or '').lower()
        return bool(instr_terms and any(term in t for term in instr_terms))

    matched_person_ids = {p.id for p in editable_people if _matches_instr(p.name) or any(_matches_instr(al.name) for al in p.aliases.all())}
    matched_loc_ids = {l.id for l in editable_locations if _matches_instr(l.name) or any(_matches_instr(al.name) for al in l.aliases.all())}

    def _event_priority(ev):
        score = 0
        if _matches_instr(ev.title) or _matches_instr(ev.description):
            score += 4
        if ev.location_id in matched_loc_ids or ev.end_location_id in matched_loc_ids:
            score += 3
        if any(ep.person_id in matched_person_ids for ep in ev.participants.all()):
            score += 3
        if target_years:
            s_jdn = ev.get_historical_jdn('start_date')
            if s_jdn is not None and jdn_to_astro(s_jdn)[0] in target_years:
                score += 4
        return -score

    if focus_people_rels and not matched_person_ids:
        prioritized_events = editable_events[:40]
    elif focus_locations and not matched_loc_ids:
        prioritized_events = editable_events[:40]
    else:
        prioritized_events = sorted(editable_events, key=_event_priority)[:120]

    prioritized_people = sorted(
        editable_people,
        key=lambda p: (0 if p.id in matched_person_ids else 1, p.name.lower()),
    )[:120]
    prioritized_locs = sorted(
        editable_locations,
        key=lambda l: (0 if l.id in matched_loc_ids else 1, l.name.lower()),
    )[:100]

    people_id_set = {p.id for p in prioritized_people}
    rels_out = []
    for rel in scope_data['relationships']:
        if rel.from_person_id in people_id_set or rel.to_person_id in people_id_set:
            rels_out.append({
                'from_person_id': rel.from_person_id,
                'from_person': rel.from_person.name,
                'type': rel.relationship_type,
                'to_person_id': rel.to_person_id,
                'to_person': rel.to_person.name,
                'start_date': jdn_to_iso(rel.get_historical_jdn('start_date')),
                'end_date': jdn_to_iso(rel.get_historical_jdn('end_date')),
            })
        if len(rels_out) >= 100:
            break

    events_out = []
    for ev in prioritized_events:
        events_out.append({
            'id': ev.id,
            'title': ev.title,
            'start_date': jdn_to_iso(ev.get_historical_jdn('start_date')),
            'start_precision': ev.start_date_precision or 'exact',
            'start_granularity': ev.start_date_granularity or 'day',
            'end_date': jdn_to_iso(ev.get_historical_jdn('end_date')),
            'location_id': ev.location_id,
            'location': ev.location.name if ev.location_id and ev.location else None,
            'end_location': ev.end_location.name if ev.end_location_id and ev.end_location else None,
            'participants': [ep.person.name for ep in ev.participants.all() if ep.person_id and ep.person][:12],
            'citation_count': len(list(ev.citations.all())),
            'note_count': len(list(ev.sourced_notes.all())),
            'description': _clean_str(ev.description, 220),
        })

    people_out = []
    for p in prioritized_people:
        people_out.append({
            'id': p.id,
            'name': p.name,
            'disambiguation': p.disambiguation or None,
            'aliases': [al.name for al in p.aliases.all() if al.name][:8],
            'birth_date': jdn_to_iso(p.get_historical_jdn('birth_date')),
            'birth_precision': p.birth_date_precision or 'exact',
            'death_date': jdn_to_iso(p.get_historical_jdn('death_date')),
            'death_precision': p.death_date_precision or 'exact',
            'birth_location': p.birth_location.name if p.birth_location_id and p.birth_location else None,
            'death_location': p.death_location.name if p.death_location_id and p.death_location else None,
            'citation_count': len(list(p.citations.all())),
            'description': _clean_str(p.description, 200),
        })

    locs_out = []
    for l in prioritized_locs:
        locs_out.append({
            'id': l.id,
            'name': l.name,
            'parent_id': l.parent_id,
            'parent_name': l.parent.name if l.parent_id and l.parent else None,
            'aliases': [al.name for al in l.aliases.all() if al.name][:8],
            'coordinates': l.coordinates or None,
            'established_date': jdn_to_iso(l.get_historical_jdn('established_date')),
            'ceased_date': jdn_to_iso(l.get_historical_jdn('ceased_date')),
            'description': _clean_str(l.description, 180),
        })

    existing_rqs = []
    existing_disputes = []
    recent_notes = []
    entity_index = {}

    for obj in [*editable_events, *editable_people, *editable_locations, *scope_data['scoped_timelines']]:
        etype = _ui_entity_type_for(obj)
        if can_edit_map.get((_model_type_for(obj), obj.id), False):
            entity_index[(etype, obj.id)] = obj

        if hasattr(obj, 'research_questions'):
            for rq in obj.research_questions.all():
                if rq.status != 'answered' and len(existing_rqs) < 40:
                    existing_rqs.append({
                        'entity_type': etype,
                        'entity_id': obj.id,
                        'question': _clean_str(rq.question, 160),
                    })
        if hasattr(obj, 'disputed_facts'):
            for df in obj.disputed_facts.all():
                if not df.is_resolved and len(existing_disputes) < 40:
                    existing_disputes.append({
                        'entity_type': etype,
                        'entity_id': obj.id,
                        'field': df.field_name,
                        'alternative_value': _clean_str(df.alternative_value, 140),
                    })
        if hasattr(obj, 'sourced_notes'):
            for sn in obj.sourced_notes.all():
                if access.can_view_note(sn, parent=obj) and (sn.note_type == 'note' or sn.is_private) and len(recent_notes) < 30:
                    recent_notes.append({
                        'entity_type': etype,
                        'entity_id': obj.id,
                        'label': sn.label or '',
                        'text': _clean_str(sn.text, 160),
                    })

    det_summary_items = [
        {
            'check_code': f['check_code'],
            'severity': f['severity'],
            'entity_type': f['entity_type'],
            'entity_id': f['entity_id'],
            'title': f['title'],
            'detail': _clean_str(f['detail'], 180),
        }
        for f in det_findings[:60]
        if (f['entity_type'], f['entity_id']) in entity_index
    ]

    context_payload = {
        'timeline_scope': {
            'timelines': [t.name for t in scope_data['selected_timelines'][:10]],
            'window_start': scope_data['window_start_iso'] or None,
            'window_end': scope_data['window_end_iso'] or None,
        },
        'review_instructions': instructions,
        'deterministic_checks': det_summary_items,
        'people': people_out,
        'locations': locs_out,
        'events': events_out,
        'relationships': rels_out,
        'existing_research_questions': existing_rqs,
        'existing_disputes': existing_disputes,
        'recent_notes': recent_notes,
    }

    stats = {
        'events_sent': len(events_out),
        'people_sent': len(people_out),
        'locations_sent': len(locs_out),
        'relationships_sent': len(rels_out),
    }
    return context_payload, entity_index, stats


def run_ai_historian_review(
    user,
    timeline_ids=None,
    include_children=True,
    scope='timeline',
    instructions='',
    api_key=None,
    model=None,
):
    """
    Runs deterministic pre-checks first, then calls Gemini (BYOK) for an assistive
    historian review pass. Never mutates DB records.
    """
    if not can_use_workspace_editor(user):
        raise PermissionError("Editor access required.")

    scope_data = resolve_dashboard_scope(
        user,
        timeline_ids=timeline_ids,
        include_children=include_children,
        scope=scope,
    )
    det_findings, det_summary = run_deterministic_checks(scope_data)

    try:
        clean_key, clean_model = _resolve_llm_credentials(api_key=api_key, model=model)
    except ValueError as exc:
        raise MissingApiKeyError(
            "No Gemini API key configured. Enter your Google AI Studio API key to run the AI Historian review pass (deterministic checks are shown below).",
            deterministic_findings=det_findings,
            deterministic_summary=det_summary,
        ) from exc

    raw_instr = _clean_str(instructions, 2000)
    used_default = not bool(raw_instr)
    effective_instr = raw_instr or DEFAULT_HISTORIAN_REVIEW_INSTRUCTIONS

    context_payload, entity_index, ctx_stats = _build_historian_review_context(
        scope_data,
        det_findings,
        effective_instr,
    )

    parsed, usage = _call_gemini_json(
        api_key=clean_key,
        model=clean_model,
        system_prompt=AI_HISTORIAN_REVIEW_PROMPT,
        user_text=json.dumps(context_payload, ensure_ascii=False),
        timeout=60,
    )

    if not isinstance(parsed, dict):
        raise ValueError("AI Historian review returned an unexpected payload.")

    review_summary = _clean_str(parsed.get('review_summary'), 1000)
    raw_findings = parsed.get('findings') or []
    if not isinstance(raw_findings, list):
        raise ValueError("AI Historian review response must include a 'findings' list.")

    ai_findings = []
    for idx, item in enumerate(raw_findings, start=1):
        if not isinstance(item, dict):
            continue
        etype = _clean_str(item.get('entity_type')).lower()
        if etype == 'timelineevent':
            etype = 'event'
        try:
            eid = int(item.get('entity_id'))
        except (TypeError, ValueError):
            continue
        target_obj = entity_index.get((etype, eid))
        if target_obj is None:
            continue

        sev = _clean_str(item.get('severity')).lower()
        if sev not in ('error', 'warning', 'info'):
            sev = 'info'

        rec_kind = _clean_str(item.get('suggested_record_kind')).lower()
        if rec_kind not in ('research_question', 'researcher_note', 'disputed_fact'):
            rec_kind = 'research_question'
        if rec_kind == 'disputed_fact' and etype not in ('person', 'location', 'event'):
            rec_kind = 'research_question'

        prio = _clean_str(item.get('suggested_priority')).lower()
        if prio not in _VALID_PRIORITIES:
            prio = 'medium'

        dispute_field = _clean_str(item.get('suggested_dispute_field')).lower()
        if dispute_field not in _VALID_DISPUTE_FIELDS:
            dispute_field = 'claim'

        title = _clean_str(item.get('title'), 180)
        detail = _clean_str(item.get('detail'), 800)
        if not title or not detail:
            continue

        ai_findings.append({
            'id': f"ai:{idx}:{etype}:{eid}",
            'source': 'ai_historian',
            'category': _clean_str(item.get('category'), 40) or 'general',
            'severity': sev,
            'entity_type': etype,
            'model_type': _model_type_for(target_obj),
            'entity_id': eid,
            'entity_label': _entity_label(target_obj),
            'title': title,
            'detail': detail,
            'suggested_record_kind': rec_kind,
            'suggested_priority': prio,
            'suggested_question': _clean_str(item.get('suggested_question'), 500) or detail,
            'suggested_note_label': _clean_str(item.get('suggested_note_label'), 100) or 'AI Review',
            'suggested_note_text': _clean_str(item.get('suggested_note_text'), 1000) or detail,
            'suggested_dispute_field': dispute_field,
            'suggested_dispute_value': _clean_str(item.get('suggested_dispute_value'), 500),
            'can_edit': True,
        })

    return {
        'review_summary': review_summary,
        'instructions_used': effective_instr,
        'used_default_instructions': used_default,
        'model': clean_model,
        'usage': usage,
        'deterministic_findings': det_findings,
        'deterministic_summary': det_summary,
        'ai_findings': ai_findings,
        'context_stats': ctx_stats,
    }


def log_dashboard_finding(user, payload):
    """
    Logs a ResearchQuestion, private/analytical SourcedNote, or DisputedFact
    ONLY after explicit user confirmation (`confirmed: True`).
    """
    if not can_use_workspace_editor(user):
        raise PermissionError("Editor access required.")
    if not isinstance(payload, dict):
        raise ValueError("JSON object required.")
    if payload.get('confirmed') is not True:
        raise ValueError("Explicit user confirmation is required before logging a finding.")

    entity_type = _clean_str(payload.get('entity_type')).lower()
    model_cls = _MODEL_MAP.get(entity_type)
    if not model_cls:
        raise ValueError("Unsupported entity_type.")
    try:
        eid = int(payload.get('entity_id'))
    except (TypeError, ValueError) as exc:
        raise ValueError("Valid entity_id is required.") from exc

    target = model_cls.objects.filter(pk=eid).first()
    if not target:
        raise LookupError("Target entity not found.")
    if not can_edit_entity(user, target):
        raise PermissionError("You do not have permission to edit this entity.")

    record_kind = _clean_str(payload.get('record_kind')).lower()
    ct = ContentType.objects.get_for_model(model_cls)

    source_obj = None
    raw_sid = payload.get('source_id')
    if raw_sid not in (None, '', 0, '0'):
        try:
            source_obj = Source.objects.filter(pk=int(raw_sid)).first()
        except (TypeError, ValueError):
            source_obj = None

    if record_kind == 'research_question':
        question = _clean_str(payload.get('question') or payload.get('text'))
        if not question:
            raise ValueError("Research question text is required.")
        prio = _clean_str(payload.get('priority')).lower()
        if prio not in _VALID_PRIORITIES:
            prio = 'medium'
        rq = ResearchQuestion.objects.create(
            content_type=ct,
            object_id=target.pk,
            question=question,
            answer=_clean_str(payload.get('answer')) or None,
            status='open',
            priority=prio,
            owner=user,
        )
        cache.clear()
        return {
            'record_kind': 'research_question',
            'id': rq.id,
            'entity_type': _ui_entity_type_for(target),
            'entity_id': target.pk,
        }

    if record_kind in ('researcher_note', 'sourced_note'):
        text = _clean_str(payload.get('text'))
        if not text:
            raise ValueError("Note text is required.")
        is_private = bool(payload.get('is_private', True))
        note = SourcedNote.objects.create(
            content_type=ct,
            object_id=target.pk,
            note_type='note',
            label=_clean_str(payload.get('label'), 100) or 'Researcher Note',
            date_context=_clean_str(payload.get('date_context'), 100) or None,
            text=text,
            source=source_obj,
            citation_detail=_clean_str(payload.get('citation_detail'), 255) or None,
            is_private=is_private,
            owner=user,
        )
        cache.clear()
        return {
            'record_kind': 'researcher_note',
            'id': note.id,
            'entity_type': _ui_entity_type_for(target),
            'entity_id': target.pk,
            'is_private': is_private,
        }

    if record_kind == 'disputed_fact':
        if model_cls not in (Person, Location, TimelineEvent):
            raise ValueError("Disputed facts can only be attached to a Person, Location, or Event.")
        field_name = _clean_str(payload.get('field_name')).lower() or 'claim'
        if field_name not in _VALID_DISPUTE_FIELDS:
            field_name = 'claim'
        alt_val = _clean_str(payload.get('alternative_value') or payload.get('text'))
        if not alt_val:
            raise ValueError("Disputed alternative value is required.")
        df = DisputedFact.objects.create(
            content_type=ct,
            object_id=target.pk,
            field_name=field_name,
            claim_label=_clean_str(payload.get('claim_label'), 120) or None,
            alternative_value=alt_val,
            source=source_obj,
            citation_detail=_clean_str(payload.get('citation_detail'), 255) or None,
            notes=_clean_str(payload.get('notes')) or None,
            is_resolved=False,
            owner=user,
        )
        cache.clear()
        return {
            'record_kind': 'disputed_fact',
            'id': df.id,
            'entity_type': _ui_entity_type_for(target),
            'entity_id': target.pk,
        }

    raise ValueError("record_kind must be 'research_question', 'researcher_note', or 'disputed_fact'.")
