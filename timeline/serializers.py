from .dates import compute_age_jdn, normalize_coarse_date_fields
from .models import Tag, Source, Location, Person, PersonRelationship, Timeline, TimelineEvent, Story, StoryEvent, Attachment, format_date_with_precision
from .permissions import can_view_private_record, is_global_researcher


def _serialized_date_meta(obj, field_name):
    """
    Returns `(precision, granularity)` for serialized output, returning `(None, None)`
    for null dates and normalizing coarse year/month dates.
    """
    jdn = obj.get_historical_jdn(field_name)
    iso = obj.get_historical_iso(field_name)
    if jdn is None and iso is None:
        return None, None
    raw_prec = getattr(obj, f'{field_name}_precision', None)
    raw_gran = getattr(obj, f'{field_name}_granularity', None)
    if jdn is not None:
        _, eff_gran, eff_prec = normalize_coarse_date_fields(jdn, raw_gran, raw_prec)
        return eff_prec, eff_gran
    return raw_prec, raw_gran


def _can_serialize_private(obj, include_private=False, request_user=None):
    """
    Returns True when `obj` is non-private, `include_private=True`, or
    `request_user` is permitted to view the private record.
    """
    if obj is None:
        return False
    if not getattr(obj, 'is_private', False) or include_private:
        return True
    if not request_user or not getattr(request_user, 'is_authenticated', False):
        return False
    return can_view_private_record(obj, request_user)



def _safe_image_url(image_field, relative=False):
    """
    Returns the URL of an ImageField, or the relative filesystem path if relative=True.
    Returns None if the field is empty.
    """
    if not image_field:
        return None
    if relative:
        return image_field.name
    try:
        return image_field.url
    except Exception:
        return None


def serialize_tags(tags_manager):
    """
    Serializes a queryset of Tags into a list of dictionaries.
    """
    return [{'id': tag.id, 'name': tag.name, 'color': tag.color} for tag in tags_manager.all()]

def serialize_attachments(attachments_manager, include_private=False):
    """
    Serializes a queryset of Attachments, ensuring file URLs are handled safely.
    """
    return [
        {
            'id': attachment.id, 
            'title': attachment.title, 
            'url': _safe_image_url(attachment.file), 
            'relative_path': _safe_image_url(attachment.file, relative=True) if include_private else None,
            'type': attachment.file_type, 
            'description': attachment.description,
            'image_attribution': attachment.image_attribution or '',
            'image_source_url': attachment.image_source_url or '',
            'image_license': attachment.image_license or '',
        } for attachment in attachments_manager.all()
    ]

def serialize_disputed_facts(disputed_facts_manager, sources_cache=None, include_private=False, request_user=None):
    from collections import defaultdict
    disputes = defaultdict(list)
    for df in disputed_facts_manager.all():
        if not df.is_resolved:
            src = df.source
            if src and not _can_serialize_private(src, include_private=include_private, request_user=request_user):
                src = None
            disputes[df.field_name].append({
                'id': df.id,
                'field_name': df.field_name,
                'claim_label': df.claim_label or '',
                'disputed_note_id': df.disputed_note_id,
                'disputed_note_label': (df.disputed_note.label or '') if df.disputed_note_id and df.disputed_note else '',
                'disputed_note_text': (df.disputed_note.text or '') if df.disputed_note_id and df.disputed_note else '',
                'alternative_value': df.alternative_value,
                'source_id': src.id if src else None,
                'source': serialize_source(src, sources_cache, include_private=include_private, request_user=request_user) if src else None,
                'citation_detail': df.citation_detail or '',
                'notes': df.notes,
                'is_resolved': False,
            })
    return dict(disputes)


