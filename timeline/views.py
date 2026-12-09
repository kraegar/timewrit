import io
import json
import logging
import math
import os
import re
import requests
from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse, HttpResponse, FileResponse
from django.db import models, transaction
from django.db.models import Count, Prefetch, Q
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from django.utils.dateparse import parse_time
from .models import (
    TimelineEvent, EventParticipant, Location, LocationAlias, Person, PersonAlias, PERSON_ALIAS_TYPE_CHOICES, Timeline, TimelineCollaborator, COLLABORATOR_ROLE_CHOICES,
    PersonRelationship, Source, Tag, Story, StoryEvent, format_date_with_precision,
    Attachment, HelpCategory, HelpTopic, UserPreference, DisputedFact, ResearchQuestion, SourcedNote, EntityCitation, MapOverlay, MapAnnotation, MergeAuditLog, IngestionBatch, StagedPassage, StagedRecord,
    ANNOTATION_KIND_CHOICES, MAP_BASEMAP_CHOICES, MAP_TYPE_CHOICES, SOURCE_TIER_CHOICES,
    DATE_PRECISION_CHOICES, DATE_GRANULARITY_CHOICES,
)
from .permissions import (
    ViewerAccess,
    can_delete_entity,
    can_edit_entity as _can_edit_entity,
    can_edit_timeline,
    can_manage_timeline,
    can_use_workspace_editor,
    can_view_private_record as _can_view_private_record,
    get_editable_timeline_ids,
    get_timeline_team_user_ids,
    get_user_timeline_role,
    get_viewable_private_timeline_ids,
    is_global_researcher,
)
from .importers.csv_importer import EventImporter, PersonImporter, LocationImporter
from .dates import (
    compute_age_jdn,
    date_to_jdn,
    format_year_short,
    jdn_to_astro,
    jdn_to_iso,
    normalize_calendar_config,
    parse_historical_date,
)
from .serializers import serialize_event, serialize_person, serialize_story, serialize_location
from django_ratelimit.decorators import ratelimit
from django.contrib.contenttypes.models import ContentType
from django.contrib import messages
from django.utils.text import slugify
from datetime import date as date_cls, datetime
from django.views.decorators.cache import cache_page
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.vary import vary_on_cookie
from collections import defaultdict
from django.contrib.auth.decorators import login_required, user_passes_test
from django.utils.html import strip_tags

logger = logging.getLogger(__name__)



# ---------------------------------------------------------------------------
# Help System Views
# ---------------------------------------------------------------------------

def help_index(request):
    """
    Landing page for help documenting all features.
    """
    categories = HelpCategory.objects.prefetch_related('topics').all()
    return render(request, 'timeline/modern/help_index.html', {'categories': categories})

def help_topic_detail(request, slug):
    """
    Detail page for a specific help topic.
    """
    topic = get_object_or_404(HelpTopic, slug=slug, is_published=True)
    categories = HelpCategory.objects.prefetch_related('topics').all()
    return render(request, 'timeline/modern/help_topic.html', {
        'topic': topic,
        'categories': categories,
    })


def _parse_iso_date_or_none(val):
    from django.utils.dateparse import parse_date
    if not val:
        return None
    return parse_date(str(val).strip())


def _parse_historical_jdn_or_none(val, calendar_config=None):
    jdn, _ = parse_historical_date(val, calendar_config=calendar_config)
    return jdn


def _parse_and_normalize_date_input(raw_date, raw_prec=None, raw_gran=None, calendar_config=None):
    """
    Parses a manual form/JSON date string and returns `(jdn, eff_prec, eff_gran)`.
    Anchors coarse year/month dates and avoids marking year-only dates as 'exact'.
    Returns `(None, None, None)` when `raw_date` is empty or unparseable.
    """
    from .dates import normalize_coarse_date_fields
    if raw_date is None or str(raw_date).strip() == '':
        return None, None, None
    jdn, inferred_gran = parse_historical_date(raw_date, calendar_config=calendar_config)
    if jdn is None:
        return None, None, None
    valid_gran = {c[0] for c in DATE_GRANULARITY_CHOICES}
    gran_in = (raw_gran or '').strip().lower()
    if inferred_gran and inferred_gran != 'day':
        eff_gran = inferred_gran
    elif gran_in in valid_gran:
        eff_gran = gran_in
    else:
        eff_gran = inferred_gran or 'day'
    norm_jdn, norm_gran, norm_prec = normalize_coarse_date_fields(jdn, eff_gran, raw_prec)
    return norm_jdn, norm_prec, norm_gran


def _get_active_calendar_config_for_timelines(timeline_ids):
    ids = [int(x) for x in (timeline_ids or []) if str(x).isdigit()]
    if not ids:
        return None
    tls = list(Timeline.objects.filter(id__in=ids).only('id', 'calendar_config'))
    for tl in tls:
        cfg = getattr(tl, 'calendar_config', None) or {}
        if isinstance(cfg, dict) and cfg.get('enabled'):
            return cfg
    return None


def _get_active_calendar_config_for_request(request):
    return _get_active_calendar_config_for_timelines(request.GET.getlist('timeline'))


def _map_overlay_sort_key(ov):
    """Sort key ordering MapOverlays by ascending year (dated first), then natural title."""
    jdn = ov.get_historical_jdn('map_date')
    year = jdn_to_astro(jdn)[0] if jdn is not None else 0
    title = (ov.title or '').strip().lower()
    natural_title = tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in re.split(r'(\d+)', title)
        if part
    )
    return (jdn is None, year, natural_title, jdn or 0, ov.id or 0)


def _resolve_source_id(raw_val):
    """Returns a valid Source primary key (int) or None."""
    if not raw_val or not str(raw_val).isdigit():
        return None
    return Source.objects.filter(pk=int(raw_val)).values_list('id', flat=True).first()


def _sync_location_aliases(location, raw_aliases):
    """Syncs LocationAlias rows for a Location when `aliases` is supplied in save payload."""
    existing = {a.id: a for a in LocationAlias.objects.filter(location=location)}
    kept_ids = set()

    for row in (raw_aliases or []):
        if not isinstance(row, dict):
            continue
        name = (row.get('name') or '').strip()[:255]
        if not name:
            continue
        valid_from_jdn = _parse_historical_jdn_or_none(row.get('valid_from'))
        valid_to_jdn = _parse_historical_jdn_or_none(row.get('valid_to'))
        raw_id = row.get('id')
        alias = existing.get(int(raw_id)) if (raw_id is not None and str(raw_id).isdigit()) else None
        if alias is not None:
            alias.name = name
            alias.set_historical_date('valid_from', valid_from_jdn)
            alias.set_historical_date('valid_to', valid_to_jdn)
            alias.save()
        else:
            alias = LocationAlias(location=location, name=name)
            alias.set_historical_date('valid_from', valid_from_jdn)
            alias.set_historical_date('valid_to', valid_to_jdn)
            alias.save()
        kept_ids.add(alias.id)

    for old_id, old_alias in existing.items():
        if old_id not in kept_ids:
            old_alias.delete()


def _sync_person_aliases(person, raw_aliases):
    """Syncs PersonAlias rows for a Person when `aliases` is supplied in save payload."""
    existing = {a.id: a for a in PersonAlias.objects.filter(person=person)}
    valid_types = {c[0] for c in PERSON_ALIAS_TYPE_CHOICES}
    kept_ids = set()

    for row in (raw_aliases or []):
        if not isinstance(row, dict):
            continue
        name = (row.get('name') or '').strip()[:255]
        if not name:
            continue
        alias_type = (row.get('alias_type') or 'other').strip()
        if alias_type not in valid_types:
            alias_type = 'other'
        valid_from_jdn = _parse_historical_jdn_or_none(row.get('valid_from'))
        valid_to_jdn = _parse_historical_jdn_or_none(row.get('valid_to'))
        raw_id = row.get('id')
        alias = existing.get(int(raw_id)) if (raw_id is not None and str(raw_id).isdigit()) else None
        if alias is not None:
            alias.name = name
            alias.alias_type = alias_type
            alias.set_historical_date('valid_from', valid_from_jdn)
            alias.set_historical_date('valid_to', valid_to_jdn)
            alias.save()
        else:
            alias = PersonAlias(person=person, name=name, alias_type=alias_type)
            alias.set_historical_date('valid_from', valid_from_jdn)
            alias.set_historical_date('valid_to', valid_to_jdn)
            alias.save()
        kept_ids.add(alias.id)

    for old_id, old_alias in existing.items():
        if old_id not in kept_ids:
            old_alias.delete()


def _parse_save_payload(request):
    """Supports both application/json and multipart/form-data (with JSON in 'payload')."""
    if request.content_type and 'multipart/form-data' in request.content_type:
        raw = request.POST.get('payload', '{}')
        return json.loads(raw)
    return json.loads(request.body.decode('utf-8'))


def _apply_primary_image(obj, request, payload):
    """Handles adding, replacing, or clearing an entity's primary ImageField."""
    uploaded = request.FILES.get('image')
    if uploaded:
        _validate_uploaded_image(uploaded, 'Image')
        obj.image = uploaded
    elif payload.get('clear_image'):
        obj.image = None


def _apply_image_attribution(obj, data):
    """Applies and validates optional TASL image attribution fields from a payload/POST dict."""
    from django.core.validators import URLValidator
    from django.core.exceptions import ValidationError

    if 'image_attribution' in data:
        obj.image_attribution = (data.get('image_attribution') or '').strip()[:300]
    if 'image_source_url' in data:
        src_url = (data.get('image_source_url') or '').strip()
        if src_url:
            if len(src_url) > 500:
                raise ValueError('Image source URL must be 500 characters or fewer.')
            validator = URLValidator(schemes=['http', 'https'])
            try:
                validator(src_url)
            except ValidationError:
                raise ValueError('Image source URL must be a valid http(s) URL.')
        obj.image_source_url = src_url
    if 'image_license' in data:
        obj.image_license = (data.get('image_license') or '').strip()[:100]


def _validate_uploaded_image(uploaded, label='Image', max_mb=25):
    """Validates uploaded image size and verifies image headers with Pillow."""
    if not uploaded:
        return
    from PIL import Image

    if uploaded.size > max_mb * 1024 * 1024:
        raise ValueError(f'{label} exceeds {max_mb} MB limit.')
    try:
        with Image.open(uploaded) as img:
            img.verify()
        uploaded.seek(0)
    except Exception:
        raise ValueError(f'{label} is not a valid image file.')


def _sanitize_story_color(raw_color):
    s = str(raw_color or '').strip()
    if re.fullmatch(r'#[0-9a-fA-F]{6}', s) or re.fullmatch(r'#[0-9a-fA-F]{3}', s):
        return s
    return '#8B5CF6'


def event_detail_json(request, event_id):
    """Returns fresh serialized Event details (including editable FK/M2M IDs for staff)."""
    event = get_object_or_404(
        TimelineEvent.objects.select_related('location', 'end_location', 'owner')
        .prefetch_related('timelines', 'people', 'participants__person__aliases', 'participants__source', 'location__aliases', 'end_location__aliases', 'tags', 'additional_images', 'attachments', 'disputed_facts__source', 'disputed_facts__disputed_note', 'research_questions', 'sourced_notes__source', 'sourced_notes__staged_passage', 'sourced_notes__disputes__source', 'citations__source'),
        pk=event_id,
    )
    if not _can_view_private_record(event, request.user):
        return JsonResponse({'error': 'Private event'}, status=403)
    sources_cache = {}
    include_priv = _can_edit_entity(request.user, event)
    data = serialize_event(event, sources_cache=sources_cache, request_user=request.user, include_private=include_priv)
    data['can_edit'] = include_priv
    data['can_delete'] = can_delete_entity(request.user, event)
    data['timeline_ids'] = list(event.timelines.values_list('id', flat=True))
    data['person_ids'] = list(event.people.values_list('id', flat=True))
    data['tag_ids'] = list(event.tags.values_list('id', flat=True))
    data['location_id'] = event.location_id
    data['end_location_id'] = event.end_location_id
    try:
        data['image'] = event.image.url if event.image else None
    except Exception:
        data['image'] = None
    gallery_images = []
    for img in event.additional_images.all():
        try:
            if img.image:
                gallery_images.append({
                    'id': img.id,
                    'url': img.image.url,
                    'caption': img.caption or '',
                    'image_attribution': img.image_attribution or '',
                    'image_source_url': img.image_source_url or '',
                    'image_license': img.image_license or '',
                })
        except Exception:
            pass
    data['gallery_images'] = gallery_images
    return JsonResponse({'event': data, 'sources': list(sources_cache.values())})


def editor_options_json(request):
    """Returns dropdown/multi-select options for the inline modern editor."""
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)
    tl_qs = Timeline.objects.select_related('parent').order_by('name')
    ov_qs = MapOverlay.objects.select_related('timeline').order_by('map_date_jdn', 'title')
    if not is_global_researcher(request.user):
        editable_tl_ids = get_editable_timeline_ids(request.user)
        viewable_tl_ids = get_viewable_private_timeline_ids(request.user)
        team_user_ids = get_timeline_team_user_ids(viewable_tl_ids)
        tl_qs = tl_qs.filter(id__in=editable_tl_ids)
        ov_qs = ov_qs.filter(
            Q(is_private=False) | Q(owner=request.user) | (Q(timeline_id__in=viewable_tl_ids) & (Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)))
        ).filter(
            Q(timeline__isnull=True) | Q(timeline__is_private=False) | Q(timeline__owner=request.user) | Q(timeline_id__in=viewable_tl_ids)
        )
    return JsonResponse({
        'timelines': [
            {
                'id': t.id,
                'name': str(t),
                'raw_name': t.name,
                'parent_id': t.parent_id,
                'parent_name': t.parent.name if t.parent else None,
                'default_window_start': t.default_window_start or '',
                'default_window_end': t.default_window_end or '',
            }
            for t in tl_qs
        ],
        'locations': [{'id': l.id, 'name': str(l)} for l in Location.objects.select_related('parent').order_by('name')],
        'people': [{'id': p.id, 'name': p.name} for p in Person.objects.order_by('name')],
        'tags': [{'id': t.id, 'name': t.name, 'color': t.color} for t in Tag.objects.order_by('name')],
        'sources': [{'id': s.id, 'name': str(s)} for s in Source.objects.select_related('parent').order_by('title')],
        'events': [
            {
                'id': e.id,
                'name': (
                    f"{e.title} ({format_year_short(e.get_historical_jdn('start_date'))})"
                    if e.get_historical_jdn('start_date') is not None
                    else e.title
                ),
                'date_label': e.get_historical_iso('start_date') or (
                    format_year_short(e.get_historical_jdn('start_date'))
                    if e.get_historical_jdn('start_date') is not None
                    else ''
                ),
                'timeline_ids': [t.id for t in e.timelines.all()],
            }
            for e in TimelineEvent.objects.prefetch_related('timelines').order_by('-start_date_jdn', 'title')
        ],
        'map_overlays': [{'id': o.id, 'name': str(o), 'folder_path': o.folder_path or ''} for o in sorted(ov_qs, key=_map_overlay_sort_key)],
        'attachments': [{'id': a.id, 'title': a.title, 'type': a.file_type} for a in Attachment.objects.order_by('title')],
    })


def _sync_entity_citations(obj, raw_citations):
    """
    Syncs pinpoint EntityCitation rows for a Person, Location, or TimelineEvent.
    Expects a list of dicts: {field_name, source_id, citation_detail}.
    """
    ct = ContentType.objects.get_for_model(obj.__class__)
    existing = {
        (c.field_name, c.source_id): c
        for c in EntityCitation.objects.filter(content_type=ct, object_id=obj.pk)
    }
    kept_keys = set()
    for row in (raw_citations or []):
        if not isinstance(row, dict):
            continue
        raw_sid = row.get('source_id')
        if not raw_sid or not str(raw_sid).isdigit():
            continue
        sid = int(raw_sid)
        detail = (row.get('citation_detail') or '').strip()[:255]
        field_name = (row.get('field_name') or 'description').strip()[:50] or 'description'
        src_obj = Source.objects.filter(pk=sid).first()
        if not src_obj:
            continue
        key = (field_name, sid)
        kept_keys.add(key)
        if key in existing:
            cit = existing[key]
            if cit.citation_detail != detail:
                cit.citation_detail = detail
                cit.save(update_fields=['citation_detail'])
        else:
            EntityCitation.objects.create(
                content_type=ct,
                object_id=obj.pk,
                field_name=field_name,
                source=src_obj,
                citation_detail=detail,
            )
    for key, cit in existing.items():
        if key not in kept_keys:
            cit.delete()


def save_event_json(request):
    """Inline create/update endpoint for TimelineEvent."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid payload'}, status=400)

    title = (payload.get('title') or '').strip()
    event_id = payload.get('id')
    if event_id:
        event = get_object_or_404(TimelineEvent, pk=event_id)
        if not _can_edit_entity(request.user, event):
            return JsonResponse({'error': 'Permission denied'}, status=403)
    else:
        event = TimelineEvent(owner=request.user)

    tl_ids_for_cal = payload.get('timeline_ids') if 'timeline_ids' in payload else (list(event.timelines.values_list('id', flat=True)) if event.pk else [])
    cal_cfg = _get_active_calendar_config_for_timelines(tl_ids_for_cal)
    start_jdn, start_prec, start_gran = _parse_and_normalize_date_input(
        payload.get('start_date'),
        payload.get('start_date_precision'),
        payload.get('start_date_granularity'),
        calendar_config=cal_cfg,
    )
    if not title or start_jdn is None:
        return JsonResponse({'error': 'Title and valid Start Date are required.'}, status=400)

    new_timeline_ids = None
    if 'timeline_ids' in payload:
        new_timeline_ids = [int(x) for x in (payload.get('timeline_ids') or []) if str(x).isdigit()]
        if not is_global_researcher(request.user):
            existing_tl_ids = set(event.timelines.values_list('id', flat=True)) if event.pk else set()
            added_tl_ids = set(new_timeline_ids) - existing_tl_ids
            editable_tl_ids = get_editable_timeline_ids(request.user)
            if added_tl_ids - editable_tl_ids:
                return JsonResponse({'error': 'You do not have edit permission for one or more selected timelines.'}, status=403)
            if not request.user.is_staff and not event.pk and not new_timeline_ids:
                return JsonResponse({'error': 'Collaborators must assign new events to a shared or owned timeline.'}, status=403)
    elif not request.user.is_staff and not is_global_researcher(request.user) and not event.pk:
        return JsonResponse({'error': 'Collaborators must assign new events to a shared or owned timeline.'}, status=403)

    event.title = title
    event.parent_id = payload.get('parent_id') or None
    event.description = payload.get('description') or ''
    event.set_historical_date('start_date', start_jdn)
    event.start_date_precision = start_prec or 'exact'
    event.start_date_granularity = start_gran or 'day'
    end_jdn, end_prec, end_gran = _parse_and_normalize_date_input(
        payload.get('end_date'),
        payload.get('end_date_precision'),
        payload.get('end_date_granularity'),
        calendar_config=cal_cfg,
    )
    event.location_id = payload.get('location_id') or None
    event.end_location_id = payload.get('end_location_id') or None
    if 'is_approximate_route' in payload:
        event.is_approximate_route = bool(payload.get('is_approximate_route', True))
    if 'start_time' in payload:
        raw_st = (payload.get('start_time') or '').strip()
        if raw_st:
            parsed_st = parse_time(raw_st)
            if parsed_st is None:
                return JsonResponse({'error': 'Invalid start_time format (use HH:MM).'}, status=400)
            event.start_time = parsed_st
        else:
            event.start_time = None
    if 'end_time' in payload:
        raw_et = (payload.get('end_time') or '').strip()
        if raw_et:
            parsed_et = parse_time(raw_et)
            if parsed_et is None:
                return JsonResponse({'error': 'Invalid end_time format (use HH:MM).'}, status=400)
            event.end_time = parsed_et
        else:
            event.end_time = None
    if end_jdn is not None and end_jdn == start_jdn and (not event.end_time or event.end_time == event.start_time):
        end_jdn = None
        end_prec = None
        end_gran = None
    event.set_historical_date('end_date', end_jdn)
    event.end_date_precision = end_prec if end_jdn is not None else None
    event.end_date_granularity = end_gran if end_jdn is not None else None
    if 'day_order' in payload:
        raw_do = payload.get('day_order')
        if raw_do in (None, ''):
            event.day_order = None
        else:
            try:
                event.day_order = int(raw_do)
            except (TypeError, ValueError):
                return JsonResponse({'error': 'day_order must be an integer.'}, status=400)
    if 'is_era_band' in payload:
        event.is_era_band = bool(payload.get('is_era_band', False))
    event.is_private = bool(payload.get('is_private', False))
    event.link = (payload.get('link') or '').strip() or None
    event.wikipedia_url = (payload.get('wikipedia_url') or '').strip() or None
    event.needs_research = bool(payload.get('needs_research', False))
    try:
        _apply_primary_image(event, request, payload)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    from django.core.exceptions import ValidationError
    try:
        event.clean()
    except ValidationError as exc:
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)

    event.save()

    if new_timeline_ids is not None:
        event.timelines.set(Timeline.objects.filter(id__in=new_timeline_ids))
    if 'participants' in payload and isinstance(payload.get('participants'), list):
        existing_eps = {ep.person_id: ep for ep in EventParticipant.objects.filter(event=event)}
        kept_pids = set()
        for p_row in payload['participants']:
            if not isinstance(p_row, dict):
                continue
            raw_pid = p_row.get('person_id')
            if not raw_pid or not str(raw_pid).isdigit():
                continue
            pid = int(raw_pid)
            if not Person.objects.filter(pk=pid).exists():
                continue
            role = (p_row.get('role') or '').strip()[:100]
            raw_src = p_row.get('source_id')
            ep_src_id = _resolve_source_id(raw_src) if raw_src else None
            kept_pids.add(pid)
            if pid in existing_eps:
                ep = existing_eps[pid]
                if ep.role != role or ep.source_id != ep_src_id:
                    ep.role = role
                    ep.source_id = ep_src_id
                    ep.save(update_fields=['role', 'source'])
            else:
                EventParticipant.objects.create(
                    event=event,
                    person_id=pid,
                    role=role,
                    source_id=ep_src_id,
                )
        for pid, ep in existing_eps.items():
            if pid not in kept_pids:
                ep.delete()
    elif 'person_ids' in payload:
        event.people.set(Person.objects.filter(id__in=payload['person_ids']))
    if 'tag_ids' in payload:
        event.tags.set(Tag.objects.filter(id__in=payload['tag_ids']))
    if 'citations' in payload:
        _sync_entity_citations(event, payload.get('citations'))
    if 'sourced_notes' in payload:
        _sync_entity_sourced_notes(event, payload.get('sourced_notes'), request.user)
    if isinstance(payload.get('inline_note'), dict):
        _add_or_dedupe_inline_note(event, payload.get('inline_note'), request.user)

    from django.core.cache import cache
    cache.clear()
    s_jdn = event.get_historical_jdn('start_date')
    year_label = format_year_short(s_jdn, calendar_config=cal_cfg) if s_jdn is not None else ""
    year_suffix = f" ({year_label})" if year_label else ""
    return JsonResponse({'status': 'ok', 'id': event.id, 'name': f"{event.title}{year_suffix}"})


def save_person_json(request):
    """Staff-only inline create/update endpoint for Person."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Staff access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid payload'}, status=400)

    name = (payload.get('name') or '').strip()
    if not name:
        return JsonResponse({'error': 'Name is required.'}, status=400)

    person_id = payload.get('id')
    if person_id:
        person = get_object_or_404(Person, pk=person_id)
        if not _can_edit_entity(request.user, person):
            return JsonResponse({'error': 'Permission denied'}, status=403)
    else:
        person = Person(owner=request.user)

    person.name = name
    person.disambiguation = (payload.get('disambiguation') or '').strip() or None
    person.gender = payload.get('gender') or 'unknown'
    if 'gender_custom' in payload:
        person.gender_custom = (payload.get('gender_custom') or '').strip()[:100] or None
    if person.gender != 'other':
        person.gender_custom = None
    person.is_private = bool(payload.get('is_private', False))
    person.description = payload.get('description') or ''
    b_jdn, b_prec, b_gran = _parse_and_normalize_date_input(
        payload.get('birth_date'),
        payload.get('birth_date_precision'),
        payload.get('birth_date_granularity'),
    )
    person.set_historical_date('birth_date', b_jdn)
    person.birth_date_precision = b_prec
    person.birth_date_granularity = b_gran
    person.birth_location_id = payload.get('birth_location_id') or None
    d_jdn, d_prec, d_gran = _parse_and_normalize_date_input(
        payload.get('death_date'),
        payload.get('death_date_precision'),
        payload.get('death_date_granularity'),
    )
    person.set_historical_date('death_date', d_jdn)
    person.death_date_precision = d_prec
    person.death_date_granularity = d_gran
    person.death_location_id = payload.get('death_location_id') or None
    person.burial_location = (payload.get('burial_location') or '').strip() or None
    person.link = (payload.get('link') or '').strip() or None
    person.wikipedia_url = (payload.get('wikipedia_url') or '').strip() or None
    person.needs_research = bool(payload.get('needs_research', False))
    new_timeline_ids = None
    if 'timeline_ids' in payload:
        new_timeline_ids = [int(x) for x in (payload.get('timeline_ids') or []) if str(x).isdigit()]
        if not is_global_researcher(request.user):
            existing_tl_ids = set(person.timelines.values_list('id', flat=True)) if person.pk else set()
            added_tl_ids = set(new_timeline_ids) - existing_tl_ids
            editable_tl_ids = get_editable_timeline_ids(request.user)
            if added_tl_ids - editable_tl_ids:
                return JsonResponse({'error': 'You do not have edit permission for one or more selected timelines.'}, status=403)
    try:
        _apply_primary_image(person, request, payload)
        _apply_image_attribution(person, payload)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    person.save()

    if new_timeline_ids is not None:
        person.timelines.set(Timeline.objects.filter(id__in=new_timeline_ids))
    if 'tag_ids' in payload:
        person.tags.set(Tag.objects.filter(id__in=payload['tag_ids']))
    if 'citations' in payload:
        _sync_entity_citations(person, payload.get('citations'))
    if 'aliases' in payload:
        _sync_person_aliases(person, payload.get('aliases'))
    if 'sourced_notes' in payload:
        _sync_entity_sourced_notes(person, payload.get('sourced_notes'), request.user)
    if isinstance(payload.get('inline_note'), dict):
        _add_or_dedupe_inline_note(person, payload.get('inline_note'), request.user)

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'id': person.id,
        'name': person.name,
        'timeline_ids': list(person.timelines.values_list('id', flat=True)),
        'linked_event_count': person.events.count(),
    })


def save_location_json(request):
    """Staff-only inline create/update endpoint for Location."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Staff access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid payload'}, status=400)

    name = (payload.get('name') or '').strip()
    if not name:
        return JsonResponse({'error': 'Name is required.'}, status=400)

    loc_id = payload.get('id')
    if loc_id:
        loc = get_object_or_404(Location, pk=loc_id)
        if not _can_edit_entity(request.user, loc):
            return JsonResponse({'error': 'Permission denied'}, status=403)
    else:
        loc = Location(owner=request.user)

    loc.name = name
    loc.parent_id = payload.get('parent_id') or None
    loc.coordinates = (payload.get('coordinates') or '').strip() or None
    loc.is_private = bool(payload.get('is_private', False))
    loc.description = payload.get('description') or ''
    est_jdn, est_prec, est_gran = _parse_and_normalize_date_input(
        payload.get('established_date'),
        payload.get('established_date_precision'),
        payload.get('established_date_granularity'),
    )
    loc.set_historical_date('established_date', est_jdn)
    loc.established_date_precision = est_prec
    loc.established_date_granularity = est_gran
    ceased_jdn, ceased_prec, ceased_gran = _parse_and_normalize_date_input(
        payload.get('ceased_date'),
        payload.get('ceased_date_precision'),
        payload.get('ceased_date_granularity'),
    )
    loc.set_historical_date('ceased_date', ceased_jdn)
    loc.ceased_date_precision = ceased_prec
    loc.ceased_date_granularity = ceased_gran
    loc.link = (payload.get('link') or '').strip() or None
    loc.wikipedia_url = (payload.get('wikipedia_url') or '').strip() or None
    loc.needs_research = bool(payload.get('needs_research', False))
    new_timeline_ids = None
    if 'timeline_ids' in payload:
        new_timeline_ids = [int(x) for x in (payload.get('timeline_ids') or []) if str(x).isdigit()]
        if not is_global_researcher(request.user):
            existing_tl_ids = set(loc.timelines.values_list('id', flat=True)) if loc.pk else set()
            added_tl_ids = set(new_timeline_ids) - existing_tl_ids
            editable_tl_ids = get_editable_timeline_ids(request.user)
            if added_tl_ids - editable_tl_ids:
                return JsonResponse({'error': 'You do not have edit permission for one or more selected timelines.'}, status=403)
    try:
        _apply_primary_image(loc, request, payload)
        _apply_image_attribution(loc, payload)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    from django.core.exceptions import ValidationError
    try:
        loc.clean()
    except ValidationError as exc:
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)

    loc.save()

    if new_timeline_ids is not None:
        loc.timelines.set(Timeline.objects.filter(id__in=new_timeline_ids))
    if 'tag_ids' in payload:
        loc.tags.set(Tag.objects.filter(id__in=payload['tag_ids']))
    if 'citations' in payload:
        _sync_entity_citations(loc, payload.get('citations'))
    if 'sourced_notes' in payload:
        _sync_entity_sourced_notes(loc, payload.get('sourced_notes'), request.user)
    if isinstance(payload.get('inline_note'), dict):
        _add_or_dedupe_inline_note(loc, payload.get('inline_note'), request.user)
    if 'aliases' in payload:
        _sync_location_aliases(loc, payload.get('aliases'))

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'id': loc.id,
        'name': str(loc),
        'timeline_ids': list(loc.timelines.values_list('id', flat=True)),
        'linked_event_count': TimelineEvent.objects.filter(Q(location=loc) | Q(end_location=loc)).count(),
    })


def source_detail_json(request, source_id):
    """Returns full editable Source metadata for the inline Source editor modal."""
    src = get_object_or_404(
        Source.objects.select_related('parent').prefetch_related(
            'tags', 'attachments', 'sourced_notes__source', 'sourced_notes__disputes__source'
        ),
        pk=source_id,
    )
    if not _can_view_private_record(src, request.user):
        return JsonResponse({'error': 'Private source'}, status=403)
    can_edit = _can_edit_entity(request.user, src)
    from .serializers import serialize_attachments, serialize_sourced_notes
    data = {
        'id': src.id,
        'title': src.title,
        'parent_id': src.parent_id,
        'parent_title': src.parent.title if src.parent else None,
        'source_tier': src.source_tier,
        'source_tier_label': src.get_source_tier_display(),
        'author': src.author or '',
        'publication_date': src.publication_date or '',
        'archive_reference': src.archive_reference or '',
        'original_date': src.get_historical_iso('original_date') or '',
        'original_date_precision': src.original_date_precision or 'exact',
        'original_date_granularity': src.original_date_granularity or 'day',
        'url': src.url or '',
        'is_private': bool(src.is_private),
        'tag_ids': list(src.tags.values_list('id', flat=True)),
        'attachments': serialize_attachments(src.attachments, include_private=can_edit),
        'sourced_notes': serialize_sourced_notes(src.sourced_notes, include_private=can_edit, request_user=request.user),
        'can_edit': can_edit,
        'can_delete': can_delete_entity(request.user, src),
    }
    if can_edit:
        data['needs_research'] = bool(src.needs_research)
    return JsonResponse({'source': data})


def save_source_json(request):
    """Inline create/update endpoint for Citation Sources."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Staff access required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    title = (payload.get('title') or '').strip()
    if not title:
        return JsonResponse({'error': 'Source title is required.'}, status=400)

    source_id = payload.get('id')
    if source_id:
        src = get_object_or_404(Source, pk=source_id)
        if not _can_edit_entity(request.user, src):
            return JsonResponse({'error': 'Permission denied'}, status=403)
    else:
        src = Source(owner=request.user)

    valid_tiers = {c[0] for c in SOURCE_TIER_CHOICES}
    tier = payload.get('source_tier') or 'unspecified'
    if tier not in valid_tiers:
        tier = 'unspecified'

    if 'parent_id' in payload:
        raw_pid = payload.get('parent_id')
        if raw_pid:
            if not str(raw_pid).isdigit():
                return JsonResponse({'error': 'Invalid parent source.'}, status=400)
            parent_src = get_object_or_404(Source, pk=int(raw_pid))
            if not is_global_researcher(request.user) and not _can_view_private_record(parent_src, request.user):
                return JsonResponse({'error': 'You do not have access to the selected parent source.'}, status=403)
            src.parent = parent_src
        else:
            src.parent = None

    if 'is_private' in payload:
        desired_priv = bool(payload.get('is_private'))
        if src.pk and desired_priv != bool(src.is_private) and not (is_global_researcher(request.user) or src.owner_id == request.user.id):
            return JsonResponse({'error': 'Only the source owner can change source privacy.'}, status=403)
        src.is_private = desired_priv

    src.title = title
    src.source_tier = tier
    if 'author' in payload or not src.pk:
        src.author = (payload.get('author') or '').strip() or None
    if 'publication_date' in payload or not src.pk:
        src.publication_date = (payload.get('publication_date') or '').strip() or None
    if 'archive_reference' in payload or not src.pk:
        src.archive_reference = (payload.get('archive_reference') or '').strip()[:255] or None
    if 'original_date' in payload:
        raw_od = (payload.get('original_date') or '').strip()
        if raw_od:
            orig_jdn, orig_prec, orig_gran = _parse_and_normalize_date_input(
                raw_od,
                payload.get('original_date_precision'),
                payload.get('original_date_granularity'),
            )
            if orig_jdn is None:
                return JsonResponse({'error': 'Invalid Original Date format. Try YYYY-MM-DD or e.g. "44 BCE".'}, status=400)
            src.set_historical_date('original_date', orig_jdn)
            src.original_date_precision = orig_prec
            src.original_date_granularity = orig_gran
        else:
            src.set_historical_date('original_date', None)
            src.original_date_precision = None
            src.original_date_granularity = None
    elif 'original_date_precision' in payload or 'original_date_granularity' in payload:
        if 'original_date_precision' in payload:
            src.original_date_precision = payload.get('original_date_precision') or 'exact'
        if 'original_date_granularity' in payload:
            src.original_date_granularity = payload.get('original_date_granularity') or 'day'
    if 'url' in payload or not src.pk:
        src.url = (payload.get('url') or '').strip() or None
    if 'needs_research' in payload:
        src.needs_research = bool(payload.get('needs_research'))

    from django.core.exceptions import ValidationError
    try:
        src.clean()
    except ValidationError as exc:
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)

    src.save()
    if 'tag_ids' in payload:
        src.tags.set(Tag.objects.filter(id__in=payload['tag_ids']))
    if 'sourced_notes' in payload:
        _sync_entity_sourced_notes(src, payload.get('sourced_notes'), request.user)

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'source': {
            'id': src.id,
            'name': str(src),
            'title': src.title,
            'parent_id': src.parent_id,
            'source_tier': src.source_tier,
            'source_tier_label': src.get_source_tier_display(),
            'author': src.author or '',
            'publication_date': src.publication_date or '',
            'url': src.url or '',
            'is_private': bool(src.is_private),
            'needs_research': bool(src.needs_research),
        },
    })


def save_tag_json(request):
    """Inline quick-create endpoint for Tags."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    name = (payload.get('name') or '').strip()[:50]
    if not name:
        return JsonResponse({'error': 'Tag name is required.'}, status=400)
    if Tag.objects.filter(name__iexact=name).exists():
        return JsonResponse({'error': 'A tag with this name already exists.'}, status=400)

    raw_color = str(payload.get('color') or '').strip()
    color = raw_color if re.fullmatch(r'#[0-9a-fA-F]{6}', raw_color) else '#3B82F6'

    tag = Tag.objects.create(name=name, color=color)
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'tag': {
            'id': tag.id,
            'name': tag.name,
            'color': tag.color,
        },
    })


def save_disputed_fact_json(request):
    """Inline create/update endpoint for competing accounts / DisputedFact."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Staff access required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    model_map = {
        'timelineevent': TimelineEvent,
        'person': Person,
        'location': Location,
    }
    entity_type = (payload.get('entity_type') or '').strip().lower()
    entity_id = payload.get('entity_id')
    field_name = (payload.get('field_name') or 'description').strip()
    alt_value = (payload.get('alternative_value') or '').strip()
    valid_fields = {c[0] for c in DisputedFact.DISPUTED_FIELD_CHOICES}

    source_id = payload.get('source_id') or None
    source_obj = Source.objects.filter(pk=source_id).first() if source_id else None
    claim_label = (payload.get('claim_label') or '').strip()[:120] or None
    citation_detail = (payload.get('citation_detail') or '').strip()[:255] or None
    has_disputed_note_key = 'disputed_note_id' in payload
    raw_disputed_note_id = payload.get('disputed_note_id')

    def _resolve_disputed_note(target_ct, target_id):
        if not raw_disputed_note_id:
            return None, None
        if not str(raw_disputed_note_id).isdigit():
            return None, JsonResponse({'error': 'Invalid disputed_note_id for this entity.'}, status=400)
        note_obj = SourcedNote.objects.filter(
            pk=int(raw_disputed_note_id),
            content_type=target_ct,
            object_id=target_id,
        ).first()
        if not note_obj:
            return None, JsonResponse({'error': 'Invalid disputed_note_id for this entity.'}, status=400)
        return note_obj, None

    fact_id = payload.get('id')
    if fact_id:
        df = get_object_or_404(DisputedFact, pk=fact_id)
        target = df.content_object
        if not (_can_edit_entity(request.user, df) or (target and _can_edit_entity(request.user, target))):
            return JsonResponse({'error': 'Permission denied'}, status=403)
        if not alt_value or field_name not in valid_fields:
            return JsonResponse({'error': 'Valid field and competing account text are required.'}, status=400)
        note_obj, err_resp = _resolve_disputed_note(df.content_type, df.object_id)
        if err_resp:
            return err_resp
        df.field_name = field_name
        df.claim_label = claim_label
        df.alternative_value = alt_value
        df.source = source_obj
        df.citation_detail = citation_detail
        if has_disputed_note_key:
            df.disputed_note = note_obj
        df.notes = (payload.get('notes') or '').strip() or None
        if 'is_resolved' in payload:
            df.is_resolved = bool(payload.get('is_resolved'))
        df.save()
    else:
        ModelClass = model_map.get(entity_type)
        if not ModelClass or not entity_id or not alt_value or field_name not in valid_fields:
            return JsonResponse({'error': 'Valid entity, field, and competing account text are required.'}, status=400)

        obj = get_object_or_404(ModelClass, pk=entity_id)
        if not _can_edit_entity(request.user, obj):
            return JsonResponse({'error': 'Permission denied'}, status=403)

        target_ct = ContentType.objects.get_for_model(ModelClass)
        note_obj, err_resp = _resolve_disputed_note(target_ct, obj.pk)
        if err_resp:
            return err_resp

        df = DisputedFact.objects.create(
            content_type=target_ct,
            object_id=obj.pk,
            field_name=field_name,
            claim_label=claim_label,
            disputed_note=note_obj,
            alternative_value=alt_value,
            source=source_obj,
            citation_detail=citation_detail,
            notes=(payload.get('notes') or '').strip() or None,
            is_resolved=bool(payload.get('is_resolved', False)),
            owner=request.user,
        )
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'id': df.id,
        'is_resolved': bool(df.is_resolved),
        'claim_label': df.claim_label or '',
        'citation_detail': df.citation_detail or '',
        'disputed_note_id': df.disputed_note_id,
    })