def serialize_resolved_disputed_facts(disputed_facts_manager, sources_cache=None):
    items = []
    for df in disputed_facts_manager.all():
        if df.is_resolved:
            items.append({
                'id': df.id,
                'field_name': df.field_name,
                'field_label': df.get_field_name_display(),
                'claim_label': df.claim_label or '',
                'disputed_note_id': df.disputed_note_id,
                'disputed_note_label': (df.disputed_note.label or '') if df.disputed_note_id and df.disputed_note else '',
                'disputed_note_text': (df.disputed_note.text or '') if df.disputed_note_id and df.disputed_note else '',
                'alternative_value': df.alternative_value,
                'source_id': df.source_id,
                'source': serialize_source(df.source, sources_cache, include_private=True),
                'citation_detail': df.citation_detail or '',
                'notes': df.notes,
                'is_resolved': True,
            })
    return items


def serialize_entity_citations(citations_manager, sources_cache=None, include_private=False, request_user=None):
    items = []
    for cit in citations_manager.all():
        src = cit.source
        if not _can_serialize_private(src, include_private=include_private, request_user=request_user):
            continue
        serialize_source(src, sources_cache, include_private=include_private, request_user=request_user)
        items.append({
            'id': cit.id,
            'field_name': cit.field_name,
            'source_id': src.id,
            'source_title': src.title,
            'citation_detail': cit.citation_detail or '',
        })
    return items


def _compute_age_at_event(person, event_jdn):
    """
    Computes whole-year age at ``event_jdn`` when ``birth_date_jdn <= event_jdn``,
    honoring ``birth_date_precision``. Returns ``(age, precision, label)``.
    """
    if not person or event_jdn is None:
        return None, None, None
    birth_jdn = person.get_historical_jdn('birth_date')
    if birth_jdn is None or birth_jdn > event_jdn:
        return None, None, None
    age = compute_age_jdn(birth_jdn, event_jdn)
    if age is None:
        return None, None, None
    precision = person.birth_date_precision or 'exact'
    if precision in ('circa', 'decade'):
        label = f"c. age {age}"
    elif precision == 'before':
        label = f"age ≥{age}"
    elif precision == 'after':
        label = f"age ≤{age}"
    else:
        label = f"age {age}"
    return age, precision, label


def serialize_event_participants(participants_manager, sources_cache=None, include_private=False, request_user=None, event_jdn=None):
    items = []
    for ep in participants_manager.all():
        p = ep.person
        if not _can_serialize_private(p, include_private=include_private, request_user=request_user):
            continue
        src = ep.source
        if src and not _can_serialize_private(src, include_private=include_private, request_user=request_user):
            src = None
        alias = p.resolve_alias_at_jdn(event_jdn) if event_jdn is not None else None
        display_name = alias.name if alias is not None else p.name
        age_at_event, birth_prec, age_label = _compute_age_at_event(p, event_jdn)
        items.append({
            'person_id': p.id,
            'name': p.name,
            'person_name': p.name,
            'display_name': display_name,
            'alias_valid_from': alias.get_historical_iso('valid_from') if alias is not None else None,
            'alias_valid_to': alias.get_historical_iso('valid_to') if alias is not None else None,
            'age_at_event': age_at_event,
            'birth_date_precision': birth_prec,
            'age_at_event_label': age_label,
            'role': ep.role or '',
            'source_id': src.id if src else None,
            'source': serialize_source(src, sources_cache, include_private=include_private, request_user=request_user) if src else None,
        })
    return items


def serialize_sourced_notes(notes_manager, sources_cache=None, include_private=False, request_user=None):
    is_auth = bool(request_user and getattr(request_user, 'is_authenticated', False))
    is_global = None
    items = []
    for note in notes_manager.all():
        if note.is_private:
            if not include_private and not (is_auth and note.owner_id == request_user.id):
                if is_global is None:
                    is_global = is_global_researcher(request_user) if is_auth else False
                if not is_global:
                    continue
        src = note.source
        if src and not _can_serialize_private(src, include_private=include_private, request_user=request_user):
            src = None
        linked_disputes = []
        for df in note.disputes.all():
            if not include_private and df.is_resolved:
                continue
            d_src = df.source
            if d_src and not _can_serialize_private(d_src, include_private=include_private, request_user=request_user):
                d_src = None
            linked_disputes.append({
                'id': df.id,
                'field_name': df.field_name,
                'claim_label': df.claim_label or '',
                'alternative_value': df.alternative_value,
                'citation_detail': df.citation_detail or '',
                'notes': df.notes or '',
                'source_id': d_src.id if d_src else None,
                'source_title': d_src.title if d_src else '',
                'is_resolved': bool(df.is_resolved),
            })
        p_meta = note.passage_meta if isinstance(getattr(note, 'passage_meta', None), dict) else {}
        if not p_meta and getattr(note, 'staged_passage_id', None) and getattr(note, 'staged_passage', None):
            sp = note.staged_passage
            p_meta = {
                'passage_id': sp.passage_id or '',
                'citation_detail': note.citation_detail or sp.citation_detail or '',
                'page_range': sp.page_range or '',
                'full_quote': (sp.quote or '').strip(),
                'batch_id': sp.batch_id,
            }
        passage_provenance = None
        if p_meta and (p_meta.get('full_quote') or p_meta.get('passage_id') or p_meta.get('page_range')):
            passage_provenance = {
                'passage_id': p_meta.get('passage_id') or '',
                'citation_detail': p_meta.get('citation_detail') or (note.citation_detail or ''),
                'page_range': p_meta.get('page_range') or '',
                'full_quote': p_meta.get('full_quote') or '',
                'batch_id': p_meta.get('batch_id'),
                'staged_passage_id': getattr(note, 'staged_passage_id', None),
            }
        items.append({
            'id': note.id,
            'note_type': note.note_type or 'fact',
            'note_type_label': note.get_note_type_display(),
            'label': note.label or '',
            'date_context': note.date_context or '',
            'text': note.text or '',
            'source_id': src.id if src else None,
            'source': serialize_source(src, sources_cache, include_private) if src else None,
            'citation_detail': note.citation_detail or '',
            'dispute_group': note.dispute_group or '',
            'disputes': linked_disputes,
            'sequence': note.sequence,
            'is_private': bool(note.is_private),
            'passage_provenance': passage_provenance,
        })
    return items

def serialize_research_questions(questions_manager, request_user=None, include_private=False):
    if not request_user or not request_user.is_authenticated:
        return []
    rank = {'open': 0, 'deferred': 1, 'answered': 2}
    items = [
        {
            'id': rq.id,
            'question': rq.question,
            'answer': rq.answer or '',
            'status': rq.status,
            'status_label': rq.get_status_display(),
            'priority': rq.priority,
            'priority_label': rq.get_priority_display(),
            'owner': rq.owner.username if rq.owner else None,
            'created_at': rq.created_at.isoformat() if rq.created_at else None,
        }
        for rq in questions_manager.all()
        if include_private or (rq.owner == request_user and rq.status == 'open')
    ]
    if include_private:
        items.sort(key=lambda x: rank.get(x['status'], 9))
    return items

def serialize_source(source, sources_cache=None, include_private=False, request_user=None):
    """
    Serializes a Source. Uses a cache to avoid duplicate objects in the main entities list.
    """
    if not source:
        return None
    
    if sources_cache is not None and source.id not in sources_cache:
        orig_prec, orig_gran = _serialized_date_meta(source, 'original_date')
        data = {
            'id': source.id,
            'title': source.title,
            'source_tier': source.source_tier,
            'source_tier_label': source.get_source_tier_display(),
            'author': source.author,
            'url': source.url,
            'publication_date': source.publication_date,
            'archive_reference': source.archive_reference or '',
            'original_date': source.get_historical_iso('original_date'),
            'original_date_precision': orig_prec,
            'original_date_granularity': orig_gran,
            'parent_title': source.parent.title if source.parent else None,
            'tags': serialize_tags(source.tags),
            'attachments': serialize_attachments(source.attachments, include_private),
            'is_private': source.is_private,
        }
        if include_private:
            data.update({
                'needs_research': source.needs_research,
                'owner': source.owner.username if source.owner else None,
                'created_at': source.created_at.isoformat() if source.created_at else None,
            })
        sources_cache[source.id] = data
        data['sourced_notes'] = serialize_sourced_notes(
            source.sourced_notes,
            sources_cache,
            include_private=include_private,
            request_user=request_user,
        )
    
    return {
        'id': source.id,
        'title': source.title,
        'source_tier': source.source_tier,
        'source_tier_label': source.get_source_tier_display(),
    }