def toggle_disputed_fact_resolved_json(request, fact_id):
    """Toggles (or explicitly sets) DisputedFact.is_resolved inline."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    df = get_object_or_404(DisputedFact, pk=fact_id)
    target = df.content_object
    if not (_can_edit_entity(request.user, df) or (target and _can_edit_entity(request.user, target))):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    desired = None
    if request.body:
        try:
            body = json.loads(request.body.decode('utf-8'))
            if isinstance(body, dict) and 'is_resolved' in body:
                desired = bool(body['is_resolved'])
        except Exception:
            pass
    df.is_resolved = (not df.is_resolved) if desired is None else desired
    df.save(update_fields=['is_resolved'])
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok', 'id': df.id, 'is_resolved': bool(df.is_resolved)})


def delete_disputed_fact_json(request, fact_id):
    """Staff-only inline delete endpoint for DisputedFact."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    df = get_object_or_404(DisputedFact, pk=fact_id)
    target = df.content_object
    if not (_can_edit_entity(request.user, df) or (target and _can_edit_entity(request.user, target))):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    df.delete()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def save_research_question_json(request):
    """Inline create/update endpoint for ResearchQuestion across Event, Person, Location, or Story."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    model_map = {
        'timelineevent': TimelineEvent,
        'person': Person,
        'location': Location,
        'story': Story,
        'source': Source,
        'timeline': Timeline,
    }
    entity_type = (payload.get('entity_type') or '').strip().lower()
    entity_id = payload.get('entity_id')
    question_text = (payload.get('question') or '').strip()
    ModelClass = model_map.get(entity_type)
    if not ModelClass or not entity_id or not question_text:
        return JsonResponse({'error': 'Valid entity and research question text are required.'}, status=400)

    target = get_object_or_404(ModelClass, pk=entity_id)
    if not _can_edit_entity(request.user, target):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    valid_statuses = {c[0] for c in ResearchQuestion.STATUS_CHOICES}
    valid_priorities = {c[0] for c in ResearchQuestion.PRIORITY_CHOICES}
    status_val = (payload.get('status') or 'open').strip()
    if status_val not in valid_statuses:
        status_val = 'open'
    priority_val = (payload.get('priority') or 'medium').strip()
    if priority_val not in valid_priorities:
        priority_val = 'medium'
    answer_val = (payload.get('answer') or '').strip() or None

    ct = ContentType.objects.get_for_model(ModelClass)
    rq_id = payload.get('id')
    if rq_id:
        rq = get_object_or_404(ResearchQuestion, pk=rq_id, content_type=ct, object_id=target.pk)
        rq.question = question_text
        rq.answer = answer_val
        rq.status = status_val
        rq.priority = priority_val
        rq.save()
    else:
        rq = ResearchQuestion.objects.create(
            content_type=ct,
            object_id=target.pk,
            question=question_text,
            answer=answer_val,
            status=status_val,
            priority=priority_val,
            owner=request.user,
        )

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'id': rq.id,
        'question': {
            'id': rq.id,
            'question': rq.question,
            'answer': rq.answer or '',
            'status': rq.status,
            'status_label': rq.get_status_display(),
            'priority': rq.priority,
            'priority_label': rq.get_priority_display(),
        },
    })


def delete_research_question_json(request, rq_id):
    """Inline delete endpoint for ResearchQuestion."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    rq = get_object_or_404(ResearchQuestion, pk=rq_id)
    target = rq.content_object
    if not (_can_edit_entity(request.user, rq) or (target and _can_edit_entity(request.user, target))):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    rq.delete()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def save_attachment_json(request):
    """Inline upload or existing-attachment link endpoint for Event, Person, Location, or Source."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    if request.content_type and 'multipart/form-data' in request.content_type:
        data = request.POST
    else:
        try:
            data = json.loads(request.body.decode('utf-8'))
        except Exception:
            return JsonResponse({'error': 'Invalid payload'}, status=400)

    model_map = {
        'timelineevent': TimelineEvent,
        'person': Person,
        'location': Location,
        'source': Source,
    }
    entity_type = (data.get('entity_type') or '').strip().lower()
    entity_id = data.get('entity_id')
    ModelClass = model_map.get(entity_type)
    if not ModelClass or not entity_id:
        return JsonResponse({'error': 'Valid entity type and ID are required.'}, status=400)

    target = get_object_or_404(ModelClass, pk=entity_id)
    if not _can_edit_entity(request.user, target):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    att_id = data.get('attachment_id')
    if att_id:
        att = get_object_or_404(Attachment, pk=att_id)
    else:
        uploaded = request.FILES.get('file')
        if not uploaded:
            return JsonResponse({'error': 'Choose a file to upload or pick an existing attachment.'}, status=400)
        if uploaded.size > 25 * 1024 * 1024:
            return JsonResponse({'error': 'Attachment exceeds 25 MB limit.'}, status=400)

        valid_types = {c[0] for c in Attachment.FILE_TYPES}
        ftype = (data.get('file_type') or '').strip().lower()
        if ftype not in valid_types:
            ext = os.path.splitext(uploaded.name or '')[1].lower()
            if ext in ('.mp3', '.wav', '.ogg', '.m4a', '.flac', '.aac'):
                ftype = 'audio'
            elif ext in ('.mp4', '.webm', '.mov', '.avi', '.mkv'):
                ftype = 'video'
            elif ext in ('.pdf', '.doc', '.docx', '.txt', '.md', '.rtf', '.odt', '.csv', '.xls', '.xlsx'):
                ftype = 'document'
            else:
                ftype = 'other'
        title = (data.get('title') or '').strip()[:255] or os.path.basename(uploaded.name or 'Attachment')[:255]
        desc = (data.get('description') or '').strip() or None
        att = Attachment(
            title=title,
            file=uploaded,
            file_type=ftype,
            description=desc,
            owner=request.user,
        )
        try:
            _apply_image_attribution(att, data)
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
        att.save()

    target.attachments.add(att)
    from django.core.cache import cache
    cache.clear()
    from .serializers import _safe_image_url
    return JsonResponse({
        'status': 'ok',
        'attachment': {
            'id': att.id,
            'title': att.title,
            'url': _safe_image_url(att.file),
            'type': att.file_type,
            'description': att.description,
            'image_attribution': att.image_attribution or '',
            'image_source_url': att.image_source_url or '',
            'image_license': att.image_license or '',
        },
    })


def unlink_attachment_json(request, att_id):
    """Unlinks an Attachment from a parent entity, optionally deleting it if unreferenced elsewhere."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    model_map = {
        'timelineevent': TimelineEvent,
        'person': Person,
        'location': Location,
        'source': Source,
    }
    entity_type = (data.get('entity_type') or '').strip().lower()
    entity_id = data.get('entity_id')
    ModelClass = model_map.get(entity_type)
    if not ModelClass or not entity_id:
        return JsonResponse({'error': 'Valid entity type and ID are required.'}, status=400)

    target = get_object_or_404(ModelClass, pk=entity_id)
    att = get_object_or_404(Attachment, pk=att_id)
    if not _can_edit_entity(request.user, target):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    target.attachments.remove(att)
    if data.get('delete_if_unused'):
        still_used = (
            att.events.exists()
            or att.people.exists()
            or att.locations.exists()
            or att.sources.exists()
        )
        if not still_used and can_delete_entity(request.user, att):
            att.delete()

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def _normalize_inline_citation_detail(raw_val):
    from .ingestion_normalizer import normalize_citation_detail
    return normalize_citation_detail(raw_val, max_len=255)


def _normalize_note_ws(text):
    return ' '.join(str(text or '').split())


def _clean_meta_str(val, max_len=None):
    if val is None:
        return ''
    s = str(val).strip()
    if s.lower() in ('undefined', 'null'):
        return ''
    if max_len is not None and len(s) > max_len:
        return s[:max_len]
    return s


def _clean_passage_meta_input(row, existing_meta=None, citation_detail=None):
    """
    Merges `passage_meta` (and top-level `full_quote`, `page_range`, `passage_id`, `batch_id`)
    onto `existing_meta` without dropping existing provenance keys on partial updates.
    """
    meta = dict(existing_meta) if isinstance(existing_meta, dict) else {}
    raw_pm = row.get('passage_meta') if isinstance(row, dict) else None
    if isinstance(raw_pm, dict):
        for k in ('full_quote', 'page_range', 'passage_id', 'citation_detail'):
            if k in raw_pm:
                max_l = 120 if k == 'page_range' else (80 if k == 'passage_id' else (255 if k == 'citation_detail' else None))
                cleaned = _clean_meta_str(raw_pm.get(k), max_len=max_l)
                if cleaned:
                    meta[k] = cleaned
                else:
                    meta.pop(k, None)
        if 'batch_id' in raw_pm:
            b_val = raw_pm.get('batch_id')
            if b_val not in (None, '') and str(b_val).isdigit():
                meta['batch_id'] = int(b_val)
            elif b_val in (None, ''):
                meta.pop('batch_id', None)

    if isinstance(row, dict):
        for k, max_l in (('full_quote', None), ('page_range', 120), ('passage_id', 80)):
            if k in row:
                cleaned = _clean_meta_str(row.get(k), max_len=max_l)
                if cleaned:
                    meta[k] = cleaned
                else:
                    meta.pop(k, None)
        if 'batch_id' in row:
            b_val = row.get('batch_id')
            if b_val not in (None, '') and str(b_val).isdigit():
                meta['batch_id'] = int(b_val)
            elif b_val in (None, ''):
                meta.pop('batch_id', None)

    cit_clean = _clean_meta_str(citation_detail, max_len=255)
    if cit_clean and meta:
        meta['citation_detail'] = cit_clean

    cleaned_meta = {}
    for k, v in meta.items():
        if v not in (None, ''):
            cleaned_meta[k] = v
    return cleaned_meta


def _find_duplicate_entity_note(ct, object_id, source, citation_detail, text, exclude_id=None):
    norm_text = _normalize_note_ws(text)
    if not norm_text or not object_id:
        return None
    norm_detail = _normalize_note_ws(citation_detail)
    qs = SourcedNote.objects.filter(content_type=ct, object_id=object_id, source=source).order_by('id')
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)
    for existing in qs:
        if (
            _normalize_note_ws(existing.text) == norm_text
            and _normalize_note_ws(existing.citation_detail) == norm_detail
        ):
            return existing
    return None


def _add_or_dedupe_inline_note(obj, raw_note, user):
    """Adds or deduplicates a single inline `SourcedNote` (preserving existing notes)."""
    if not obj or not obj.pk or not isinstance(raw_note, dict):
        return None
    text = (raw_note.get('text') or '').strip()
    if not text:
        return None
    ct = ContentType.objects.get_for_model(obj.__class__)
    valid_types = {c[0] for c in SourcedNote._meta.get_field('note_type').choices}
    note_type = (raw_note.get('note_type') or 'fact').strip()
    if note_type not in valid_types:
        note_type = 'fact'
    label = (raw_note.get('label') or '').strip()[:100] or None
    date_context = (raw_note.get('date_context') or '').strip()[:100] or None
    citation_detail = _normalize_inline_citation_detail(raw_note.get('citation_detail')) or None
    dispute_group = (raw_note.get('dispute_group') or '').strip()[:100] or None
    is_private = bool(raw_note.get('is_private', False))
    raw_src = raw_note.get('source_id') or None
    src_obj = Source.objects.filter(pk=raw_src).first() if raw_src else None

    existing = _find_duplicate_entity_note(ct, obj.pk, src_obj, citation_detail, text)
    if existing is not None:
        merged_meta = _clean_passage_meta_input(raw_note, existing_meta=existing.passage_meta, citation_detail=citation_detail)
        update_fields = []
        if merged_meta != (existing.passage_meta or {}):
            existing.passage_meta = merged_meta
            update_fields.append('passage_meta')
        if label and not existing.label:
            existing.label = label
            update_fields.append('label')
        if date_context and not existing.date_context:
            existing.date_context = date_context
            update_fields.append('date_context')
        if update_fields:
            existing.save(update_fields=update_fields)
        return existing

    max_seq = SourcedNote.objects.filter(content_type=ct, object_id=obj.pk).aggregate(m=models.Max('sequence'))['m']
    next_seq = 0 if max_seq is None else max_seq + 1
    p_meta = _clean_passage_meta_input(raw_note, citation_detail=citation_detail)
    return SourcedNote.objects.create(
        content_type=ct,
        object_id=obj.pk,
        note_type=note_type,
        label=label,
        date_context=date_context,
        text=text,
        source=src_obj,
        citation_detail=citation_detail,
        dispute_group=dispute_group,
        sequence=next_seq,
        is_private=is_private,
        passage_meta=p_meta,
        owner=user,
    )


def _sync_entity_sourced_notes(obj, raw_notes, user):
    """
    Replaces/syncs ordered SourcedNote rows for a Person, Location, or TimelineEvent.
    Updates existing rows matching IDs on the same entity, creates new rows (deduplicating
    identical `(source, citation_detail, text)`), preserves `passage_meta`, and removes
    any rows omitted from `raw_notes`.
    """
    ct = ContentType.objects.get_for_model(obj.__class__)
    existing = {n.id: n for n in SourcedNote.objects.filter(content_type=ct, object_id=obj.pk)}
    valid_types = {c[0] for c in SourcedNote._meta.get_field('note_type').choices}
    kept_ids = set()
    kept_dedupe_map = {}

    for idx, row in enumerate(raw_notes or []):
        if not isinstance(row, dict):
            continue
        text = (row.get('text') or '').strip()
        if not text:
            continue
        note_type = (row.get('note_type') or 'fact').strip()
        if note_type not in valid_types:
            note_type = 'fact'
        label = (row.get('label') or '').strip()[:100] or None
        date_context = (row.get('date_context') or '').strip()[:100] or None
        citation_detail = _normalize_inline_citation_detail(row.get('citation_detail')) or None
        dispute_group = (row.get('dispute_group') or '').strip()[:100] or None
        is_private = bool(row.get('is_private', False))
        raw_src = row.get('source_id')
        src_obj = Source.objects.filter(pk=raw_src).first() if raw_src else None
        dedupe_key = (src_obj.id if src_obj else None, _normalize_note_ws(citation_detail), _normalize_note_ws(text))

        raw_id = row.get('id')
        note_obj = None
        if raw_id is not None and str(raw_id).isdigit():
            note_obj = existing.get(int(raw_id))

        if note_obj is not None:
            note_obj.note_type = note_type
            note_obj.label = label
            note_obj.date_context = date_context
            note_obj.text = text
            note_obj.source = src_obj
            note_obj.citation_detail = citation_detail
            note_obj.dispute_group = dispute_group
            note_obj.sequence = idx
            note_obj.is_private = is_private
            note_obj.passage_meta = _clean_passage_meta_input(
                row, existing_meta=note_obj.passage_meta, citation_detail=citation_detail
            )
            note_obj.save()
        else:
            dup_note = kept_dedupe_map.get(dedupe_key) or _find_duplicate_entity_note(
                ct, obj.pk, src_obj, citation_detail, text
            )
            if dup_note is not None:
                merged_meta = _clean_passage_meta_input(
                    row, existing_meta=dup_note.passage_meta, citation_detail=citation_detail
                )
                update_fields = []
                if merged_meta != (dup_note.passage_meta or {}):
                    dup_note.passage_meta = merged_meta
                    update_fields.append('passage_meta')
                if label and not dup_note.label:
                    dup_note.label = label
                    update_fields.append('label')
                if date_context and not dup_note.date_context:
                    dup_note.date_context = date_context
                    update_fields.append('date_context')
                if update_fields:
                    dup_note.save(update_fields=update_fields)
                note_obj = dup_note
            else:
                note_obj = SourcedNote.objects.create(
                    content_type=ct,
                    object_id=obj.pk,
                    note_type=note_type,
                    label=label,
                    date_context=date_context,
                    text=text,
                    source=src_obj,
                    citation_detail=citation_detail,
                    dispute_group=dispute_group,
                    sequence=idx,
                    is_private=is_private,
                    passage_meta=_clean_passage_meta_input(row, citation_detail=citation_detail),
                    owner=user,
                )
        kept_ids.add(note_obj.id)
        kept_dedupe_map[dedupe_key] = note_obj

    for old_id, old_note in existing.items():
        if old_id not in kept_ids:
            old_note.delete()


def save_sourced_note_json(request):
    """Inline create/update endpoint for SourcedNote attached to Person, Location, or TimelineEvent."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    model_map = {
        'timelineevent': TimelineEvent,
        'person': Person,
        'location': Location,
        'story': Story,
        'source': Source,
        'timeline': Timeline,
    }
    entity_type = (payload.get('entity_type') or '').strip().lower()
    entity_id = payload.get('entity_id')
    text = (payload.get('text') or '').strip()
    ModelClass = model_map.get(entity_type)
    if not ModelClass or not entity_id or not text:
        return JsonResponse({'error': 'Valid entity and statement/quote text are required.'}, status=400)

    obj = get_object_or_404(ModelClass, pk=entity_id)
    if not _can_edit_entity(request.user, obj):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    valid_types = {c[0] for c in SourcedNote._meta.get_field('note_type').choices}
    note_type = (payload.get('note_type') or 'fact').strip()
    if note_type not in valid_types:
        note_type = 'fact'
    label = (payload.get('label') or '').strip()[:100] or None
    date_context = (payload.get('date_context') or '').strip()[:100] or None
    citation_detail = _normalize_inline_citation_detail(payload.get('citation_detail')) or None
    dispute_group = (payload.get('dispute_group') or '').strip()[:100] or None
    is_private = bool(payload.get('is_private', False))
    source_id = payload.get('source_id') or None
    source_obj = Source.objects.filter(pk=source_id).first() if source_id else None

    ct = ContentType.objects.get_for_model(ModelClass)
    note_id = payload.get('id')
    deduplicated = False
    if note_id:
        note = get_object_or_404(SourcedNote, pk=note_id, content_type=ct, object_id=obj.pk)
        note.note_type = note_type
        note.label = label
        note.date_context = date_context
        note.text = text
        note.source = source_obj
        note.citation_detail = citation_detail
        note.dispute_group = dispute_group
        note.is_private = is_private
        note.passage_meta = _clean_passage_meta_input(
            payload, existing_meta=note.passage_meta, citation_detail=citation_detail
        )
        note.save()
    else:
        dup_note = _find_duplicate_entity_note(ct, obj.pk, source_obj, citation_detail, text)
        if dup_note is not None:
            merged_meta = _clean_passage_meta_input(
                payload, existing_meta=dup_note.passage_meta, citation_detail=citation_detail
            )
            update_fields = []
            if merged_meta != (dup_note.passage_meta or {}):
                dup_note.passage_meta = merged_meta
                update_fields.append('passage_meta')
            if label and not dup_note.label:
                dup_note.label = label
                update_fields.append('label')
            if date_context and not dup_note.date_context:
                dup_note.date_context = date_context
                update_fields.append('date_context')
            if update_fields:
                dup_note.save(update_fields=update_fields)
            note = dup_note
            deduplicated = True
        else:
            max_seq = SourcedNote.objects.filter(content_type=ct, object_id=obj.pk).aggregate(
                m=models.Max('sequence')
            )['m']
            next_seq = 0 if max_seq is None else max_seq + 1
            note = SourcedNote.objects.create(
                content_type=ct,
                object_id=obj.pk,
                note_type=note_type,
                label=label,
                date_context=date_context,
                text=text,
                source=source_obj,
                citation_detail=citation_detail,
                dispute_group=dispute_group,
                sequence=next_seq,
                is_private=is_private,
                passage_meta=_clean_passage_meta_input(payload, citation_detail=citation_detail),
                owner=request.user,
            )

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'id': note.id,
        'deduplicated': deduplicated,
        'dispute_group': note.dispute_group or '',
    })


def delete_sourced_note_json(request, note_id):
    """Inline delete endpoint for SourcedNote."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    note = get_object_or_404(SourcedNote, pk=note_id)
    target = note.content_object
    if not (_can_edit_entity(request.user, note) or (target and _can_edit_entity(request.user, target))):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    note.delete()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def bulk_save_events_json(request):
    """Staff-only atomic bulk create endpoint for spreadsheet-style event entry."""
    from datetime import date as date_cls
    from django.db import transaction

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Staff access required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    raw_rows = payload.get('rows')
    if not isinstance(raw_rows, list):
        return JsonResponse({'error': 'rows must be a list'}, status=400)

    timeline_ids = [int(x) for x in (payload.get('timeline_ids') or []) if str(x).isdigit()]
    if not is_global_researcher(request.user):
        editable_tl_ids = get_editable_timeline_ids(request.user)
        if set(timeline_ids) - editable_tl_ids:
            return JsonResponse({'error': 'You do not have edit permission for one or more selected timelines.'}, status=403)
        if not request.user.is_staff and not timeline_ids:
            return JsonResponse({'error': 'Collaborators must select a shared or owned timeline.'}, status=403)
    default_source_id = payload.get('default_source_id') or None
    if default_source_id is not None and str(default_source_id).isdigit():
        default_source_id = int(default_source_id)
    else:
        default_source_id = None

    cal_cfg = _get_active_calendar_config_for_timelines(timeline_ids)
    parsed_rows = []
    row_errors = []

    for idx, row in enumerate(raw_rows):
        if not isinstance(row, dict):
            continue
        title = (row.get('title') or '').strip()
        start_raw = (row.get('start_date') or '').strip()
        end_raw = (row.get('end_date') or '').strip()
        desc = (row.get('description') or '').strip()

        # Skip completely blank rows
        if not title and not start_raw and not end_raw and not desc:
            continue

        if not title:
            row_errors.append({'row_index': idx, 'message': f'Row {idx + 1}: Title is required.'})
            continue
        if not start_raw:
            row_errors.append({'row_index': idx, 'message': f'Row {idx + 1}: Start date is required.'})
            continue
        start_jdn, _ = parse_historical_date(start_raw, calendar_config=cal_cfg)
        if start_jdn is None:
            row_errors.append({'row_index': idx, 'message': f'Row {idx + 1}: Invalid start date.'})
            continue

        end_jdn = None
        if end_raw:
            end_jdn, _ = parse_historical_date(end_raw, calendar_config=cal_cfg)
            if end_jdn is None:
                row_errors.append({'row_index': idx, 'message': f'Row {idx + 1}: Invalid end date.'})
                continue

        loc_id = row.get('location_id') or None
        loc_id = int(loc_id) if loc_id and str(loc_id).isdigit() else None

        src_id = row.get('source_id') or default_source_id
        src_id = int(src_id) if src_id and str(src_id).isdigit() else None

        person_ids = [int(x) for x in (row.get('person_ids') or []) if str(x).isdigit()]

        parsed_rows.append({
            'title': title,
            'start_jdn': start_jdn,
            'end_jdn': end_jdn,
            'location_id': loc_id,
            'source_id': src_id,
            'person_ids': person_ids,
            'description': desc,
        })

    if row_errors:
        return JsonResponse({
            'error': row_errors[0]['message'],
            'row_errors': row_errors,
        }, status=400)

    if not parsed_rows:
        return JsonResponse({'error': 'Enter at least one event row before saving.'}, status=400)

    created_ids = []
    event_ct = ContentType.objects.get_for_model(TimelineEvent)
    with transaction.atomic():
        timelines_qs = list(Timeline.objects.filter(pk__in=timeline_ids)) if timeline_ids else []
        for r in parsed_rows:
            ev = TimelineEvent(
                title=r['title'],
                location_id=r['location_id'],
                description=r['description'],
                owner=request.user,
            )
            ev.set_historical_date('start_date', r['start_jdn'])
            ev.set_historical_date('end_date', r['end_jdn'])
            ev.save()
            if timelines_qs:
                ev.timelines.set(timelines_qs)
            if r['person_ids']:
                ev.people.set(Person.objects.filter(pk__in=r['person_ids']))
            if r['source_id']:
                src_obj = Source.objects.filter(pk=r['source_id']).first()
                if src_obj:
                    EntityCitation.objects.get_or_create(
                        content_type=event_ct,
                        object_id=ev.pk,
                        field_name='description',
                        source=src_obj,
                        defaults={'citation_detail': ''},
                    )
            created_ids.append(ev.id)

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok', 'created_count': len(created_ids), 'ids': created_ids})


def add_event_gallery_image_json(request, event_id):
    """Staff-only inline upload for an EventImage gallery photo."""
    from .models import EventImage

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    event = get_object_or_404(TimelineEvent, pk=event_id)
    if not _can_edit_entity(request.user, event):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    img_file = request.FILES.get('image')
    if not img_file:
        return JsonResponse({'error': 'Image file is required.'}, status=400)
    try:
        _validate_uploaded_image(img_file, 'Image')
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    caption = (request.POST.get('caption') or '').strip() or None
    ev_img = EventImage(event=event, image=img_file, caption=caption)
    try:
        _apply_image_attribution(ev_img, request.POST)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    ev_img.save()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'image': {
            'id': ev_img.id,
            'url': ev_img.image.url if ev_img.image else '',
            'caption': ev_img.caption or '',
            'image_attribution': ev_img.image_attribution or '',
            'image_source_url': ev_img.image_source_url or '',
            'image_license': ev_img.image_license or '',
        },
    })


def delete_event_gallery_image_json(request, image_id):
    """Staff-only inline delete for an EventImage gallery photo."""
    from .models import EventImage

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    ev_img = get_object_or_404(EventImage.objects.select_related('event'), pk=image_id)
    if not _can_edit_entity(request.user, ev_img.event):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    ev_img.delete()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def save_relationship_json(request):
    """Inline create/update endpoint for PersonRelationship (supporting fuzzy date precision & granularity)."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Staff access required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    from_id = payload.get('from_person_id')
    to_id = payload.get('to_person_id')
    rel_type = (payload.get('relationship_type') or '').strip()
    valid_types = {choice[0] for choice in PersonRelationship.RELATIONSHIP_CHOICES}
    valid_prec = {c[0] for c in DATE_PRECISION_CHOICES}
    valid_gran = {c[0] for c in DATE_GRANULARITY_CHOICES}

    if not from_id or not to_id or rel_type not in valid_types:
        return JsonResponse({'error': 'Valid people and relationship type are required.'}, status=400)
    if int(from_id) == int(to_id):
        return JsonResponse({'error': 'A person cannot have a relationship with themselves.'}, status=400)

    from_person = get_object_or_404(Person, pk=from_id)
    to_person = get_object_or_404(Person, pk=to_id)
    if not _can_edit_entity(request.user, from_person):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    from .ingestion_normalizer import normalize_citation_detail
    start_jdn, start_prec, start_gran = _parse_and_normalize_date_input(
        payload.get('start_date'),
        payload.get('start_date_precision'),
        payload.get('start_date_granularity'),
    )
    end_jdn, end_prec, end_gran = _parse_and_normalize_date_input(
        payload.get('end_date'),
        payload.get('end_date_precision'),
        payload.get('end_date_granularity'),
    )

    source_id = payload.get('source_id') or None
    source_obj = Source.objects.filter(pk=source_id).first() if source_id else None
    citation_detail = normalize_citation_detail(payload.get('citation_detail'), max_len=255) or None
    notes = (payload.get('notes') or '').strip() or None

    rel_id = payload.get('id')
    if rel_id:
        rel = get_object_or_404(PersonRelationship.objects.select_related('from_person', 'to_person'), pk=rel_id)
        if not (_can_edit_entity(request.user, rel.from_person) or _can_edit_entity(request.user, rel.to_person)):
            return JsonResponse({'error': 'Permission denied'}, status=403)
        if payload.get('edit_from_inverse'):
            if rel.to_person_id != from_person.id:
                return JsonResponse({'error': 'Relationship does not belong to this person.'}, status=400)
            rel.from_person = to_person
            rel.relationship_type = PersonRelationship.INVERSE_TYPES.get(rel_type, rel_type)
        else:
            if rel.from_person_id != from_person.id:
                return JsonResponse({'error': 'Relationship does not belong to this person.'}, status=400)
            rel.to_person = to_person
            rel.relationship_type = rel_type
        rel.set_historical_date('start_date', start_jdn)
        rel.start_date_precision = start_prec
        rel.start_date_granularity = start_gran
        rel.set_historical_date('end_date', end_jdn)
        rel.end_date_precision = end_prec
        rel.end_date_granularity = end_gran
        rel.source = source_obj
        rel.citation_detail = citation_detail
        rel.notes = notes
        rel.save()
    else:
        rel = PersonRelationship.objects.filter(
            from_person=from_person,
            to_person=to_person,
            relationship_type=rel_type,
            start_date_jdn=start_jdn,
            end_date_jdn=end_jdn,
        ).first()
        if rel is None:
            rel = PersonRelationship(
                from_person=from_person,
                to_person=to_person,
                relationship_type=rel_type,
                start_date_precision=start_prec,
                start_date_granularity=start_gran,
                end_date_precision=end_prec,
                end_date_granularity=end_gran,
                notes=notes,
                source=source_obj,
                citation_detail=citation_detail,
            )
            rel.set_historical_date('start_date', start_jdn)
            rel.set_historical_date('end_date', end_jdn)
            rel.save()
        else:
            rel.start_date_precision = start_prec
            rel.start_date_granularity = start_gran
            rel.end_date_precision = end_prec
            rel.end_date_granularity = end_gran
            if notes is not None:
                rel.notes = notes
            if source_obj is not None:
                rel.source = source_obj
            if citation_detail is not None:
                rel.citation_detail = citation_detail
            rel.save()

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok', 'id': rel.id})


def delete_relationship_json(request, rel_id):
    """Staff-only inline delete endpoint for PersonRelationship."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    rel = get_object_or_404(PersonRelationship.objects.select_related('from_person', 'to_person'), pk=rel_id)
    if not (_can_edit_entity(request.user, rel.from_person) or _can_edit_entity(request.user, rel.to_person)):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    rel.delete()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def _sync_timeline_collaborators(timeline, raw_collaborators, acting_user):
    """
    Replaces `TimelineCollaborator` rows for `timeline` from a list of
    `{"username": str, "role": "editor"|"viewer"}` dicts.
    Raises ValueError on invalid format, unknown user, or invalid role.
    """
    from django.contrib.auth import get_user_model

    if raw_collaborators is None:
        return []
    if not isinstance(raw_collaborators, list):
        raise ValueError('collaborators must be a list.')

    valid_roles = {c[0] for c in COLLABORATOR_ROLE_CHOICES}
    UserModel = get_user_model()
    desired = {}  # user_id -> (target_user, role)
    for item in raw_collaborators:
        if isinstance(item, str):
            ident = item.strip()
            role = 'editor'
        elif isinstance(item, dict):
            ident = (item.get('username') or '').strip()
            role = (item.get('role') or 'editor').strip().lower()
        else:
            raise ValueError('Each collaborator entry must be an object or username string.')
        if not ident:
            continue
        if role not in valid_roles:
            raise ValueError('Collaborator role must be editor or viewer.')
        target_user = (
            UserModel.objects.filter(is_active=True)
            .filter(Q(username__iexact=ident) | Q(email__iexact=ident))
            .order_by('id')
            .first()
        )
        if not target_user:
            raise ValueError(f'No active user found matching "{ident}".')
        if timeline.owner_id and target_user.id == timeline.owner_id:
            continue
        desired[target_user.id] = (target_user, role)

    TimelineCollaborator.objects.filter(timeline=timeline).exclude(user_id__in=desired.keys()).delete()
    synced = []
    for target_user, role in desired.values():
        collab, _ = TimelineCollaborator.objects.update_or_create(
            timeline=timeline,
            user=target_user,
            defaults={'role': role, 'added_by': acting_user},
        )
        synced.append(collab)
    return synced


def save_timeline_json(request, timeline_id):
    """Allows the timeline owner, an editor collaborator, or a global Researcher to rename or update a Timeline inline."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)

    timeline = get_object_or_404(Timeline, pk=timeline_id)
    if not can_edit_timeline(request.user, timeline):
        return JsonResponse({'error': 'Only the timeline owner or an editor collaborator can edit this timeline.'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    if 'name' in payload:
        name = (payload.get('name') or '').strip()
        if not name:
            return JsonResponse({'error': 'Timeline name is required.'}, status=400)
    else:
        name = timeline.name

    if 'is_private' in payload:
        desired_priv = bool(payload.get('is_private'))
        if desired_priv != bool(timeline.is_private) and not (can_manage_timeline(request.user, timeline) or is_global_researcher(request.user)):
            return JsonResponse({'error': 'Only the timeline owner can change timeline privacy.'}, status=403)
        timeline.is_private = desired_priv

    if 'collaborators' in payload and not (can_manage_timeline(request.user, timeline) or is_global_researcher(request.user)):
        return JsonResponse({'error': 'Only the timeline owner can manage collaborators.'}, status=403)

    if 'parent_id' in payload:
        raw_pid = payload.get('parent_id')
        if raw_pid:
            if not str(raw_pid).isdigit():
                return JsonResponse({'error': 'Invalid parent timeline.'}, status=400)
            parent_tl = get_object_or_404(Timeline, pk=int(raw_pid))
            if not is_global_researcher(request.user) and not _can_view_private_record(parent_tl, request.user):
                return JsonResponse({'error': 'You do not have access to the selected parent timeline.'}, status=403)
            timeline.parent = parent_tl
        else:
            timeline.parent = None

    timeline.name = name
    if 'description' in payload:
        timeline.description = payload.get('description') or ''
    if 'map_basemap' in payload:
        bm = (payload.get('map_basemap') or 'default').strip()
        if bm not in {c[0] for c in MAP_BASEMAP_CHOICES}:
            return JsonResponse({'error': 'Invalid map basemap choice.'}, status=400)
        timeline.map_basemap = bm
    if 'calendar_config' in payload:
        raw_cc = payload.get('calendar_config')
        if raw_cc is not None and not isinstance(raw_cc, dict):
            return JsonResponse({'error': 'Invalid calendar_config payload.'}, status=400)
        timeline.calendar_config = normalize_calendar_config(raw_cc) if raw_cc else {}
    if 'default_window_start' in payload:
        timeline.default_window_start = (payload.get('default_window_start') or '').strip()
    if 'default_window_end' in payload:
        timeline.default_window_end = (payload.get('default_window_end') or '').strip()
    if 'needs_research' in payload:
        timeline.needs_research = bool(payload.get('needs_research'))

    from django.core.exceptions import ValidationError
    from django.db import transaction
    try:
        timeline.clean()
    except ValidationError as exc:
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)

    try:
        with transaction.atomic():
            timeline.save()
            if 'collaborators' in payload:
                _sync_timeline_collaborators(timeline, payload.get('collaborators'), request.user)
            if 'sourced_notes' in payload:
                _sync_entity_sourced_notes(timeline, payload.get('sourced_notes'), request.user)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    from django.core.cache import cache
    cache.clear()
    from .serializers import serialize_sourced_notes
    collabs = list(
        TimelineCollaborator.objects.filter(timeline=timeline)
        .select_related('user')
        .order_by('user__username')
    )
    return JsonResponse({
        'status': 'ok',
        'timeline': {
            'id': timeline.id,
            'name': timeline.name,
            'parent_id': timeline.parent_id,
            'parent_name': timeline.parent.name if timeline.parent else None,
            'description': timeline.description or '',
            'map_basemap': timeline.map_basemap or 'default',
            'calendar_config': timeline.calendar_config or {},
            'default_window_start': timeline.default_window_start or '',
            'default_window_end': timeline.default_window_end or '',
            'is_private': bool(timeline.is_private),
            'needs_research': bool(timeline.needs_research),
            'sourced_notes': serialize_sourced_notes(timeline.sourced_notes, include_private=True, request_user=request.user),
            'owner': timeline.owner.username if timeline.owner else 'Public',
            'role': get_user_timeline_role(request.user, timeline),
            'can_edit': can_edit_timeline(request.user, timeline),
            'can_manage': can_manage_timeline(request.user, timeline),
            'collaborator_count': len(collabs),
            'collaborators': [_serialize_collaborator(c) for c in collabs],
        },
    })


def _serialize_collaborator(collab):
    u = collab.user
    full_name = (u.get_full_name() or '').strip()
    return {
        'id': collab.id,
        'user_id': u.id,
        'username': u.username,
        'full_name': full_name,
        'role': collab.role,
        'role_label': collab.get_role_display(),
    }


def timeline_collaborators_json(request, timeline_id):
    """Returns collaborator list and management capability for a Timeline."""
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)

    timeline = get_object_or_404(Timeline.objects.select_related('owner'), pk=timeline_id)
    if not _can_view_private_record(timeline, request.user):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    can_manage = can_manage_timeline(request.user, timeline)
    user_role = get_user_timeline_role(request.user, timeline)
    if not (can_manage or user_role in ('editor', 'viewer') or is_global_researcher(request.user)):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    collabs = (
        TimelineCollaborator.objects.filter(timeline=timeline)
        .select_related('user')
        .order_by('user__username')
    )
    return JsonResponse({
        'timeline_id': timeline.id,
        'owner': timeline.owner.username if timeline.owner else 'Public',
        'can_manage': can_manage,
        'collaborators': [_serialize_collaborator(c) for c in collabs],
    })


def save_timeline_collaborator_json(request, timeline_id):
    """Owner/superuser-only endpoint to add or update a collaborator role on a Timeline."""
    from django.contrib.auth import get_user_model

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    timeline = get_object_or_404(Timeline, pk=timeline_id)
    if not can_manage_timeline(request.user, timeline):
        return JsonResponse({'error': 'Only the timeline owner can manage collaborators.'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    ident = (payload.get('username') or '').strip()
    if not ident:
        return JsonResponse({'error': 'Username or email is required.'}, status=400)

    role = (payload.get('role') or 'editor').strip().lower()
    valid_roles = {c[0] for c in COLLABORATOR_ROLE_CHOICES}
    if role not in valid_roles:
        return JsonResponse({'error': 'Role must be editor or viewer.'}, status=400)

    UserModel = get_user_model()
    target_user = (
        UserModel.objects.filter(is_active=True)
        .filter(Q(username__iexact=ident) | Q(email__iexact=ident))
        .order_by('id')
        .first()
    )
    if not target_user:
        return JsonResponse({'error': f'No active user found matching "{ident}".'}, status=404)

    if timeline.owner_id and target_user.id == timeline.owner_id:
        return JsonResponse({'error': 'The timeline owner already has full access.'}, status=400)

    collab, _ = TimelineCollaborator.objects.update_or_create(
        timeline=timeline,
        user=target_user,
        defaults={'role': role, 'added_by': request.user},
    )

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'collaborator': _serialize_collaborator(collab),
    })


def remove_timeline_collaborator_json(request, timeline_id, user_id):
    """Owner/superuser-only endpoint to remove a collaborator from a Timeline."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    timeline = get_object_or_404(Timeline, pk=timeline_id)
    if not can_manage_timeline(request.user, timeline):
        return JsonResponse({'error': 'Only the timeline owner can manage collaborators.'}, status=403)

    TimelineCollaborator.objects.filter(timeline=timeline, user_id=user_id).delete()

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def create_timeline_json(request):
    """Self-service inline create endpoint for Timelines (any authenticated user)."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    name = (payload.get('name') or '').strip()
    if not name:
        return JsonResponse({'error': 'Timeline name is required.'}, status=400)

    parent_tl = None
    raw_pid = payload.get('parent_id')
    if raw_pid:
        if not str(raw_pid).isdigit():
            return JsonResponse({'error': 'Invalid parent timeline.'}, status=400)
        parent_tl = get_object_or_404(Timeline, pk=int(raw_pid))
        if not is_global_researcher(request.user) and not _can_view_private_record(parent_tl, request.user):
            return JsonResponse({'error': 'You do not have access to the selected parent timeline.'}, status=403)

    bm = (payload.get('map_basemap') or 'default').strip()
    if bm not in {c[0] for c in MAP_BASEMAP_CHOICES}:
        return JsonResponse({'error': 'Invalid map basemap choice.'}, status=400)
    raw_cc = payload.get('calendar_config')
    cal_cfg = normalize_calendar_config(raw_cc) if isinstance(raw_cc, dict) else {}

    tl = Timeline(
        name=name,
        parent=parent_tl,
        description=(payload.get('description') or ''),
        map_basemap=bm,
        calendar_config=cal_cfg,
        default_window_start=(payload.get('default_window_start') or '').strip(),
        default_window_end=(payload.get('default_window_end') or '').strip(),
        is_private=bool(payload.get('is_private', False)),
        needs_research=bool(payload.get('needs_research', False)),
        owner=request.user,
    )
    from django.core.exceptions import ValidationError
    from django.db import transaction
    try:
        tl.clean()
    except ValidationError as exc:
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)

    try:
        with transaction.atomic():
            tl.save()
            collabs = []
            if 'collaborators' in payload:
                collabs = _sync_timeline_collaborators(tl, payload.get('collaborators'), request.user)
            if 'sourced_notes' in payload:
                _sync_entity_sourced_notes(tl, payload.get('sourced_notes'), request.user)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    from django.core.cache import cache
    cache.clear()
    from .serializers import serialize_sourced_notes
    return JsonResponse({
        'status': 'ok',
        'timeline': {
            'id': tl.id,
            'name': str(tl),
            'raw_name': tl.name,
            'parent_id': tl.parent_id,
            'parent_name': tl.parent.name if tl.parent else None,
            'description': tl.description or '',
            'map_basemap': tl.map_basemap or 'default',
            'calendar_config': tl.calendar_config or {},
            'default_window_start': tl.default_window_start or '',
            'default_window_end': tl.default_window_end or '',
            'is_private': bool(tl.is_private),
            'needs_research': bool(tl.needs_research),
            'sourced_notes': serialize_sourced_notes(tl.sourced_notes, include_private=True, request_user=request.user),
            'owner': request.user.username,
            'role': 'owner',
            'can_edit': True,
            'can_manage': True,
            'collaborator_count': len(collabs),
            'collaborators': [_serialize_collaborator(c) for c in collabs],
        },
    })


def save_default_timelines_json(request):
    """Saves per-user default timelines for any authenticated user."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    raw_ids = payload.get('timeline_ids', [])
    if not isinstance(raw_ids, list):
        return JsonResponse({'error': 'timeline_ids must be a list'}, status=400)

    valid_timelines = Timeline.objects.filter(id__in=raw_ids)
    pref, _ = UserPreference.objects.get_or_create(user=request.user)
    pref.default_timelines.set(valid_timelines)

    return JsonResponse({
        'status': 'ok',
        'default_timeline_ids': list(pref.default_timelines.values_list('id', flat=True)),
    })