def resolve_location_name(location, event_date=None):
    if not location:
        return None
    if isinstance(location, str):
        return location
    if not event_date:
        return location.name
    return location.name_at_jdn(event_date)

def resolve_location_full_name(location, event_date=None, _seen=None):
    if not location:
        return None
    if isinstance(location, str):
        return location
    if _seen is None:
        _seen = set()
    if getattr(location, 'pk', None) in _seen:
        return location.name
    if getattr(location, 'pk', None) is not None:
        _seen.add(location.pk)

    local_name = resolve_location_name(location, event_date)
    if hasattr(location, 'parent') and location.parent:
        parent_name = resolve_location_full_name(location.parent, event_date, _seen=_seen)
        return f"{parent_name} > {local_name}"
    return local_name

def resolve_location_coordinates(location):
    """
    Returns `(effective_coordinates, is_approximate, source_location_name)`.
    Walks up the `parent` chain with a cycle guard if `location.coordinates` is empty.
    """
    if not location:
        return None, False, None
    own = (location.coordinates or '').strip()
    if own:
        return own, False, None
    seen = set()
    if getattr(location, 'pk', None) is not None:
        seen.add(location.pk)
    curr = getattr(location, 'parent', None)
    depth = 0
    while curr is not None and depth < 10:
        curr_pk = getattr(curr, 'pk', None)
        if curr_pk is not None:
            if curr_pk in seen:
                break
            seen.add(curr_pk)
        coords = (curr.coordinates or '').strip()
        if coords:
            return coords, True, curr.name
        curr = getattr(curr, 'parent', None)
        depth += 1
    return None, False, None


def serialize_location_alias(alias):
    return {
        'id': alias.id,
        'name': alias.name,
        'valid_from': alias.get_historical_iso('valid_from'),
        'valid_to': alias.get_historical_iso('valid_to'),
    }

def serialize_location(location, sources_cache=None, event_date=None, request_user=None, include_private=False):
    """
    Serializes a Location, including its aliases and research metadata.
    """
    if not location:
        return None
    
    image_url = _safe_image_url(location.image)
    image_path = _safe_image_url(location.image, relative=True) if include_private else None

    resolved_short_name = resolve_location_name(location, event_date)
    resolved_full_name = resolve_location_full_name(location, event_date)
    eff_coords, coords_approx, coords_src_name = resolve_location_coordinates(location)

    data = {
        'id': location.id,
        'name': location.name, # Base name for re-linking
        'display_name': resolved_full_name,
        'parent_name': location.parent.name if location.parent else None,
        'coordinates': location.coordinates,
        'effective_coordinates': eff_coords,
        'coordinates_approximate': coords_approx,
        'coordinates_source_name': coords_src_name,
        'description': location.description,
        'image': image_url,
        'image_attribution': location.image_attribution or '',
        'image_source_url': location.image_source_url or '',
        'image_license': location.image_license or '',
        'link': location.link,
        'wikipedia_url': location.wikipedia_url,
        'established_date': location.get_historical_iso('established_date'),
        'established_date_precision': _serialized_date_meta(location, 'established_date')[0],
        'established_date_granularity': _serialized_date_meta(location, 'established_date')[1],
        'ceased_date': location.get_historical_iso('ceased_date'),
        'ceased_date_precision': _serialized_date_meta(location, 'ceased_date')[0],
        'ceased_date_granularity': _serialized_date_meta(location, 'ceased_date')[1],
        'owner': location.owner.username if location.owner else None,
        'timeline_ids': [t.id for t in location.timelines.all()],
        'tags': serialize_tags(location.tags),
        'attachments': serialize_attachments(location.attachments, include_private),
        'aliases': [serialize_location_alias(a) for a in location.aliases.all()],
        'disputed_facts': serialize_disputed_facts(location.disputed_facts, sources_cache, include_private=include_private, request_user=request_user),
        'sourced_notes': serialize_sourced_notes(location.sourced_notes, sources_cache, include_private=include_private, request_user=request_user),
        'citations': serialize_entity_citations(location.citations, sources_cache, include_private=include_private, request_user=request_user),
        'research_questions': serialize_research_questions(location.research_questions, request_user, include_private=include_private),
        'is_private': location.is_private,
    }

    if include_private:
        data.update({
            'image_path': image_path,
            'needs_research': location.needs_research,
            'resolved_disputed_facts': serialize_resolved_disputed_facts(location.disputed_facts, sources_cache),
            'created_at': location.created_at.isoformat() if location.created_at else None,
        })

    return data

def serialize_person_alias(alias):
    return {
        'id': alias.id,
        'name': alias.name,
        'alias_type': alias.alias_type,
        'alias_type_label': alias.get_alias_type_display(),
        'valid_from': alias.get_historical_iso('valid_from'),
        'valid_from_jdn': alias.get_historical_jdn('valid_from'),
        'valid_to': alias.get_historical_iso('valid_to'),
        'valid_to_jdn': alias.get_historical_jdn('valid_to'),
    }


def serialize_person(person, sources_cache=None, include_details=True, relationship_cache=None, request_user=None, include_private=False, include_family_tree=False):
    """
    Serializes a Person. Supports Full Archive parity.
    Pass include_family_tree=True only when a full person detail is needed
    (e.g. person_detail_json). Avoid during bulk event loading — it runs
    expensive graph traversal queries per person.
    """
    if not person:
        return None
    
    data = {
        'id': person.id,
        'name': person.name,
        'is_private': person.is_private,
    }
    
    if include_details:
        relationships_data = []
        for r in person.get_relationships(relationship_cache=relationship_cache):
            to_p = r['to_person']
            if not _can_serialize_private(to_p, include_private=include_private, request_user=request_user):
                continue
            rel_src = r.get('source')
            if rel_src and not _can_serialize_private(rel_src, include_private=include_private, request_user=request_user):
                rel_src = None
            rel_start_iso = r.get('start_date_iso') or (r['start_date'].isoformat() if r.get('start_date') else None)
            rel_end_iso = r.get('end_date_iso') or (r['end_date'].isoformat() if r.get('end_date') else None)
            relationships_data.append({
                'id': r.get('id'),
                'to_person': to_p.name,
                'to_person_id': to_p.id,
                'type': r['relationship_type'],
                'type_label': r.get('relationship_label') or PersonRelationship.LABEL_MAP.get(
                    r['relationship_type'], r['relationship_type'].replace('_', ' ').title()
                ),
                'is_familial': r.get('is_familial', r['relationship_type'] in PersonRelationship.FAMILIAL_TYPES),
                # Legacy UI Compatibility
                'start': rel_start_iso,
                'end': rel_end_iso,
                # Deep Archive Parity
                'start_date': rel_start_iso,
                'start_date_precision': r.get('start_date_precision', 'exact'),
                'start_date_granularity': r.get('start_date_granularity', 'day'),
                'end_date': rel_end_iso,
                'end_date_precision': r.get('end_date_precision', 'exact'),
                'end_date_granularity': r.get('end_date_granularity', 'day'),
                'notes': r.get('notes'),
                'source': serialize_source(rel_src, sources_cache, include_private) if rel_src else None,
                'citation_detail': r.get('citation_detail') or '',
                'raw_type': r.get('raw_relationship_type'),
                'is_from_self': r.get('is_from_self', not r.get('is_auto', False)),
                'is_auto': r.get('is_auto', False)
            })
            
        data.update({
            'gender': person.gender,
            'gender_custom': person.gender_custom,
            'disambiguation': person.disambiguation,
            'description': person.description,
            'image': _safe_image_url(person.image),
            'image_attribution': person.image_attribution or '',
            'image_source_url': person.image_source_url or '',
            'image_license': person.image_license or '',
            'link': person.link,
            'wikipedia_url': person.wikipedia_url,
            'birth_date': person.get_historical_iso('birth_date'),
            'birth_date_jdn': person.get_historical_jdn('birth_date'),
            'birth_date_precision': _serialized_date_meta(person, 'birth_date')[0],
            'birth_date_granularity': _serialized_date_meta(person, 'birth_date')[1],
            'birth_location_name': person.birth_location.name if person.birth_location else None,
            'death_date': person.get_historical_iso('death_date'),
            'death_date_jdn': person.get_historical_jdn('death_date'),
            'death_date_precision': _serialized_date_meta(person, 'death_date')[0],
            'death_date_granularity': _serialized_date_meta(person, 'death_date')[1],
            'death_location_name': person.death_location.name if person.death_location else None,
            'burial_location': person.burial_location,
            'relationships': relationships_data,
            'aliases': [serialize_person_alias(a) for a in person.aliases.all()],
            'family_tree': person.get_family_tree_data(relationship_cache=relationship_cache) if include_family_tree else None,
            'timeline_ids': [t.id for t in person.timelines.all()],
            'tags': serialize_tags(person.tags),
            'attachments': serialize_attachments(person.attachments, include_private),
            'disputed_facts': serialize_disputed_facts(person.disputed_facts, sources_cache, include_private=include_private, request_user=request_user),
            'sourced_notes': serialize_sourced_notes(person.sourced_notes, sources_cache, include_private=include_private, request_user=request_user),
            'citations': serialize_entity_citations(person.citations, sources_cache, include_private=include_private, request_user=request_user),
            'research_questions': serialize_research_questions(person.research_questions, request_user, include_private=include_private)
        })

        if include_private:
            data.update({
                'image_path': _safe_image_url(person.image, relative=True),
                'needs_research': person.needs_research,
                'resolved_disputed_facts': serialize_resolved_disputed_facts(person.disputed_facts, sources_cache),
                'owner': person.owner.username if person.owner else None,
                'created_at': person.created_at.isoformat() if person.created_at else None,
            })
    
    return data