def _parse_flexible_map_date(raw_val, calendar_config=None):
    """
    Parses YYYY, YYYY-MM, YYYY-MM-DD, BCE strings (e.g. '44 BCE', '-0043-03-15'),
    or custom calendar strings into ``(jdn, granularity)``.
    Returns ``(None, 'year')`` for blank input. Raises ValueError on malformed dates.
    """
    s = str(raw_val or '').strip()
    if not s:
        return None, 'year'
    jdn, inferred_gran = parse_historical_date(s, calendar_config=calendar_config)
    if jdn is None:
        raise ValueError('Use YYYY, YYYY-MM, YYYY-MM-DD, or a BCE date (e.g. "44 BCE") for map date.')
    return jdn, (inferred_gran or 'year')


def _validate_overlay_corners(raw_corners):
    """Validates and normalizes {'tl': [lat, lng], 'tr': [lat, lng], 'bl': [lat, lng]}."""
    if not isinstance(raw_corners, dict):
        raise ValueError('Corners must be a JSON object with tl, tr, and bl points.')
    cleaned = {}
    for key in ('tl', 'tr', 'bl'):
        pt = raw_corners.get(key)
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            raise ValueError(f"Corner '{key}' must be a [lat, lng] pair.")
        lat_raw, lng_raw = pt[0], pt[1]
        if isinstance(lat_raw, bool) or isinstance(lng_raw, bool):
            raise ValueError(f"Corner '{key}' coordinates must be numbers.")
        try:
            lat = float(lat_raw)
            lng = float(lng_raw)
        except (TypeError, ValueError):
            raise ValueError(f"Corner '{key}' coordinates must be numeric.")
        if not (math.isfinite(lat) and math.isfinite(lng)):
            raise ValueError(f"Corner '{key}' coordinates must be finite numbers.")
        if lat < -90 or lat > 90 or lng < -180 or lng > 180:
            raise ValueError(f"Corner '{key}' coordinates out of bounds.")
        cleaned[key] = [lat, lng]
    return cleaned


def _serialize_map_overlay(ov, user):
    src = ov.source
    if src and src.is_private and not (user and user.is_authenticated and (user.is_superuser or src.owner_id == user.id)):
        src = None
    return {
        'id': ov.id,
        'title': ov.title,
        'description': ov.description or '',
        'map_type': ov.map_type,
        'timeline_id': ov.timeline_id,
        'timeline_name': str(ov.timeline) if ov.timeline_id else '',
        'source_id': src.id if src else None,
        'source_title': str(src) if src else '',
        'source_tier': src.source_tier if src else '',
        'map_date': ov.get_historical_iso('map_date') or '',
        'map_date_jdn': ov.get_historical_jdn('map_date'),
        'map_date_granularity': ov.map_date_granularity or 'year',
        'map_date_label': ov.format_map_date(ov.timeline.calendar_config if ov.timeline_id else None),
        'image_url': ov.image.url if ov.image else '',
        'corners': ov.corners or {},
        'default_opacity': ov.default_opacity,
        'z_order': ov.z_order,
        'folder_path': ov.folder_path or '',
        'is_private': ov.is_private,
        'can_edit': _can_edit_entity(user, ov),
    }


def map_overlays_json(request):
    """Returns historical MapOverlay records scoped to the active timeline selection (including child timelines by default)."""
    raw_tl_ids = [int(x) for x in request.GET.getlist('timeline') if str(x).isdigit()]
    if not raw_tl_ids:
        return JsonResponse({'overlays': []})

    expanded = _get_expanded_timelines(raw_tl_ids) if _include_children_param(request) else set(raw_tl_ids)
    tl_ids = _filter_visible_timeline_ids(expanded, request.user)
    if not tl_ids:
        return JsonResponse({'overlays': []})

    qs = MapOverlay.objects.select_related('timeline', 'source').filter(timeline_id__in=tl_ids)
    if not request.user.is_authenticated:
        qs = qs.filter(is_private=False).filter(Q(timeline__isnull=True) | Q(timeline__is_private=False))
    elif not is_global_researcher(request.user):
        viewable_tl_ids = get_viewable_private_timeline_ids(request.user)
        team_user_ids = get_timeline_team_user_ids(viewable_tl_ids)
        qs = qs.filter(
            Q(is_private=False) | Q(owner=request.user) | (Q(timeline_id__in=viewable_tl_ids) & (Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)))
        ).filter(
            Q(timeline__isnull=True) | Q(timeline__is_private=False) | Q(timeline__owner=request.user) | Q(timeline_id__in=viewable_tl_ids)
        )

    overlays = sorted(qs, key=_map_overlay_sort_key)
    return JsonResponse({'overlays': [_serialize_map_overlay(o, request.user) for o in overlays]})


def save_map_overlay_json(request):
    """Inline create/update endpoint for georeferenced MapOverlay records."""
    from PIL import Image

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid request payload'}, status=400)

    ov_id = payload.get('id')
    if ov_id:
        ov = get_object_or_404(MapOverlay, pk=ov_id)
        if not _can_edit_entity(request.user, ov):
            return JsonResponse({'error': 'Permission denied'}, status=403)
        creating = False
    else:
        ov = MapOverlay(owner=request.user)
        creating = True

    if creating or 'timeline_id' in payload:
        tid = payload.get('timeline_id')
        new_tid = int(tid) if tid and str(tid).isdigit() else None
        if not is_global_researcher(request.user) and (creating or new_tid != ov.timeline_id):
            if new_tid is not None and new_tid not in get_editable_timeline_ids(request.user):
                return JsonResponse({'error': 'You do not have edit permission for the selected timeline.'}, status=403)
            if creating and not request.user.is_staff and new_tid is None:
                return JsonResponse({'error': 'Collaborators must assign new overlays to a shared or owned timeline.'}, status=403)
        ov.timeline = Timeline.objects.filter(pk=new_tid).first() if new_tid else None

    if creating or 'title' in payload:
        title = (payload.get('title') or '').strip()
        if not title:
            return JsonResponse({'error': 'Map overlay title is required.'}, status=400)
        ov.title = title

    uploaded = request.FILES.get('image')
    if creating and not uploaded:
        return JsonResponse({'error': 'A map image file is required.'}, status=400)

    if uploaded:
        if uploaded.size > 25 * 1024 * 1024:
            return JsonResponse({'error': 'Map image exceeds 25 MB limit.'}, status=400)
        try:
            with Image.open(uploaded) as img:
                img.verify()
            uploaded.seek(0)
        except Exception:
            return JsonResponse({'error': 'Invalid image file.'}, status=400)
        ov.image = uploaded

    if creating or 'description' in payload:
        ov.description = (payload.get('description') or '').strip() or None

    valid_types = {c[0] for c in MAP_TYPE_CHOICES}
    if creating or 'map_type' in payload:
        mtype = (payload.get('map_type') or 'survey').strip()
        ov.map_type = mtype if mtype in valid_types else 'survey'

    if creating or 'source_id' in payload:
        sid = payload.get('source_id')
        ov.source = Source.objects.filter(pk=int(sid)).first() if sid and str(sid).isdigit() else None

    if creating or 'map_date' in payload:
        cal_cfg = (ov.timeline.calendar_config or None) if ov.timeline_id else None
        try:
            parsed_jdn, inferred_gran = _parse_flexible_map_date(payload.get('map_date', ''), calendar_config=cal_cfg)
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
        ov.set_historical_date('map_date', parsed_jdn)
        explicit_gran = payload.get('map_date_granularity')
        if parsed_jdn is not None and explicit_gran in {'day', 'month', 'year'}:
            ov.map_date_granularity = explicit_gran
        else:
            ov.map_date_granularity = inferred_gran

    if creating or 'default_opacity' in payload:
        try:
            raw_op = float(payload.get('default_opacity', 0.75))
            if not math.isfinite(raw_op):
                raw_op = 0.75
        except (TypeError, ValueError):
            raw_op = 0.75
        ov.default_opacity = max(0.05, min(1.0, raw_op))

    if creating or 'z_order' in payload:
        try:
            ov.z_order = int(payload.get('z_order') or 0)
        except (TypeError, ValueError):
            ov.z_order = 0

    if creating or 'is_private' in payload:
        ov.is_private = bool(payload.get('is_private'))

    if creating or 'folder_path' in payload:
        folder_path = MapOverlay.normalize_folder_path(payload.get('folder_path', ''))
        if len(folder_path) > 255:
            return JsonResponse({'error': 'Folder path must be 255 characters or fewer.'}, status=400)
        ov.folder_path = folder_path

    if 'corners' in payload and payload.get('corners'):
        try:
            ov.corners = _validate_overlay_corners(payload['corners'])
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)

    ov.save()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok', 'overlay': _serialize_map_overlay(ov, request.user)})


def delete_map_overlay_json(request, overlay_id):
    """Inline delete endpoint for MapOverlay records."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    ov = get_object_or_404(MapOverlay, pk=overlay_id)
    if not can_delete_entity(request.user, ov):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    ov.delete()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def move_map_overlays_json(request):
    """Lightweight single or bulk move endpoint updating only MapOverlay.folder_path."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid request payload'}, status=400)

    raw_ids = payload.get('overlay_ids')
    if not isinstance(raw_ids, list) or not raw_ids:
        return JsonResponse({'error': 'overlay_ids must be a non-empty list.'}, status=400)

    overlay_ids = []
    seen_ids = set()
    for raw_id in raw_ids:
        if isinstance(raw_id, bool) or not str(raw_id).isdigit():
            return JsonResponse({'error': 'Invalid overlay_id in overlay_ids.'}, status=400)
        oid = int(raw_id)
        if oid <= 0:
            return JsonResponse({'error': 'Invalid overlay_id in overlay_ids.'}, status=400)
        if oid not in seen_ids:
            seen_ids.add(oid)
            overlay_ids.append(oid)

    folder_path = MapOverlay.normalize_folder_path(payload.get('folder_path', ''))
    if len(folder_path) > 255:
        return JsonResponse({'error': 'Folder path must be 255 characters or fewer.'}, status=400)

    overlays = list(MapOverlay.objects.select_related('timeline', 'source').filter(pk__in=overlay_ids))
    if len(overlays) != len(overlay_ids):
        return JsonResponse({'error': 'One or more map overlays were not found.'}, status=404)

    for ov in overlays:
        if not _can_edit_entity(request.user, ov):
            return JsonResponse({'error': f'Permission denied for overlay "{ov.title}".'}, status=403)

    from django.core.cache import cache
    from django.utils import timezone

    MapOverlay.objects.filter(pk__in=overlay_ids).update(folder_path=folder_path, updated_at=timezone.now())
    for ov in overlays:
        ov.folder_path = folder_path
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'moved_count': len(overlays),
        'folder_path': folder_path,
        'overlays': [_serialize_map_overlay(o, request.user) for o in overlays],
    })


def _validate_lat_lng_pair(pt, label='point'):
    if not isinstance(pt, (list, tuple)) or len(pt) != 2:
        raise ValueError(f'{label} must be a [lat, lng] pair.')
    lat_raw, lng_raw = pt[0], pt[1]
    if isinstance(lat_raw, bool) or isinstance(lng_raw, bool):
        raise ValueError(f'{label} coordinates must be numbers.')
    try:
        lat = float(lat_raw)
        lng = float(lng_raw)
    except (TypeError, ValueError):
        raise ValueError(f'{label} coordinates must be numeric.')
    if not (math.isfinite(lat) and math.isfinite(lng)):
        raise ValueError(f'{label} coordinates must be finite numbers.')
    if lat < -90 or lat > 90 or lng < -180 or lng > 180:
        raise ValueError(f'{label} coordinates out of bounds.')
    return [lat, lng]


def _validate_annotation_geometry(kind, raw_geom):
    if not isinstance(raw_geom, dict):
        raise ValueError('Annotation geometry must be a JSON object.')
    if kind in ('pin', 'photo'):
        pt = _validate_lat_lng_pair(raw_geom.get('point'), label='Pin point')
        return {'point': pt}
    if kind in ('path', 'zone'):
        raw_pts = raw_geom.get('points')
        min_pts = 2 if kind == 'path' else 3
        if not isinstance(raw_pts, list) or len(raw_pts) < min_pts or len(raw_pts) > 500:
            raise ValueError(f'{kind.title()} geometry must contain between {min_pts} and 500 points.')
        cleaned = [_validate_lat_lng_pair(p, label=f'Point {i + 1}') for i, p in enumerate(raw_pts)]
        return {'points': cleaned}
    raise ValueError('Unsupported annotation kind.')


def _sanitize_annotation_color(raw_color):
    s = str(raw_color or '').strip()
    if re.fullmatch(r'#[0-9a-fA-F]{6}', s) or re.fullmatch(r'#[0-9a-fA-F]{3}', s):
        return s
    return '#2563eb'


def _sanitize_annotation_style(kind, raw_style):
    raw = raw_style if isinstance(raw_style, dict) else {}
    allowed_icons = {'pin', 'camera', 'person', 'crosshair', 'star', 'flag', 'building'}
    default_icon = 'camera' if kind == 'photo' else 'pin'
    icon = raw.get('icon') if raw.get('icon') in allowed_icons else default_icon
    raw_bearing = raw.get('bearing')
    bearing = None
    if raw_bearing not in (None, '') and not isinstance(raw_bearing, bool):
        try:
            b_float = float(raw_bearing)
            if math.isfinite(b_float):
                bearing = int(round(b_float)) % 360
        except (TypeError, ValueError):
            bearing = None
    return {
        'show_label': bool(raw.get('show_label', kind == 'pin')),
        'dashed': bool(raw.get('dashed', False)),
        'arrow': bool(raw.get('arrow', kind == 'path')),
        'icon': icon,
        'bearing': bearing,
    }


def _serialize_map_annotation(ann, user):
    visible_overlays = []
    seen_ov_ids = set()
    for o in ann.map_overlays.all():
        if _can_view_private_record(o, user) and o.id not in seen_ov_ids:
            seen_ov_ids.add(o.id)
            visible_overlays.append(o)
    if ann.overlay and _can_view_private_record(ann.overlay, user) and ann.overlay.id not in seen_ov_ids:
        seen_ov_ids.add(ann.overlay.id)
        visible_overlays.insert(0, ann.overlay)

    ov = (
        ann.overlay
        if (ann.overlay and _can_view_private_record(ann.overlay, user))
        else (visible_overlays[0] if visible_overlays else None)
    )
    ev = ann.event if _can_view_private_record(ann.event, user) else None
    loc = ann.location if _can_view_private_record(ann.location, user) else None
    src = ann.source if _can_view_private_record(ann.source, user) else None
    visible_people = [p for p in ann.people.all() if _can_view_private_record(p, user)]
    return {
        'id': ann.id,
        'timeline_id': ann.timeline_id,
        'folder_path': ann.folder_path or '',
        'overlay_id': ov.id if ov else None,
        'overlay_title': ov.title if ov else '',
        'map_overlays': [
            {'id': o.id, 'title': o.title, 'folder_path': o.folder_path or ''}
            for o in visible_overlays
        ],
        'kind': ann.kind,
        'label': ann.label,
        'notes': ann.notes or '',
        'image': _safe_media_url(ann.image),
        'image_attribution': ann.image_attribution or '',
        'image_source_url': ann.image_source_url or '',
        'image_license': ann.image_license or '',
        'color': ann.color or '#2563eb',
        'style': _sanitize_annotation_style(ann.kind, ann.style),
        'geometry': ann.geometry or {},
        'people': [{'id': p.id, 'name': p.name} for p in visible_people],
        'event_id': ev.id if ev else None,
        'event_title': ev.title if ev else '',
        'event_start_date_jdn': ev.get_historical_jdn('start_date') if ev else None,
        'event_end_date_jdn': (ev.get_historical_jdn('end_date') or ev.get_historical_jdn('start_date')) if ev else None,
        'overlay_map_date_jdn': ov.get_historical_jdn('map_date') if ov else None,
        'location_id': loc.id if loc else None,
        'location_name': str(loc) if loc else '',
        'source_id': src.id if src else None,
        'source_title': str(src) if src else '',
        'source_tier': src.source_tier if src else '',
        'is_private': ann.is_private,
        'can_edit': _can_edit_entity(user, ann),
    }


def map_annotations_json(request):
    """Returns tactical/historiographical MapAnnotation records scoped to selected timelines (including child timelines by default)."""
    raw_tl_ids = [int(x) for x in request.GET.getlist('timeline') if str(x).isdigit()]
    if not raw_tl_ids:
        return JsonResponse({'annotations': []})

    expanded = _get_expanded_timelines(raw_tl_ids) if _include_children_param(request) else set(raw_tl_ids)
    tl_ids = _filter_visible_timeline_ids(expanded, request.user)
    if not tl_ids:
        return JsonResponse({'annotations': []})

    qs = (
        MapAnnotation.objects.select_related('timeline', 'overlay', 'event', 'location', 'source')
        .prefetch_related('people', 'map_overlays')
        .filter(timeline_id__in=tl_ids)
    )
    if not request.user.is_authenticated:
        qs = (
            qs.filter(is_private=False)
            .filter(Q(timeline__isnull=True) | Q(timeline__is_private=False))
            .filter(Q(overlay__isnull=True) | Q(overlay__is_private=False))
        )
    elif not is_global_researcher(request.user):
        viewable_tl_ids = get_viewable_private_timeline_ids(request.user)
        team_user_ids = get_timeline_team_user_ids(viewable_tl_ids)
        team_scope = Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)
        qs = (
            qs.filter(
                Q(is_private=False)
                | Q(owner=request.user)
                | ((Q(timeline_id__in=viewable_tl_ids) | Q(overlay__timeline_id__in=viewable_tl_ids)) & team_scope)
            )
            .filter(Q(timeline__isnull=True) | Q(timeline__is_private=False) | Q(timeline__owner=request.user) | Q(timeline_id__in=viewable_tl_ids))
            .filter(Q(overlay__isnull=True) | Q(overlay__is_private=False) | Q(overlay__owner=request.user) | (Q(overlay__timeline_id__in=viewable_tl_ids) & (Q(overlay__owner__isnull=True) | Q(overlay__owner_id__in=team_user_ids))))
        )

    return JsonResponse({'annotations': [_serialize_map_annotation(a, request.user) for a in qs]})


def save_map_annotation_json(request):
    """Staff-only create/update endpoint for MapAnnotation records."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Staff access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid request payload'}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({'error': 'Invalid JSON object'}, status=400)

    ann_id = payload.get('id')
    if ann_id:
        ann = get_object_or_404(MapAnnotation, pk=ann_id)
        if not _can_edit_entity(request.user, ann):
            return JsonResponse({'error': 'Permission denied'}, status=403)
        creating = False
    else:
        ann = MapAnnotation(owner=request.user)
        creating = True

    image_file = request.FILES.get('image')
    try:
        _validate_uploaded_image(image_file, 'Photo')
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    valid_kinds = {c[0] for c in ANNOTATION_KIND_CHOICES}
    if creating or 'kind' in payload:
        kind = (payload.get('kind') or 'pin').strip()
        if kind not in valid_kinds:
            return JsonResponse({'error': 'Invalid annotation kind.'}, status=400)
        ann.kind = kind

    if ann.kind == 'photo':
        if creating and not image_file:
            return JsonResponse({'error': 'A photo image is required for a Photo pin.'}, status=400)
        if not creating and payload.get('clear_image') and not image_file:
            return JsonResponse(
                {'error': 'A Photo pin must keep a photo image (upload a replacement or delete the pin).'},
                status=400,
            )
        if not creating and not ann.image and not image_file:
            return JsonResponse({'error': 'A photo image is required for a Photo pin.'}, status=400)

    if creating or 'label' in payload:
        label = (payload.get('label') or '').strip()
        if not label:
            return JsonResponse({'error': 'Annotation label is required.'}, status=400)
        ann.label = label

    if creating or 'geometry' in payload:
        try:
            ann.geometry = _validate_annotation_geometry(ann.kind, payload.get('geometry'))
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)

    if creating or 'notes' in payload:
        ann.notes = (payload.get('notes') or '').strip() or None

    if creating or 'color' in payload:
        ann.color = _sanitize_annotation_color(payload.get('color'))

    if creating or 'style' in payload:
        ann.style = _sanitize_annotation_style(ann.kind, payload.get('style'))

    if creating or 'is_private' in payload:
        ann.is_private = bool(payload.get('is_private'))

    def _fk_lookup(model_cls, key):
        raw = payload.get(key)
        return model_cls.objects.filter(pk=int(raw)).first() if raw and str(raw).isdigit() else None

    if creating or 'timeline_id' in payload:
        raw_tid = payload.get('timeline_id')
        new_tid = int(raw_tid) if raw_tid and str(raw_tid).isdigit() else None
        if not is_global_researcher(request.user) and (creating or new_tid != ann.timeline_id):
            if new_tid is not None and new_tid not in get_editable_timeline_ids(request.user):
                return JsonResponse({'error': 'You do not have edit permission for the selected timeline.'}, status=403)
            if creating and not request.user.is_staff and new_tid is None:
                return JsonResponse({'error': 'Collaborators must assign new map markup to a shared or owned timeline.'}, status=403)
        ann.timeline = Timeline.objects.filter(pk=new_tid).first() if new_tid else None
    if creating or 'folder_path' in payload:
        folder_path = MapAnnotation.normalize_folder_path(payload.get('folder_path', ''))
        if len(folder_path) > 255:
            return JsonResponse({'error': 'Folder path must be 255 characters or fewer.'}, status=400)
        ann.folder_path = folder_path

    def _parse_pos_int_list(raw_val, field_name):
        if not isinstance(raw_val, list):
            raise ValueError(f'{field_name} must be a list.')
        out = []
        seen = set()
        for item in raw_val:
            if isinstance(item, bool) or not str(item).isdigit():
                raise ValueError(f'Invalid ID in {field_name}.')
            val = int(item)
            if val <= 0:
                raise ValueError(f'Invalid ID in {field_name}.')
            if val not in seen:
                seen.add(val)
                out.append(val)
        return out

    ov_objs_to_sync = None
    if 'map_overlay_ids' in payload:
        raw_ov_ids = payload.get('map_overlay_ids')
        if raw_ov_ids is None:
            ov_ids = []
        else:
            try:
                ov_ids = _parse_pos_int_list(raw_ov_ids, 'map_overlay_ids')
            except ValueError as exc:
                return JsonResponse({'error': str(exc)}, status=400)
        ov_by_id = {
            o.id: o
            for o in MapOverlay.objects.filter(pk__in=ov_ids)
            if _can_view_private_record(o, request.user)
        }
        ov_objs_to_sync = [ov_by_id[oid] for oid in ov_ids if oid in ov_by_id]
        ann.overlay = ov_objs_to_sync[0] if ov_objs_to_sync else None
    elif creating or 'overlay_id' in payload:
        ann.overlay = _fk_lookup(MapOverlay, 'overlay_id')
        ov_objs_to_sync = [ann.overlay] if ann.overlay else []

    if creating or 'event_id' in payload:
        ann.event = _fk_lookup(TimelineEvent, 'event_id')
    if creating or 'location_id' in payload:
        ann.location = _fk_lookup(Location, 'location_id')
    if creating or 'source_id' in payload:
        ann.source = _fk_lookup(Source, 'source_id')

    if image_file:
        ann.image = image_file
    elif payload.get('clear_image') and ann.kind != 'photo':
        ann.image = None

    try:
        _apply_image_attribution(ann, payload)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    ann.save()

    if ov_objs_to_sync is not None:
        ann.map_overlays.set(ov_objs_to_sync)

    if creating or 'person_ids' in payload or 'person_id' in payload:
        if 'person_ids' in payload and isinstance(payload.get('person_ids'), list):
            raw_pids = payload['person_ids']
        elif payload.get('person_id'):
            raw_pids = [payload.get('person_id')]
        else:
            raw_pids = []
        pids = [int(x) for x in raw_pids if str(x).isdigit()]
        ann.people.set(Person.objects.filter(pk__in=pids) if pids else Person.objects.none())

    from django.core.cache import cache
    cache.clear()
    ann = (
        MapAnnotation.objects.select_related('timeline', 'overlay', 'event', 'location', 'source')
        .prefetch_related('people', 'map_overlays')
        .get(pk=ann.pk)
    )
    return JsonResponse({'status': 'ok', 'annotation': _serialize_map_annotation(ann, request.user)})


def organize_map_annotations_json(request):
    """Single or bulk organize/associate endpoint updating MapAnnotation.folder_path and/or map_overlays."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid request payload'}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({'error': 'Invalid JSON object'}, status=400)

    def _parse_id_list(raw_val, field_name, allow_empty=True):
        if not isinstance(raw_val, list):
            raise ValueError(f'{field_name} must be a list.')
        if not allow_empty and not raw_val:
            raise ValueError(f'{field_name} must be a non-empty list.')
        out = []
        seen = set()
        for item in raw_val:
            if isinstance(item, bool) or not str(item).isdigit():
                raise ValueError(f'Invalid ID in {field_name}.')
            val = int(item)
            if val <= 0:
                raise ValueError(f'Invalid ID in {field_name}.')
            if val not in seen:
                seen.add(val)
                out.append(val)
        return out

    try:
        annotation_ids = _parse_id_list(payload.get('annotation_ids'), 'annotation_ids', allow_empty=False)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    has_folder = 'folder_path' in payload
    has_set = 'set_map_overlay_ids' in payload
    has_add = 'add_map_overlay_ids' in payload
    has_remove = 'remove_map_overlay_ids' in payload
    if not (has_folder or has_set or has_add or has_remove):
        return JsonResponse({'error': 'Provide folder_path or map overlay association updates.'}, status=400)

    folder_path = None
    if has_folder:
        folder_path = MapAnnotation.normalize_folder_path(payload.get('folder_path', ''))
        if len(folder_path) > 255:
            return JsonResponse({'error': 'Folder path must be 255 characters or fewer.'}, status=400)

    set_ids = add_ids = remove_ids = None
    try:
        if has_set:
            set_ids = _parse_id_list(payload.get('set_map_overlay_ids') if payload.get('set_map_overlay_ids') is not None else [], 'set_map_overlay_ids')
        if has_add:
            add_ids = _parse_id_list(payload.get('add_map_overlay_ids') if payload.get('add_map_overlay_ids') is not None else [], 'add_map_overlay_ids')
        if has_remove:
            remove_ids = _parse_id_list(payload.get('remove_map_overlay_ids') if payload.get('remove_map_overlay_ids') is not None else [], 'remove_map_overlay_ids')
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    annotations = list(
        MapAnnotation.objects.select_related('timeline', 'overlay', 'event', 'location', 'source')
        .prefetch_related('people', 'map_overlays')
        .filter(pk__in=annotation_ids)
    )
    if len(annotations) != len(annotation_ids):
        return JsonResponse({'error': 'One or more map annotations were not found.'}, status=404)

    for ann in annotations:
        if not _can_edit_entity(request.user, ann):
            return JsonResponse({'error': f'Permission denied for annotation "{ann.label}".'}, status=403)

    from django.core.cache import cache
    from django.db import transaction
    from django.utils import timezone

    def _resolve_visible_overlays(ov_ids):
        if not ov_ids:
            return []
        ov_map = {
            o.id: o
            for o in MapOverlay.objects.filter(pk__in=ov_ids)
            if _can_view_private_record(o, request.user)
        }
        return [ov_map[oid] for oid in ov_ids if oid in ov_map]

    set_overlays = _resolve_visible_overlays(set_ids) if has_set else None
    add_overlays = _resolve_visible_overlays(add_ids) if has_add else None
    now = timezone.now()

    with transaction.atomic():
        if has_folder:
            MapAnnotation.objects.filter(pk__in=annotation_ids).update(folder_path=folder_path, updated_at=now)
        if has_set or has_add or has_remove:
            for ann in annotations:
                if has_set:
                    ann.map_overlays.set(set_overlays)
                if has_add and add_overlays:
                    ann.map_overlays.add(*add_overlays)
                if has_remove and remove_ids:
                    ann.map_overlays.remove(*remove_ids)
                first_ov = ann.map_overlays.order_by('z_order', 'id').first()
                ann.overlay = first_ov
                ann.save(update_fields=['overlay', 'updated_at'])

    cache.clear()
    by_id = {
        a.id: a
        for a in MapAnnotation.objects.select_related('timeline', 'overlay', 'event', 'location', 'source')
        .prefetch_related('people', 'map_overlays')
        .filter(pk__in=annotation_ids)
    }
    updated = [by_id[aid] for aid in annotation_ids if aid in by_id]
    resp_data = {
        'status': 'ok',
        'updated_count': len(updated),
        'annotations': [_serialize_map_annotation(a, request.user) for a in updated],
    }
    if has_folder:
        resp_data['folder_path'] = folder_path
    return JsonResponse(resp_data)