def serialize_timeline(timeline, include_private=False, request_user=None):
    data = {
        'id': timeline.id,
        'name': timeline.name,
        'parent_name': timeline.parent.name if timeline.parent else None,
        'description': timeline.description,
        'map_basemap': getattr(timeline, 'map_basemap', 'default') or 'default',
        'calendar_config': getattr(timeline, 'calendar_config', None) or {},
        'default_window_start': getattr(timeline, 'default_window_start', '') or '',
        'default_window_end': getattr(timeline, 'default_window_end', '') or '',
        'is_default': timeline.is_default,
        'is_private': timeline.is_private,
        'sourced_notes': serialize_sourced_notes(timeline.sourced_notes, None, include_private=include_private, request_user=request_user),
        'owner': timeline.owner.username if timeline.owner else None,
    }
    if include_private:
        data.update({
            'needs_research': timeline.needs_research,
            'created_at': timeline.created_at.isoformat() if timeline.created_at else None,
        })
    return data

def serialize_person_relationship(rel):
    s_prec, s_gran = _serialized_date_meta(rel, 'start_date')
    e_prec, e_gran = _serialized_date_meta(rel, 'end_date')
    return {
        'from_person_name': rel.from_person.name,
        'to_person_name': rel.to_person.name,
        'relationship_type': rel.relationship_type,
        'start_date': rel.get_historical_iso('start_date'),
        'start_date_precision': s_prec,
        'start_date_granularity': s_gran,
        'end_date': rel.get_historical_iso('end_date'),
        'end_date_precision': e_prec,
        'end_date_granularity': e_gran,
        'notes': rel.notes,
        'source_id': rel.source_id,
        'source_title': rel.source.title if rel.source else None,
        'citation_detail': rel.citation_detail or '',
    }

def serialize_story(story, request_user=None, include_private=False, sources_cache=None):
    """
    Serializes a Story with owner and tags.
    Note: uses ``'title'`` (not ``'name'``) to match the Story model field.
    """
    data = {
        'id': story.id,
        'title': story.title,
        'subtitle': story.subtitle or '',
        'description': story.description,
        'cover_image': _safe_image_url(story.cover_image),
        'conclusion': story.conclusion,
        'color': story.color,
        'tags': serialize_tags(story.tags),
        'sourced_notes': serialize_sourced_notes(story.sourced_notes, sources_cache, include_private=include_private, request_user=request_user),
        'owner': story.owner.username if story.owner else None,
        'research_questions': serialize_research_questions(story.research_questions, request_user)
    }

    if include_private:
        data.update({
            'needs_research': story.needs_research,
            'is_private': story.is_private,
        })
    return data

def serialize_event(event, sources_cache=None, request_user=None, include_private=False):
    """
    Serializes a TimelineEvent with 100% field parity for Deep Archive.
    """
    images = []
    main_url = _safe_image_url(event.image)
    main_path = _safe_image_url(event.image, relative=True) if include_private else None
    
    if main_url:
        images.append({
            'url': main_url,
            'path': main_path,
            'caption': event.title,
            'image_attribution': '',
            'image_source_url': '',
            'image_license': '',
        })

    featured_url = main_url
    for img in event.additional_images.all():
        url = _safe_image_url(img.image)
        path = _safe_image_url(img.image, relative=True) if include_private else None
        if url and url != featured_url:
            images.append({
                'id': img.id,
                'url': url,
                'path': path,
                'caption': img.caption or event.title,
                'image_attribution': img.image_attribution or '',
                'image_source_url': img.image_source_url or '',
                'image_license': img.image_license or '',
            })

    start_iso = event.get_historical_iso('start_date')
    end_iso = event.get_historical_iso('end_date')
    start_jdn = event.get_historical_jdn('start_date')
    end_jdn = event.get_historical_jdn('end_date') or start_jdn
    ev_loc = event.location if _can_serialize_private(event.location, include_private=include_private, request_user=request_user) else None
    ev_end_loc = event.end_location if _can_serialize_private(event.end_location, include_private=include_private, request_user=request_user) else None
    loc_alias = ev_loc.resolve_alias_at_jdn(start_jdn) if ev_loc else None
    end_loc_alias = ev_end_loc.resolve_alias_at_jdn(end_jdn) if ev_end_loc else None
    loc_eff_coords, loc_coords_approx, loc_coords_src = resolve_location_coordinates(ev_loc)
    end_eff_coords, end_coords_approx, end_coords_src = resolve_location_coordinates(ev_end_loc)
    timelines_list = list(event.timelines.all())
    data = {
        'id': event.id,
        # Legacy UI Compatibility (Vis.js requires 'content' and 'start')
        'content': event.title,
        'start': start_iso,
        'end': end_iso,
        # Tooltip for vis.js
        'title': event.description[:100] + '...' if event.description else event.title,

        # Deep Archive Parity (Field-accurate names)
        'event_title': event.title,
        'parent_id': event.parent_id,
        'parent_title': event.parent.title if event.parent else None,
        'description': event.description,
        'start_date': start_iso,
        'start_date_jdn': start_jdn,
        'start_date_precision': _serialized_date_meta(event, 'start_date')[0],
        'start_date_granularity': _serialized_date_meta(event, 'start_date')[1],
        'start_time': event.start_time.strftime('%H:%M:%S') if event.start_time else None,
        'end_date': end_iso,
        'end_date_jdn': event.get_historical_jdn('end_date'),
        'end_date_precision': _serialized_date_meta(event, 'end_date')[0],
        'end_date_granularity': _serialized_date_meta(event, 'end_date')[1],
        'end_time': event.end_time.strftime('%H:%M:%S') if event.end_time else None,
        'day_order': event.day_order,
        'is_era_band': bool(event.is_era_band),
        'location_name': ev_loc.name if ev_loc else None,
        'location': {
            'id': ev_loc.id,
            'name': ev_loc.name,
            'display_name': loc_alias.name if loc_alias is not None else ev_loc.name,
            'alias_valid_from': loc_alias.get_historical_iso('valid_from') if loc_alias is not None else None,
            'alias_valid_to': loc_alias.get_historical_iso('valid_to') if loc_alias is not None else None,
            'coordinates': ev_loc.coordinates,
            'effective_coordinates': loc_eff_coords,
            'coordinates_approximate': loc_coords_approx,
            'coordinates_source_name': loc_coords_src,
        } if ev_loc else None,
        'end_location_name': ev_end_loc.name if ev_end_loc else None,
        'end_location': {
            'id': ev_end_loc.id,
            'name': ev_end_loc.name,
            'display_name': end_loc_alias.name if end_loc_alias is not None else ev_end_loc.name,
            'alias_valid_from': end_loc_alias.get_historical_iso('valid_from') if end_loc_alias is not None else None,
            'alias_valid_to': end_loc_alias.get_historical_iso('valid_to') if end_loc_alias is not None else None,
            'coordinates': ev_end_loc.coordinates,
            'effective_coordinates': end_eff_coords,
            'coordinates_approximate': end_coords_approx,
            'coordinates_source_name': end_coords_src,
        } if ev_end_loc else None,
        'is_approximate_route': bool(event.is_approximate_route),
        'owner': event.owner.username if event.owner else None,
        'is_private': event.is_private,
        'timelines': [tl.name for tl in timelines_list],
        'timeline_ids': [tl.id for tl in timelines_list],
        'people': [p.name for p in event.people.all()],
        'participants': serialize_event_participants(event.participants, sources_cache, include_private=include_private, request_user=request_user, event_jdn=start_jdn),
        'tags': serialize_tags(event.tags),
        'attachments': serialize_attachments(event.attachments, include_private),
        'disputed_facts': serialize_disputed_facts(event.disputed_facts, sources_cache, include_private=include_private, request_user=request_user),
        'sourced_notes': serialize_sourced_notes(event.sourced_notes, sources_cache, include_private=include_private, request_user=request_user),
        'citations': serialize_entity_citations(event.citations, sources_cache, include_private=include_private, request_user=request_user),
        'research_questions': serialize_research_questions(event.research_questions, request_user, include_private=include_private),
        'images': images,
        'link': event.link,
        'wikipedia_url': event.wikipedia_url,
        'stories': [], # Filled by view
    }

    if include_private:
        data.update({
            'image_path': main_path,
            'needs_research': event.needs_research,
            'resolved_disputed_facts': serialize_resolved_disputed_facts(event.disputed_facts, sources_cache),
            'created_at': event.created_at.isoformat() if event.created_at else None,
        })
    
    return data


def serialize_merge_audit_log(log):
    """Serializes a MergeAuditLog record for API responses and JSON backups."""
    return {
        'id': log.id,
        'entity_type': log.entity_type,
        'survivor_id': log.survivor_id,
        'survivor_label': log.survivor_label,
        'absorbed_id': log.absorbed_id,
        'absorbed_label': log.absorbed_label,
        'snapshot_json': log.snapshot_json or {},
        'summary': log.summary or {},
        'merged_by': log.merged_by.username if log.merged_by else None,
        'merged_at': log.merged_at.isoformat() if log.merged_at else None,
    }