def delete_map_annotation_json(request, annotation_id):
    """Inline delete endpoint for MapAnnotation records."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    ann = get_object_or_404(MapAnnotation, pk=annotation_id)
    if not can_delete_entity(request.user, ann):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    ann.delete()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def person_detail_json(request, person_id):
    """
    Returns a freshly serialized Person object for the given ID.
    Used by the frontend to fetch current person data on demand when clicking
    a person card, bypassing the stale JS dict built at page load.
    """
    person = get_object_or_404(Person.objects.prefetch_related('timelines__parent', 'aliases', 'attachments', 'disputed_facts__source', 'disputed_facts__disputed_note', 'research_questions', 'sourced_notes__source', 'sourced_notes__staged_passage', 'sourced_notes__disputes__source', 'citations__source'), pk=person_id)
    if not _can_view_private_record(person, request.user):
        return JsonResponse({'error': 'Private person'}, status=403)
    sources_cache = {}
    include_priv = _can_edit_entity(request.user, person)
    data = serialize_person(
        person,
        sources_cache=sources_cache,
        request_user=request.user,
        include_private=include_priv,
        include_family_tree=True,
    )
    data['can_edit'] = include_priv
    data['can_delete'] = can_delete_entity(request.user, person)
    data['birth_location_id'] = person.birth_location_id
    data['death_location_id'] = person.death_location_id
    data['tag_ids'] = list(person.tags.values_list('id', flat=True))
    data['timeline_ids'] = [t.id for t in person.timelines.all()]
    data['timeline_names'] = [str(t) for t in person.timelines.all()]
    data['linked_event_count'] = person.events.count()
    return JsonResponse({'person': data, 'sources': list(sources_cache.values())})

def location_detail_json(request, location_id):
    """
    Returns a freshly serialized Location object for the given ID.
    Used by the frontend to fetch current location data on demand.
    """
    location = get_object_or_404(Location.objects.select_related('parent', 'parent__parent').prefetch_related('timelines__parent', 'aliases', 'attachments', 'disputed_facts__source', 'disputed_facts__disputed_note', 'research_questions', 'sourced_notes__source', 'sourced_notes__staged_passage', 'sourced_notes__disputes__source', 'citations__source'), pk=location_id)
    if not _can_view_private_record(location, request.user):
        return JsonResponse({'error': 'Private location'}, status=403)
    sources_cache = {}
    include_priv = _can_edit_entity(request.user, location)
    data = serialize_location(
        location,
        sources_cache=sources_cache,
        request_user=request.user,
        include_private=include_priv,
    )
    data['can_edit'] = include_priv
    data['can_delete'] = can_delete_entity(request.user, location)
    data['parent_id'] = location.parent_id
    data['tag_ids'] = list(location.tags.values_list('id', flat=True))
    data['timeline_ids'] = [t.id for t in location.timelines.all()]
    data['timeline_names'] = [str(t) for t in location.timelines.all()]
    data['linked_event_count'] = TimelineEvent.objects.filter(Q(location=location) | Q(end_location=location)).count()
    return JsonResponse({'location': data, 'sources': list(sources_cache.values())})


def story_tour_json(request, story_id):
    """
    Returns full narrative deck metadata for Guided Story Tour mode:
    Story header/cover/conclusion, ordered StoryEvent steps (including
    narrative-only interludes), cited sources, and scoped MapOverlays + MapAnnotations.
    """
    access = ViewerAccess(request.user)
    story = get_object_or_404(Story, pk=story_id)
    if not access.can_view(story):
        return JsonResponse({'error': 'Private story'}, status=403)

    people_qs = access.filter_people(Person.objects.all())
    steps_qs = (
        StoryEvent.objects.filter(story=story)
        .select_related(
            'event',
            'event__parent',
            'event__location',
            'event__end_location',
            'map_overlay',
            'map_overlay__timeline',
            'map_overlay__source',
        )
        .prefetch_related(
            'event__timelines',
            'event__additional_images',
            'event__tags',
            'event__attachments',
            'event__disputed_facts__source',
            'event__disputed_facts__disputed_note',
            'event__sourced_notes__source',
            'event__sourced_notes__disputes__source',
            'event__citations__source',
            'event__participants__person',
            'event__participants__source',
            models.Prefetch('event__people', queryset=people_qs),
        )
        .order_by('sequence', 'id')
    )

    sources_cache = {}
    overlays_by_id = {}
    timeline_ids = set()
    if story.timeline_id and _can_view_private_record(story.timeline, request.user):
        timeline_ids.add(story.timeline_id)
    steps_data = []

    def _safe_file_url(f):
        if not f:
            return None
        try:
            return f.url
        except Exception:
            return None

    for step in steps_qs:
        ev = step.event
        if ev and not access.can_view(ev):
            continue

        ev_data = None
        if ev:
            for tl in ev.timelines.all():
                if access.can_view(tl):
                    timeline_ids.add(tl.id)
            ev_data = serialize_event(
                ev,
                sources_cache=sources_cache,
                request_user=request.user,
                include_private=False,
            )
            visible_people = [p for p in ev.people.all() if access.can_view(p)]
            ev_data['people'] = [p.name for p in visible_people]
            ev_data['people_details'] = [{'id': p.id, 'name': p.name} for p in visible_people]
            if ev.location and not access.can_view(ev.location):
                ev_data['location'] = None
                ev_data['location_name'] = None
                ev_data['citations'] = [
                    c for c in (ev_data.get('citations') or []) if c.get('field_name') != 'location'
                ]
            if ev.end_location and not access.can_view(ev.end_location):
                ev_data['end_location'] = None
                ev_data['end_location_name'] = None
                ev_data['citations'] = [
                    c for c in (ev_data.get('citations') or []) if c.get('field_name') != 'end_location'
                ]
            priv_df_ids = {
                df.id for df in ev.disputed_facts.all()
                if df.source and not access.can_view(df.source)
            }
            if priv_df_ids and ev_data.get('disputed_facts'):
                filtered_disputes = {}
                for fname, dlist in ev_data['disputed_facts'].items():
                    kept = [d for d in dlist if d.get('id') not in priv_df_ids]
                    if kept:
                        filtered_disputes[fname] = kept
                ev_data['disputed_facts'] = filtered_disputes

        step_overlay = None
        if step.map_overlay_id and step.map_overlay:
            ov = step.map_overlay
            ov_allowed = _can_view_private_record(ov, request.user) and (
                not ov.timeline_id or _can_view_private_record(ov.timeline, request.user)
            )
            if ov_allowed:
                step_overlay = _serialize_map_overlay(ov, request.user)
                overlays_by_id[ov.id] = step_overlay

        steps_data.append({
            'id': step.id,
            'sequence': step.sequence,
            'is_narrative_only': ev is None,
            'heading': step.heading or '',
            'narrative': step.narrative or '',
            'replace_event_description': bool(step.replace_event_description),
            'image': _safe_file_url(step.image),
            'image_caption': step.image_caption or '',
            'map_zoom': step.map_zoom,
            'map_overlay_id': step_overlay['id'] if step_overlay else None,
            'map_overlay': step_overlay,
            'event': ev_data,
        })

    if not access.is_global:
        private_source_ids = {
            sid for sid, sdata in sources_cache.items()
            if sdata.get('is_private') and not access.can_view(Source(id=sid, is_private=True, owner=None))
        }
        # Note: sources_cache only holds sources already vetted by serializers,
        # but we keep a defensive check for any private source_id not viewable.
        if private_source_ids:
            sources_by_id = Source.objects.in_bulk(private_source_ids)
            private_source_ids = {
                sid for sid in private_source_ids
                if not access.can_view(sources_by_id.get(sid))
            }
        for sid in private_source_ids:
            sources_cache.pop(sid, None)
        if private_source_ids:
            for st in steps_data:
                ev_d = st.get('event')
                if not ev_d:
                    continue
                ev_d['citations'] = [
                    c for c in (ev_d.get('citations') or [])
                    if c.get('source_id') not in private_source_ids
                ]
                filtered_disputes = {}
                for fname, dlist in (ev_d.get('disputed_facts') or {}).items():
                    kept = [
                        d for d in dlist
                        if not (d.get('source') and d['source'].get('id') in private_source_ids)
                    ]
                    if kept:
                        filtered_disputes[fname] = kept
                ev_d['disputed_facts'] = filtered_disputes

    # Include visible MapOverlays from timelines referenced by this Story's events
    if timeline_ids:
        ov_qs = access.filter_overlays(
            MapOverlay.objects.select_related('timeline', 'source').filter(timeline_id__in=timeline_ids)
        )
        for ov in ov_qs:
            if ov.id not in overlays_by_id:
                overlays_by_id[ov.id] = _serialize_map_overlay(ov, request.user)

    overlays_list = sorted(
        overlays_by_id.values(),
        key=lambda o: (not o.get('map_date'), o.get('map_date') or '9999-99-99', o.get('z_order', 0), (o.get('title') or '').lower()),
    )

    annotations_list = []
    if timeline_ids or overlays_by_id:
        ann_qs = access.filter_annotations(
            MapAnnotation.objects.select_related('timeline', 'overlay', 'event', 'location', 'source')
            .prefetch_related('people', 'map_overlays')
            .filter(
                Q(timeline_id__in=timeline_ids)
                | Q(overlay_id__in=list(overlays_by_id.keys()))
                | Q(map_overlays__id__in=list(overlays_by_id.keys()))
            )
            .distinct()
        )
        annotations_list = [_serialize_map_annotation(a, request.user) for a in ann_qs.order_by('created_at', 'id')]

    story_data = serialize_story(story, request_user=request.user, include_private=False)
    story_data['can_edit'] = _can_edit_entity(request.user, story)

    return JsonResponse({
        'story': story_data,
        'steps': steps_data,
        'sources': sorted(sources_cache.values(), key=lambda s: (s.get('title') or '').lower()),
        'overlays': overlays_list,
        'annotations': annotations_list,
    })


def _safe_media_url(f):
    if not f:
        return None
    try:
        return f.url
    except Exception:
        return None


def _parse_optional_positive_int(val, field_label):
    if val in (None, ''):
        return None
    if isinstance(val, bool):
        raise ValueError(f'{field_label} must be an integer.')
    try:
        parsed = int(val)
    except (TypeError, ValueError):
        raise ValueError(f'{field_label} must be an integer.')
    if parsed <= 0:
        raise ValueError(f'{field_label} must be positive.')
    return parsed


def story_edit_detail_json(request, story_id):
    """Returns full editable Story fields and ordered StoryEvent steps for staff inline editing."""
    story = get_object_or_404(Story.objects.prefetch_related('tags'), pk=story_id)
    if not _can_edit_entity(request.user, story):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    steps = (
        StoryEvent.objects.filter(story=story)
        .select_related('event', 'map_overlay')
        .order_by('sequence', 'id')
    )

    from .serializers import serialize_sourced_notes
    return JsonResponse({
        'story': {
            'id': story.id,
            'title': story.title,
            'timeline_id': story.timeline_id,
            'description': story.description or '',
            'conclusion': story.conclusion or '',
            'color': story.color or '#8B5CF6',
            'is_private': bool(story.is_private),
            'needs_research': bool(story.needs_research),
            'sourced_notes': serialize_sourced_notes(story.sourced_notes, include_private=True, request_user=request.user),
            'cover_image': _safe_media_url(story.cover_image),
            'tag_ids': list(story.tags.values_list('id', flat=True)),
            'can_edit': True,
        },
        'steps': [
            {
                'id': st.id,
                'sequence': st.sequence,
                'event_id': st.event_id,
                'event_title': st.event.title if st.event else None,
                'heading': st.heading or '',
                'narrative': st.narrative or '',
                'replace_event_description': bool(st.replace_event_description),
                'image': _safe_media_url(st.image),
                'image_caption': st.image_caption or '',
                'map_overlay_id': st.map_overlay_id,
                'map_zoom': st.map_zoom,
            }
            for st in steps
        ],
    })


def save_story_json(request):
    """Staff-only inline create/update endpoint for Story + ordered StoryEvent stops."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not _can_edit_entity(request.user):
        return JsonResponse({'error': 'Staff access required'}, status=403)

    try:
        payload = _parse_save_payload(request)
    except Exception:
        return JsonResponse({'error': 'Invalid payload'}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({'error': 'Invalid JSON object'}, status=400)

    raw_story_id = payload.get('id')
    if raw_story_id not in (None, ''):
        try:
            story_id = _parse_optional_positive_int(raw_story_id, 'Story ID')
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
        story = get_object_or_404(Story, pk=story_id)
        if not _can_edit_entity(request.user, story):
            return JsonResponse({'error': 'Permission denied'}, status=403)
    else:
        story = Story(owner=request.user)

    title = (payload.get('title') or '').strip()
    if not title:
        return JsonResponse({'error': 'Story title is required.'}, status=400)

    has_timeline_id = 'timeline_id' in payload
    story_timeline_id = story.timeline_id if story.pk else None
    if has_timeline_id:
        try:
            story_timeline_id = _parse_optional_positive_int(payload.get('timeline_id'), 'Timeline ID')
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
        if story_timeline_id is not None and not Timeline.objects.filter(pk=story_timeline_id).exists():
            return JsonResponse({'error': 'Selected timeline no longer exists.'}, status=400)
        if not is_global_researcher(request.user) and (not story.pk or story_timeline_id != story.timeline_id):
            if story_timeline_id is not None and story_timeline_id not in get_editable_timeline_ids(request.user):
                return JsonResponse({'error': 'You do not have edit permission for the selected timeline.'}, status=403)

    cover_file = request.FILES.get('cover_image')
    try:
        _validate_uploaded_image(cover_file, 'Cover image')
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    has_steps = 'steps' in payload
    cleaned_steps = []
    if has_steps:
        raw_steps = payload.get('steps')
        if not isinstance(raw_steps, list):
            return JsonResponse({'error': 'Steps must be a list.'}, status=400)

        seen_event_ids = set()
        for idx, raw in enumerate(raw_steps):
            if not isinstance(raw, dict):
                return JsonResponse({'error': f'Stop #{idx + 1} must be an object.'}, status=400)

            try:
                step_id = _parse_optional_positive_int(raw.get('id'), f'Stop #{idx + 1} ID')
                event_id = _parse_optional_positive_int(raw.get('event_id'), f'Stop #{idx + 1} event')
                map_overlay_id = _parse_optional_positive_int(raw.get('map_overlay_id'), f'Stop #{idx + 1} map overlay')
            except ValueError as exc:
                return JsonResponse({'error': str(exc)}, status=400)

            raw_zoom = raw.get('map_zoom')
            if raw_zoom in (None, ''):
                map_zoom = None
            elif isinstance(raw_zoom, bool):
                return JsonResponse({'error': f'Stop #{idx + 1} map zoom must be between 1 and 21.'}, status=400)
            else:
                try:
                    map_zoom = int(raw_zoom)
                except (TypeError, ValueError):
                    return JsonResponse({'error': f'Stop #{idx + 1} map zoom must be an integer.'}, status=400)
                if not (1 <= map_zoom <= 21):
                    return JsonResponse({'error': f'Stop #{idx + 1} map zoom must be between 1 and 21.'}, status=400)

            heading = (raw.get('heading') or '').strip()
            narrative = (raw.get('narrative') or '').strip()
            if not event_id and not heading and not narrative:
                return JsonResponse(
                    {'error': f'Stop #{idx + 1} must either link to an event or include a heading or narrative.'},
                    status=400,
                )

            if event_id:
                if event_id in seen_event_ids:
                    return JsonResponse({'error': 'Each event can only appear once in a story.'}, status=400)
                seen_event_ids.add(event_id)

            step_file = request.FILES.get(f'step_image_{idx}')
            try:
                _validate_uploaded_image(step_file, f'Stop #{idx + 1} image')
            except ValueError as exc:
                return JsonResponse({'error': str(exc)}, status=400)

            cleaned_steps.append({
                'id': step_id,
                'event_id': event_id,
                'heading': heading,
                'narrative': narrative,
                'replace_event_description': bool(raw.get('replace_event_description')) and bool(event_id),
                'image_caption': (raw.get('image_caption') or '').strip(),
                'map_overlay_id': map_overlay_id,
                'map_zoom': map_zoom,
                'clear_image': bool(raw.get('clear_image')),
                'step_file': step_file,
            })

        ev_ids = {item['event_id'] for item in cleaned_steps if item['event_id']}
        if ev_ids:
            found_ev_ids = set(TimelineEvent.objects.filter(pk__in=ev_ids).values_list('id', flat=True))
            if found_ev_ids != ev_ids:
                return JsonResponse({'error': 'One or more selected events no longer exist.'}, status=400)

        ov_ids = {item['map_overlay_id'] for item in cleaned_steps if item['map_overlay_id']}
        if ov_ids:
            ovs = {o.id: o for o in MapOverlay.objects.select_related('timeline').filter(pk__in=ov_ids)}
            for oid in ov_ids:
                ov = ovs.get(oid)
                if not ov or not _can_view_private_record(ov, request.user) or (
                    ov.timeline_id and not _can_view_private_record(ov.timeline, request.user)
                ):
                    return JsonResponse({'error': 'Selected historical map overlay is unavailable.'}, status=400)

    if not story.pk and not request.user.is_staff and not is_global_researcher(request.user):
        editable_tl_ids = get_editable_timeline_ids(request.user)
        ev_ids_in_steps = [item['event_id'] for item in cleaned_steps if item.get('event_id')]
        has_tl_match = bool(story_timeline_id and story_timeline_id in editable_tl_ids)
        has_ev_match = bool(
            ev_ids_in_steps and TimelineEvent.objects.filter(pk__in=ev_ids_in_steps, timelines__id__in=editable_tl_ids).exists()
        )
        if not (has_tl_match or has_ev_match):
            return JsonResponse(
                {'error': 'Collaborators must link new stories to a shared or owned timeline.'},
                status=403,
            )

    with transaction.atomic():
        story.title = title
        if has_timeline_id:
            story.timeline_id = story_timeline_id
        story.description = (payload.get('description') or '').strip() or None
        story.conclusion = (payload.get('conclusion') or '').strip() or None
        story.color = _sanitize_story_color(payload.get('color'))
        story.is_private = bool(payload.get('is_private', story.is_private if story.pk else False))
        if 'needs_research' in payload:
            story.needs_research = bool(payload.get('needs_research'))
        if cover_file:
            story.cover_image = cover_file
        elif payload.get('clear_cover_image'):
            story.cover_image = None
        story.save()

        if 'tag_ids' in payload:
            raw_tag_ids = [int(x) for x in (payload.get('tag_ids') or []) if str(x).isdigit()]
            story.tags.set(Tag.objects.filter(pk__in=raw_tag_ids))
        if 'sourced_notes' in payload:
            _sync_entity_sourced_notes(story, payload.get('sourced_notes'), request.user)

        if has_steps:
            existing_map = {se.id: se for se in StoryEvent.objects.filter(story=story)}
            keep_ids = {item['id'] for item in cleaned_steps if item['id'] in existing_map}

            # Delete removed steps first so re-using a previously linked event never trips unique_story_event_when_linked
            StoryEvent.objects.filter(story=story).exclude(id__in=keep_ids).delete()

            # Clear event FK on kept stops whose linked event changed so swapped events do not collide mid-loop
            changing_ids = [
                item['id']
                for item in cleaned_steps
                if item['id'] in existing_map and existing_map[item['id']].event_id != item['event_id']
            ]
            if changing_ids:
                StoryEvent.objects.filter(id__in=changing_ids).update(event=None)
                for sid in changing_ids:
                    existing_map[sid].event_id = None

            for seq, item in enumerate(cleaned_steps, start=1):
                se = existing_map[item['id']] if item['id'] in existing_map else StoryEvent(story=story)
                se.sequence = seq
                se.event_id = item['event_id']
                se.heading = item['heading'] or None
                se.narrative = item['narrative'] or None
                se.replace_event_description = item['replace_event_description']
                se.image_caption = item['image_caption'] or None
                se.map_overlay_id = item['map_overlay_id']
                se.map_zoom = item['map_zoom']
                if item['step_file']:
                    se.image = item['step_file']
                elif item['clear_image']:
                    se.image = None
                se.save()

    from django.core.cache import cache
    cache.clear()
    from .serializers import serialize_sourced_notes
    return JsonResponse({
        'status': 'ok',
        'story': {
            'id': story.id,
            'title': story.title,
            'timeline_id': story.timeline_id,
            'color': story.color,
            'is_private': bool(story.is_private),
            'needs_research': bool(story.needs_research),
            'sourced_notes': serialize_sourced_notes(story.sourced_notes, include_private=True, request_user=request.user),
            'can_edit': True,
        },
    })


def _delete_entity_json(request, model_cls, obj_id):
    """Shared permission-gated POST-only inline delete helper for core entities."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    obj = get_object_or_404(model_cls, pk=obj_id)
    if not can_delete_entity(request.user, obj):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    obj.delete()
    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok'})


def delete_event_json(request, event_id):
    """Inline delete endpoint for TimelineEvent records."""
    return _delete_entity_json(request, TimelineEvent, event_id)


def delete_person_json(request, person_id):
    """Inline delete endpoint for Person records."""
    return _delete_entity_json(request, Person, person_id)


def delete_location_json(request, location_id):
    """Inline delete endpoint for Location records."""
    return _delete_entity_json(request, Location, location_id)


def delete_timeline_json(request, timeline_id):
    """Inline delete endpoint for Timeline records."""
    return _delete_entity_json(request, Timeline, timeline_id)


def delete_source_json(request, source_id):
    """Inline delete endpoint for Source records."""
    return _delete_entity_json(request, Source, source_id)


def delete_story_json(request, story_id):
    """Inline delete endpoint for Story records."""
    return _delete_entity_json(request, Story, story_id)


def index(request):
    """
    Main view for the timeline application.
    """
    locations = Location.objects.select_related('parent', 'owner').all().order_by('name')
    people = Person.objects.select_related('owner').all().order_by('name')
    timelines = (
        Timeline.objects.select_related('owner', 'parent')
        .prefetch_related('sourced_notes__source', 'sourced_notes__disputes__source')
        .annotate(collaborator_count=Count('collaborators', distinct=True))
        .order_by('owner__username', 'name')
    )
    tags = Tag.objects.all().order_by('name')
    stories = Story.objects.select_related('owner', 'timeline').all().order_by('title')

    if not request.user.is_authenticated:
        locations = locations.exclude(is_private=True)
        people = people.exclude(is_private=True)
        timelines = timelines.exclude(is_private=True)
        stories = stories.exclude(is_private=True)
    elif not is_global_researcher(request.user):
        viewable_tl_ids = get_viewable_private_timeline_ids(request.user)
        team_user_ids = get_timeline_team_user_ids(viewable_tl_ids)
        timelines = timelines.filter(
            Q(is_private=False) | Q(owner=request.user) | Q(id__in=viewable_tl_ids)
        )
        stories = stories.filter(
            Q(is_private=False)
            | Q(owner=request.user)
            | ((Q(timeline_id__in=viewable_tl_ids) | Q(storyevent__event__timelines__id__in=viewable_tl_ids)) & (Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)))
        ).distinct()

    stories = list(stories)
    for s in stories:
        s.can_edit = _can_edit_entity(request.user, s)

    user_default_timeline_ids = []
    if request.user.is_authenticated:
        try:
            pref = request.user.timeline_preferences
            user_default_timeline_ids = list(pref.default_timelines.values_list('id', flat=True))
        except UserPreference.DoesNotExist:
            user_default_timeline_ids = []

    from .serializers import serialize_sourced_notes
    timelines_meta = [
        {
            'id': tl.id,
            'name': tl.name,
            'parent_id': tl.parent_id,
            'parent_name': tl.parent.name if tl.parent else None,
            'description': tl.description or '',
            'map_basemap': tl.map_basemap or 'default',
            'calendar_config': tl.calendar_config or {},
            'default_window_start': tl.default_window_start or '',
            'default_window_end': tl.default_window_end or '',
            'owner': tl.owner.username if tl.owner else 'Public',
            'is_default': tl.is_default,
            'is_private': bool(tl.is_private),
            'needs_research': bool(tl.needs_research) if can_edit_timeline(request.user, tl) else False,
            'sourced_notes': serialize_sourced_notes(
                tl.sourced_notes,
                include_private=can_edit_timeline(request.user, tl),
                request_user=request.user,
            ),
            'collaborator_count': tl.collaborator_count,
            'role': get_user_timeline_role(request.user, tl),
            'can_edit': can_edit_timeline(request.user, tl),
            'can_manage': can_manage_timeline(request.user, tl),
        }
        for tl in timelines
    ]

    return render(request, 'timeline/modern/index.html', {
        'locations': locations,
        'people': people,
        'timelines': timelines,
        'tags': tags,
        'stories': stories,
        'can_edit_workspace': can_use_workspace_editor(request.user),
        'timelines_meta': timelines_meta,
        'user_default_timeline_ids': user_default_timeline_ids,
    })


def _filter_visible_timeline_ids(timeline_ids, user):
    if not timeline_ids:
        return set()
    if not user or not user.is_authenticated:
        return set(Timeline.objects.filter(id__in=timeline_ids, is_private=False).values_list('id', flat=True))
    if is_global_researcher(user):
        return set(timeline_ids)
    viewable_tl_ids = get_viewable_private_timeline_ids(user)
    return set(
        Timeline.objects.filter(id__in=timeline_ids)
        .filter(Q(is_private=False) | Q(id__in=viewable_tl_ids))
        .values_list('id', flat=True)
    )

def _include_children_param(request):
    raw = (request.GET.get('include_children') or 'true').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _parse_int_id_set(raw_ids):
    return {int(x) for x in raw_ids if str(x).isdigit()}


def _collect_child_ids(parent, id_set):
    """
    Recursively adds all child IDs of ``parent`` to ``id_set``.
    Used by the timeline and location expansion helpers.
    """
    for child in parent.children.all():
        if child.id not in id_set:
            id_set.add(child.id)
            _collect_child_ids(child, id_set)


def _get_expanded_timelines(timeline_ids):
    """
    Given a list of timeline IDs, returns a set of those IDs plus all
    descendant (child) timeline IDs so that sub-timelines are always included.
    """
    all_timeline_ids = set()
    for tl_id in timeline_ids:
        try:
            timeline = Timeline.objects.get(id=tl_id)
            all_timeline_ids.add(timeline.id)
            _collect_child_ids(timeline, all_timeline_ids)
        except Timeline.DoesNotExist:
            pass
    return all_timeline_ids


def _get_expanded_locations(location_ids):
    """
    Given a list of location IDs, returns a set of those IDs plus all
    descendant (child) location IDs.
    """
    all_location_ids = set()
    for loc_id in location_ids:
        try:
            location = Location.objects.get(id=loc_id)
            all_location_ids.add(location.id)
            _collect_child_ids(location, all_location_ids)
        except Location.DoesNotExist:
            pass
    return all_location_ids

def _get_filtered_events(request):
    """
    Shared helper to filter events based on request parameters.
    """
    # Privacy filtering: base entity scopes
    events_qs = TimelineEvent.objects.all()
    people_qs = Person.objects.all()
    location_qs = Location.objects.all()

    if not request.user.is_authenticated:
        events_qs = events_qs.exclude(is_private=True)
        people_qs = people_qs.exclude(is_private=True)
        location_qs = location_qs.exclude(is_private=True)
    elif not is_global_researcher(request.user):
        viewable_tl_ids = get_viewable_private_timeline_ids(request.user)
        team_user_ids = get_timeline_team_user_ids(viewable_tl_ids)
        events_qs = events_qs.filter(
            pk__in=TimelineEvent.objects.filter(
                Q(is_private=False)
                | Q(owner=request.user)
                | (Q(timelines__id__in=viewable_tl_ids) & (Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)))
            ).values('pk')
        )
        people_qs = people_qs.filter(
            pk__in=Person.objects.filter(
                Q(is_private=False)
                | Q(owner=request.user)
                | ((Q(events__timelines__id__in=viewable_tl_ids) | Q(timelines__id__in=viewable_tl_ids)) & (Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)))
            ).values('pk')
        )
        location_qs = location_qs.filter(
            pk__in=Location.objects.filter(
                Q(is_private=False)
                | Q(owner=request.user)
                | (Q(events__timelines__id__in=viewable_tl_ids) & (Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)))
                | (Q(events_ending_here__timelines__id__in=viewable_tl_ids) & (Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)))
                | (Q(timelines__id__in=viewable_tl_ids) & (Q(owner__isnull=True) | Q(owner_id__in=team_user_ids)))
            ).values('pk')
        )

    events = events_qs.select_related(
        'parent', 'location', 'location__parent', 'location__parent__parent', 'end_location', 'end_location__parent', 'end_location__parent__parent', 'end_location__owner', 'owner'
    ).prefetch_related(
        'timelines', 
        'additional_images',
        'tags',
        'attachments',
        'disputed_facts__source',
        'disputed_facts__disputed_note',
        'research_questions',
        'sourced_notes__source',
        'sourced_notes__disputes__source',
        'citations__source',
        'participants__person__aliases',
        'participants__source',
        'location__timelines',
        'location__tags',
        'location__attachments',
        'location__owner',
        'location__aliases',
        'location__parent__aliases',
        'location__disputed_facts__source',
        'location__disputed_facts__disputed_note',
        'location__sourced_notes__source',
        'location__sourced_notes__disputes__source',
        'location__citations__source',
        'end_location__timelines',
        'end_location__tags',
        'end_location__attachments',
        'end_location__aliases',
        'end_location__parent__aliases',
        'end_location__disputed_facts__source',
        'end_location__disputed_facts__disputed_note',
        'end_location__sourced_notes__source',
        'end_location__sourced_notes__disputes__source',
        'end_location__citations__source',
        models.Prefetch('people', queryset=people_qs.select_related(
            'birth_location', 'death_location',
        ).prefetch_related(
            'timelines',
            'aliases',
            'tags',
            'attachments',
            'research_questions',
            'disputed_facts__source',
            'disputed_facts__disputed_note',
            'sourced_notes__source',
            'sourced_notes__disputes__source',
            'citations__source',
            models.Prefetch('relationships_from', queryset=PersonRelationship.objects.all().select_related('to_person', 'source'))
        ))
    )
    
    # NEW LOGIC: Build base query components before filtering
    location_ids = request.GET.getlist('location')
    person_ids = request.GET.getlist('person')
    tag_ids = request.GET.getlist('tag')
    timeline_ids = request.GET.getlist('timeline')
    story_ids = request.GET.getlist('story')
    
    # --- PHASE 1: ADDITIVE BASE SCOPE ---
    if not timeline_ids:
        return TimelineEvent.objects.none()

    # 1.1 Base Timeline Scope
    base_tl_ids = _get_expanded_timelines(timeline_ids) if _include_children_param(request) else _parse_int_id_set(timeline_ids)
    all_timeline_ids = _filter_visible_timeline_ids(base_tl_ids, request.user)
    if not all_timeline_ids:
        return TimelineEvent.objects.none()
    events = events.filter(timelines__id__in=all_timeline_ids).distinct()

    # --- PHASE 2: SUBTRACTIVE FILTERS (The Mask) ---
    
    # 2.1 Person Mask
    if person_ids:
        events = events.filter(people__id__in=person_ids).distinct()

    # 2.2 Location Mask
    if location_ids:
        expanded_location_ids = _get_expanded_locations(location_ids)
        events = events.filter(Q(location_id__in=expanded_location_ids) | Q(end_location_id__in=expanded_location_ids)).distinct()

    # 2.3 Tag Mask
    if tag_ids:
        events = events.filter(
            Q(tags__id__in=tag_ids) | 
            Q(location__tags__id__in=tag_ids) | 
            Q(people__tags__id__in=tag_ids)
        ).distinct()
    
    # 2.4 Story Mask (Subtractive: Only events in selected timelines AND this story)
    if story_ids:
        events = events.filter(storyevent__story_id__in=story_ids).distinct()

    # 2.5 Search Mask
    search_query = request.GET.get('search')
    if search_query:
        can_edit_search = can_use_workspace_editor(request.user)
        note_q = (
            Q(sourced_notes__text__icontains=search_query)
            | Q(sourced_notes__label__icontains=search_query)
            | Q(sourced_notes__citation_detail__icontains=search_query)
        )
        if not can_edit_search:
            note_q = Q(sourced_notes__is_private=False) & note_q
        events = events.filter(
            Q(title__icontains=search_query)
            | Q(description__icontains=search_query)
            | Q(location__aliases__name__icontains=search_query)
            | Q(end_location__aliases__name__icontains=search_query)
            | Q(people__name__icontains=search_query)
            | Q(people__aliases__name__icontains=search_query)
            | Q(people__birth_location__aliases__name__icontains=search_query)
            | Q(people__death_location__aliases__name__icontains=search_query)
            | Q(citations__citation_detail__icontains=search_query)
            | Q(disputed_facts__claim_label__icontains=search_query)
            | Q(disputed_facts__alternative_value__icontains=search_query)
            | note_q
        ).distinct()

    # 2.6 Date Mask
    cal_cfg = _get_active_calendar_config_for_request(request)
    start_filter = request.GET.get('start_date')
    end_filter = request.GET.get('end_date')

    if start_filter:
        start_filter_jdn = _parse_historical_jdn_or_none(start_filter, calendar_config=cal_cfg)
        if start_filter_jdn is not None:
            events = events.filter(Q(start_date_jdn__gte=start_filter_jdn) | Q(end_date_jdn__gte=start_filter_jdn))
        else:
            events = events.filter(Q(start_date__gte=start_filter) | Q(end_date__gte=start_filter))

    if end_filter:
        end_filter_jdn = _parse_historical_jdn_or_none(end_filter, calendar_config=cal_cfg)
        if end_filter_jdn is not None:
            events = events.filter(start_date_jdn__lte=end_filter_jdn)
        else:
            events = events.filter(start_date__lte=end_filter)
        
    # 2.7 Certainty Mask
    certainty = request.GET.get('certainty')
    UNCERTAIN_PRECISIONS = ['circa', 'before', 'after', 'decade']
    if certainty == 'certain':
        events = events.exclude(start_date_precision__in=UNCERTAIN_PRECISIONS)
    elif certainty == 'uncertain':
        events = events.filter(start_date_precision__in=UNCERTAIN_PRECISIONS)

    # 2.8 Evidence Strength Lens (Opt-in historiography filter)
    evidence = (request.GET.get('evidence') or '').strip()
    if evidence in ('multi', 'primary_tier', 'single', 'uncited'):
        matched_ids = []
        for ev in events:
            cited_sources = {}
            for cit in ev.citations.all():
                if cit.source_id and cit.source:
                    cited_sources[cit.source_id] = cit.source
            for df in ev.disputed_facts.all():
                if df.source_id and df.source:
                    cited_sources[df.source_id] = df.source

            count = len(cited_sources)
            if evidence == 'uncited' and count == 0:
                matched_ids.append(ev.id)
            elif evidence == 'single' and count == 1:
                matched_ids.append(ev.id)
            elif evidence == 'multi' and count >= 2:
                matched_ids.append(ev.id)
            elif evidence == 'primary_tier' and any(
                s.source_tier in ('primary', 'contemporary') for s in cited_sources.values()
            ):
                matched_ids.append(ev.id)
        events = events.filter(pk__in=matched_ids)

    return events.order_by(
        'start_date_jdn',
        models.F('start_time').asc(nulls_last=True),
        models.F('day_order').asc(nulls_last=True),
        'title',
    )
@cache_page(60)  # Cache for 60 seconds
@vary_on_cookie
def events_json(request):
    """
    API endpoint to return events and related entities in JSON format.
    Uses serializers for modularity and performance.
    """
    events = _get_filtered_events(request)
    
    events_data = []
    all_locations = {}
    all_people = {}
    all_stories = {}
    sources_cache = {}
    conflict_tracker = {}

    # Build a single relationship cache for this entire request.
    # Structuring as two indexes (by from_person_id and to_person_id) gives
    # O(1) lookup in get_family_tree_data instead of a DB query per person.
    _all_rels = list(
        PersonRelationship.objects.all().select_related('from_person', 'to_person', 'source')
    )
    relationship_cache = {
        'from': defaultdict(list),
        'to': defaultdict(list),
    }
    for r in _all_rels:
        relationship_cache['from'][r.from_person_id].append(r)
        relationship_cache['to'][r.to_person_id].append(r)

    # Bulk-fetch StoryEvents upfront to avoid an N+1 query (one DB hit per event).
    access = ViewerAccess(request.user)
    global_ed = access.is_global
    editable_tl_ids = get_editable_timeline_ids(request.user) if access.is_authenticated and not global_ed else set()
    story_events_by_event = defaultdict(list)
    se_qs = StoryEvent.objects.filter(event__in=events).select_related('story')
    if access.is_public:
        se_qs = se_qs.exclude(story__is_private=True)
    elif not global_ed:
        viewable_tl_ids = access.viewable_tl_ids
        team_user_ids = access.team_user_ids
        se_qs = se_qs.filter(
            Q(story__is_private=False)
            | Q(story__owner=request.user)
            | ((Q(story__timeline_id__in=viewable_tl_ids) | Q(story__storyevent__event__timelines__id__in=viewable_tl_ids)) & (Q(story__owner__isnull=True) | Q(story__owner_id__in=team_user_ids)))
        ).distinct()
    for se in se_qs:
        story_events_by_event[se.event_id].append(se)

    for event in events:
        if not request.user.is_authenticated:
            ev_can_edit = False
        elif global_ed or getattr(event, 'owner_id', None) == request.user.id:
            ev_can_edit = True
        else:
            ev_can_edit = any(tl.id in editable_tl_ids for tl in event.timelines.all())
        # 1. Serialize core event data (includes nested tags, attachments, and simple people/location refs)
        item = serialize_event(event, sources_cache, request_user=request.user)
        item['can_edit'] = ev_can_edit
        if ev_can_edit:
            from .serializers import serialize_research_questions, serialize_resolved_disputed_facts
            item['research_questions'] = serialize_research_questions(event.research_questions, request.user, include_private=True)
            item['resolved_disputed_facts'] = serialize_resolved_disputed_facts(event.disputed_facts, sources_cache)

        # 2. Handle Story sequences (context-dependent sequence overrides)
        for se in story_events_by_event[event.id]:
            story = se.story
            item['stories'].append({
                'id': story.id,
                'title': story.title,
                'color': story.color,
                'sequence': se.sequence
            })
            if story.id not in all_stories:
                all_stories[story.id] = serialize_story(story, request_user=request.user)

        # 3. Conflict Detection & Entity Aggregation
        if event.location and access.can_view(event.location):
            key = (item['start'], item['end'], event.location.id)
            conflict_tracker[key] = conflict_tracker.get(key, 0) + 1
            if event.location.id not in all_locations:
                loc_inc_priv = bool(global_ed or (request.user.is_authenticated and event.location.owner_id == request.user.id))
                all_locations[event.location.id] = serialize_location(
                    event.location, sources_cache, request_user=request.user, include_private=loc_inc_priv
                )

        if event.end_location and access.can_view(event.end_location):
            if event.end_location.id not in all_locations:
                end_loc_inc_priv = bool(global_ed or (request.user.is_authenticated and event.end_location.owner_id == request.user.id))
                all_locations[event.end_location.id] = serialize_location(
                    event.end_location, sources_cache, request_user=request.user, include_private=end_loc_inc_priv
                )

        for p in event.people.all():
            if p.id not in all_people:
                all_people[p.id] = serialize_person(p, sources_cache, relationship_cache=relationship_cache, request_user=request.user)
        
        events_data.append(item)

    # 4. Collect Additional People (Relatives without events + explicitly timeline-associated or standalone people)
    timeline_ids = request.GET.getlist('timeline')
    expanded_timeline_ids = _filter_visible_timeline_ids(_get_expanded_timelines(timeline_ids), request.user)

    additional_ids = set()
    for p_id, p_data in list(all_people.items()):
        # Check relationships — ensure related people are included in the dict
        # so they are clickable and fully interactive in the UI.
        if 'relationships' in p_data:
            for rel in p_data['relationships']:
                if rel['to_person_id'] not in all_people:
                    additional_ids.add(rel['to_person_id'])
        # NOTE: family_tree node expansion is intentionally omitted here.
        # Family tree data is fetched on-demand via /api/people/<id>/ when
        # the user opens a person modal, keeping bulk load fast.

    if expanded_timeline_ids:
        additional_ids.update(
            access.filter_people(
                Person.objects.filter(timelines__id__in=expanded_timeline_ids)
            ).values_list('id', flat=True)
        )
    additional_ids -= set(all_people.keys())

    if additional_ids:
        # Bulk load and serialize these additional people (relatives/timeline-assigned/standalone without direct events).
        extra_people_qs = access.filter_people(
            Person.objects.filter(id__in=additional_ids).select_related(
                'birth_location', 'death_location',
            ).prefetch_related(
                'timelines', 'tags', 'attachments', 'aliases', 'research_questions',
                'disputed_facts__source', 'disputed_facts__disputed_note',
                'sourced_notes__source', 'sourced_notes__disputes__source',
                'citations__source',
            )
        )
        for extra_p in extra_people_qs:
            if extra_p.id not in all_people:
                p_inc_priv = bool(
                    global_ed or (request.user.is_authenticated and extra_p.owner_id == request.user.id)
                )
                all_people[extra_p.id] = serialize_person(
                    extra_p, sources_cache,
                    include_details=True,
                    relationship_cache=relationship_cache,
                    request_user=request.user,
                    include_private=p_inc_priv,
                )

    # 5. Return unified response
    # 5.1 Calculate Available Entities (Scoped ONLY by Timelines)
    # This matches the "Phase 1: Additive Base Scope" in _get_filtered_events.

    # 4.5 Places Display Parity: include birth/death locations of visible people,
    # map annotation locations, ancestors/descendants of scoped locations,
    # locations explicitly associated with the selected timelines, and
    # newly created truly standalone/unlinked locations visible to this user.
    extra_loc_ids = set()
    for p_data in all_people.values():
        if p_data.get('birth_location_id'):
            extra_loc_ids.add(p_data['birth_location_id'])
        if p_data.get('death_location_id'):
            extra_loc_ids.add(p_data['death_location_id'])
    if expanded_timeline_ids:
        extra_loc_ids.update(
            MapAnnotation.objects.filter(
                timeline_id__in=expanded_timeline_ids,
                location_id__isnull=False,
            ).values_list('location_id', flat=True)
        )
        extra_loc_ids.update(
            access.filter_locations(
                Location.objects.filter(timelines__id__in=expanded_timeline_ids)
            ).values_list('id', flat=True)
        )
    # Include visible truly standalone/unlinked locations (no events AND no explicit timeline)
    extra_loc_ids.update(
        access.filter_locations(
            Location.objects.filter(events__isnull=True, events_ending_here__isnull=True, timelines__isnull=True)
        ).values_list('id', flat=True)
    )
    # Iteratively include visible ancestors and descendants of scoped locations
    frontier_ids = set(all_locations.keys()) | extra_loc_ids
    seen_hierarchy_ids = set(frontier_ids)
    while frontier_ids:
        parent_ids = set(
            access.filter_locations(
                Location.objects.filter(id__in=frontier_ids, parent_id__isnull=False)
            ).values_list('parent_id', flat=True)
        )
        child_ids = set(
            access.filter_locations(
                Location.objects.filter(parent_id__in=frontier_ids)
            ).values_list('id', flat=True)
        )
        next_ids = (parent_ids | child_ids) - seen_hierarchy_ids
        if not next_ids:
            break
        seen_hierarchy_ids.update(next_ids)
        extra_loc_ids.update(next_ids)
        frontier_ids = next_ids

    missing_loc_ids = extra_loc_ids - set(all_locations.keys())
    if missing_loc_ids:
        extra_locs_qs = access.filter_locations(
            Location.objects.filter(id__in=missing_loc_ids).select_related('parent').prefetch_related(
                'timelines', 'tags', 'attachments', 'aliases', 'research_questions',
                'disputed_facts__source', 'disputed_facts__disputed_note',
                'sourced_notes__source', 'sourced_notes__disputes__source',
                'citations__source',
            )
        )
        for extra_loc in extra_locs_qs:
            if extra_loc.id not in all_locations:
                extra_inc_priv = bool(
                    global_ed or (request.user.is_authenticated and extra_loc.owner_id == request.user.id)
                )
                all_locations[extra_loc.id] = serialize_location(
                    extra_loc,
                    sources_cache,
                    request_user=request.user,
                    include_private=extra_inc_priv,
                )

    # Annotate linked_event_count on all serialized locations & people for UI visibility clarity
    loc_event_counts = defaultdict(int)
    person_event_counts = defaultdict(int)
    for ev_item in events_data:
        seen_ev_locs = set()
        if ev_item.get('location_id'):
            seen_ev_locs.add(ev_item['location_id'])
        if ev_item.get('end_location_id'):
            seen_ev_locs.add(ev_item['end_location_id'])
        for lid in seen_ev_locs:
            loc_event_counts[lid] += 1
        seen_ev_people = set()
        for p_ref in (ev_item.get('people') or []):
            pid = p_ref.get('id') if isinstance(p_ref, dict) else None
            if pid:
                seen_ev_people.add(pid)
        for pid in seen_ev_people:
            person_event_counts[pid] += 1
    for lid, loc_data in all_locations.items():
        loc_data['linked_event_count'] = loc_event_counts.get(lid, 0)
    for pid, p_data in all_people.items():
        p_data['linked_event_count'] = person_event_counts.get(pid, 0)
    
    # Base Scope Querset (Everything in the selected timelines)
    if expanded_timeline_ids:
        events_in_scope = access.filter_events(TimelineEvent.objects.filter(timelines__id__in=expanded_timeline_ids))
    else:
        events_in_scope = TimelineEvent.objects.none()
    
    available_people = access.filter_people(
        Person.objects.filter(events__in=events_in_scope)
    ).distinct().order_by('name')
    available_locations = access.filter_locations(
        Location.objects.filter(
            Q(events__in=events_in_scope) | Q(events_ending_here__in=events_in_scope)
        )
    ).distinct().order_by('name')
    available_tags = Tag.objects.filter(
        Q(tagged_events__in=events_in_scope) |
        Q(locations__events__in=events_in_scope) |
        Q(people__events__in=events_in_scope) |
        Q(stories__storyevent__event__in=events_in_scope)
    ).distinct().order_by('name')

    # Sort stories by title (consistent with other entity sort keys)
    return JsonResponse({
        'events': events_data,
        'available_entities': {
            'people': [{'id': p.id, 'name': p.name} for p in available_people],
            'locations': [{'id': l.id, 'name': str(l)} for l in available_locations],
            'tags': [{'id': t.id, 'name': t.name} for t in available_tags]
        },
        'entities': {
            'locations': sorted(all_locations.values(), key=lambda x: x['name']),
            'people': sorted(all_people.values(), key=lambda x: x['name']),
            'stories': sorted(all_stories.values(), key=lambda x: x['title']),
            'sources': list(sources_cache.values())
        }
    })


SOURCE_TIER_TOOLTIPS = {
    'primary': 'Indicates proximity to the event, not guaranteed truth.',
    'contemporary': 'Indicates proximity to the event, not guaranteed truth.',
    'memoir': 'Indicates proximity to the event, not guaranteed truth.',
    'secondary': 'Indicates proximity to the event, not guaranteed truth.',
    'folklore': 'Indicates proximity to the event, not guaranteed truth.',
    'unspecified': '',
}


class SourceTracker:
    """
    Accumulates and deduplicates source citations during Markdown/PDF generation,
    assigning sequential reference numbers for footnote/bibliography rendering.

    Usage::

        tracker = SourceTracker(is_public=not request.user.is_authenticated)
        text = f"Born{tracker.ref(person.birth_date_source)} in London."
        bibliography = tracker.bibliography()
    """

    def __init__(self, is_public=False, access=None):
        self._sources = []   # ordered list of Source objects in citation order
        self._index = {}     # source.id -> 1-based reference number
        self.is_public = is_public
        self.access = access

    def _is_visible(self, source_obj):
        if not source_obj:
            return False
        if self.access is not None:
            return self.access.can_view(source_obj)
        if self.is_public and getattr(source_obj, 'is_private', False):
            return False
        return True

    def can_view_source(self, source_obj):
        return self._is_visible(source_obj)

    def ref(self, source_obj):
        """
        Returns a superscript HTML reference like ``<sup>[1]</sup>`` for a single
        source, or an empty string if ``source_obj`` is None or private in public mode.
        """
        if not self._is_visible(source_obj):
            return ""
        if source_obj.id not in self._index:
            self._sources.append(source_obj)
            self._index[source_obj.id] = len(self._sources)
        return f" <sup>[{self._index[source_obj.id]}]</sup>"

    def multi_ref(self, source_objs):
        """
        Returns a combined superscript reference for an iterable of sources,
        e.g. ``<sup>[1, 3]</sup>``. Returns an empty string if no visible sources given.
        """
        indices = []
        for src in source_objs:
            if not self._is_visible(src):
                continue
            if src.id not in self._index:
                self._sources.append(src)
                self._index[src.id] = len(self._sources)
            indices.append(str(self._index[src.id]))
        if not indices:
            return ""
        return f" <sup>[{', '.join(indices)}]</sup>"

    def bibliography(self):
        """Returns the ordered list of Source objects in first-citation order."""
        return self._sources


def _disputed_facts_by_entity(model_cls, object_ids, is_public=False, access=None):
    """
    Bulk-fetches DisputedFact rows keyed by object_id for the given model class,
    filtering out private sources for unauthorized callers while keeping
    unattributed (source=None) competing accounts intact.
    """
    ids = list(object_ids)
    if not ids:
        return {}
    ct = ContentType.objects.get_for_model(model_cls)
    qs = (
        DisputedFact.objects.filter(content_type=ct, object_id__in=ids)
        .select_related('source', 'source__parent')
        .order_by('field_name', 'created_at', 'id')
    )
    if access is None and is_public:
        qs = qs.filter(Q(source__isnull=True) | Q(source__is_private=False))
    grouped = defaultdict(list)
    for df in qs:
        if access is not None and df.source and not access.can_view(df.source):
            continue
        grouped[df.object_id].append(df)
    return grouped


def _sourced_notes_by_entity(model_cls, object_ids, is_public=False, access=None, parents_by_id=None):
    """Bulk-fetches ordered SourcedNote rows keyed by object_id for the given model class."""
    ids = list(object_ids)
    if not ids:
        return {}
    ct = ContentType.objects.get_for_model(model_cls)
    qs = (
        SourcedNote.objects.filter(content_type=ct, object_id__in=ids)
        .select_related('source', 'source__parent')
        .order_by('sequence', 'id')
    )
    if access is not None:
        qs = access.filter_sourced_notes(qs)
    elif is_public:
        qs = qs.exclude(is_private=True)
    grouped = defaultdict(list)
    for note in qs:
        if access is not None:
            parent_obj = parents_by_id.get(note.object_id) if parents_by_id else None
            if not access.can_view_note(note, parent_obj):
                continue
            if note.source and not access.can_view(note.source):
                note.source = None
        elif is_public and note.source and note.source.is_private:
            note.source = None
        grouped[note.object_id].append(note)
    return grouped


def _format_sourced_notes_md(notes, tracker):
    """Formats ordered SourcedNote items in Markdown with footnotes and pinpoint citations."""
    if not notes:
        return ""
    lines = []
    for n in notes:
        prefix_parts = []
        if n.label:
            prefix_parts.append(f"**{n.label.strip()}**")
        if n.date_context:
            prefix_parts.append(f"*({n.date_context.strip()})*")
        prefix = " ".join(prefix_parts)
        text = (n.text or '').strip()
        if n.note_type == 'quote':
            body = f'"{text}"'
        else:
            body = text
        cite_str = ""
        ref = tracker.ref(n.source)
        detail = f", {n.citation_detail.strip()}" if n.citation_detail and n.citation_detail.strip() else ""
        if n.source and tracker.can_view_source(n.source):
            cite_str = f" — *{n.source.title}*{detail}{ref}"
        elif detail:
            cite_str = f" *({n.citation_detail.strip()})*"
        if prefix:
            lines.append(f"- {prefix}: {body}{cite_str}\n")
        else:
            lines.append(f"- {body}{cite_str}\n")
    lines.append("\n")
    return "".join(lines)


def _format_disputes_md(disputes, tracker):
    """Formats a Competing Accounts Markdown block and registers cited sources."""
    if not disputes:
        return ""
    lines = ["**⚖️ Competing Accounts:**\n"]
    for df in disputes:
        field_label = df.get_field_name_display()
        alt_val = (df.alternative_value or '').strip()
        ref = tracker.ref(df.source)
        src_meta = ""
        if df.source and tracker.can_view_source(df.source):
            tier = (
                f" [{df.source.get_source_tier_display()}]"
                if df.source.source_tier and df.source.source_tier != 'unspecified'
                else ""
            )
            src_meta = f" — *{df.source.title}*{tier}{ref}"
        note_str = f" *(Note: {df.notes.strip()})*" if df.notes and df.notes.strip() else ""
        lines.append(f"- **{field_label}:** {alt_val}{src_meta}{note_str}\n")
    lines.append("\n")
    return "".join(lines)


def _render_disputes_pdf(pdf, disputes, tracker):
    """Renders a Competing Accounts block into an FPDF document and registers cited sources."""
    if not disputes:
        return
    pdf.set_font(pdf.font_name, 'B', 9)
    pdf.set_text_color(190, 18, 60)
    pdf.set_x(pdf.l_margin)
    pdf.multi_cell(pdf.epw, 5, pdf.s("Competing Accounts:"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(pdf.font_name, '', 9)
    pdf.set_text_color(71, 85, 105)
    for df in disputes:
        field_label = df.get_field_name_display()
        alt_val = (df.alternative_value or '').strip()
        ref = tracker.ref(df.source)
        src_meta = ""
        if df.source and tracker.can_view_source(df.source):
            tier = (
                f" [{df.source.get_source_tier_display()}]"
                if df.source.source_tier and df.source.source_tier != 'unspecified'
                else ""
            )
            src_meta = f" ({df.source.title}{tier}){ref}"
        note_str = f" -- Note: {df.notes.strip()}" if df.notes and df.notes.strip() else ""
        line = f"- {field_label}: {alt_val}{src_meta}{note_str}"
        pdf.set_x(pdf.l_margin + 4)
        pdf.multi_cell(max(20, pdf.epw - 4), 4.5, pdf.s(line), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(pdf.font_name, '', 10)
    pdf.set_text_color(71, 85, 105)
    pdf.ln(1)


def _format_person_relationships(rels, tracker, calendar_config=None):
    """Formats familial and historical relationships with optional date spans and source refs."""
    formatted = []
    for r in rels:
        label = r.get('relationship_label') or PersonRelationship.LABEL_MAP.get(
            r['relationship_type'], r['relationship_type'].replace('_', ' ').title()
        )
        entry = f"{label}: {r['to_person'].name}"
        start_val = r.get('start_date_jdn') if r.get('start_date_jdn') is not None else r.get('start_date')
        end_val = r.get('end_date_jdn') if r.get('end_date_jdn') is not None else r.get('end_date')
        if start_val is not None or end_val is not None:
            s_str = (
                format_date_with_precision(
                    start_val,
                    r.get('start_date_precision') or 'exact',
                    r.get('start_date_granularity') or 'day',
                    calendar_config=calendar_config,
                )
                if start_val is not None
                else '?'
            )
            e_str = (
                format_date_with_precision(
                    end_val,
                    r.get('end_date_precision') or 'exact',
                    r.get('end_date_granularity') or 'day',
                    calendar_config=calendar_config,
                )
                if end_val is not None
                else ''
            )
            span = f"{s_str}–{e_str}" if e_str else s_str
            entry += f" ({span})"
        entry += tracker.ref(r.get('source'))
        formatted.append(entry)
    return formatted


def _field_citation_sources(obj, field_name):
    """Returns deduplicated Source objects from ``obj.citations`` for ``field_name``."""
    seen = set()
    sources = []
    for cit in obj.citations.all():
        if cit.field_name == field_name and cit.source_id and cit.source_id not in seen:
            seen.add(cit.source_id)
            sources.append(cit.source)
    return sources


def export_markdown(request):
    """
    Generates a Markdown report of the filtered events, including people,
    locations, stories, competing accounts, and a tiered bibliography.
    """
    access = ViewerAccess(request.user)
    cal_cfg = _get_active_calendar_config_for_request(request)
    events = _get_filtered_events(request)
    events_list = list(events)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    md_content = f"# Timeline Report\n*Generated on {now}*\n\n---\n\n"

    tracker = SourceTracker(access=access)

    if not events_list:
        md_content += "No events found matching the selected filters.\n"
    else:
        event_ids = [e.id for e in events_list]
        events_by_id = {e.id: e for e in events_list}
        event_disputes = _disputed_facts_by_entity(TimelineEvent, event_ids, access=access)
        event_notes = _sourced_notes_by_entity(TimelineEvent, event_ids, access=access, parents_by_id=events_by_id)

        stories_by_event = defaultdict(list)
        for se in StoryEvent.objects.filter(event_id__in=event_ids).select_related('story').order_by('story__title', 'sequence', 'id'):
            if se.story and access.can_view(se.story):
                stories_by_event[se.event_id].append(se.story)

        for event in events_list:
            s_jdn = event.get_historical_jdn('start_date')
            e_jdn = event.get_historical_jdn('end_date')
            date_label = format_date_with_precision(s_jdn, event.start_date_precision or 'exact', event.start_date_granularity or 'day', calendar_config=cal_cfg)
            date_label += tracker.multi_ref(_field_citation_sources(event, 'start_date'))
            if e_jdn is not None:
                end_label = format_date_with_precision(e_jdn, event.end_date_precision or 'exact', event.end_date_granularity or 'day', calendar_config=cal_cfg)
                end_label += tracker.multi_ref(_field_citation_sources(event, 'end_date'))
                date_label += f" — {end_label}"

            md_content += f"## 📅 {date_label} | {event.title}\n"

            ev_loc = event.location if access.can_view(event.location) else None
            ev_end_loc = event.end_location if access.can_view(event.end_location) else None
            if ev_loc or ev_end_loc:
                loc_str = ""
                if ev_loc:
                    loc_str += f"{ev_loc}{tracker.multi_ref(_field_citation_sources(event, 'location'))}"
                if ev_end_loc:
                    if loc_str:
                        loc_str += f" → {ev_end_loc}{tracker.multi_ref(_field_citation_sources(event, 'end_location'))}"
                    else:
                        loc_str += f"To {ev_end_loc}{tracker.multi_ref(_field_citation_sources(event, 'end_location'))}"
                md_content += f"**📍 Location:** {loc_str}\n\n"

            people = [p for p in event.people.all() if access.can_view(p)]
            if people:
                people_list = ", ".join([p.name for p in people])
                md_content += f"**👥 Involved:** {people_list}\n\n"

            ev_stories = stories_by_event.get(event.id, [])
            if ev_stories:
                seen_st = set()
                unique_stories = []
                for st in ev_stories:
                    if st.id not in seen_st:
                        seen_st.add(st.id)
                        unique_stories.append(st)
                stories_list = ", ".join([s.title for s in unique_stories])
                md_content += f"**📖 Stories:** {stories_list}\n\n"

            desc_sources = tracker.multi_ref(_field_citation_sources(event, 'description'))
            if event.description:
                md_content += f"> {event.description}{desc_sources}\n\n"
            md_content += _format_sourced_notes_md(event_notes.get(event.id), tracker)
            md_content += _format_disputes_md(event_disputes.get(event.id), tracker)

            if event.link:
                md_content += f"[🔗 More Information]({event.link})\n"

            md_content += "\n---\n\n"

        # People Appendix
        all_people = access.filter_people(
            Person.objects.filter(events__id__in=event_ids)
            .select_related('birth_location', 'death_location')
            .prefetch_related('citations__source')
        ).distinct().order_by('name')
        people_list = list(all_people)
        person_ids = [p.id for p in people_list]
        if people_list:
            people_by_id = {p.id: p for p in people_list}
            person_disputes = _disputed_facts_by_entity(Person, person_ids, access=access)
            person_notes = _sourced_notes_by_entity(Person, person_ids, access=access, parents_by_id=people_by_id)
            relationship_cache = {'from': defaultdict(list), 'to': defaultdict(list)}
            for r in PersonRelationship.objects.filter(
                Q(from_person_id__in=person_ids) | Q(to_person_id__in=person_ids)
            ).select_related('from_person', 'to_person', 'source'):
                relationship_cache['from'][r.from_person_id].append(r)
                relationship_cache['to'][r.to_person_id].append(r)

            md_content += "# 👥 People Appendix\n\n"
            for person in people_list:
                name_display = person.name
                if person.disambiguation:
                    name_display += f" ({person.disambiguation})"

                md_content += f"## 👤 {name_display}\n"

                if person.gender != 'unknown':
                    md_content += f"**⚧ Gender:** {person.get_gender_display()}\n"

                birth_info = ""
                b_jdn = person.get_historical_jdn('birth_date')
                if b_jdn is not None:
                    date = format_date_with_precision(b_jdn, person.birth_date_precision or 'exact', person.birth_date_granularity or 'day', calendar_config=cal_cfg)
                    date += tracker.multi_ref(_field_citation_sources(person, 'birth_date'))
                    b_loc = person.birth_location if access.can_view(person.birth_location) else None
                    loc_source = tracker.multi_ref(_field_citation_sources(person, 'birth_location')) if b_loc else ""
                    loc = f" in {b_loc}{loc_source}" if b_loc else ""
                    birth_info = f"**👶 Birth:** {date}{loc}\n"

                death_info = ""
                d_jdn = person.get_historical_jdn('death_date')
                if d_jdn is not None:
                    date = format_date_with_precision(d_jdn, person.death_date_precision or 'exact', person.death_date_granularity or 'day', calendar_config=cal_cfg)
                    date += tracker.multi_ref(_field_citation_sources(person, 'death_date'))
                    d_loc = person.death_location if access.can_view(person.death_location) else None
                    loc_source = tracker.multi_ref(_field_citation_sources(person, 'death_location')) if d_loc else ""
                    loc = f" in {d_loc}{loc_source}" if d_loc else ""
                    death_info = f"**⚰️ Death:** {date}{loc}\n"

                burial_info = ""
                if person.burial_location:
                    burial_info = f"**🪦 Burial:** {person.burial_location}{tracker.multi_ref(_field_citation_sources(person, 'burial_location'))}\n"

                if birth_info or death_info or burial_info:
                    md_content += f"{birth_info}{death_info}{burial_info}\n"

                # Relationships
                rels = [
                    r for r in person.get_relationships(relationship_cache=relationship_cache)
                    if access.can_view(r['to_person'])
                ]
                if rels:
                    rel_strings = _format_person_relationships(rels, tracker, calendar_config=cal_cfg)
                    md_content += f"**🔗 Relationships:** {', '.join(rel_strings)}\n\n"

                desc_sources = tracker.multi_ref(_field_citation_sources(person, 'description'))
                if person.description:
                    md_content += f"> {person.description}{desc_sources}\n\n"
                md_content += _format_sourced_notes_md(person_notes.get(person.id), tracker)
                md_content += _format_disputes_md(person_disputes.get(person.id), tracker)

            md_content += "\n---\n\n"

        # Locations Appendix
        all_event_locations = Location.objects.filter(events__id__in=event_ids).distinct()
        all_end_locations = Location.objects.filter(events_ending_here__id__in=event_ids).distinct()
        all_birth_locations = Location.objects.filter(births__id__in=person_ids).distinct() if person_ids else Location.objects.none()
        all_death_locations = Location.objects.filter(deaths__id__in=person_ids).distinct() if person_ids else Location.objects.none()

        all_locations = access.filter_locations(
            (all_event_locations | all_end_locations | all_birth_locations | all_death_locations).prefetch_related('citations__source')
        ).distinct().order_by('name')
        locations_list = list(all_locations)

        if locations_list:
            locs_by_id = {l.id: l for l in locations_list}
            loc_disputes = _disputed_facts_by_entity(Location, [l.id for l in locations_list], access=access)
            loc_notes = _sourced_notes_by_entity(Location, [l.id for l in locations_list], access=access, parents_by_id=locs_by_id)
            md_content += "# 📍 Locations Appendix\n\n"
            for loc in locations_list:
                md_content += f"## 🗺️ {loc.name}\n"

                meta_info = []
                est_jdn = loc.get_historical_jdn('established_date')
                ceased_jdn = loc.get_historical_jdn('ceased_date')
                if est_jdn is not None:
                    meta_info.append(f"Est: {format_date_with_precision(est_jdn, loc.established_date_precision or 'exact', loc.established_date_granularity or 'day', calendar_config=cal_cfg)}{tracker.multi_ref(_field_citation_sources(loc, 'established_date'))}")
                if ceased_jdn is not None:
                    meta_info.append(f"Ceased: {format_date_with_precision(ceased_jdn, loc.ceased_date_precision or 'exact', loc.ceased_date_granularity or 'day', calendar_config=cal_cfg)}{tracker.multi_ref(_field_citation_sources(loc, 'ceased_date'))}")
                if loc.coordinates:
                    meta_info.append(f"Coords: `{loc.coordinates}`{tracker.multi_ref(_field_citation_sources(loc, 'coordinates'))}")

                if meta_info:
                    md_content += f"**Info:** {' | '.join(meta_info)}\n\n"

                if loc.description:
                    desc_sources = tracker.multi_ref(_field_citation_sources(loc, 'description'))
                    md_content += f"> {loc.description}{desc_sources}\n\n"
                md_content += _format_sourced_notes_md(loc_notes.get(loc.id), tracker)
                md_content += _format_disputes_md(loc_disputes.get(loc.id), tracker)

            md_content += "\n---\n\n"

        # Stories Appendix
        all_stories_list = list(
            access.filter_stories(
                Story.objects.filter(storyevent__event__id__in=event_ids)
            ).distinct().order_by('title')
        )
        if all_stories_list:
            story_events_by_story = defaultdict(list)
            for se in (
                StoryEvent.objects.filter(story_id__in=[s.id for s in all_stories_list])
                .filter(Q(event__id__in=event_ids) | Q(event__isnull=True))
                .select_related('event')
                .order_by('sequence', 'id')
            ):
                story_events_by_story[se.story_id].append(se)

            md_content += "# 📖 Stories Appendix\n\n"
            for story in all_stories_list:
                md_content += f"## 📚 {story.title}\n"
                if story.color:
                    md_content += f"*Theme Color: {story.color}*\n\n"
                if story.description:
                    md_content += f"> {story.description}\n\n"

                story_events = story_events_by_story.get(story.id, [])
                if story_events:
                    md_content += "### Story Timeline:\n"
                    for se in story_events:
                        if se.event:
                            ev = se.event
                            date = format_date_with_precision(ev.get_historical_jdn('start_date'), ev.start_date_precision or 'exact', ev.start_date_granularity or 'day', calendar_config=cal_cfg)
                            prefix = f"{se.heading} — " if se.heading else ""
                            md_content += f"- {prefix}**{date}**: {ev.title}\n"
                            if se.narrative:
                                md_content += f"  > {se.narrative}\n"
                        else:
                            title_part = se.heading or "Narrative Interlude"
                            md_content += f"- **{title_part}**\n"
                            if se.narrative:
                                md_content += f"  > {se.narrative}\n"
                    md_content += "\n"

                if story.conclusion:
                    md_content += f"**Conclusion:**\n\n> {story.conclusion}\n\n"

                md_content += "\n---\n\n"

        # Bibliography
        sources = tracker.bibliography()
        if sources:
            md_content += "# 📚 Bibliography\n\n"
            for idx, source in enumerate(sources, 1):
                md_content += f"{idx}. **{source.title}**"
                if source.source_tier and source.source_tier != 'unspecified':
                    md_content += f" *[{source.get_source_tier_display()}]*"
                if source.parent and access.can_view(source.parent):
                    md_content += f" (in *{source.parent.title}*)"
                if source.author:
                    md_content += f", by {source.author}"
                if source.publication_date:
                    md_content += f" ({source.publication_date})"
                if source.url:
                    md_content += f" - [Link]({source.url})"
                md_content += "\n"

    response = HttpResponse(md_content, content_type='text/markdown')
    filename = slugify(f"timeline_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}") + ".md"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response



def sources_library(request):
    """
    View to browse all Citation Sources and see what entities cite them.
    Aggregates direct citations across Events, People, Locations, DisputedFacts,
    MapOverlays, and MapAnnotations, and rolls child-source citations up to parents.
    """
    class SourceStat:
        def __init__(self, obj, visible_parent=None):
            self.obj = obj
            self.visible_parent = visible_parent
            self.event_count = 0
            self.person_count = 0
            self.loc_count = 0
            self.map_count = 0
            self.usages = []
            self.direct_usages = []
            self.rolled_up_usages = []
            self.direct_count = 0
            self.rolled_up_count = 0
            self.total_usages = 0
            self.child_sources = []
            self.tier_tooltip = SOURCE_TIER_TOOLTIPS.get(obj.source_tier, '')

    access = ViewerAccess(request.user)
    sources_qs = access.filter_sources(Source.objects.select_related('parent').all()).order_by('title')
    sources = list(sources_qs)
    source_stats = {
        s.id: SourceStat(
            s,
            visible_parent=s.parent if (s.parent and access.can_view(s.parent)) else None,
        )
        for s in sources
    }
    
    # Entity citations (TimelineEvent, Person, Location)
    event_ct = ContentType.objects.get_for_model(TimelineEvent)
    person_ct = ContentType.objects.get_for_model(Person)
    loc_ct = ContentType.objects.get_for_model(Location)
    cit_rows = list(
        EntityCitation.objects.filter(source_id__in=source_stats.keys())
        .values_list('source_id', 'content_type_id', 'object_id')
    )
    cit_event_ids = {oid for _, ctid, oid in cit_rows if ctid == event_ct.id}
    cit_person_ids = {oid for _, ctid, oid in cit_rows if ctid == person_ct.id}
    cit_loc_ids = {oid for _, ctid, oid in cit_rows if ctid == loc_ct.id}

    ev_map = {e.id: e for e in TimelineEvent.objects.filter(pk__in=cit_event_ids)} if cit_event_ids else {}
    p_map = {p.id: p for p in Person.objects.filter(pk__in=cit_person_ids)} if cit_person_ids else {}
    loc_map = {l.id: l for l in Location.objects.filter(pk__in=cit_loc_ids)} if cit_loc_ids else {}

    seen_cit_usages = set()
    for sid, ctid, oid in cit_rows:
        if sid not in source_stats or (sid, ctid, oid) in seen_cit_usages:
            continue
        seen_cit_usages.add((sid, ctid, oid))
        if ctid == event_ct.id:
            ev = ev_map.get(oid)
            if ev and access.can_view(ev):
                source_stats[sid].event_count += 1
                source_stats[sid].usages.append({'type': 'Event', 'open_kind': 'event', 'title': ev.title, 'id': ev.id, 'link': f'/admin/timeline/timelineevent/{ev.id}/change/'})
        elif ctid == person_ct.id:
            person = p_map.get(oid)
            if person and access.can_view(person):
                source_stats[sid].person_count += 1
                source_stats[sid].usages.append({'type': 'Person', 'open_kind': 'person', 'title': person.name, 'id': person.id, 'link': f'/admin/timeline/person/{person.id}/change/'})
        elif ctid == loc_ct.id:
            loc = loc_map.get(oid)
            if loc and access.can_view(loc):
                source_stats[sid].loc_count += 1
                source_stats[sid].usages.append({'type': 'Location', 'open_kind': 'location', 'title': loc.name, 'id': loc.id, 'link': f'/admin/timeline/location/{loc.id}/change/'})

    # Disputed Facts / Competing Accounts (credits sources behind conflicting claims!)
    disputed_list = list(
        DisputedFact.objects.select_related('content_type', 'source').filter(source_id__in=source_stats.keys())
    )
    disputed_parents = _bulk_resolve_generic_parents(disputed_list)
    for df in disputed_list:
        sid = df.source_id
        if sid not in source_stats:
            continue
        parent_info = disputed_parents.get((df.content_type_id, df.object_id))
        if not parent_info:
            continue
        target, _, target_label = parent_info
        if not access.can_view(target):
            continue
        model_name = df.content_type.model
        open_kind = 'event' if model_name == 'timelineevent' else model_name
        source_stats[sid].event_count += 1
        source_stats[sid].usages.append({
            'type': 'Disputed Claim',
            'open_kind': open_kind,
            'title': f"{target_label} ({df.get_field_name_display()})",
            'id': target.pk,
            'link': f'/admin/timeline/{model_name}/{target.pk}/change/',
        })

    # Historical Map Overlays
    overlays = access.filter_overlays(MapOverlay.objects.select_related('timeline').filter(source__isnull=False))
    for ov in overlays:
        sid = ov.source_id
        if sid not in source_stats:
            continue
        date_str = ov.format_map_date()
        ov_title = f"{ov.title} ({date_str})" if date_str else ov.title
        href = f"/?view=map&timeline={ov.timeline_id}" if ov.timeline_id else "/?view=map"
        source_stats[sid].map_count += 1
        source_stats[sid].usages.append({
            'type': 'Map Overlay',
            'open_kind': 'map',
            'href': href,
            'title': ov_title,
            'id': ov.id,
            'link': f'/admin/timeline/mapoverlay/{ov.id}/change/',
        })

    # Tactical Map Markup / Annotations
    annotations = access.filter_annotations(MapAnnotation.objects.select_related('timeline', 'overlay').filter(source__isnull=False))
    for ann in annotations:
        sid = ann.source_id
        if sid not in source_stats:
            continue
        href = f"/?view=map&timeline={ann.timeline_id}" if ann.timeline_id else "/?view=map"
        source_stats[sid].map_count += 1
        source_stats[sid].usages.append({
            'type': 'Map Photo' if ann.kind == 'photo' else 'Map Markup',
            'open_kind': 'map',
            'href': href,
            'title': ann.label,
            'id': ann.id,
            'link': f'/admin/timeline/mapannotation/{ann.id}/change/',
        })

    # Person Relationships (documented historical or familial connections)
    rel_sources_qs = PersonRelationship.objects.select_related('from_person', 'to_person').filter(source__isnull=False)
    for rel in rel_sources_qs:
        sid = rel.source_id
        if sid not in source_stats:
            continue
        if not (access.can_view(rel.from_person) and access.can_view(rel.to_person)):
            continue
        source_stats[sid].person_count += 1
        source_stats[sid].usages.append({
            'type': 'Relationship',
            'open_kind': 'person',
            'title': f"{rel.from_person.name} — {rel.get_relationship_type_display()} of {rel.to_person.name}",
            'id': rel.from_person_id,
            'link': f'/admin/timeline/person/{rel.from_person_id}/change/',
        })

    # Sourced Notes & Claims across Events, People, and Locations
    sn_list = list(
        access.filter_sourced_notes(
            SourcedNote.objects.select_related('content_type', 'source').filter(source_id__in=source_stats.keys())
        )
    )
    sn_parents = _bulk_resolve_generic_parents(sn_list)
    for sn in sn_list:
        sid = sn.source_id
        if sid not in source_stats:
            continue
        parent_info = sn_parents.get((sn.content_type_id, sn.object_id))
        if not parent_info:
            continue
        target, _, target_label = parent_info
        if not access.can_view_note(sn, target):
            continue
        model_name = sn.content_type.model
        if model_name == 'timelineevent':
            open_kind = 'event'
            source_stats[sid].event_count += 1
            type_label = 'Event Quote' if sn.note_type == 'quote' else 'Event Note'
        elif model_name == 'person':
            open_kind = 'person'
            source_stats[sid].person_count += 1
            type_label = 'Person Quote' if sn.note_type == 'quote' else 'Person Note'
        elif model_name == 'location':
            open_kind = 'location'
            source_stats[sid].loc_count += 1
            type_label = 'Location Quote' if sn.note_type == 'quote' else 'Location Note'
        else:
            continue
        detail_bits = [sn.label, sn.citation_detail]
        suffix = f" ({', '.join(b for b in detail_bits if b)})" if any(detail_bits) else ""
        source_stats[sid].usages.append({
            'type': type_label,
            'open_kind': open_kind,
            'title': f"{target_label}{suffix}",
            'id': target.pk,
            'link': f'/admin/timeline/{model_name}/{target.pk}/change/',
        })

    # Roll up direct citations from visible child sources into visible ancestor sources (cycle-safe)
    for stat in source_stats.values():
        stat.direct_usages = list(stat.usages)
        stat.direct_count = len(stat.direct_usages)

    for sid, stat in source_stats.items():
        if stat.obj.parent_id and stat.obj.parent_id in source_stats:
            source_stats[stat.obj.parent_id].child_sources.append(stat.obj)
        seen = {sid}
        curr_parent_id = stat.obj.parent_id
        while curr_parent_id and curr_parent_id not in seen:
            seen.add(curr_parent_id)
            parent_stat = source_stats.get(curr_parent_id)
            if not parent_stat:
                break
            for u in stat.direct_usages:
                rolled = dict(u)
                rolled['via_source_title'] = stat.obj.title
                rolled['via_source_id'] = stat.obj.id
                parent_stat.rolled_up_usages.append(rolled)
            curr_parent_id = parent_stat.obj.parent_id

    # Prepare list for template
    library_data = []
    for stat in source_stats.values():
        stat.child_sources.sort(key=lambda c: c.title.lower())
        stat.usages = stat.direct_usages + stat.rolled_up_usages
        stat.usages.sort(key=lambda x: (x['title'].lower(), x.get('via_source_title', '').lower()))
        stat.rolled_up_count = len(stat.rolled_up_usages)
        stat.total_usages = len(stat.usages)
        stat.can_edit = _can_edit_entity(request.user, stat.obj)
        library_data.append(stat)
        
    library_data.sort(key=lambda x: str(x.obj))
    all_sources_list = [{'id': s.id, 'name': str(s)} for s in sources]
    all_tags_list = [{'id': t.id, 'name': t.name, 'color': t.color} for t in Tag.objects.order_by('name')]
    
    return render(request, 'timeline/modern/sources.html', {
        'sources': library_data,
        'source_tiers': SOURCE_TIER_CHOICES,
        'can_edit_workspace': can_use_workspace_editor(request.user),
        'all_sources_json': json.dumps(all_sources_list),
        'all_tags_json': json.dumps(all_tags_list),
    })


def source_detail_view(request, source_id):
    """
    Source Cross-Examination Chronology:
    Displays every event, disputed claim, person, location, and map overlay/markup
    attributed to a specific Source (or its child excerpts) in chronological order,
    side-by-side with corroborating sources and competing accounts from other sources.
    """
    access = ViewerAccess(request.user)
    source = get_object_or_404(Source.objects.select_related('parent'), pk=source_id)
    if not access.can_view(source):
        return HttpResponse("Private source", status=403)

    visible_parent = (
        source.parent if (source.parent and access.can_view(source.parent)) else None
    )

    # Collect visible descendant child sources (cycle-safe BFS)
    all_descendants = []
    seen_ids = {source.id}
    frontier = [source.id]
    direct_children = []
    while frontier:
        children_qs = access.filter_sources(Source.objects.filter(parent_id__in=frontier)).order_by('title')
        batch = []
        for ch in children_qs:
            if ch.id not in seen_ids:
                seen_ids.add(ch.id)
                batch.append(ch)
                if ch.parent_id == source.id:
                    direct_children.append(ch)
        all_descendants.extend(batch)
        frontier = [ch.id for ch in batch]

    direct_children.sort(key=lambda c: c.title.lower())
    scope_source_ids = {source.id} | {c.id for c in all_descendants}
    descendant_by_id = {c.id: c for c in all_descendants}

    # Gather events referenced via EntityCitation, DisputedFact, or SourcedNote
    event_ct = ContentType.objects.get_for_model(TimelineEvent)
    person_ct = ContentType.objects.get_for_model(Person)
    loc_ct = ContentType.objects.get_for_model(Location)

    disputed_by_this_source = list(
        DisputedFact.objects.filter(source_id__in=scope_source_ids).select_related('content_type')
    )
    disputed_event_ids = {df.object_id for df in disputed_by_this_source if df.content_type_id == event_ct.id}
    notes_qs = access.filter_sourced_notes(
        SourcedNote.objects.filter(source_id__in=scope_source_ids)
        .select_related('content_type', 'source')
        .order_by('sequence', 'id')
    )
    notes_by_this_source = list(notes_qs)
    notes_event_ids = {sn.object_id for sn in notes_by_this_source if sn.content_type_id == event_ct.id}
    entity_cits_by_this_source = list(
        EntityCitation.objects.filter(source_id__in=scope_source_ids)
        .select_related('content_type', 'source')
        .order_by('field_name', 'id')
    )
    cit_event_ids = {c.object_id for c in entity_cits_by_this_source if c.content_type_id == event_ct.id}
    cit_event_pinpoints = {}
    cit_person_pinpoints = {}
    cit_location_pinpoints = {}
    for c in entity_cits_by_this_source:
        if not c.citation_detail:
            continue
        if c.content_type_id == event_ct.id:
            cit_event_pinpoints.setdefault(c.object_id, []).append(c.citation_detail)
        elif c.content_type_id == person_ct.id:
            cit_person_pinpoints.setdefault(c.object_id, []).append(c.citation_detail)
        elif c.content_type_id == loc_ct.id:
            cit_location_pinpoints.setdefault(c.object_id, []).append(c.citation_detail)
    direct_event_ids = cit_event_ids
    extra_event_ids = (disputed_event_ids | notes_event_ids) - direct_event_ids

    all_events_qs = access.filter_events(
        TimelineEvent.objects.filter(
            pk__in=(direct_event_ids | extra_event_ids)
        ).select_related(
            'location'
        ).prefetch_related('citations__source', 'disputed_facts__source', 'sourced_notes__source')
    ).order_by('start_date_jdn', 'title')

    chronology = []
    corroborated_count = 0
    disputed_claims_count = 0

    for ev in all_events_qs:
        # Collect all other sources citing this event (excluding self and child excerpts)
        other_sources = {}
        ev_cit_source_ids = set()
        for cit in ev.citations.all():
            if cit.source_id:
                ev_cit_source_ids.add(cit.source_id)
                if cit.source_id not in scope_source_ids and access.can_view(cit.source):
                    other_sources[cit.source_id] = cit.source

        this_source_notes = []
        for sn in ev.sourced_notes.all():
            if not access.can_view_note(sn, ev):
                continue
            if sn.source_id in scope_source_ids:
                this_source_notes.append(sn)
            elif sn.source and access.can_view(sn.source):
                other_sources[sn.source.id] = sn.source

        this_source_claims = []
        other_source_disputes = []
        for df in ev.disputed_facts.all():
            if df.source_id in scope_source_ids:
                this_source_claims.append(df)
            else:
                if df.source and not access.can_view(df.source):
                    continue
                other_source_disputes.append(df)

        is_direct = ev.id in direct_event_ids
        if other_sources:
            corroborated_count += 1
        disputed_claims_count += len(this_source_claims)

        ev_source_ids = ev_cit_source_ids | {df.source_id for df in this_source_claims} | {sn.source_id for sn in this_source_notes}
        via_children = []
        seen_child_titles = set()
        for sid in ev_source_ids:
            if sid in descendant_by_id:
                child_title = descendant_by_id[sid].title
                if child_title not in seen_child_titles:
                    seen_child_titles.add(child_title)
                    via_children.append(child_title)
        via_children.sort(key=str.lower)

        ev_pinpoints = list(dict.fromkeys(
            cit_event_pinpoints.get(ev.id, [])
            + [sn.citation_detail for sn in this_source_notes if sn.citation_detail]
            + [df.citation_detail for df in this_source_claims if df.citation_detail]
        ))

        chronology.append({
            'event': ev,
            'start_date_display': format_date_with_precision(
                ev.get_historical_jdn('start_date'),
                ev.start_date_precision,
                ev.start_date_granularity,
            ),
            'is_direct': is_direct,
            'via_children': via_children,
            'pinpoints': ev_pinpoints,
            'this_source_notes': this_source_notes,
            'this_source_claims': this_source_claims,
            'corroborating_sources': sorted(other_sources.values(), key=lambda s: s.title.lower()),
            'other_source_disputes': other_source_disputes,
        })

    # Cited People & Locations
    rel_qs_for_source = PersonRelationship.objects.select_related('from_person', 'to_person').filter(source_id__in=scope_source_ids)
    rel_person_ids = set()
    for rel in rel_qs_for_source:
        if access.can_view(rel.from_person) and access.can_view(rel.to_person):
            rel_person_ids.add(rel.from_person_id)
            rel_person_ids.add(rel.to_person_id)

    cited_people_qs = access.filter_people(
        Person.objects.filter(
            Q(pk__in=[df.object_id for df in disputed_by_this_source if df.content_type_id == person_ct.id]) |
            Q(pk__in=[sn.object_id for sn in notes_by_this_source if sn.content_type_id == person_ct.id]) |
            Q(pk__in=[c.object_id for c in entity_cits_by_this_source if c.content_type_id == person_ct.id]) |
            Q(pk__in=rel_person_ids)
        )
    ).distinct().order_by('name')

    cited_locations_qs = access.filter_locations(
        Location.objects.filter(
            Q(pk__in=[df.object_id for df in disputed_by_this_source if df.content_type_id == loc_ct.id]) |
            Q(pk__in=[sn.object_id for sn in notes_by_this_source if sn.content_type_id == loc_ct.id]) |
            Q(pk__in=[c.object_id for c in entity_cits_by_this_source if c.content_type_id == loc_ct.id])
        )
    ).distinct().order_by('name')

    cited_notes = []
    note_parents = _bulk_resolve_generic_parents(notes_by_this_source)
    for sn in notes_by_this_source:
        parent_info = note_parents.get((sn.content_type_id, sn.object_id))
        if not parent_info:
            continue
        target, _, _ = parent_info
        if not access.can_view_note(sn, target):
            continue
        if sn.content_type_id == event_ct.id:
            entity_type_label = 'Event'
            open_url = f"/?open=event:{target.pk}"
            entity_name = target.title
        elif sn.content_type_id == person_ct.id:
            entity_type_label = 'Person'
            open_url = f"/?open=person:{target.pk}"
            entity_name = target.name
        elif sn.content_type_id == loc_ct.id:
            entity_type_label = 'Location'
            open_url = f"/?open=location:{target.pk}"
            entity_name = target.name
        else:
            continue
        cited_notes.append({
            'note': sn,
            'entity_type_label': entity_type_label,
            'entity_name': entity_name,
            'open_url': open_url,
            'via_child': descendant_by_id[sn.source_id].title if sn.source_id in descendant_by_id else None,
        })

    cited_overlays_qs = access.filter_overlays(
        MapOverlay.objects.select_related('timeline', 'source').filter(source_id__in=scope_source_ids)
    )
    cited_overlays = list(cited_overlays_qs.order_by('map_date_jdn', 'title'))

    cited_annotations_qs = access.filter_annotations(
        MapAnnotation.objects.select_related('timeline', 'overlay', 'source').filter(source_id__in=scope_source_ids)
    )
    cited_annotations = list(cited_annotations_qs.order_by('label', 'id'))

    cited_people = list(cited_people_qs)
    for cp in cited_people:
        cp.citation_pinpoints = list(dict.fromkeys(cit_person_pinpoints.get(cp.id, [])))
    cited_locations = list(cited_locations_qs)
    for cl in cited_locations:
        cl.citation_pinpoints = list(dict.fromkeys(cit_location_pinpoints.get(cl.id, [])))
    orig_jdn = source.get_historical_jdn('original_date')
    original_date_display = format_date_with_precision(
        orig_jdn,
        source.original_date_precision or 'exact',
        source.original_date_granularity or 'day',
    ) if orig_jdn is not None else ''

    can_edit_source = _can_edit_entity(request.user, source)
    all_src_qs = access.filter_sources(Source.objects.select_related('parent')).order_by('title')
    all_sources_list = [{'id': s.id, 'name': str(s)} for s in all_src_qs]
    all_tags_list = [{'id': t.id, 'name': t.name, 'color': t.color} for t in Tag.objects.order_by('name')]
    from .serializers import serialize_attachments
    source_attachments = serialize_attachments(source.attachments, include_private=can_edit_source)
    existing_attachments = [{'id': a.id, 'title': a.title, 'type': a.file_type} for a in Attachment.objects.order_by('title')] if can_edit_source else []

    return render(request, 'timeline/modern/source_detail.html', {
        'source': source,
        'original_date_display': original_date_display,
        'visible_parent': visible_parent,
        'tier_tooltip': SOURCE_TIER_TOOLTIPS.get(source.source_tier, ''),
        'child_sources': direct_children,
        'chronology': chronology,
        'cited_people': cited_people,
        'cited_locations': cited_locations,
        'cited_overlays': cited_overlays,
        'cited_annotations': cited_annotations,
        'cited_notes': cited_notes,
        'can_edit_source': can_edit_source,
        'can_edit_workspace': can_use_workspace_editor(request.user),
        'source_attachments': source_attachments,
        'existing_attachments': existing_attachments,
        'source_tiers': SOURCE_TIER_CHOICES,
        'all_sources_json': json.dumps(all_sources_list),
        'all_tags_json': json.dumps(all_tags_list),
        'stats': {
            'events_count': len(chronology),
            'corroborated_count': corroborated_count,
            'disputed_claims_count': disputed_claims_count,
            'entities_count': len(cited_people) + len(cited_locations),
            'maps_count': len(cited_overlays) + len(cited_annotations),
        },
    })

def get_history(request, model_name, obj_id):
    """
    Read-only revision history endpoint returning field-level diffs across
    HistoricalRecords (Person, Location, TimelineEvent, Source, SourcedNote)
    interleaved with any MergeAuditLog entries involving that entity.
    """
    model_map = {
        'TimelineEvent': (TimelineEvent, 'event'),
        'timelineevent': (TimelineEvent, 'event'),
        'event': (TimelineEvent, 'event'),
        'Person': (Person, 'person'),
        'person': (Person, 'person'),
        'Location': (Location, 'location'),
        'location': (Location, 'location'),
        'Source': (Source, 'source'),
        'source': (Source, 'source'),
        'SourcedNote': (SourcedNote, None),
        'sourcednote': (SourcedNote, None),
        'sourced_note': (SourcedNote, None),
    }
    entry = model_map.get(model_name)
    if not entry:
        return JsonResponse({'error': 'Invalid model'}, status=400)
    ModelClass, merge_entity_type = entry

    if ModelClass is SourcedNote:
        obj = get_object_or_404(SourcedNote.objects.select_related('content_type', 'owner'), pk=obj_id)
        parent = obj.content_object
        if parent is not None and not _can_view_private_record(parent, request.user):
            return JsonResponse({'error': 'Private entity'}, status=403)
        if obj.is_private:
            if not request.user.is_authenticated or not (
                is_global_researcher(request.user)
                or obj.owner_id == request.user.id
                or _can_edit_entity(request.user, obj)
            ):
                return JsonResponse({'error': 'Private sourced note'}, status=403)
    else:
        obj = get_object_or_404(ModelClass, pk=obj_id)
        if not _can_view_private_record(obj, request.user):
            return JsonResponse({'error': 'Private entity'}, status=403)

    include_private_fields = _can_edit_entity(request.user, obj)
    private_history_fields = {'researcher_notes', 'needs_research', 'is_private'}
    history_type_map = {'+': 'create', '~': 'update', '-': 'delete'}

    history_records = obj.history.select_related('history_user').all()

    history_data = []
    previous_record = None

    # Iterate oldest -> newest to compute forward field-level diffs
    for record in reversed(list(history_records)):
        if ModelClass is SourcedNote and not include_private_fields and getattr(record, 'is_private', False):
            previous_record = record
            continue

        changes = []
        if previous_record:
            diff = record.diff_against(previous_record)
            for change in diff.changes:
                if not include_private_fields and change.field in private_history_fields:
                    continue
                changes.append({
                    'field': change.field,
                    'old': '' if change.old is None else str(change.old),
                    'new': '' if change.new is None else str(change.new),
                })
        else:
            changes.append({'field': 'All', 'old': '', 'new': 'Created'})

        iso_ts = record.history_date.isoformat()
        history_data.append({
            'history_id': record.history_id,
            'date': iso_ts,
            'timestamp': iso_ts,
            'user': record.history_user.username if record.history_user else 'System',
            'type': record.get_history_type_display(),
            'change_type': history_type_map.get(record.history_type, 'update'),
            'changes': changes,
        })
        previous_record = record

    if merge_entity_type:
        merge_logs = (
            MergeAuditLog.objects.select_related('merged_by')
            .filter(entity_type=merge_entity_type)
            .filter(Q(survivor_id=obj.pk) | Q(absorbed_id=obj.pk))
        )
        for log in merge_logs:
            iso_ts = log.merged_at.isoformat()
            summary = log.summary or {}
            summary_parts = [f"{k}: {v}" for k, v in summary.items() if v]
            changes = [{
                'field': 'merged_record',
                'old': f"{log.absorbed_label} (#{log.absorbed_id})",
                'new': f"{log.survivor_label} (#{log.survivor_id})",
            }]
            if summary_parts:
                changes.append({
                    'field': 'merge_summary',
                    'old': '',
                    'new': ', '.join(summary_parts),
                })
            history_data.append({
                'history_id': f'merge-{log.id}',
                'date': iso_ts,
                'timestamp': iso_ts,
                'user': log.merged_by.username if log.merged_by else 'System',
                'type': 'Merged',
                'change_type': 'merge',
                'merge_audit': {
                    'id': log.id,
                    'survivor_id': log.survivor_id,
                    'survivor_label': log.survivor_label,
                    'absorbed_id': log.absorbed_id,
                    'absorbed_label': log.absorbed_label,
                    'summary': summary,
                },
                'changes': changes,
            })

    history_data.sort(key=lambda item: item['date'], reverse=True)
    return JsonResponse({
        'entity_type': model_name,
        'entity_id': obj.pk,
        'history': history_data,
    })



def network_graph_api(request):
    """
    Returns the JSON representation of the entire active timeline
    for vis-network visualization, dynamically respecting user filters.
    """
    nodes = []
    edges = []

    events_qs = _get_filtered_events(request)
    
    person_ids = set()
    location_ids = set()
    source_ids = set()
    story_ids = set()

    # Bulk-fetch StoryEvents upfront to avoid N+1 queries inside the event loop
    access = ViewerAccess(request.user)
    se_by_event = defaultdict(list)
    se_qs = StoryEvent.objects.filter(event__in=events_qs).select_related('story')
    for se in se_qs:
        if se.story and access.can_view(se.story):
            se_by_event[se.event_id].append(se)

    # 1. Events
    for e in events_qs:
        events_node_id = f'event_{e.pk}'
        nodes.append({
            'id': events_node_id,
            'label': e.title,
            'shape': 'dot',
            'color': '#3B82F6', # Blue
            'group': 'event',
            'title': f'Event Element (ID: {e.pk})'
        })
        
        if e.location and access.can_view(e.location):
            location_ids.add(e.location.pk)
            edges.append({'from': events_node_id, 'to': f'location_{e.location.pk}', 'label': 'occurred at'})
        
        for p in e.people.all():
            if access.can_view(p):
                person_ids.add(p.pk)
                edges.append({'from': f'person_{p.pk}', 'to': events_node_id, 'label': 'participated in'})
            
        for cit in e.citations.all():
            if not cit.source_id or not access.can_view(cit.source):
                continue
            source_ids.add(cit.source_id)
            edges.append({'from': events_node_id, 'to': f'source_{cit.source_id}', 'label': f'{cit.field_name} sourced'})

        for se in se_by_event[e.pk]:
            story_ids.add(se.story_id)
            edges.append({'from': events_node_id, 'to': f'story_{se.story_id}', 'label': 'part of story'})

    # 2. People
    people = access.filter_people(
        Person.objects.filter(pk__in=person_ids).prefetch_related(
            'citations__source', 'relationships_from__to_person', 'relationships_from__source'
        )
    )
    people_list = list(people)
    visible_person_ids = {p.pk for p in people_list}
    seen_symmetric_rel_edges = set()
    visible_rels = []
    for p in people_list:
        person_node_id = f'person_{p.pk}'
        nodes.append({
            'id': person_node_id,
            'label': p.name,
            'shape': 'icon',
            'icon': {'face': '"Font Awesome 6 Free"', 'code': '\uf007', 'weight': 900, 'color': '#10B981'}, # Green User
            'group': 'person',
            'title': f'Person Entity (ID: {p.pk})'
        })
        
        if p.birth_location and access.can_view(p.birth_location):
            location_ids.add(p.birth_location.pk)
            edges.append({'from': person_node_id, 'to': f'location_{p.birth_location.pk}', 'label': 'born at'})
        if p.death_location and access.can_view(p.death_location):
            location_ids.add(p.death_location.pk)
            edges.append({'from': person_node_id, 'to': f'location_{p.death_location.pk}', 'label': 'died at'})
            
        for cit in p.citations.all():
            if not cit.source_id or not access.can_view(cit.source):
                continue
            source_ids.add(cit.source_id)
            edges.append({'from': person_node_id, 'to': f'source_{cit.source_id}', 'label': f'{cit.field_name} sourced'})
             
        for rel in p.relationships_from.all():
            if rel.to_person_id in visible_person_ids:
                visible_rels.append((p, rel))

    for p, rel in sorted(visible_rels, key=lambda pair: pair[1].id):
        person_node_id = f'person_{p.pk}'
        rtype = rel.relationship_type
        if rtype == PersonRelationship.get_inverse_type(rtype):
            sym_key = (min(p.pk, rel.to_person_id), max(p.pk, rel.to_person_id), rtype)
            if sym_key in seen_symmetric_rel_edges:
                continue
            seen_symmetric_rel_edges.add(sym_key)
        rlabel = rel.get_relationship_type_display()
        tip_parts = [f"{p.name} — {rlabel} — {rel.to_person.name}"]
        if rel.start_date or rel.end_date:
            s_str = format_date_with_precision(rel.start_date, rel.start_date_precision or 'exact', rel.start_date_granularity or 'day') if rel.start_date else '?'
            e_str = format_date_with_precision(rel.end_date, rel.end_date_precision or 'exact', rel.end_date_granularity or 'day') if rel.end_date else 'present'
            tip_parts.append(f"{s_str} – {e_str}")
        if rel.notes:
            tip_parts.append(rel.notes)
        if rel.source and access.can_view(rel.source):
            tip_parts.append(f"Source: {rel.source.title}")

        edge = {
            'from': person_node_id,
            'to': f'person_{rel.to_person_id}',
            'label': rlabel,
            'title': ' | '.join(tip_parts),
        }
        if rtype in PersonRelationship.FAMILIAL_TYPES:
            edge['color'] = {'color': '#10b981', 'highlight': '#059669'}
            if rtype in ('spouse', 'sibling', 'relative'):
                edge['arrows'] = ''
        elif rtype == 'romantic_partner':
            edge['color'] = {'color': '#db2777', 'highlight': '#be185d'}
            edge['arrows'] = ''
        elif rtype == 'rival':
            edge['color'] = {'color': '#e11d48', 'highlight': '#be123c'}
            edge['dashes'] = True
            edge['arrows'] = ''
        elif rtype in ('friend', 'business_partner', 'ally', 'colleague', 'associate', 'witness'):
            edge['color'] = {'color': '#2563eb', 'highlight': '#1d4ed8'}
            edge['dashes'] = [6, 4]
            edge['arrows'] = ''
        elif rtype in ('employer', 'employee', 'commanding_officer', 'subordinate', 'mentor', 'student', 'attorney', 'client'):
            edge['color'] = {'color': '#7c3aed', 'highlight': '#6d28d9'}
        else:
            edge['color'] = {'color': '#64748b', 'highlight': '#475569'}
            edge['dashes'] = [3, 3]
            edge['arrows'] = ''
        edges.append(edge)

    # 3. Locations
    locations = access.filter_locations(
        Location.objects.filter(pk__in=location_ids).select_related('parent').prefetch_related('citations__source')
    )
    for loc in locations:
        loc_node_id = f'location_{loc.pk}'
        nodes.append({
            'id': loc_node_id,
            'label': loc.name,
            'shape': 'icon',
            'icon': {'face': '"Font Awesome 6 Free"', 'code': '\uf3c5', 'weight': 900, 'color': '#F59E0B'}, # Yellow Map Marker
            'group': 'location',
            'title': f'Location Node (ID: {loc.pk})'
        })
        
        if loc.parent:
            if loc.parent.pk in location_ids:
                edges.append({'from': loc_node_id, 'to': f'location_{loc.parent.pk}', 'label': 'part of'})
        
        for cit in loc.citations.all():
            if not cit.source_id or not access.can_view(cit.source):
                continue
            source_ids.add(cit.source_id)
            edges.append({'from': loc_node_id, 'to': f'source_{cit.source_id}', 'label': f'{cit.field_name} sourced'})

    # 4. Stories
    stories = access.filter_stories(Story.objects.filter(pk__in=story_ids).prefetch_related('tags'))
    for s in stories:
        story_node_id = f'story_{s.pk}'
        nodes.append({
            'id': story_node_id,
            'label': s.title,
            'shape': 'icon',
            'icon': {'face': '"Font Awesome 6 Free"', 'code': '\uf02d', 'weight': 900, 'color': s.color or '#8B5CF6'}, # Purple Book
            'group': 'story',
            'title': f'Story Narrative (ID: {s.pk})'
        })
        
        for tag in s.tags.all():
            # Optional: link stories to tags if we want to show that in the graph
            pass

    # 5. Sources
    sources = access.filter_sources(Source.objects.filter(pk__in=source_ids).select_related('parent'))
    for src in sources:
        src_node_id = f'source_{src.pk}'
        nodes.append({
            'id': src_node_id,
            'label': src.title,
            'shape': 'icon',
            'icon': {'face': '"Font Awesome 6 Free"', 'code': '\uf02d', 'weight': 900, 'color': '#6B7280'}, # Gray Book
            'group': 'source',
            'title': f'Citation Source (ID: {src.pk})'
        })
        
        if src.parent:
            if src.parent.pk in source_ids:
                edges.append({'from': src_node_id, 'to': f'source_{src.parent.pk}', 'label': 'contained in'})

    valid_node_ids = {n['id'] for n in nodes}
    edges = [e for e in edges if e['from'] in valid_node_ids and e['to'] in valid_node_ids]

    return JsonResponse({'nodes': nodes, 'edges': edges})

import json

@user_passes_test(lambda u: u.is_superuser)
def backup_all_json(request):
    """
    Exports a high-fidelity 'Deep Archive' including ALL objects in the database.
    Ensures 100% field parity for instance-to-instance migration.
    """
    from .serializers import (
        serialize_event, serialize_location, serialize_person, 
        serialize_story, serialize_source, serialize_timeline,
        serialize_person_relationship, serialize_tags, serialize_merge_audit_log
    )
    
    sources_cache = {}
    
    # 1. Timelines
    timelines = [
        serialize_timeline(tl, include_private=True, request_user=request.user)
        for tl in Timeline.objects.prefetch_related('sourced_notes__source', 'sourced_notes__disputes__source').all()
    ]
    
    # 2. People & Relationships
    people = [serialize_person(p, sources_cache, include_private=True) for p in Person.objects.prefetch_related('aliases', 'sourced_notes__source', 'sourced_notes__disputes__source', 'disputed_facts__disputed_note', 'citations__source').all()]
    relationships = [
        serialize_person_relationship(r)
        for r in PersonRelationship.objects.select_related('from_person', 'to_person', 'source').all()
    ]
    
    # 3. Locations
    locations = [serialize_location(l, sources_cache, include_private=True) for l in Location.objects.prefetch_related('sourced_notes__source', 'sourced_notes__disputes__source', 'disputed_facts__disputed_note', 'citations__source').all()]
    
    # 4. Stories & StoryEvents
    stories = [serialize_story(s, request_user=request.user, include_private=True, sources_cache=sources_cache) for s in Story.objects.prefetch_related('sourced_notes__source', 'sourced_notes__disputes__source').all()]
    
    # 5. Events - fully populated
    events = []
    # Bulk-fetch StoryEvents for grouping
    from collections import defaultdict
    story_events_by_event = defaultdict(list)
    for se in StoryEvent.objects.all().select_related('story'):
        if se.event_id:
            story_events_by_event[se.event_id].append(se)

    for e in TimelineEvent.objects.all().prefetch_related('timelines', 'people', 'participants__person__aliases', 'participants__source', 'location__aliases', 'end_location__aliases', 'tags', 'attachments', 'additional_images', 'sourced_notes__source', 'sourced_notes__disputes__source', 'disputed_facts__disputed_note', 'citations__source'):
        item = serialize_event(e, sources_cache=sources_cache, request_user=request.user, include_private=True)
        for se in story_events_by_event[e.id]:
            item['stories'].append({
                'title': se.story.title,
                'sequence': se.sequence
            })
        events.append(item)

    # 6. Tags & Final Sources
    tags = serialize_tags(Tag.objects.all())
    # Note: serialize_source might have populated sources_cache while serializing other objects
    # We ensure we have every single source regardless
    for s in Source.objects.prefetch_related('sourced_notes__source', 'sourced_notes__disputes__source').all():
        serialize_source(s, sources_cache, include_private=True, request_user=request.user)

    export_payload = {
        'version': '4.0',
        'type': 'deep-archive',
        'export_date': datetime.now().isoformat(),
        'entities': {
            'tags': tags,
            'sources': list(sources_cache.values()),
            'locations': locations,
            'people': people,
            'relationships': relationships,
            'timelines': timelines,
            'stories': stories,
            'events': events,
            'merge_audit_logs': [
                serialize_merge_audit_log(m)
                for m in MergeAuditLog.objects.select_related('merged_by').all()
            ],
        }
    }
    
    response = HttpResponse(json.dumps(export_payload, indent=2), content_type='application/json')
    response['Content-Disposition'] = f'attachment; filename="timewrit_full_backup_{datetime.now().strftime("%Y%m%d_%H%M")}.json"'
    return response

def export_json(request):
    """
    Exports the filtered timeline events (Public only if logged out)
    for portability.
    """
    access = ViewerAccess(request.user)
    events = _get_filtered_events(request)
    sources_cache = {}
    
    serialized_events = []
    
    from collections import defaultdict
    story_events_by_event = defaultdict(list)
    for se in StoryEvent.objects.filter(event__in=events).select_related('story'):
        if se.story and access.can_view(se.story):
            story_events_by_event[se.event_id].append(se)

    for e in events:
        # include_private=False ensuring public portability
        item = serialize_event(e, sources_cache=sources_cache, request_user=request.user, include_private=False)
        for se in story_events_by_event[e.id]:
            story = se.story
            item['stories'].append({
                'id': story.id,
                'title': story.title,
                'color': story.color,
                'sequence': se.sequence
            })
        serialized_events.append(item)
    
    export_payload = {
        'version': '2.0',
        'type': 'portable-export',
        'export_date': datetime.now().isoformat(),
        'events': serialized_events,
        'sources': list(sources_cache.values()),
    }
    
    response = HttpResponse(json.dumps(export_payload, indent=2), content_type='application/json')
    response['Content-Disposition'] = 'attachment; filename="timeline_portable.json"'
    return response


def export_full_json(request):
    """
    Authoritative Full-Fidelity JSON Export (schema_version "2.0").
    Supports ?timeline_ids=1,2 (or repeated ?timeline_ids=1 / ?timeline=1)
    or exports the full accessible workspace if omitted.
    """
    from .interchange import serialize_workspace_bundle_bytes

    raw_ids = request.GET.getlist('timeline_ids') or request.GET.getlist('timeline')
    compact = request.GET.get('compact') in ('1', 'true', 'yes')
    try:
        payload_bytes = serialize_workspace_bundle_bytes(
            user=request.user,
            timeline_ids=raw_ids,
            compact=compact,
        )
    except Exception as exc:
        logger.exception("Full JSON export failed for user=%s timeline_ids=%s", getattr(request.user, 'pk', None), raw_ids)
        return JsonResponse({'error': f'JSON export failed: {exc}'}, status=500)

    response = HttpResponse(payload_bytes, content_type='application/json; charset=utf-8')
    response['Content-Length'] = str(len(payload_bytes))
    response['Content-Disposition'] = (
        f'attachment; filename="timewrit_export_v2_{datetime.now().strftime("%Y%m%d_%H%M")}.json"'
    )
    response['Cache-Control'] = 'no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def import_full_json(request):
    """
    Dry-run validation and atomic commit endpoint for schema_version "2.0" JSON bundles.
    """
    from .importers.json_importer import JsonEventImporter

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    MAX_JSON_IMPORT_BYTES = 10 * 1024 * 1024
    mode = (request.GET.get('mode') or request.POST.get('mode') or '').strip().lower()
    raw_bundle = None

    uploaded = request.FILES.get('file')
    if uploaded is not None:
        if uploaded.size is not None and uploaded.size > MAX_JSON_IMPORT_BYTES:
            return JsonResponse(
                {'ok': False, 'errors': ['JSON upload exceeds 10 MB limit.'], 'warnings': [], 'summary': {}},
                status=400,
            )
        try:
            raw_bundle = json.loads(uploaded.read().decode('utf-8'))
        except Exception as exc:
            return JsonResponse({'ok': False, 'errors': [f'Invalid JSON file: {exc}'], 'warnings': [], 'summary': {}}, status=400)
    else:
        if len(request.body or b'') > MAX_JSON_IMPORT_BYTES:
            return JsonResponse(
                {'ok': False, 'errors': ['JSON upload exceeds 10 MB limit.'], 'warnings': [], 'summary': {}},
                status=400,
            )
        try:
            body = json.loads(request.body.decode('utf-8') or '{}')
        except Exception as exc:
            return JsonResponse({'ok': False, 'errors': [f'Invalid JSON body: {exc}'], 'warnings': [], 'summary': {}}, status=400)
        if isinstance(body, dict) and 'bundle' in body and 'schema_version' not in body:
            if not mode:
                mode = str(body.get('mode') or '').strip().lower()
            raw_bundle = body.get('bundle')
        else:
            raw_bundle = body

    if not mode:
        mode = 'dry_run'

    importer = JsonEventImporter(user=request.user)
    result = importer.import_bundle(raw_bundle, mode=mode)
    if mode == 'commit' and result.get('ok'):
        from django.core.cache import cache
        cache.clear()
    status_code = 200 if result.get('ok') else 400
    return JsonResponse(result, status=status_code)


def export_csv(request):
    """
    Flat tabular CSV export for filtered events with Batch 1 parity
    (start_time, end_time, day_order, is_era_band, end_location, participant_roles,
    and BCE ISO dates like '-0043-03-15').
    """
    import csv
    import io

    events = _get_filtered_events(request)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        'title',
        'description',
        'start_date',
        'start_time',
        'end_date',
        'end_time',
        'day_order',
        'is_era_band',
        'location',
        'end_location',
        'people',
        'participant_roles',
        'timelines',
        'link',
        'sources',
    ])

    for ev in events:
        vis_people = []
        role_parts = []
        for ep in ev.participants.all():
            if not _can_view_private_record(ep.person, request.user):
                continue
            vis_people.append(ep.person.name)
            if ep.role:
                role_parts.append(f"{ep.person.name}:{ep.role}")
            else:
                role_parts.append(ep.person.name)

        vis_sources = []
        seen_src_ids = set()
        for cit in ev.citations.all():
            if cit.source_id in seen_src_ids:
                continue
            if not _can_view_private_record(cit.source, request.user):
                continue
            seen_src_ids.add(cit.source_id)
            vis_sources.append(cit.source.title)

        loc_name = ev.location.name if (ev.location and _can_view_private_record(ev.location, request.user)) else ''
        end_loc_name = ev.end_location.name if (ev.end_location and _can_view_private_record(ev.end_location, request.user)) else ''
        tl_names = [tl.name for tl in ev.timelines.all() if _can_view_private_record(tl, request.user)]

        writer.writerow([
            ev.title,
            ev.description or '',
            ev.get_historical_iso('start_date') or '',
            ev.start_time.strftime('%H:%M:%S') if ev.start_time else '',
            ev.get_historical_iso('end_date') or '',
            ev.end_time.strftime('%H:%M:%S') if ev.end_time else '',
            '' if ev.day_order is None else str(ev.day_order),
            'true' if ev.is_era_band else 'false',
            loc_name,
            end_loc_name,
            ', '.join(vis_people),
            '; '.join(role_parts),
            ', '.join(tl_names),
            ev.link or '',
            ', '.join(vis_sources),
        ])

    response = HttpResponse(buf.getvalue(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = (
        f'attachment; filename="timewrit_events_{datetime.now().strftime("%Y%m%d_%H%M")}.csv"'
    )
    return response

@login_required
def export_gedcom(request):
    """
    Exports the People and their Relationships into a basic GEDCOM format.
    Ensures families (spouses/children) are correctly linked via FAM records.
    """
    from datetime import datetime
    from collections import defaultdict
    
    timeline_ids = request.GET.getlist('timeline')
    people_qs = Person.objects.filter(owner=request.user)
    if timeline_ids:
        expanded_tl_ids = _get_expanded_timelines(timeline_ids)
        people_qs = people_qs.filter(events__timelines__id__in=expanded_tl_ids).distinct()
    
    # Internal maps for building FAM records
    # family_id -> {husb: id, wife: id, children: [ids]}
    families = {}
    next_fam_id = 1
    
    # person_id -> [family_ids where spouse]
    person_fams_s = defaultdict(list)
    # person_id -> family_id where child
    person_fam_c = {}
    
    people_ids = list(people_qs.values_list('id', flat=True))
    all_rels = PersonRelationship.objects.filter(
        models.Q(from_person_id__in=people_ids) | models.Q(to_person_id__in=people_ids)
    )
    
    # helper for finding/creating a family for a couple
    def get_couple_fam(h_id, w_id):
        nonlocal next_fam_id
        for fid, data in families.items():
            if (data['husb'] == h_id and data['wife'] == w_id) or \
               (data['husb'] == w_id and data['wife'] == h_id):
                return fid
        fid = next_fam_id
        next_fam_id += 1
        families[fid] = {'husb': h_id, 'wife': w_id, 'children': []}
        if h_id: person_fams_s[h_id].append(fid)
        if w_id: person_fams_s[w_id].append(fid)
        return fid

    # 1. Process Spouse relationships
    for rel in all_rels.filter(relationship_type='spouse'):
        get_couple_fam(rel.from_person_id, rel.to_person_id)
        
    # 2. Process Parent & Child relationships (handle both storage directions)
    # Group children by parents
    child_to_parents = defaultdict(set)
    for rel in all_rels.filter(relationship_type='parent'):
        child_to_parents[rel.to_person_id].add(rel.from_person_id)
    for rel in all_rels.filter(relationship_type='child'):
        child_to_parents[rel.from_person_id].add(rel.to_person_id)
        
    for c_id, parents in child_to_parents.items():
        parents = list(parents)
        if len(parents) >= 2:
            fid = get_couple_fam(parents[0], parents[1])
        elif len(parents) == 1:
            fid = get_couple_fam(parents[0], None)
        else:
            continue
        
        if c_id not in families[fid]['children']:
            families[fid]['children'].append(c_id)
        person_fam_c[c_id] = fid

    lines = []
    lines.append("0 HEAD")
    lines.append("1 SOUR TimeWrit")
    lines.append(f"1 DATE {datetime.now().strftime('%d %b %Y').upper()}")
    lines.append("1 GEDC")
    lines.append("2 VERS 5.5.1")
    lines.append("2 FORM LINEAGE_LINKED")
    lines.append("1 CHAR UTF-8")
    
    # INDI records
    for p in people_qs:
        lines.append(f"0 @I{p.id}@ INDI")
        # Name
        name_parts = p.name.split(' ')
        if len(name_parts) > 1:
            surname = name_parts[-1]
            given = " ".join(name_parts[:-1])
            lines.append(f"1 NAME {given} /{surname}/")
        else:
            lines.append(f"1 NAME {p.name}")
        
        # Gender mapping
        sex = 'U'
        if p.gender == 'male': sex = 'M'
        elif p.gender == 'female': sex = 'F'
        elif p.gender in ['non-binary', 'intersex']: sex = 'X'
        lines.append(f"1 SEX {sex}")
        b_jdn = p.get_historical_jdn('birth_date')
        if b_jdn is not None:
            lines.append("1 BIRT")
            lines.append(f"2 DATE {format_date_with_precision(b_jdn, p.birth_date_precision or 'exact', p.birth_date_granularity or 'day')}")
            if p.birth_location:
                lines.append(f"2 PLAC {p.birth_location.name}")
        d_jdn = p.get_historical_jdn('death_date')
        if d_jdn is not None:
            lines.append("1 DEAT")
            lines.append(f"2 DATE {format_date_with_precision(d_jdn, p.death_date_precision or 'exact', p.death_date_granularity or 'day')}")
            if p.death_location:
                lines.append(f"2 PLAC {p.death_location.name}")
        
        # Family pointers
        if p.id in person_fam_c:
            lines.append(f"1 FAMC @F{person_fam_c[p.id]}@")
        for fid in person_fams_s[p.id]:
            lines.append(f"1 FAMS @F{fid}@")
            
    # FAM records
    for fid, data in families.items():
        lines.append(f"0 @F{fid}@ FAM")
        if data['husb']:
            lines.append(f"1 HUSB @I{data['husb']}@")
        if data['wife']:
            lines.append(f"1 WIFE @I{data['wife']}@")
        for c_id in data['children']:
            lines.append(f"1 CHIL @I{c_id}@")
        
    lines.append("0 TRLR")
    
    response = HttpResponse("\n".join(lines), content_type='text/plain')
    response['Content-Disposition'] = 'attachment; filename="family_tree.ged"'
    return response

class PDFReport(FPDF):
    def __init__(self, orientation='P', font_family='Serif', *args, **kwargs):
        super().__init__(orientation=orientation, *args, **kwargs)
        self.font_name = 'Times' if font_family == 'Serif' else 'Helvetica'
        self.set_auto_page_break(auto=True, margin=15)
        self.add_page()
        
    def header(self):
        # Premium feel: thin blue line at the top
        self.set_draw_color(59, 130, 246) # Blue-600
        self.set_line_width(0.5)
        self.line(10, 10, self.w - 10, 10)
        
        self.set_font(self.font_name, 'I', 8)
        self.set_text_color(128)
        self.cell(0, 10, 'TimeWrit Research Report', align='R', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(5)

    def footer(self):
        self.set_y(-15)
        self.set_font(self.font_name, 'I', 8)
        self.set_text_color(128)
        self.cell(0, 10, f'Page {self.page_no()}/{{nb}}', align='C', new_x=XPos.RIGHT, new_y=YPos.TOP)

    def chapter_title(self, title):
        self.set_font(self.font_name, 'B', 16)
        self.set_text_color(30, 41, 59) # Slate-800
        self.cell(0, 10, title, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='L')
        self.set_font(self.font_name, '', 10) # Reset
        self.ln(5)

    def section_title(self, title):
        self.set_font(self.font_name, 'B', 12)
        self.set_text_color(51, 65, 85) # Slate-700
        # Explicitly reset X and use epw (effective page width)
        self.set_x(self.l_margin)
        self.multi_cell(self.epw, 8, title, align='L', new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_font(self.font_name, '', 10) # Immediate reset

    def body_text(self, text, indent=False):
        text = self.s(text)
        self.set_font(self.font_name, '', 10)
        self.set_text_color(71, 85, 105) # Slate-600
        self.set_x(self.l_margin)
        if indent:
            self.set_x(self.l_margin + 5)
            self.multi_cell(self.epw - 5, 5, text, markdown=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        else:
            self.multi_cell(self.epw, 5, text, markdown=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_font(self.font_name, '', 10) # Explicit reset after markdown block
        self.ln(2)

    def s(self, text):
        """Sanitize text for Latin-1 encoding used by core PDF fonts."""
        if not text: return ""
        # Strip superscript tags for clean PDF output
        text = text.replace('<sup>', '').replace('</sup>', '')
        mapping = {
            '\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"',
            '\u2014': '-', '\u2013': '-', '\u2026': '...', '\u00a0': ' ',
        }
        for char, repl in mapping.items():
            text = text.replace(char, repl)
        return text.encode('latin-1', 'replace').decode('latin-1')

def _load_image_stream(image_field):
    """
    Loads an ImageField into an in-memory BytesIO stream so fpdf2 works
    consistently with both local FileSystemStorage and GoogleCloudStorage.
    """
    if not image_field:
        return None
    with image_field.open('rb') as f:
        buf = io.BytesIO(f.read())
    buf.seek(0)
    return buf


def export_pdf(request):
    """
    Generates a professional PDF report using fpdf2, respecting filters and
    user-selected configuration, including competing accounts and tiered bibliography.
    """
    access = ViewerAccess(request.user)
    cal_cfg = _get_active_calendar_config_for_request(request)
    events = _get_filtered_events(request)
    events_list = list(events)
    event_ids = [e.id for e in events_list]

    # Configuration from request
    orientation = request.GET.get('orientation', 'P') # 'P' or 'L'
    font_family = request.GET.get('font_family', 'Serif')
    show_sections = request.GET.getlist('sections') # ['timeline', 'people', 'stories', 'bibliography']

    # If no sections selected via GET (e.g. direct link), default to all
    if not show_sections:
        show_sections = ['timeline', 'people', 'stories', 'bibliography']

    pdf = PDFReport(orientation=orientation, font_family=font_family)
    pdf.alias_nb_pages()

    # Title Page / Report Header
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pdf.set_font(pdf.font_name, 'B', 24)
    pdf.set_text_color(30, 41, 59)
    pdf.cell(0, 20, 'Timeline Report', 0, 1, 'C')
    pdf.set_font(pdf.font_name, 'I', 10)
    pdf.cell(0, 10, f'Generated on {now}', 0, 1, 'C')
    pdf.ln(10)

    tracker = SourceTracker(access=access)
    base_right_margin = pdf.r_margin

    if 'timeline' in show_sections:
        pdf.chapter_title('Timeline Events')
        if not events_list:
            pdf.body_text("No events found matching the selected filters.")
        else:
            event_disputes = _disputed_facts_by_entity(TimelineEvent, event_ids, access=access)
            for event in events_list:
                # Individual Event Block
                s_jdn = event.get_historical_jdn('start_date')
                e_jdn = event.get_historical_jdn('end_date')
                date_label = format_date_with_precision(s_jdn, event.start_date_precision or 'exact', event.start_date_granularity or 'day', calendar_config=cal_cfg)
                date_label += tracker.multi_ref(_field_citation_sources(event, 'start_date'))
                if e_jdn is not None:
                    end_label = format_date_with_precision(e_jdn, event.end_date_precision or 'exact', event.end_date_granularity or 'day', calendar_config=cal_cfg)
                    end_label += tracker.multi_ref(_field_citation_sources(event, 'end_date'))
                    date_label += f" — {end_label}"

                # Check for image to determine layout
                has_image = bool(event.image)

                # Image Height Check: 34mm height (15% reduction)
                # Ensure we don't start it near the bottom
                if has_image and pdf.get_y() > pdf.h - 50:
                    pdf.add_page()

                start_y = pdf.get_y()
                start_page = pdf.page_no()

                # Ensure we start at the left margin to avoid carrying over X from previous event
                pdf.set_x(pdf.l_margin)

                if has_image:
                    pdf.set_right_margin(base_right_margin + 40) # Leave room for image (34mm + padding)

                # Header: Date | Title
                pdf.section_title(pdf.s(f"{date_label} | {event.title}"))

                # Metadata
                ev_loc = event.location if access.can_view(event.location) else None
                ev_end_loc = event.end_location if access.can_view(event.end_location) else None
                if ev_loc or ev_end_loc:
                    loc_str = ""
                    if ev_loc:
                        loc_str += f"{ev_loc}{tracker.multi_ref(_field_citation_sources(event, 'location'))}"
                    if ev_end_loc:
                        if loc_str:
                            loc_str += f" -> {ev_end_loc}{tracker.multi_ref(_field_citation_sources(event, 'end_location'))}"
                        else:
                            loc_str += f"To {ev_end_loc}{tracker.multi_ref(_field_citation_sources(event, 'end_location'))}"

                    pdf.set_font(pdf.font_name, 'B', 9)
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 5, pdf.s(f"Location: {loc_str}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                people_involved = [p for p in event.people.all() if access.can_view(p)]
                if people_involved:
                    names = ", ".join([p.name for p in people_involved])
                    pdf.set_font(pdf.font_name, 'B', 9)
                    # Use explicit reset and width for safety
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 5, pdf.s(f"Involved: {names}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                # Description & Competing Accounts
                desc_sources = tracker.multi_ref(_field_citation_sources(event, 'description'))
                pdf.ln(2)
                pdf.body_text(f"{event.description}{desc_sources}", indent=True)
                _render_disputes_pdf(pdf, event_disputes.get(event.id), tracker)

                # Place Image at the TOP of the block (aligned with title)
                if has_image:
                    try:
                        img_stream = _load_image_stream(event.image)
                        if img_stream:
                            current_y = pdf.get_y()
                            current_page = pdf.page_no()

                            # Go back to start page and pos to place image
                            if current_page == start_page:
                                pdf.image(img_stream, x=pdf.w - 44, y=start_y, w=34)
                                # Ensure next content starts after the image OR the text, whichever is lower
                                # Add 5mm buffer
                                pdf.set_y(max(current_y, start_y + 34) + 5)
                            else:
                                # Page break happened; placing image at start_y might overlap old page content.
                                pdf.image(img_stream, w=34)
                    except Exception:
                        pass

                    # Reset margin explicitly
                    pdf.set_right_margin(base_right_margin)

                pdf.ln(5)

    if 'people' in show_sections:
        all_people = access.filter_people(
            Person.objects.filter(events__id__in=event_ids)
            .select_related('birth_location', 'death_location')
            .prefetch_related('citations__source')
        ).distinct().order_by('name') if event_ids else Person.objects.none()
        people_list = list(all_people)
        person_ids = [p.id for p in people_list]
        if people_list:
            people_by_id = {p.id: p for p in people_list}
            person_disputes = _disputed_facts_by_entity(Person, person_ids, access=access)
            person_notes = _sourced_notes_by_entity(Person, person_ids, access=access, parents_by_id=people_by_id)
            relationship_cache = {'from': defaultdict(list), 'to': defaultdict(list)}
            for r in PersonRelationship.objects.filter(
                Q(from_person_id__in=person_ids) | Q(to_person_id__in=person_ids)
            ).select_related('from_person', 'to_person', 'source'):
                relationship_cache['from'][r.from_person_id].append(r)
                relationship_cache['to'][r.to_person_id].append(r)
            pdf.add_page()
            pdf.chapter_title('People Appendix')
            for person in people_list:
                name_display = person.name
                if person.disambiguation:
                    name_display += f" ({person.disambiguation})"

                # Image layout check
                has_image = bool(person.image)

                if has_image and pdf.get_y() > pdf.h - 50:
                    pdf.add_page()

                start_y = pdf.get_y()
                start_page = pdf.page_no()

                # Ensure we start at the left margin to avoid carrying over X from previous person
                pdf.set_x(pdf.l_margin)

                if has_image:
                    pdf.set_right_margin(base_right_margin + 40)

                pdf.section_title(pdf.s(name_display))

                if person.gender != 'unknown':
                    pdf.set_font(pdf.font_name, 'B', 9)
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 5, pdf.s(f"Gender: {person.get_gender_display()}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                # Life dates
                b_jdn = person.get_historical_jdn('birth_date')
                if b_jdn is not None:
                    date = format_date_with_precision(b_jdn, person.birth_date_precision or 'exact', person.birth_date_granularity or 'day', calendar_config=cal_cfg)
                    date += tracker.multi_ref(_field_citation_sources(person, 'birth_date'))
                    b_loc = person.birth_location if access.can_view(person.birth_location) else None
                    loc_source = tracker.multi_ref(_field_citation_sources(person, 'birth_location')) if b_loc else ""
                    loc = f" in {b_loc}{loc_source}" if b_loc else ""
                    pdf.set_font(pdf.font_name, 'B', 9)
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 5, pdf.s(f"Birth: {date}{loc}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                d_jdn = person.get_historical_jdn('death_date')
                if d_jdn is not None:
                    date = format_date_with_precision(d_jdn, person.death_date_precision or 'exact', person.death_date_granularity or 'day', calendar_config=cal_cfg)
                    date += tracker.multi_ref(_field_citation_sources(person, 'death_date'))
                    d_loc = person.death_location if access.can_view(person.death_location) else None
                    loc_source = tracker.multi_ref(_field_citation_sources(person, 'death_location')) if d_loc else ""
                    loc = f" in {d_loc}{loc_source}" if d_loc else ""
                    pdf.set_font(pdf.font_name, 'B', 9)
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 5, pdf.s(f"Death: {date}{loc}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                if person.burial_location:
                    pdf.set_font(pdf.font_name, 'B', 9)
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 5, pdf.s(f"Burial: {person.burial_location}{tracker.multi_ref(_field_citation_sources(person, 'burial_location'))}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                # Relationships
                rels = [
                    r for r in person.get_relationships(relationship_cache=relationship_cache)
                    if access.can_view(r['to_person'])
                ]
                if rels:
                    rel_strings = _format_person_relationships(rels, tracker, calendar_config=cal_cfg)
                    pdf.set_font(pdf.font_name, 'B', 9)
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 5, pdf.s(f"Relationships: {', '.join(rel_strings)}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                if person.description:
                    desc_sources = tracker.multi_ref(_field_citation_sources(person, 'description'))
                    pdf.ln(2)
                    pdf.body_text(f"{person.description}{desc_sources}", indent=True)
                _render_disputes_pdf(pdf, person_disputes.get(person.id), tracker)

                # Place Image at the TOP
                if has_image:
                    try:
                        img_stream = _load_image_stream(person.image)
                        if img_stream:
                            current_y = pdf.get_y()
                            current_page = pdf.page_no()
                            if current_page == start_page:
                                pdf.image(img_stream, x=pdf.w - 44, y=start_y, w=34)
                                # Ensure next block starts after photo + padding
                                pdf.set_y(max(current_y, start_y + 34) + 5)
                            else:
                                pdf.image(img_stream, x=pdf.w - 44, w=34)
                    except Exception:
                        pass
                    pdf.set_right_margin(base_right_margin)

                pdf.ln(5)

        # Location Appendix
        if event_ids:
            all_event_locations = Location.objects.filter(events__id__in=event_ids).distinct()
            all_end_locations = Location.objects.filter(events_ending_here__id__in=event_ids).distinct()
        else:
            all_event_locations = Location.objects.none()
            all_end_locations = Location.objects.none()
        all_birth_locations = Location.objects.filter(births__id__in=person_ids).distinct() if person_ids else Location.objects.none()
        all_death_locations = Location.objects.filter(deaths__id__in=person_ids).distinct() if person_ids else Location.objects.none()
        all_locations = access.filter_locations(
            (all_event_locations | all_end_locations | all_birth_locations | all_death_locations).prefetch_related('citations__source')
        ).distinct().order_by('name')
        locations_list = list(all_locations)

        if locations_list:
            locs_by_id = {l.id: l for l in locations_list}
            loc_disputes = _disputed_facts_by_entity(Location, [l.id for l in locations_list], access=access)
            loc_notes = _sourced_notes_by_entity(Location, [l.id for l in locations_list], access=access, parents_by_id=locs_by_id)
            pdf.add_page()
            pdf.chapter_title('Locations Appendix')
            for loc in locations_list:
                pdf.section_title(pdf.s(loc.name))

                meta = []
                est_jdn = loc.get_historical_jdn('established_date')
                ceased_jdn = loc.get_historical_jdn('ceased_date')
                if est_jdn is not None:
                    meta.append(f"Est: {format_date_with_precision(est_jdn, loc.established_date_precision or 'exact', loc.established_date_granularity or 'day', calendar_config=cal_cfg)}{tracker.multi_ref(_field_citation_sources(loc, 'established_date'))}")
                if ceased_jdn is not None:
                    meta.append(f"Ceased: {format_date_with_precision(ceased_jdn, loc.ceased_date_precision or 'exact', loc.ceased_date_granularity or 'day', calendar_config=cal_cfg)}{tracker.multi_ref(_field_citation_sources(loc, 'ceased_date'))}")
                if loc.coordinates:
                    meta.append(f"Coords: {loc.coordinates}{tracker.multi_ref(_field_citation_sources(loc, 'coordinates'))}")

                if meta:
                    pdf.set_font(pdf.font_name, 'I', 9)
                    pdf.set_x(pdf.l_margin)
                    pdf.multi_cell(pdf.epw, 5, pdf.s(f"{' | '.join(meta)}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                if loc.description:
                    desc_sources = tracker.multi_ref(_field_citation_sources(loc, 'description'))
                    pdf.ln(2)
                    pdf.body_text(f"{loc.description}{desc_sources}", indent=True)
                _render_disputes_pdf(pdf, loc_disputes.get(loc.id), tracker)
                pdf.ln(5)

    if 'stories' in show_sections:
        all_stories_list = list(
            access.filter_stories(
                Story.objects.filter(storyevent__event__id__in=event_ids)
            ).distinct().order_by('title')
        ) if event_ids else []
        if all_stories_list:
            story_events_by_story = defaultdict(list)
            for se in (
                StoryEvent.objects.filter(story_id__in=[s.id for s in all_stories_list])
                .filter(Q(event__id__in=event_ids) | Q(event__isnull=True))
                .select_related('event')
                .order_by('sequence', 'id')
            ):
                story_events_by_story[se.story_id].append(se)

            pdf.add_page()
            pdf.chapter_title('Stories Appendix')
            for story in all_stories_list:
                pdf.section_title(pdf.s(story.title))
                if story.description:
                    pdf.body_text(story.description, indent=True)

                story_events = story_events_by_story.get(story.id, [])

                if story_events:
                    pdf.set_font(pdf.font_name, 'I', 9)
                    pdf.cell(0, 5, "Story Timeline:", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                    for se in story_events:
                        pdf.set_font(pdf.font_name, '', 9)
                        pdf.set_x(pdf.l_margin + 5)
                        if se.event:
                            ev = se.event
                            date = format_date_with_precision(ev.get_historical_jdn('start_date'), ev.start_date_precision or 'exact', ev.start_date_granularity or 'day', calendar_config=cal_cfg)
                            prefix = f"{se.heading} -- " if se.heading else ""
                            pdf.multi_cell(max(20, pdf.epw - 5), 5, pdf.s(f"- {prefix}{date}: {ev.title}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                        else:
                            label = se.heading or "Narrative Interlude"
                            pdf.multi_cell(max(20, pdf.epw - 5), 5, pdf.s(f"- {label}"), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                        if se.narrative:
                            pdf.body_text(se.narrative, indent=True)
                if story.conclusion:
                    pdf.set_font(pdf.font_name, 'B', 9)
                    pdf.set_x(pdf.l_margin)
                    pdf.cell(0, 5, "Conclusion:", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
                    pdf.body_text(story.conclusion, indent=True)
                pdf.ln(8)

    if 'bibliography' in show_sections:
        sources = tracker.bibliography()
        if sources:
            pdf.add_page()
            pdf.chapter_title('Bibliography')
            for idx, source in enumerate(sources, 1):
                pdf.set_font(pdf.font_name, 'B', 10)
                pdf.set_x(pdf.l_margin)

                details = []
                if source.source_tier and source.source_tier != 'unspecified':
                    details.append(source.get_source_tier_display())
                if source.parent and access.can_view(source.parent):
                    details.append(f"in {source.parent.title}")
                if source.author:
                    details.append(f"by {source.author}")
                if source.publication_date:
                    details.append(f"({source.publication_date})")

                source_text = f"{idx}. {source.title}"
                if details:
                    source_text += f" ({', '.join(details)})"

                pdf.multi_cell(pdf.epw, 6, pdf.s(source_text), markdown=False, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

                if source.url:
                    pdf.ln(5)
                    pdf.set_font(pdf.font_name, '', 8)
                    pdf.set_text_color(59, 130, 246)
                    pdf.set_x(pdf.get_x() + 5) # Indent
                    pdf.write(5, pdf.s(f"Link: {source.url}"))
                    pdf.set_text_color(71, 85, 105)
                pdf.ln(8)

    # Output to response
    filename = slugify(f"timeline_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}") + ".pdf"
    
    # Use BytesIO to avoid any encoding corruption during transmission
    buffer = io.BytesIO()
    pdf.output(buffer)
    buffer.seek(0)
    
    return FileResponse(buffer, as_attachment=True, filename=filename)

def _extract_search_snippet(text, query, radius=65):
    """Returns a concise whitespace-normalized excerpt centered around the first match."""
    cleaned = re.sub(r'\s+', ' ', strip_tags(str(text or ''))).strip()
    if not cleaned:
        return ''
    q_low = (query or '').lower()
    idx = cleaned.lower().find(q_low) if q_low else -1
    if idx == -1:
        return cleaned[:radius * 2] + ('...' if len(cleaned) > radius * 2 else '')
    start = max(0, idx - radius)
    end = min(len(cleaned), idx + len(q_low) + radius)
    prefix = '...' if start > 0 else ''
    suffix = '...' if end < len(cleaned) else ''
    return f"{prefix}{cleaned[start:end]}{suffix}"


def _bulk_resolve_generic_parents(records):
    """
    Bulk-resolves GenericForeignKey parents for SourcedNote, EntityCitation,
    DisputedFact, and ResearchQuestion without N+1 queries.
    Returns a dict: (content_type_id, object_id) -> (parent_obj, parent_type, parent_label).
    """
    model_specs = [
        (TimelineEvent, 'event', lambda o: o.title),
        (Person, 'person', lambda o: o.name),
        (Location, 'location', lambda o: o.name),
        (Source, 'source', lambda o: o.title),
        (Story, 'story', lambda o: o.title),
        (Timeline, 'timeline', lambda o: o.name),
    ]
    ct_map = ContentType.objects.get_for_models(*[m for m, _, _ in model_specs])
    spec_by_ct_id = {ct_map[m].id: (m, ptype, lbl_fn) for m, ptype, lbl_fn in model_specs}

    ids_by_ct = defaultdict(set)
    for rec in records:
        if rec.content_type_id in spec_by_ct_id:
            ids_by_ct[rec.content_type_id].add(rec.object_id)

    resolved = {}
    for ct_id, obj_ids in ids_by_ct.items():
        model_cls, ptype, lbl_fn = spec_by_ct_id[ct_id]
        objs = model_cls.objects.in_bulk(obj_ids)
        for oid, obj in objs.items():
            resolved[(ct_id, oid)] = (obj, ptype, lbl_fn(obj))
    return resolved


def global_search_json(request):
    """
    Unified cross-entity search returning categorized JSON results across
    Events, People, Locations, Sources, Stories, SourcedNotes, EntityCitations,
    DisputedFacts, ResearchQuestions, and Attachments.
    Strictly enforces is_private=False on parent entities and SourcedNotes for non-editors.
    """
    query = request.GET.get('q', '').strip()
    if not query or len(query) < 2:
        return JsonResponse({'results': {}})

    results = {
        'events': [],
        'people': [],
        'locations': [],
        'sources': [],
        'stories': [],
        'notes': [],
        'citations': [],
        'disputes': [],
        'questions': [],
        'attachments': [],
    }

    is_editor = can_use_workspace_editor(request.user)
    is_global = is_global_researcher(request.user)
    q_low = query.lower()
    note_match_q = (
        Q(sourced_notes__text__icontains=query)
        | Q(sourced_notes__label__icontains=query)
        | Q(sourced_notes__citation_detail__icontains=query)
    )
    if not is_editor:
        note_match_q = Q(sourced_notes__is_private=False) & note_match_q

    def _can_see_entity(obj):
        if obj is None:
            return False
        if not getattr(obj, 'is_private', False):
            return True
        if not is_editor:
            return False
        if is_global:
            return True
        return _can_view_private_record(obj, request.user)

    def _can_see_note(note, parent):
        if not _can_see_entity(parent):
            return False
        if getattr(note, 'is_private', False):
            if not is_editor:
                return False
            return is_global or note.owner_id == request.user.id or _can_edit_entity(request.user, parent)
        return True

    # 1. Events
    events_qs = TimelineEvent.objects.filter(
        Q(title__icontains=query) | Q(description__icontains=query) | note_match_q
    )
    if not is_editor:
        events_qs = events_qs.filter(is_private=False)
    events_qs = events_qs.distinct().order_by('title', '-start_date_jdn')

    seen_event_titles = set()
    for e in events_qs:
        if not _can_see_entity(e):
            continue
        key = e.title.strip().lower()
        if key not in seen_event_titles:
            snippet = ''
            if q_low not in (e.title or '').lower() and q_low in (e.description or '').lower():
                snippet = _extract_search_snippet(e.description, query)
            results['events'].append({
                'id': e.id,
                'title': e.title,
                'date': e.get_historical_iso('start_date') or (str(e.start_date) if e.start_date else ''),
                'snippet': snippet,
            })
            seen_event_titles.add(key)
            if len(results['events']) >= 10:
                break

    # 2. People (name, disambiguation, description, aliases__name)
    people_qs = Person.objects.prefetch_related('aliases').filter(
        Q(name__icontains=query)
        | Q(disambiguation__icontains=query)
        | Q(description__icontains=query)
        | Q(aliases__name__icontains=query)
        | note_match_q
    )
    if not is_editor:
        people_qs = people_qs.filter(is_private=False)
    people_qs = people_qs.distinct().order_by('name')
    seen_people = set()
    for p in people_qs:
        if not _can_see_entity(p):
            continue
        key = p.name.strip().lower()
        if key not in seen_people:
            matched_alias = next(
                (a.name for a in p.aliases.all() if q_low in (a.name or '').lower()),
                '',
            )
            snippet = ''
            if not matched_alias and q_low not in (p.name or '').lower() and q_low in (p.description or '').lower():
                snippet = _extract_search_snippet(p.description, query)
            results['people'].append({
                'id': p.id,
                'name': p.name,
                'disambiguation': p.disambiguation,
                'matched_alias': matched_alias,
                'snippet': snippet,
            })
            seen_people.add(key)
            if len(results['people']) >= 10:
                break

    # 3. Locations (name, description, aliases__name)
    locations_qs = Location.objects.prefetch_related('aliases').filter(
        Q(name__icontains=query)
        | Q(description__icontains=query)
        | Q(aliases__name__icontains=query)
        | note_match_q
    )
    if not is_editor:
        locations_qs = locations_qs.filter(is_private=False)
    locations_qs = locations_qs.distinct().order_by('name')
    seen_locations = set()
    for loc in locations_qs:
        if not _can_see_entity(loc):
            continue
        key = loc.name.strip().lower()
        if key not in seen_locations:
            matched_alias = next(
                (a.name for a in loc.aliases.all() if q_low in (a.name or '').lower()),
                '',
            )
            snippet = ''
            if not matched_alias and q_low not in (loc.name or '').lower() and q_low in (loc.description or '').lower():
                snippet = _extract_search_snippet(loc.description, query)
            results['locations'].append({
                'id': loc.id,
                'name': loc.name,
                'matched_alias': matched_alias,
                'snippet': snippet,
            })
            seen_locations.add(key)
            if len(results['locations']) >= 10:
                break

    # 4. Sources (title, author, archive_reference)
    sources_qs = Source.objects.filter(
        Q(title__icontains=query)
        | Q(author__icontains=query)
        | Q(archive_reference__icontains=query)
    )
    if not is_editor:
        sources_qs = sources_qs.filter(is_private=False)
    sources_qs = sources_qs.distinct().order_by('title')
    seen_sources = set()
    for s in sources_qs:
        if not _can_see_entity(s):
            continue
        key = s.title.strip().lower()
        if key not in seen_sources:
            match_hint = ''
            if s.archive_reference and q_low in s.archive_reference.lower():
                match_hint = s.archive_reference
            results['sources'].append({
                'id': s.id,
                'title': s.title,
                'author': s.author,
                'archive_reference': s.archive_reference or '',
                'match_hint': match_hint,
            })
            seen_sources.add(key)
            if len(results['sources']) >= 10:
                break

    # 5. Stories (title, subtitle, description)
    stories_qs = Story.objects.filter(
        Q(title__icontains=query) | Q(subtitle__icontains=query) | Q(description__icontains=query)
    )
    if not is_editor:
        stories_qs = stories_qs.filter(is_private=False)
    stories_qs = stories_qs.distinct().order_by('title')
    seen_stories = set()
    for st in stories_qs:
        if not _can_see_entity(st):
            continue
        key = st.title.strip().lower()
        if key not in seen_stories:
            snippet = ''
            if q_low not in (st.title or '').lower() and q_low in (st.description or '').lower():
                snippet = _extract_search_snippet(st.description, query)
            results['stories'].append({
                'id': st.id,
                'title': st.title,
                'subtitle': st.subtitle or '',
                'snippet': snippet,
            })
            seen_stories.add(key)
            if len(results['stories']) >= 10:
                break

    # 6. SourcedNotes (text, label, citation_detail)
    notes_qs = SourcedNote.objects.select_related('source', 'content_type').filter(
        Q(text__icontains=query) | Q(label__icontains=query) | Q(citation_detail__icontains=query)
    )
    if not is_editor:
        notes_qs = notes_qs.filter(is_private=False)
    notes_list = list(notes_qs.order_by('-id')[:40])
    note_parents = _bulk_resolve_generic_parents(notes_list)
    for n in notes_list:
        parent_info = note_parents.get((n.content_type_id, n.object_id))
        if not parent_info:
            continue
        parent_obj, parent_type, parent_label = parent_info
        if not _can_see_note(n, parent_obj):
            continue
        if q_low in (n.text or '').lower():
            snippet = _extract_search_snippet(n.text, query)
        elif n.citation_detail and q_low in n.citation_detail.lower():
            snippet = f"{n.citation_detail} — {_extract_search_snippet(n.text, '', radius=45)}"
        else:
            snippet = _extract_search_snippet(n.text, '', radius=55)
        results['notes'].append({
            'id': n.id,
            'note_type': n.note_type,
            'label': n.label or '',
            'citation_detail': n.citation_detail or '',
            'source_title': n.source.title if n.source and _can_see_entity(n.source) else '',
            'snippet': snippet,
            'parent_type': parent_type,
            'parent_id': n.object_id,
            'parent_label': parent_label,
            'is_private': bool(n.is_private),
        })
        if len(results['notes']) >= 12:
            break

    # 7. EntityCitations (citation_detail)
    cits_qs = EntityCitation.objects.select_related('source', 'content_type').filter(
        Q(citation_detail__icontains=query)
    )
    if not is_editor:
        cits_qs = cits_qs.filter(source__is_private=False)
    cits_list = list(cits_qs.order_by('-id')[:40])
    cit_parents = _bulk_resolve_generic_parents(cits_list)
    for c in cits_list:
        parent_info = cit_parents.get((c.content_type_id, c.object_id))
        if not parent_info:
            continue
        parent_obj, parent_type, parent_label = parent_info
        if not _can_see_entity(parent_obj) or not _can_see_entity(c.source):
            continue
        results['citations'].append({
            'id': c.id,
            'field_name': c.field_name,
            'citation_detail': c.citation_detail,
            'source_id': c.source_id,
            'source_title': c.source.title,
            'snippet': c.citation_detail,
            'parent_type': parent_type,
            'parent_id': c.object_id,
            'parent_label': parent_label,
        })
        if len(results['citations']) >= 10:
            break

    # 8. DisputedFacts (claim_label, alternative_value)
    disputes_qs = DisputedFact.objects.select_related('source', 'content_type').filter(
        Q(claim_label__icontains=query) | Q(alternative_value__icontains=query)
    )
    disputes_list = list(disputes_qs.order_by('-id')[:40])
    dispute_parents = _bulk_resolve_generic_parents(disputes_list)
    for d in disputes_list:
        parent_info = dispute_parents.get((d.content_type_id, d.object_id))
        if not parent_info:
            continue
        parent_obj, parent_type, parent_label = parent_info
        if not _can_see_entity(parent_obj):
            continue
        snippet = _extract_search_snippet(d.alternative_value, query)
        results['disputes'].append({
            'id': d.id,
            'field_name': d.field_name,
            'claim_label': d.claim_label or '',
            'snippet': snippet,
            'parent_type': parent_type,
            'parent_id': d.object_id,
            'parent_label': parent_label,
        })
        if len(results['disputes']) >= 10:
            break

    # 9. ResearchQuestions (question) - authenticated users only
    if request.user.is_authenticated:
        rqs_list = list(
            ResearchQuestion.objects.select_related('content_type')
            .filter(Q(question__icontains=query))
            .order_by('-id')[:40]
        )
        rq_parents = _bulk_resolve_generic_parents(rqs_list)
        for rq in rqs_list:
            parent_info = rq_parents.get((rq.content_type_id, rq.object_id))
            if not parent_info:
                continue
            parent_obj, parent_type, parent_label = parent_info
            if not _can_see_entity(parent_obj):
                continue
            results['questions'].append({
                'id': rq.id,
                'status': rq.status,
                'snippet': _extract_search_snippet(rq.question, query),
                'parent_type': parent_type,
                'parent_id': rq.object_id,
                'parent_label': parent_label,
            })
            if len(results['questions']) >= 10:
                break

    # 10. Attachments - authenticated users only
    if request.user.is_authenticated:
        attachments_qs = Attachment.objects.filter(
            Q(title__icontains=query) | Q(description__icontains=query)
        ).distinct().order_by('title')
        seen_attachments = set()
        for a in attachments_qs:
            key = a.title.strip().lower()
            if key not in seen_attachments:
                results['attachments'].append({'id': a.id, 'title': a.title, 'type': a.file_type})
                seen_attachments.add(key)
                if len(results['attachments']) >= 10:
                    break

    return JsonResponse({'results': results})


def _resolve_period_location_name(location, target_jdn):
    """Returns (period_name, is_alias) for a Location at target_jdn (or date) using LocationAlias."""
    if not location:
        return None, False
    if not isinstance(target_jdn, int):
        target_jdn = date_to_jdn(target_jdn)
    best_alias = None
    for alias in location.aliases.all():
        vf = alias.get_historical_jdn('valid_from')
        vt = alias.get_historical_jdn('valid_to')
        if vf is not None and target_jdn is not None and vf > target_jdn:
            continue
        if vt is not None and target_jdn is not None and vt < target_jdn:
            continue
        if best_alias is None or (vf is not None and best_alias.get_historical_jdn('valid_from') is None):
            best_alias = alias
    if best_alias and best_alias.name:
        return best_alias.name, (best_alias.name != location.name)
    return location.name, False


def timeslice_json(request):
    """
    Time-Slice Snapshot API scoped strictly to the selected timelines.
    Supports both CE and BCE dates via astronomical JDN arithmetic.
    Returns:
      - people alive on `date` (with exact age + last known location on/before `date`)
      - active locations on `date` (with period-accurate LocationAlias names)
      - events occurring within ±window_days (default 90) or ongoing on `date`
    """
    access = ViewerAccess(request.user)
    timeline_ids = request.GET.getlist('timeline')
    base_tl_ids = _get_expanded_timelines(timeline_ids) if _include_children_param(request) else _parse_int_id_set(timeline_ids)
    expanded_ids = _filter_visible_timeline_ids(base_tl_ids, request.user)
    cal_cfg = _get_active_calendar_config_for_timelines(timeline_ids)

    try:
        window_days = int(request.GET.get('window_days', 90))
    except (TypeError, ValueError):
        window_days = 90
    window_days = max(0, min(window_days, 365))

    if not expanded_ids:
        return JsonResponse({
            'date': request.GET.get('date') or None,
            'window_days': window_days,
            'min_date': None,
            'max_date': None,
            'people': [],
            'locations': [],
            'events': [],
        })

    events_in_scope = access.filter_events(
        TimelineEvent.objects.filter(timelines__id__in=expanded_ids)
    ).distinct()

    # Determine date bounds across the selected timelines
    bounds = events_in_scope.aggregate(min_jdn=models.Min('start_date_jdn'), max_jdn=models.Max('start_date_jdn'))
    min_jdn = bounds['min_jdn']
    max_jdn = bounds['max_jdn']

    raw_date = (request.GET.get('date') or '').strip()
    if raw_date:
        target_jdn, _ = parse_historical_date(raw_date, calendar_config=cal_cfg)
        if target_jdn is None:
            return JsonResponse({'error': 'Invalid date format. Expected YYYY-MM-DD or BCE date (e.g. 44 BCE).'}, status=400)
    else:
        if min_jdn is not None and max_jdn is not None:
            target_jdn = min_jdn + (max_jdn - min_jdn) // 2
        elif min_jdn is not None:
            target_jdn = min_jdn
        else:
            target_jdn = date_to_jdn(date_cls.today())

    # 1. Active Locations in selected timelines + period-accurate LocationAlias
    locations_qs = access.filter_locations(
        Location.objects.filter(
            Q(events__in=events_in_scope) | Q(events_ending_here__in=events_in_scope)
        ).distinct().select_related('parent').prefetch_related('aliases')
    )

    active_locations = []
    period_name_by_loc_id = {}
    for loc in locations_qs.order_by('name'):
        loc_alias = loc.resolve_alias_at_jdn(target_jdn)
        period_name = loc_alias.name if loc_alias is not None else loc.name
        is_alias = bool(loc_alias is not None and loc_alias.name != loc.name)
        period_name_by_loc_id[loc.id] = period_name
        est_jdn = loc.get_historical_jdn('established_date')
        ceased_jdn = loc.get_historical_jdn('ceased_date')
        if est_jdn is not None and est_jdn > target_jdn:
            continue
        if ceased_jdn is not None and ceased_jdn < target_jdn:
            continue
        active_locations.append({
            'id': loc.id,
            'name': loc.name,
            'display_name': period_name,
            'period_name': period_name,
            'is_alias': is_alias,
            'alias_valid_from': loc_alias.get_historical_iso('valid_from') if loc_alias is not None else None,
            'alias_valid_to': loc_alias.get_historical_iso('valid_to') if loc_alias is not None else None,
            'parent_name': loc.parent.name if loc.parent else None,
            'coordinates': loc.coordinates,
            'established_date': loc.get_historical_iso('established_date'),
            'ceased_date': loc.get_historical_iso('ceased_date'),
            'image': loc.image.url if loc.image else None,
        })

    # 2. Last known location per person on or before target_jdn (within selected timelines)
    prior_events = events_in_scope.filter(
        start_date_jdn__lte=target_jdn
    ).select_related('location', 'end_location').prefetch_related(
        'people', 'location__aliases', 'end_location__aliases'
    ).order_by('-start_date_jdn', '-id')

    last_known_by_pid = {}
    for ev in prior_events:
        ev_end_jdn = ev.get_historical_jdn('end_date')
        if ev.end_location and ev_end_jdn is not None and ev_end_jdn <= target_jdn:
            chosen_loc = ev.end_location
        else:
            chosen_loc = ev.location or ev.end_location
        if not chosen_loc or not access.can_view(chosen_loc):
            continue
        if chosen_loc.id not in period_name_by_loc_id:
            p_name, _ = _resolve_period_location_name(chosen_loc, target_jdn)
            period_name_by_loc_id[chosen_loc.id] = p_name
        loc_display = period_name_by_loc_id[chosen_loc.id]
        for p in ev.people.all():
            if p.id not in last_known_by_pid:
                last_known_by_pid[p.id] = {
                    'location_id': chosen_loc.id,
                    'location_name': loc_display,
                    'event_id': ev.id,
                    'event_title': ev.title,
                    'event_date': ev.get_historical_iso('start_date'),
                }

    # 3. People Alive on target_jdn (scoped to selected timelines)
    people_qs = access.filter_people(
        Person.objects.filter(
            events__in=events_in_scope
        ).distinct().select_related('birth_location').prefetch_related('birth_location__aliases', 'aliases')
    )

    alive_people = []
    for p in people_qs.order_by('name'):
        b_jdn = p.get_historical_jdn('birth_date')
        d_jdn = p.get_historical_jdn('death_date')
        if b_jdn is not None and b_jdn > target_jdn:
            continue
        if d_jdn is not None and d_jdn < target_jdn:
            continue
        age = compute_age_jdn(b_jdn, target_jdn) if b_jdn is not None else None
        if b_jdn is not None and age is None:
            continue

        b_prec = p.birth_date_precision or 'exact'
        if age is None:
            age_label = None
        elif b_prec in ('circa', 'decade'):
            age_label = f"c. age {age}"
        elif b_prec == 'before':
            age_label = f"age ≥{age}"
        elif b_prec == 'after':
            age_label = f"age ≤{age}"
        else:
            age_label = f"age {age}"

        p_alias = p.resolve_alias_at_jdn(target_jdn)
        p_display_name = p_alias.name if p_alias is not None else p.name

        last_known = last_known_by_pid.get(p.id)
        if not last_known and p.birth_location and access.can_view(p.birth_location):
            b_name, _ = _resolve_period_location_name(p.birth_location, target_jdn)
            last_known = {
                'location_id': p.birth_location.id,
                'location_name': b_name,
                'event_id': None,
                'event_title': 'Birthplace',
                'event_date': p.get_historical_iso('birth_date'),
            }

        alive_people.append({
            'id': p.id,
            'name': p.name,
            'display_name': p_display_name,
            'is_alias': bool(p_alias is not None and p_alias.name != p.name),
            'alias_valid_from': p_alias.get_historical_iso('valid_from') if p_alias is not None else None,
            'alias_valid_to': p_alias.get_historical_iso('valid_to') if p_alias is not None else None,
            'disambiguation': p.disambiguation,
            'age': age,
            'birth_date_precision': b_prec,
            'age_label': age_label,
            'birth_date': p.get_historical_iso('birth_date'),
            'death_date': p.get_historical_iso('death_date'),
            'image': p.image.url if p.image else None,
            'last_known': last_known,
        })

    # 4. Events within ±window_days OR ongoing across target_jdn
    win_start = target_jdn - window_days
    win_end = target_jdn + window_days
    nearby_qs = events_in_scope.filter(
        Q(start_date_jdn__gte=win_start, start_date_jdn__lte=win_end) |
        Q(start_date_jdn__lte=target_jdn, end_date_jdn__gte=target_jdn)
    ).select_related('location').prefetch_related(
        'people', 'timelines', 'location__aliases',
        'participants__person__aliases', 'participants__source',
        'citations__source', 'sourced_notes__source',
    ).order_by(
        'start_date_jdn',
        models.F('start_time').asc(nulls_last=True),
        models.F('day_order').asc(nulls_last=True),
        'id',
    )

    from .serializers import serialize_event_participants
    nearby_events = []
    for ev in nearby_qs:
        ev_s_jdn = ev.get_historical_jdn('start_date')
        ev_e_jdn = ev.get_historical_jdn('end_date')
        diff_days = (ev_s_jdn - target_jdn) if ev_s_jdn is not None else 0
        is_ongoing = bool(ev_s_jdn is not None and ev_e_jdn is not None and ev_s_jdn <= target_jdn <= ev_e_jdn)
        loc_display = None
        loc_id = None
        if ev.location and access.can_view(ev.location):
            loc_id = ev.location.id
            loc_display = period_name_by_loc_id.get(ev.location.id)
            if loc_display is None:
                loc_display, _ = _resolve_period_location_name(ev.location, target_jdn)
                period_name_by_loc_id[ev.location.id] = loc_display

        ev_people = [
            p.name for p in ev.people.all()
            if access.can_view(p)
        ]
        ev_participants = serialize_event_participants(
            ev.participants,
            request_user=request.user,
            event_jdn=ev_s_jdn,
        )
        ev_timelines = list(ev.timelines.all())
        ev_source_ids = set()
        for cit in ev.citations.all():
            if cit.source_id and access.can_view(cit.source):
                ev_source_ids.add(cit.source_id)
        for sn in ev.sourced_notes.all():
            if not access.can_view_note(sn, ev):
                continue
            if sn.source_id and access.can_view(sn.source):
                ev_source_ids.add(sn.source_id)

        nearby_events.append({
            'id': ev.id,
            'title': ev.title,
            'start_date': ev.get_historical_iso('start_date'),
            'end_date': ev.get_historical_iso('end_date'),
            'start_date_precision': ev.start_date_precision,
            'start_date_granularity': ev.start_date_granularity,
            'start_time': ev.start_time.strftime('%H:%M:%S') if ev.start_time else None,
            'end_time': ev.end_time.strftime('%H:%M:%S') if ev.end_time else None,
            'day_order': ev.day_order,
            'diff_days': diff_days,
            'is_ongoing': is_ongoing,
            'location_id': loc_id,
            'location_name': loc_display,
            'people': ev_people,
            'participants': ev_participants,
            'timelines': [tl.name for tl in ev_timelines],
            'timeline_ids': [tl.id for tl in ev_timelines],
            'source_ids': sorted(ev_source_ids),
        })

    return JsonResponse({
        'date': jdn_to_iso(target_jdn),
        'window_days': window_days,
        'min_date': jdn_to_iso(min_jdn) if min_jdn is not None else None,
        'max_date': jdn_to_iso(max_jdn) if max_jdn is not None else None,
        'people': alive_people,
        'locations': active_locations,
        'events': nearby_events,
    })


def _parse_merge_request(request):
    """Parses and validates {entity_type, survivor_id, absorbed_id} for merge endpoints."""
    from .merge import ENTITY_MODEL_MAP

    if request.method != 'POST':
        return None, JsonResponse({'error': 'POST required'}, status=405)
    if not request.user or not request.user.is_authenticated:
        return None, JsonResponse({'error': 'Authentication required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return None, JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    entity_type = (payload.get('entity_type') or '').strip().lower()
    if entity_type not in ENTITY_MODEL_MAP:
        return None, JsonResponse({'error': 'Invalid entity_type. Must be person, location, event, source, or tag.'}, status=400)

    try:
        survivor_id = int(payload.get('survivor_id'))
        absorbed_id = int(payload.get('absorbed_id'))
    except (TypeError, ValueError):
        return None, JsonResponse({'error': 'Valid survivor_id and absorbed_id are required.'}, status=400)

    if survivor_id <= 0 or absorbed_id <= 0:
        return None, JsonResponse({'error': 'survivor_id and absorbed_id must be positive integers.'}, status=400)

    model_cls = ENTITY_MODEL_MAP[entity_type]
    survivor = get_object_or_404(model_cls, pk=survivor_id)
    absorbed = get_object_or_404(model_cls, pk=absorbed_id)
    return (entity_type, survivor, absorbed), None


def merge_preview_json(request):
    """Dry-run impact preview for merging two duplicate entities."""
    from .merge import preview_merge

    parsed, err_resp = _parse_merge_request(request)
    if err_resp:
        return err_resp
    entity_type, survivor, absorbed = parsed
    try:
        preview = preview_merge(entity_type, survivor, absorbed, user=request.user)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    return JsonResponse({'status': 'ok', 'preview': preview})


def merge_execute_json(request):
    """Atomically merges `absorbed` into `survivor`, returning updated entity data and audit log."""
    from .merge import execute_merge
    from .serializers import serialize_merge_audit_log, serialize_source

    parsed, err_resp = _parse_merge_request(request)
    if err_resp:
        return err_resp
    entity_type, survivor, absorbed = parsed
    try:
        survivor, audit_log = execute_merge(entity_type, survivor, absorbed, user=request.user)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    if entity_type == 'person':
        survivor = Person.objects.prefetch_related(
            'aliases', 'tags', 'attachments', 'disputed_facts__source', 'disputed_facts__disputed_note',
            'research_questions', 'sourced_notes__source', 'sourced_notes__disputes__source', 'citations__source',
        ).get(pk=survivor.pk)
        serialized_entity = serialize_person(
            survivor,
            sources_cache={},
            request_user=request.user,
            include_private=True,
            include_family_tree=True,
        )
    elif entity_type == 'location':
        survivor = Location.objects.select_related('parent').prefetch_related(
            'aliases', 'tags', 'attachments', 'disputed_facts__source', 'disputed_facts__disputed_note',
            'research_questions', 'sourced_notes__source', 'sourced_notes__disputes__source', 'citations__source',
        ).get(pk=survivor.pk)
        serialized_entity = serialize_location(
            survivor,
            sources_cache={},
            request_user=request.user,
            include_private=True,
        )
    elif entity_type == 'event':
        serialized_entity = _serialize_merged_event(survivor, request.user)
    elif entity_type == 'source':
        survivor = Source.objects.select_related('parent').prefetch_related(
            'tags', 'attachments', 'sourced_notes__source', 'sourced_notes__disputes__source',
        ).get(pk=survivor.pk)
        sources_cache = {}
        serialize_source(survivor, sources_cache=sources_cache, include_private=True, request_user=request.user)
        serialized_entity = sources_cache.get(survivor.id)
    else:
        serialized_entity = {'id': survivor.id, 'name': survivor.name, 'color': survivor.color}

    return JsonResponse({
        'status': 'ok',
        'entity_type': entity_type,
        'survivor_id': survivor.id,
        'entity': serialized_entity,
        'audit_log': serialize_merge_audit_log(audit_log),
    })


def _serialize_merged_event(survivor, request_user):
    """Refetches and serializes a surviving TimelineEvent after merge."""
    survivor = TimelineEvent.objects.select_related(
        'parent', 'location', 'end_location', 'owner',
    ).prefetch_related(
        'timelines', 'tags', 'attachments', 'additional_images',
        'participants__person', 'participants__source',
        'disputed_facts__source', 'disputed_facts__disputed_note',
        'research_questions', 'sourced_notes__source', 'sourced_notes__disputes__source', 'citations__source',
    ).get(pk=survivor.pk)
    return serialize_event(
        survivor,
        sources_cache={},
        request_user=request_user,
        include_private=True,
    )


def event_merge_json(request, survivor_id):
    """POST /api/events/<survivor_id>/merge/ accepting JSON {"absorbed_id": <int>} or form POST."""
    from .merge import execute_merge
    from .serializers import serialize_merge_audit_log

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not request.user or not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)

    raw_absorbed_id = None
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8'))
            raw_absorbed_id = payload.get('absorbed_id') if isinstance(payload, dict) else None
        except Exception:
            return JsonResponse({'error': 'Invalid JSON payload'}, status=400)
    else:
        raw_absorbed_id = request.POST.get('absorbed_id')
        if raw_absorbed_id is None and request.body:
            try:
                payload = json.loads(request.body.decode('utf-8'))
                raw_absorbed_id = payload.get('absorbed_id') if isinstance(payload, dict) else None
            except Exception:
                pass

    try:
        absorbed_id = int(raw_absorbed_id)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Valid absorbed_id is required.'}, status=400)

    if absorbed_id <= 0:
        return JsonResponse({'error': 'absorbed_id must be a positive integer.'}, status=400)

    survivor = get_object_or_404(TimelineEvent, pk=survivor_id)
    absorbed = get_object_or_404(TimelineEvent, pk=absorbed_id)

    try:
        survivor, audit_log = execute_merge('event', survivor, absorbed, user=request.user)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({
        'status': 'ok',
        'entity_type': 'event',
        'survivor_id': survivor.id,
        'entity': _serialize_merged_event(survivor, request.user),
        'audit_log': serialize_merge_audit_log(audit_log),
    })


DISMISSED_DUPLICATES_SESSION_KEY = 'tw_dismissed_duplicates'


def duplicates_json(request):
    """Returns candidate duplicate pairs grouped by confidence tier for editable entities."""
    from .duplicates import SUPPORTED_DUPLICATE_TYPES, find_duplicates

    if request.method != 'GET':
        return JsonResponse({'error': 'GET required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    entity_type = (request.GET.get('type') or 'person').strip().lower()
    if entity_type not in SUPPORTED_DUPLICATE_TYPES:
        return JsonResponse({'error': 'Invalid type. Must be person, location, or source.'}, status=400)

    raw_tl = (request.GET.get('timeline_id') or '').strip()
    timeline_id = None
    if raw_tl:
        try:
            timeline_id = int(raw_tl)
            if timeline_id <= 0:
                raise ValueError
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Invalid timeline_id.'}, status=400)

    dismissed = set(request.session.get(DISMISSED_DUPLICATES_SESSION_KEY, []))
    try:
        result = find_duplicates(
            entity_type,
            request.user,
            timeline_id=timeline_id,
            dismissed_keys=dismissed,
        )
    except Timeline.DoesNotExist:
        return JsonResponse({'error': 'Timeline not found.'}, status=404)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({'status': 'ok', **result})


def dismiss_duplicate_json(request):
    """Records a pair as 'Not a Duplicate' in the current researcher's session."""
    from .duplicates import SUPPORTED_DUPLICATE_TYPES, _canonical_pair_key

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    entity_type = (payload.get('entity_type') or '').strip().lower()
    if entity_type not in SUPPORTED_DUPLICATE_TYPES:
        return JsonResponse({'error': 'Invalid entity_type. Must be person, location, or source.'}, status=400)

    raw_left = payload.get('left_id') if payload.get('left_id') is not None else payload.get('id_a')
    raw_right = payload.get('right_id') if payload.get('right_id') is not None else payload.get('id_b')
    try:
        left_id = int(raw_left)
        right_id = int(raw_right)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Valid left_id and right_id are required.'}, status=400)

    if left_id <= 0 or right_id <= 0 or left_id == right_id:
        return JsonResponse({'error': 'left_id and right_id must be distinct positive integers.'}, status=400)

    pair_key = _canonical_pair_key(entity_type, left_id, right_id)
    dismissed = list(request.session.get(DISMISSED_DUPLICATES_SESSION_KEY, []))
    if pair_key not in dismissed:
        dismissed.append(pair_key)
        request.session[DISMISSED_DUPLICATES_SESSION_KEY] = dismissed
        request.session.modified = True

    return JsonResponse({
        'status': 'ok',
        'pair_key': pair_key,
        'dismissed_count': len(dismissed),
    })


# ---------------------------------------------------------------------------
# Batch 3A: LLM-Assisted JSON Staging, Fact-Check & BYOK Gemini Extraction
# ---------------------------------------------------------------------------

def staging_schema_json(request):
    """Returns the documented extraction prompt and JSON schema for LLM-assisted staging."""
    from .staging import get_staging_schema_payload

    if request.method != 'GET':
        return JsonResponse({'error': 'GET required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)
    return JsonResponse({'status': 'ok', **get_staging_schema_payload()})


def staging_batches_json(request):
    """Lists staging batches for the current researcher (GET) or creates a new batch from JSON (POST)."""
    from .staging import create_staging_batch, serialize_batch, serialize_batch_summary

    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    if request.method == 'GET':
        qs = IngestionBatch.objects.select_related('timeline', 'source', 'owner').prefetch_related('records', 'passages')
        if not is_global_researcher(request.user):
            editable_tl_ids = get_editable_timeline_ids(request.user)
            qs = qs.filter(Q(owner=request.user) | Q(timeline_id__in=editable_tl_ids)).distinct()
        status_filter = (request.GET.get('status') or '').strip().lower()
        if status_filter in ('draft', 'committed', 'archived'):
            qs = qs.filter(status=status_filter)
        batches = [serialize_batch_summary(b) for b in qs[:50]]
        return JsonResponse({'status': 'ok', 'batches': batches})

    if request.method != 'POST':
        return JsonResponse({'error': 'GET or POST required'}, status=405)

    try:
        body = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON request body'}, status=400)

    if isinstance(body, dict) and ('raw_json' in body or 'records' in body or 'passages' in body):
        raw_data = body.get('raw_json') if 'raw_json' in body else body
        if isinstance(raw_data, str):
            try:
                raw_data = json.loads(raw_data)
            except Exception as exc:
                return JsonResponse({'error': f'Invalid raw_json string: {exc}'}, status=400)
        title = body.get('title')
        timeline_id = body.get('timeline_id')
        source_id = body.get('source_id')
    else:
        raw_data = body
        title = None
        timeline_id = None
        source_id = None

    try:
        batch = create_staging_batch(
            user=request.user,
            raw_data=raw_data,
            title=title,
            timeline_id=timeline_id,
            source_id=source_id,
        )
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({'status': 'ok', 'batch': serialize_batch(batch, request.user)}, status=201)


def staging_batch_detail_json(request, batch_id):
    """Fetches a full staging batch with match candidates (GET) or updates batch metadata (PATCH)."""
    from .staging import _can_access_batch, _resolve_batch_relations, serialize_batch

    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    batch = (
        IngestionBatch.objects.select_related('timeline', 'source', 'owner')
        .prefetch_related(Prefetch('records', queryset=StagedRecord.objects.select_related('passage')), 'passages')
        .filter(pk=batch_id)
        .first()
    )
    if not batch:
        return JsonResponse({'error': 'Staging batch not found'}, status=404)
    if not _can_access_batch(request.user, batch):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    if request.method == 'GET':
        return JsonResponse({'status': 'ok', 'batch': serialize_batch(batch, request.user)})

    if request.method != 'PATCH':
        return JsonResponse({'error': 'GET or PATCH required'}, status=405)

    if batch.status == 'committed':
        return JsonResponse({'error': 'Committed batches cannot be modified'}, status=400)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    updated = []
    if 'title' in data and str(data.get('title') or '').strip():
        batch.title = str(data['title']).strip()[:255]
        updated.append('title')
    if 'status' in data:
        st = str(data.get('status') or '').strip().lower()
        if st not in ('draft', 'archived'):
            return JsonResponse({'error': "status may only be set to 'draft' or 'archived'."}, status=400)
        batch.status = st
        updated.append('status')
    if 'timeline_id' in data or 'source_id' in data:
        try:
            tl, src = _resolve_batch_relations(
                request.user,
                timeline_id=data.get('timeline_id') if 'timeline_id' in data else batch.timeline_id,
                source_id=data.get('source_id') if 'source_id' in data else batch.source_id,
            )
        except PermissionError as exc:
            return JsonResponse({'error': str(exc)}, status=403)
        except LookupError as exc:
            return JsonResponse({'error': str(exc)}, status=404)
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
        batch.timeline = tl
        batch.source = src
        updated.extend(['timeline', 'source'])

    if updated:
        from django.core.cache import cache
        batch.save(update_fields=list(dict.fromkeys(updated + ['updated_at'])))
        cache.clear()

    return JsonResponse({'status': 'ok', 'batch': serialize_batch(batch, request.user)})


def staging_batch_update_json(request, batch_id):
    """Updates title, source_id, or timeline_id on an uncommitted IngestionBatch."""
    from django.core.cache import cache
    from .staging import _can_access_batch, _resolve_batch_relations, serialize_batch

    if request.method not in ('POST', 'PATCH'):
        return JsonResponse({'error': 'POST or PATCH required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    batch = (
        IngestionBatch.objects.select_related('timeline', 'source', 'owner')
        .prefetch_related(Prefetch('records', queryset=StagedRecord.objects.select_related('passage')), 'passages')
        .filter(pk=batch_id)
        .first()
    )
    if not batch:
        return JsonResponse({'error': 'Staging batch not found'}, status=404)
    if not _can_access_batch(request.user, batch):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    if batch.status == 'committed':
        return JsonResponse({'error': 'Committed batches cannot be modified'}, status=400)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({'error': 'JSON object required'}, status=400)

    updated = []
    if 'title' in data:
        clean_title = str(data.get('title') or '').strip()[:255]
        if not clean_title:
            return JsonResponse({'error': 'Batch title cannot be empty.'}, status=400)
        batch.title = clean_title
        updated.append('title')

    if 'theme' in data:
        batch.theme = str(data.get('theme') or '').strip()[:255]
        updated.append('theme')

    if 'timeline_id' in data or 'source_id' in data:
        try:
            tl, src = _resolve_batch_relations(
                request.user,
                timeline_id=data.get('timeline_id') if 'timeline_id' in data else batch.timeline_id,
                source_id=data.get('source_id') if 'source_id' in data else batch.source_id,
            )
        except PermissionError as exc:
            return JsonResponse({'error': str(exc)}, status=403)
        except LookupError as exc:
            return JsonResponse({'error': str(exc)}, status=404)
        except ValueError as exc:
            return JsonResponse({'error': str(exc)}, status=400)
        batch.timeline = tl
        batch.source = src
        updated.extend(['timeline', 'source'])

    if updated:
        batch.save(update_fields=list(dict.fromkeys(updated + ['updated_at'])))
        cache.clear()

    return JsonResponse({'status': 'ok', 'batch': serialize_batch(batch, request.user)})


def staging_batch_delete_json(request, batch_id):
    """Deletes an uncommitted IngestionBatch (cascading to StagedRecord rows)."""
    from django.core.cache import cache
    from .staging import _can_access_batch

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    batch = IngestionBatch.objects.select_related('timeline', 'source', 'owner').filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'error': 'Staging batch not found'}, status=404)
    if not _can_access_batch(request.user, batch):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    if batch.status == 'committed' or batch.records.filter(review_status='committed').exists():
        return JsonResponse({'error': 'Committed batches cannot be deleted'}, status=400)

    deleted_records = batch.records.count()
    batch.delete()
    cache.clear()
    return JsonResponse({
        'status': 'ok',
        'deleted_batch_id': batch_id,
        'deleted_records': deleted_records,
    })


def staging_batch_records_bulk_action_json(request, batch_id):
    """Applies bulk triage actions (approve, reject, restore, delete, recheck_matches) to StagedRecords."""
    from django.core.cache import cache
    from .staging import (
        _build_passage_nesting_map,
        _can_access_batch,
        _cascade_event_snippet_state,
        _find_checked_events_using_location,
        _get_nested_descendants,
        recheck_batch_matches,
        serialize_batch,
    )

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    batch = (
        IngestionBatch.objects.select_related('timeline', 'source', 'owner')
        .prefetch_related(Prefetch('records', queryset=StagedRecord.objects.select_related('passage')), 'passages')
        .filter(pk=batch_id)
        .first()
    )
    if not batch:
        return JsonResponse({'error': 'Staging batch not found'}, status=404)
    if not _can_access_batch(request.user, batch):
        return JsonResponse({'error': 'Permission denied'}, status=403)
    if batch.status == 'committed':
        return JsonResponse({'error': 'Committed batches cannot be modified'}, status=400)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({'error': 'JSON object required'}, status=400)

    action = str(data.get('action') or '').strip().lower()
    if action not in ('approve', 'reject', 'restore', 'delete', 'recheck_matches'):
        return JsonResponse({'error': 'Unsupported bulk action.'}, status=400)

    raw_ids = data.get('record_ids')
    clean_ids = None
    if raw_ids is not None:
        if not isinstance(raw_ids, list):
            return JsonResponse({'error': 'record_ids must be a list of integers.'}, status=400)
        try:
            clean_ids = [int(rid) for rid in raw_ids]
        except (TypeError, ValueError):
            return JsonResponse({'error': 'record_ids must contain valid integers.'}, status=400)

    if action == 'recheck_matches':
        updated_count = recheck_batch_matches(
            batch,
            request.user,
            record_ids=clean_ids or None,
            overwrite=bool(data.get('overwrite', False)),
        )
    else:
        if not clean_ids:
            return JsonResponse({'error': 'record_ids must be a non-empty list for this action.'}, status=400)
        qs = batch.records.filter(id__in=clean_ids).exclude(review_status='committed')
        all_recs = list(batch.records.all())
        nested_parent_map, children_by_parent = _build_passage_nesting_map(all_recs)
        clean_id_set = set(clean_ids)
        if action == 'approve':
            allowed_ids = []
            for r in qs:
                if r.id in nested_parent_map:
                    # Check entire ancestor chain
                    blocked = False
                    curr = nested_parent_map.get(r.id)
                    seen = {r.id}
                    while curr is not None and curr.id not in seen:
                        seen.add(curr.id)
                        if curr.review_status not in ('approved', 'committed') and curr.id not in clean_id_set:
                            blocked = True
                            break
                        curr = nested_parent_map.get(curr.id)
                    if blocked:
                        continue
                allowed_ids.append(r.id)
            approve_qs = batch.records.filter(id__in=allowed_ids).exclude(review_status='committed')
            passage_ids = []
            updated_count = 0
            for rec in approve_qs:
                upd_fields = []
                if rec.record_type == 'event' and _cascade_event_snippet_state(rec, 'approved'):
                    upd_fields.extend(['payload', 'reconcile_meta'])
                if rec.review_status != 'approved':
                    rec.review_status = 'approved'
                    upd_fields.append('review_status')
                if upd_fields:
                    rec.save(update_fields=upd_fields)
                    updated_count += 1
                if rec.passage_id:
                    passage_ids.append(rec.passage_id)
            if passage_ids:
                StagedPassage.objects.filter(id__in=set(passage_ids), included=False).update(included=True)
        elif action == 'reject':
            reject_ids = {r.id for r in qs}
            for r in list(qs):
                for desc in _get_nested_descendants(r.id, children_by_parent):
                    if desc.review_status != 'committed':
                        reject_ids.add(desc.id)
            for r in qs:
                if r.record_type == 'location' and r.review_status == 'approved':
                    loc_name = str((r.payload or {}).get('name') or '').strip()[:255]
                    conflicts = _find_checked_events_using_location(batch, loc_name, exclude_event_ids=reject_ids)
                    if conflicts:
                        return JsonResponse(
                            {'error': f"Cannot remove {loc_name} as a location while it is used in {', '.join(conflicts)}."},
                            status=400,
                        )
            reject_qs = batch.records.filter(id__in=reject_ids).exclude(review_status='committed')
            updated_count = 0
            for rec in reject_qs:
                upd_fields = []
                if rec.id in nested_parent_map and rec.review_status != 'rejected':
                    d_meta = dict(rec.reconcile_meta or {})
                    d_meta['nested_child_prev_status'] = rec.review_status
                    d_meta['nested_dispute_prev_status'] = rec.review_status
                    rec.reconcile_meta = d_meta
                    upd_fields.append('reconcile_meta')
                if rec.record_type == 'event' and _cascade_event_snippet_state(rec, 'rejected'):
                    for f in ('payload', 'reconcile_meta'):
                        if f not in upd_fields:
                            upd_fields.append(f)
                if rec.review_status != 'rejected':
                    rec.review_status = 'rejected'
                    upd_fields.append('review_status')
                if upd_fields:
                    rec.save(update_fields=upd_fields)
                    updated_count += 1
        elif action == 'restore':
            updated_count = qs.update(review_status='pending')
        else:  # delete
            updated_count = qs.count()
            qs.delete()

    if updated_count > 0:
        cache.clear()

    batch = IngestionBatch.objects.select_related('timeline', 'source', 'owner').prefetch_related('records', 'passages').get(pk=batch.pk)
    return JsonResponse({
        'status': 'ok',
        'action': action,
        'updated_count': updated_count,
        'batch': serialize_batch(batch, request.user),
    })


def staging_passage_patch_json(request, passage_id):
    """Updates inclusion, relevance, or summary on a StagedPassage."""
    from django.core.cache import cache
    from .staging import serialize_batch, update_staged_passage

    if request.method != 'PATCH':
        return JsonResponse({'error': 'PATCH required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    passage = StagedPassage.objects.select_related('batch', 'batch__timeline', 'batch__source').filter(pk=passage_id).first()
    if not passage:
        return JsonResponse({'error': 'Staged passage not found'}, status=404)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    try:
        update_staged_passage(passage, request.user, data)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    cache.clear()
    batch = IngestionBatch.objects.select_related('timeline', 'source', 'owner').prefetch_related('records', 'passages').get(pk=passage.batch_id)
    return JsonResponse({
        'status': 'ok',
        'passage_id': passage.id,
        'batch': serialize_batch(batch, request.user),
    })


def staging_record_patch_json(request, record_id):
    """Incrementally updates a single StagedRecord during human fact-checking."""
    from .staging import serialize_batch, update_staged_record

    if request.method != 'PATCH':
        return JsonResponse({'error': 'PATCH required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    record = StagedRecord.objects.select_related('batch', 'passage', 'batch__timeline', 'batch__source').filter(pk=record_id).first()
    if not record:
        return JsonResponse({'error': 'Staged record not found'}, status=404)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    try:
        update_staged_record(record, request.user, data)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    batch = IngestionBatch.objects.select_related('timeline', 'source', 'owner').prefetch_related('records', 'passages').get(pk=record.batch_id)
    batch_ser = serialize_batch(batch, request.user, include_candidates=False)
    rec_ser = next((r for r in batch_ser['records'] if r['id'] == record.id), None)
    return JsonResponse({
        'status': 'ok',
        'record': rec_ser or {
            'id': record.id,
            'batch_id': record.batch_id,
            'passage_pk': record.passage_id,
            'passage_id': record.passage.passage_id if record.passage_id and record.passage else None,
            'record_type': record.record_type,
            'payload': record.payload,
            'verbatim_quote': record.verbatim_quote,
            'citation_detail': record.citation_detail,
            'is_inferred': record.is_inferred,
            'track_as_record': bool(record.track_as_record),
            'coalesce_key': record.coalesce_key or '',
            'match_status': 'existing_match' if record.matched_entity_id else 'new',
            'matched_entity_id': record.matched_entity_id,
            'reconcile_meta': record.reconcile_meta or {},
            'review_status': record.review_status,
            'reviewer_notes': record.reviewer_notes,
        },
        'records': batch_ser['records'],
        'passages': [
            {'id': p['id'], 'included': p['included'], 'relevance': p['relevance']}
            for p in batch_ser['passages']
        ],
        'coalesced_entities': batch_ser['coalesced_entities'],
        'counts': batch_ser['counts'],
    })


def staging_batch_commit_json(request, batch_id):
    """Atomically commits approved/selected StagedRecord items in a batch."""
    from .staging import commit_batch, serialize_batch

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    batch = IngestionBatch.objects.select_related('timeline', 'source', 'owner').prefetch_related('records', 'passages').filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'error': 'Staging batch not found'}, status=404)

    record_ids = None
    if request.body:
        try:
            body = json.loads(request.body.decode('utf-8'))
            if isinstance(body, dict) and 'record_ids' in body and body['record_ids'] is not None:
                if not isinstance(body['record_ids'], list):
                    return JsonResponse({'error': 'record_ids must be a list of integers.'}, status=400)
                record_ids = [int(rid) for rid in body['record_ids']]
        except (TypeError, ValueError):
            return JsonResponse({'error': 'record_ids must contain valid integers.'}, status=400)
        except Exception:
            return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    try:
        summary = commit_batch(batch, request.user, record_ids=record_ids)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    batch.refresh_from_db()
    return JsonResponse({
        'status': 'ok',
        'summary': summary,
        'batch': serialize_batch(batch, request.user),
    })


@sensitive_post_parameters('api_key')
def staging_batch_reconcile_json(request, batch_id):
    """Runs an LLM-assisted reconciliation pass over uncommitted staged records in a batch."""
    from .staging import reconcile_batch_with_llm, serialize_batch

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    batch = (
        IngestionBatch.objects.select_related('timeline', 'source', 'owner')
        .prefetch_related(Prefetch('records', queryset=StagedRecord.objects.select_related('passage')), 'passages')
        .filter(pk=batch_id)
        .first()
    )
    if not batch:
        return JsonResponse({'error': 'Staging batch not found'}, status=404)

    data = {}
    if request.body:
        try:
            parsed = json.loads(request.body.decode('utf-8'))
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    try:
        summary = reconcile_batch_with_llm(
            batch=batch,
            user=request.user,
            api_key=data.get('api_key'),
            model=data.get('model'),
        )
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except RuntimeError as exc:
        return JsonResponse({'error': str(exc)}, status=502)

    batch = (
        IngestionBatch.objects.select_related('timeline', 'source', 'owner')
        .prefetch_related(Prefetch('records', queryset=StagedRecord.objects.select_related('passage')), 'passages')
        .filter(pk=batch_id)
        .first()
    )
    return JsonResponse({
        'status': 'ok',
        'summary': summary,
        'usage': summary.get('usage'),
        'batch': serialize_batch(batch, request.user),
    })


def _load_staging_hygiene_request_payload(request):
    """Parses JSON body and optional batch for staging validate-selection / final-pass-review."""
    data = {}
    if request.body:
        try:
            parsed = json.loads(request.body.decode('utf-8'))
            if not isinstance(parsed, dict):
                return None, None, JsonResponse({'error': 'JSON object required'}, status=400)
            data = parsed
        except Exception:
            return None, None, JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    batch = None
    batch_id = data.get('batch_id')
    if batch_id not in (None, ''):
        try:
            bid = int(batch_id)
        except (TypeError, ValueError):
            return None, None, JsonResponse({'error': 'Invalid batch_id'}, status=400)
        batch = (
            IngestionBatch.objects.select_related('timeline', 'source', 'owner')
            .prefetch_related('records', 'passages')
            .filter(pk=bid)
            .first()
        )
        if not batch:
            return None, None, JsonResponse({'error': 'Staging batch not found'}, status=404)
    return data, batch, None


def staging_validate_selection_json(request):
    """Stage A: Deterministic Python validation and repair pass over current staging state."""
    from .staging import validate_staging_selection

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    data, batch, err_resp = _load_staging_hygiene_request_payload(request)
    if err_resp is not None:
        return err_resp

    try:
        result = validate_staging_selection(
            records_data=data.get('records'),
            passages_data=data.get('passages'),
            batch=batch,
            user=request.user,
        )
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({
        'status': 'ok',
        'findings': result['findings'],
        'repaired_records': result['repaired_records'],
        'summary': result['summary'],
    })


@sensitive_post_parameters('api_key')
def staging_final_pass_review_json(request):
    """Stage B: Two-stage pre-commit hygiene pass (Python validation + semantic AI review)."""
    from .staging import final_pass_review_staging

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    data, batch, err_resp = _load_staging_hygiene_request_payload(request)
    if err_resp is not None:
        return err_resp

    try:
        result = final_pass_review_staging(
            records_data=data.get('records'),
            passages_data=data.get('passages'),
            batch=batch,
            user=request.user,
            api_key=data.get('api_key'),
            model=data.get('model'),
        )
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({
        'status': 'ok',
        'llm_executed': result['llm_executed'],
        'fallback_reason': result['fallback_reason'],
        'python_findings': result['python_findings'],
        'ai_findings': result['ai_findings'],
        'findings': result['findings'],
        'repaired_records': result['repaired_records'],
        'usage': result['usage'],
        'summary': result['summary'],
    })


@sensitive_post_parameters('api_key')
def synthesize_sourced_notes_json(request):
    """Calls Gemini to synthesize an entity's SourcedNotes into concise chronological fact previews."""
    from .staging import synthesize_entity_notes_with_llm

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({'error': 'JSON object required'}, status=400)

    try:
        result = synthesize_entity_notes_with_llm(
            entity_type=data.get('entity_type'),
            entity_id=data.get('entity_id'),
            user=request.user,
            api_key=data.get('api_key'),
            model=data.get('model'),
        )
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except RuntimeError as exc:
        return JsonResponse({'error': str(exc)}, status=502)

    return JsonResponse({'status': 'ok', **result})


def lookup_location_coordinates_json(request):
    """Queries OpenStreetMap Nominatim for location coordinates using `name` (plus optional `parent_id`/`parent_name`)."""
    if request.method not in ('GET', 'POST'):
        return JsonResponse({'error': 'GET or POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    if request.method == 'POST':
        try:
            payload = json.loads(request.body.decode('utf-8')) if request.body else {}
        except Exception:
            payload = {}
        raw_q = (payload.get('q') or '').strip()
        name = (payload.get('name') or '').strip()
        parent_id = payload.get('parent_id')
        parent_name = (payload.get('parent_name') or '').strip()
    else:
        raw_q = (request.GET.get('q') or '').strip()
        name = (request.GET.get('name') or '').strip()
        parent_id = request.GET.get('parent_id')
        parent_name = (request.GET.get('parent_name') or '').strip()

    if not parent_name and parent_id not in (None, '', '0', 0):
        try:
            pid = int(parent_id)
        except (TypeError, ValueError):
            pid = None
        if pid is not None:
            parent_loc = Location.objects.filter(pk=pid).only('id', 'name').first()
            if parent_loc:
                parent_name = (parent_loc.name or '').strip()

    if raw_q:
        query = raw_q
    else:
        clean_name = name.replace('>', ', ').strip()
        clean_parent = parent_name.replace('>', ', ').strip()
        if clean_name and clean_parent and clean_parent.lower() not in clean_name.lower():
            query = f"{clean_name}, {clean_parent}"
        else:
            query = clean_name

    if not query:
        return JsonResponse({'error': 'Location name or query is required.'}, status=400)

    try:
        resp = requests.get(
            'https://nominatim.openstreetmap.org/search',
            params={'q': query, 'format': 'jsonv2', 'limit': 5},
            headers={
                'User-Agent': 'TimeWrit/2.0 (Historical Research App)',
                'Accept': 'application/json',
            },
            timeout=10,
        )
    except requests.RequestException as exc:
        return JsonResponse({'error': f'Coordinate lookup failed: {exc.__class__.__name__}'}, status=502)

    if resp.status_code != 200:
        return JsonResponse({'error': f'Nominatim returned HTTP {resp.status_code}'}, status=502)

    try:
        raw_results = resp.json()
    except Exception:
        return JsonResponse({'error': 'Invalid response from coordinate lookup service.'}, status=502)

    if not isinstance(raw_results, list):
        return JsonResponse({'error': 'Unexpected response format from coordinate lookup service.'}, status=502)

    results = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        try:
            lat = float(item.get('lat'))
            lng = float(item.get('lon'))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lng)):
            continue
        results.append({
            'display_name': (item.get('display_name') or query)[:300],
            'lat': lat,
            'lng': lng,
            'coordinates': f"{lat:.6f}, {lng:.6f}",
            'type': item.get('type') or item.get('class') or '',
        })

    return JsonResponse({'query': query, 'results': results})


def _parse_bool_param(val, default=True):
    if val is None or val == '':
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() not in ('0', 'false', 'no', 'off')


def research_dashboard_json(request):
    """Returns scoped follow-up items, disputes, researcher notes, flags, and deterministic checks."""
    from .research_dashboard import build_dashboard_payload

    if request.method != 'GET':
        return JsonResponse({'error': 'GET required'}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)

    tl_ids = request.GET.getlist('timeline') or request.GET.getlist('timeline_ids')
    include_children = _parse_bool_param(request.GET.get('include_children'), default=True)
    scope = (request.GET.get('scope') or 'timeline').strip().lower()
    status_filter = (request.GET.get('status') or '').strip().lower()
    category_filter = (request.GET.get('category') or '').strip().lower()
    entity_type_filter = (request.GET.get('entity_type') or '').strip().lower()
    search_query = (request.GET.get('q') or '').strip()

    try:
        payload = build_dashboard_payload(
            request.user,
            timeline_ids=tl_ids,
            include_children=include_children,
            scope=scope,
            status_filter=status_filter,
            category_filter=category_filter,
            entity_type_filter=entity_type_filter,
            search_query=search_query,
        )
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({'status': 'ok', **payload})


def research_dashboard_summary_json(request):
    """Returns a clean Markdown summary of flagged research notes and follow-ups."""
    from .research_dashboard import build_dashboard_payload, build_notes_summary

    if request.method != 'GET':
        return JsonResponse({'error': 'GET required'}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=403)

    tl_ids = request.GET.getlist('timeline') or request.GET.getlist('timeline_ids')
    include_children = _parse_bool_param(request.GET.get('include_children'), default=True)
    scope = (request.GET.get('scope') or 'timeline').strip().lower()
    status_filter = (request.GET.get('status') or '').strip().lower()
    category_filter = (request.GET.get('category') or '').strip().lower()
    search_query = (request.GET.get('q') or '').strip()
    include_private = _parse_bool_param(request.GET.get('include_private'), default=True)

    try:
        payload = build_dashboard_payload(
            request.user,
            timeline_ids=tl_ids,
            include_children=include_children,
            scope=scope,
            status_filter=status_filter,
            category_filter=category_filter,
            search_query=search_query,
        )
        summary = build_notes_summary(
            payload,
            status_filter=status_filter,
            category_filter=category_filter,
            search_query=search_query,
            include_private=include_private,
        )
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({'status': 'ok', **summary})


@sensitive_post_parameters('api_key')
def research_dashboard_ai_review_json(request):
    """Runs deterministic pre-checks + optional BYOK Gemini Historian review pass."""
    from .research_dashboard import MissingApiKeyError, run_ai_historian_review

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    data = {}
    if request.body:
        try:
            parsed = json.loads(request.body.decode('utf-8'))
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    try:
        result = run_ai_historian_review(
            request.user,
            timeline_ids=data.get('timeline_ids') or data.get('timeline'),
            include_children=_parse_bool_param(data.get('include_children'), default=True),
            scope=data.get('scope') or 'timeline',
            instructions=data.get('instructions') or '',
            api_key=data.get('api_key'),
            model=data.get('model'),
        )
    except MissingApiKeyError as exc:
        return JsonResponse({
            'error': str(exc),
            'ai_available': False,
            'deterministic_findings': exc.deterministic_findings,
            'deterministic_summary': exc.deterministic_summary,
        }, status=400)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except RuntimeError as exc:
        return JsonResponse({'error': str(exc)}, status=502)

    return JsonResponse({'status': 'ok', 'ai_available': True, **result})


def research_dashboard_log_finding_json(request):
    """Persists a ResearchQuestion, Researcher Note, or DisputedFact after explicit confirmation."""
    from .research_dashboard import log_dashboard_finding

    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    try:
        created = log_dashboard_finding(request.user, data)
    except PermissionError as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except LookupError as exc:
        return JsonResponse({'error': str(exc)}, status=404)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    return JsonResponse({'status': 'ok', **created}, status=201)


def research_dashboard_toggle_needs_research_json(request):
    """Updates `needs_research` on an editable Event, Person, Location, Source, Story, or Timeline."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    if not can_use_workspace_editor(request.user):
        return JsonResponse({'error': 'Editor access required'}, status=403)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except Exception:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({'error': 'JSON object required'}, status=400)

    model_map = {
        'event': TimelineEvent,
        'timelineevent': TimelineEvent,
        'person': Person,
        'location': Location,
        'source': Source,
        'story': Story,
        'timeline': Timeline,
    }
    etype = (data.get('entity_type') or '').strip().lower()
    model_cls = model_map.get(etype)
    eid = data.get('entity_id')
    if not model_cls or not eid:
        return JsonResponse({'error': 'Valid entity_type and entity_id are required.'}, status=400)

    obj = get_object_or_404(model_cls, pk=eid)
    if not _can_edit_entity(request.user, obj):
        return JsonResponse({'error': 'Permission denied'}, status=403)

    desired = (not bool(obj.needs_research)) if 'needs_research' not in data else bool(data.get('needs_research'))
    obj.needs_research = desired
    obj.save(update_fields=['needs_research'])

    from django.core.cache import cache
    cache.clear()
    return JsonResponse({'status': 'ok', 'needs_research': bool(obj.needs_research)})
