import math
import re
import unicodedata
from difflib import SequenceMatcher

from django.contrib.contenttypes.models import ContentType
from django.db.models import Q

from .dates import jdn_to_astro
from .models import (
    EntityCitation,
    EventParticipant,
    Location,
    MapAnnotation,
    MapOverlay,
    Person,
    Source,
    SourcedNote,
    Timeline,
    TimelineEvent,
    format_date_with_precision,
)
from .permissions import (
    can_edit_entity,
    can_edit_timeline,
    can_use_workspace_editor,
    get_descendant_timeline_ids,
    get_editable_timeline_ids,
    is_global_researcher,
)

SUPPORTED_DUPLICATE_TYPES = ('person', 'location', 'source')

PERSON_HONORIFICS_AND_SUFFIXES = frozenset({
    'mr', 'mrs', 'ms', 'miss', 'dr', 'prof', 'rev', 'reverend', 'fr', 'father',
    'capt', 'captain', 'col', 'colonel', 'gen', 'general', 'maj', 'major',
    'lt', 'lieutenant', 'sgt', 'sergeant', 'cpl', 'corporal', 'pvt', 'private',
    'adm', 'admiral', 'cmdr', 'commander', 'sir', 'lady', 'lord', 'hon',
    'honorable', 'judge', 'gov', 'governor', 'sen', 'senator', 'rep', 'pres',
    'president', 'jr', 'sr', 'ii', 'iii', 'iv', 'esq', 'phd', 'md',
})

LEADING_ARTICLES = frozenset({'the', 'a', 'an'})
_YEAR_RE = re.compile(r'\b(1\d{3}|20\d{2})\b')
_PUNCT_RE = re.compile(r'[^\w\s]+', re.UNICODE)
_SPACE_RE = re.compile(r'\s+')


def _strip_accents_and_punct(text):
    """NFKD-normalizes text, strips accents/punctuation, lowercases, and collapses whitespace."""
    if not text:
        return ''
    norm = unicodedata.normalize('NFKD', str(text))
    no_marks = ''.join(ch for ch in norm if not unicodedata.combining(ch))
    cleaned = _PUNCT_RE.sub(' ', no_marks.lower())
    return _SPACE_RE.sub(' ', cleaned).strip()


def _person_tokens(name):
    """
    Returns `(full_tokens, no_middle_initial_tokens)` after stripping honorifics/suffixes
    when at least one non-honorific token remains.
    """
    cleaned = _strip_accents_and_punct(name)
    if not cleaned:
        return [], []
    raw_tokens = cleaned.split()
    filtered = [tok for tok in raw_tokens if tok not in PERSON_HONORIFICS_AND_SUFFIXES]
    tokens = filtered if filtered else raw_tokens
    if len(tokens) >= 3:
        no_mid = [tokens[0]] + [t for t in tokens[1:-1] if len(t) > 1] + [tokens[-1]]
    else:
        no_mid = list(tokens)
    return tokens, no_mid


def _normalize_person_name(name):
    _, no_mid = _person_tokens(name)
    return ' '.join(no_mid)


def _normalize_location_name(name):
    return _strip_accents_and_punct(name)


def _normalize_source_title(title):
    cleaned = _strip_accents_and_punct(title)
    if not cleaned:
        return ''
    tokens = cleaned.split()
    if len(tokens) > 1 and tokens[0] in LEADING_ARTICLES:
        return ' '.join(tokens[1:])
    return cleaned


def _is_initial_surname_match(tokens_a, tokens_b):
    """Checks for shared surname and matching first initial (e.g. 'J. Smith' vs 'John A. Smith')."""
    if len(tokens_a) < 2 or len(tokens_b) < 2:
        return False
    last_a, last_b = tokens_a[-1], tokens_b[-1]
    if len(last_a) < 2 or last_a != last_b:
        return False
    first_a, first_b = tokens_a[0], tokens_b[0]
    if not first_a or not first_b or first_a[0] != first_b[0]:
        return False
    return len(first_a) == 1 or len(first_b) == 1


def _jdn_to_year(jdn):
    if jdn is None:
        return None
    return jdn_to_astro(int(jdn))[0]


def _extract_source_year(src):
    jdn = src.get_historical_jdn('original_date')
    if jdn is not None:
        return _jdn_to_year(jdn)
    pub = src.publication_date or ''
    m = _YEAR_RE.search(pub)
    return int(m.group(1)) if m else None


def _parse_coordinates(raw):
    if not raw:
        return None
    parts = [p.strip() for p in str(raw).split(',')]
    if len(parts) != 2:
        return None
    try:
        lat = float(parts[0])
        lon = float(parts[1])
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return (lat, lon)


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _name_similarity(norm_a, norm_b):
    if not norm_a or not norm_b:
        return 0.0
    direct = SequenceMatcher(None, norm_a, norm_b).ratio()
    sorted_a = ' '.join(sorted(norm_a.split()))
    sorted_b = ' '.join(sorted(norm_b.split()))
    reordered = SequenceMatcher(None, sorted_a, sorted_b).ratio()
    return max(direct, reordered)


def _format_entity_date(obj, field_name):
    jdn = obj.get_historical_jdn(field_name)
    if jdn is None:
        return ''
    prec = getattr(obj, f'{field_name}_precision', 'exact') or 'exact'
    gran = getattr(obj, f'{field_name}_granularity', 'day') or 'day'
    return format_date_with_precision(jdn, prec, gran)


def _classify_tier(score):
    if score >= 0.90:
        return 'definite'
    if score >= 0.70:
        return 'probable'
    if score >= 0.50:
        return 'possible'
    return None


def _canonical_pair_key(entity_type, id_a, id_b):
    lo, hi = (id_a, id_b) if id_a < id_b else (id_b, id_a)
    return f'{entity_type}:{lo}:{hi}'


def _load_scoped_entities(entity_type, user, timeline_id):
    """Loads candidate entities scoped to `timeline_id` (optional) and editable by `user`."""
    scoped_tl_ids = None
    if timeline_id is not None:
        tl = Timeline.objects.get(pk=timeline_id)
        if not can_edit_timeline(user, tl):
            raise PermissionError("You do not have permission to scan this timeline.")
        scoped_tl_ids = get_descendant_timeline_ids([tl.id])

    global_researcher = is_global_researcher(user)
    editable_tl_ids = None if global_researcher else get_editable_timeline_ids(user)

    if entity_type == 'person':
        qs = Person.objects.select_related('birth_location', 'death_location').prefetch_related('aliases').order_by('id')
        if scoped_tl_ids is not None:
            p_ids = set(
                EventParticipant.objects.filter(event__timelines__id__in=scoped_tl_ids).values_list('person_id', flat=True)
            )
            p_ids.update(
                MapAnnotation.objects.filter(timeline_id__in=scoped_tl_ids).values_list('people__id', flat=True)
            )
            qs = qs.filter(id__in=[pid for pid in p_ids if pid])
        if not global_researcher:
            tl_p_ids = set(
                EventParticipant.objects.filter(event__timelines__id__in=editable_tl_ids).values_list('person_id', flat=True)
            )
            tl_p_ids.update(
                MapAnnotation.objects.filter(timeline_id__in=editable_tl_ids).values_list('people__id', flat=True)
            )
            qs = qs.filter(Q(owner=user) | Q(id__in=[pid for pid in tl_p_ids if pid]))

    elif entity_type == 'location':
        qs = Location.objects.select_related('parent').prefetch_related('aliases').order_by('id')
        if scoped_tl_ids is not None:
            ev_rows = TimelineEvent.objects.filter(timelines__id__in=scoped_tl_ids).values_list('location_id', 'end_location_id')
            l_ids = {lid for pair in ev_rows for lid in pair if lid}
            l_ids.update(
                MapAnnotation.objects.filter(timeline_id__in=scoped_tl_ids, location_id__isnull=False).values_list('location_id', flat=True)
            )
            qs = qs.filter(id__in=l_ids)
        if not global_researcher:
            ev_rows = TimelineEvent.objects.filter(timelines__id__in=editable_tl_ids).values_list('location_id', 'end_location_id')
            tl_l_ids = {lid for pair in ev_rows for lid in pair if lid}
            tl_l_ids.update(
                MapAnnotation.objects.filter(timeline_id__in=editable_tl_ids, location_id__isnull=False).values_list('location_id', flat=True)
            )
            qs = qs.filter(Q(owner=user) | Q(id__in=tl_l_ids))

    else:  # source
        qs = Source.objects.select_related('parent').order_by('id')
        if scoped_tl_ids is not None:
            ev_ids = set(TimelineEvent.objects.filter(timelines__id__in=scoped_tl_ids).values_list('id', flat=True))
            ev_ct = ContentType.objects.get_for_model(TimelineEvent)
            s_ids = set(
                EntityCitation.objects.filter(content_type=ev_ct, object_id__in=ev_ids).values_list('source_id', flat=True)
            )
            s_ids.update(
                SourcedNote.objects.filter(content_type=ev_ct, object_id__in=ev_ids, source_id__isnull=False).values_list('source_id', flat=True)
            )
            s_ids.update(
                EventParticipant.objects.filter(event_id__in=ev_ids, source_id__isnull=False).values_list('source_id', flat=True)
            )
            s_ids.update(
                MapOverlay.objects.filter(timeline_id__in=scoped_tl_ids, source_id__isnull=False).values_list('source_id', flat=True)
            )
            s_ids.update(
                MapAnnotation.objects.filter(timeline_id__in=scoped_tl_ids, source_id__isnull=False).values_list('source_id', flat=True)
            )
            qs = qs.filter(id__in=[sid for sid in s_ids if sid])
        if not global_researcher:
            ev_ids = set(TimelineEvent.objects.filter(timelines__id__in=editable_tl_ids).values_list('id', flat=True))
            ev_ct = ContentType.objects.get_for_model(TimelineEvent)
            tl_s_ids = set(
                EntityCitation.objects.filter(content_type=ev_ct, object_id__in=ev_ids).values_list('source_id', flat=True)
            )
            tl_s_ids.update(
                SourcedNote.objects.filter(content_type=ev_ct, object_id__in=ev_ids, source_id__isnull=False).values_list('source_id', flat=True)
            )
            tl_s_ids.update(
                EventParticipant.objects.filter(event_id__in=ev_ids, source_id__isnull=False).values_list('source_id', flat=True)
            )
            tl_s_ids.update(
                MapOverlay.objects.filter(timeline_id__in=editable_tl_ids, source_id__isnull=False).values_list('source_id', flat=True)
            )
            tl_s_ids.update(
                MapAnnotation.objects.filter(timeline_id__in=editable_tl_ids, source_id__isnull=False).values_list('source_id', flat=True)
            )
            qs = qs.filter(Q(owner=user) | Q(id__in=[sid for sid in tl_s_ids if sid]))

    entities = list(qs)
    if global_researcher:
        return entities
    return [obj for obj in entities if can_edit_entity(user, obj)]


def _preload_person_metadata(people):
    ids = [p.id for p in people]
    if not ids:
        return {}, {}, {}, {}

    event_ids_by_person = {pid: set() for pid in ids}
    location_ids_by_person = {pid: set() for pid in ids}

    for pid, eid, loc_id, end_loc_id in EventParticipant.objects.filter(person_id__in=ids).values_list(
        'person_id', 'event_id', 'event__location_id', 'event__end_location_id'
    ):
        event_ids_by_person[pid].add(eid)
        if loc_id:
            location_ids_by_person[pid].add(loc_id)
        if end_loc_id:
            location_ids_by_person[pid].add(end_loc_id)

    for p in people:
        if p.birth_location_id:
            location_ids_by_person[p.id].add(p.birth_location_id)
        if p.death_location_id:
            location_ids_by_person[p.id].add(p.death_location_id)

    all_loc_ids = {lid for lids in location_ids_by_person.values() for lid in lids}
    loc_name_map = dict(Location.objects.filter(id__in=all_loc_ids).values_list('id', 'name')) if all_loc_ids else {}

    ct = ContentType.objects.get_for_model(Person)
    citation_counts = {pid: 0 for pid in ids}
    for oid in EntityCitation.objects.filter(content_type=ct, object_id__in=ids).values_list('object_id', flat=True):
        if oid in citation_counts:
            citation_counts[oid] += 1

    return event_ids_by_person, location_ids_by_person, loc_name_map, citation_counts


def _preload_location_metadata(locations):
    ids = [loc.id for loc in locations]
    if not ids:
        return {}, {}

    event_ids_by_loc = {lid: set() for lid in ids}
    for eid, loc_id, end_loc_id in TimelineEvent.objects.filter(
        Q(location_id__in=ids) | Q(end_location_id__in=ids)
    ).values_list('id', 'location_id', 'end_location_id'):
        if loc_id in event_ids_by_loc:
            event_ids_by_loc[loc_id].add(eid)
        if end_loc_id in event_ids_by_loc:
            event_ids_by_loc[end_loc_id].add(eid)

    ct = ContentType.objects.get_for_model(Location)
    citation_counts = {lid: 0 for lid in ids}
    for oid in EntityCitation.objects.filter(content_type=ct, object_id__in=ids).values_list('object_id', flat=True):
        if oid in citation_counts:
            citation_counts[oid] += 1

    return {lid: len(eids) for lid, eids in event_ids_by_loc.items()}, citation_counts


def _preload_source_metadata(sources):
    ids = [s.id for s in sources]
    if not ids:
        return {}, {}

    citation_counts = {sid: 0 for sid in ids}
    event_ids_by_source = {sid: set() for sid in ids}
    ev_ct_id = ContentType.objects.get_for_model(TimelineEvent).id

    for sid, ct_id, oid in EntityCitation.objects.filter(source_id__in=ids).values_list('source_id', 'content_type_id', 'object_id'):
        citation_counts[sid] += 1
        if ct_id == ev_ct_id:
            event_ids_by_source[sid].add(oid)

    for sid, oid in SourcedNote.objects.filter(
        source_id__in=ids, content_type_id=ev_ct_id
    ).values_list('source_id', 'object_id'):
        event_ids_by_source[sid].add(oid)

    for sid, eid in EventParticipant.objects.filter(source_id__in=ids).values_list('source_id', 'event_id'):
        event_ids_by_source[sid].add(eid)

    return {sid: len(eids) for sid, eids in event_ids_by_source.items()}, citation_counts


def _score_person_pair(a, b, meta):
    event_ids_by_person, location_ids_by_person, loc_name_map, _ = meta

    # Hard-exclude contradictory exact birth or death years (> 2 years apart)
    b_jdn_a, b_jdn_b = a.get_historical_jdn('birth_date'), b.get_historical_jdn('birth_date')
    b_yr_a, b_yr_b = _jdn_to_year(b_jdn_a), _jdn_to_year(b_jdn_b)
    b_exact_a = (a.birth_date_precision or 'exact') == 'exact'
    b_exact_b = (b.birth_date_precision or 'exact') == 'exact'
    if b_yr_a is not None and b_yr_b is not None and b_exact_a and b_exact_b and abs(b_yr_a - b_yr_b) > 2:
        return None

    d_jdn_a, d_jdn_b = a.get_historical_jdn('death_date'), b.get_historical_jdn('death_date')
    d_yr_a, d_yr_b = _jdn_to_year(d_jdn_a), _jdn_to_year(d_jdn_b)
    d_exact_a = (a.death_date_precision or 'exact') == 'exact'
    d_exact_b = (b.death_date_precision or 'exact') == 'exact'
    if d_yr_a is not None and d_yr_b is not None and d_exact_a and d_exact_b and abs(d_yr_a - d_yr_b) > 2:
        return None

    toks_a, no_mid_a = _person_tokens(a.name)
    toks_b, no_mid_b = _person_tokens(b.name)
    norm_a = ' '.join(no_mid_a)
    norm_b = ' '.join(no_mid_b)
    if not norm_a or not norm_b:
        return None

    aliases_a = {_normalize_person_name(al.name): al.name for al in a.aliases.all() if _normalize_person_name(al.name)}
    aliases_b = {_normalize_person_name(al.name): al.name for al in b.aliases.all() if _normalize_person_name(al.name)}

    reasons = []
    base_score = 0.0
    exact_or_alias = False

    if norm_a == norm_b:
        base_score = 0.84
        exact_or_alias = True
        reasons.append("Exact normalized name match")
    elif norm_a in aliases_b:
        base_score = 0.84
        exact_or_alias = True
        reasons.append(f"Matches alias '{aliases_b[norm_a]}'")
    elif norm_b in aliases_a:
        base_score = 0.84
        exact_or_alias = True
        reasons.append(f"Matches alias '{aliases_a[norm_b]}'")
    else:
        sim = _name_similarity(norm_a, norm_b)
        if _is_initial_surname_match(toks_a, toks_b):
            base_score = 0.74
            reasons.append("Shared surname and matching first initial")
        if sim >= 0.82:
            cand = 0.72 + (sim - 0.82) * 0.5
            if cand > base_score:
                base_score = cand
            reasons.append(f"High name similarity ({int(round(sim * 100))}%)")
        shared_aliases = set(aliases_a.keys()) & set(aliases_b.keys())
        if shared_aliases:
            shared_key = sorted(shared_aliases)[0]
            if base_score < 0.62:
                base_score = 0.62
            else:
                base_score += 0.06
            reasons.append(f"Shared alias '{aliases_a[shared_key]}'")
        if base_score == 0.0 and 0.68 <= sim < 0.82:
            base_score = 0.52 + (sim - 0.68) * 1.0
            reasons.append(f"Similar name ({int(round(sim * 100))}%)")

    if base_score == 0.0:
        return None

    score = base_score
    corroborated = False

    if b_yr_a is not None and b_yr_b is not None and abs(b_yr_a - b_yr_b) <= 2:
        score += 0.08
        corroborated = True
        reasons.append(f"Compatible birth year ({b_yr_a} vs {b_yr_b})")

    if d_yr_a is not None and d_yr_b is not None and abs(d_yr_a - d_yr_b) <= 2:
        score += 0.06
        corroborated = True
        reasons.append(f"Compatible death year ({d_yr_a} vs {d_yr_b})")

    shared_events = event_ids_by_person[a.id] & event_ids_by_person[b.id]
    if shared_events:
        score += 0.07
        corroborated = True
        reasons.append(f"Share {len(shared_events)} event(s)")

    shared_locs = location_ids_by_person[a.id] & location_ids_by_person[b.id]
    if shared_locs:
        score += 0.06
        corroborated = True
        loc_id = sorted(shared_locs)[0]
        loc_label = loc_name_map.get(loc_id, f"Location #{loc_id}")
        reasons.append(f"Both linked to {loc_label}")

    if exact_or_alias and corroborated:
        score = max(score, 0.92)
    elif not exact_or_alias:
        score = min(score, 0.89)

    score = round(min(score, 0.99), 2)
    tier = _classify_tier(score)
    if not tier:
        return None
    return score, tier, reasons


def _score_location_pair(a, b):
    coords_a = _parse_coordinates(a.coordinates)
    coords_b = _parse_coordinates(b.coordinates)
    dist_km = None
    if coords_a and coords_b:
        dist_km = _haversine_km(coords_a[0], coords_a[1], coords_b[0], coords_b[1])
        if dist_km > 5.0:
            return None

    norm_a = _normalize_location_name(a.name)
    norm_b = _normalize_location_name(b.name)
    if not norm_a or not norm_b:
        return None

    aliases_a = {_normalize_location_name(al.name): al.name for al in a.aliases.all() if _normalize_location_name(al.name)}
    aliases_b = {_normalize_location_name(al.name): al.name for al in b.aliases.all() if _normalize_location_name(al.name)}

    reasons = []
    base_score = 0.0
    exact_or_alias = False

    if norm_a == norm_b:
        base_score = 0.84
        exact_or_alias = True
        reasons.append("Exact normalized location name match")
    elif norm_a in aliases_b:
        base_score = 0.84
        exact_or_alias = True
        reasons.append(f"Matches alias '{aliases_b[norm_a]}'")
    elif norm_b in aliases_a:
        base_score = 0.84
        exact_or_alias = True
        reasons.append(f"Matches alias '{aliases_a[norm_b]}'")
    else:
        sim = _name_similarity(norm_a, norm_b)
        if sim >= 0.82:
            base_score = 0.72 + (sim - 0.82) * 0.5
            reasons.append(f"High name similarity ({int(round(sim * 100))}%)")
        shared_aliases = set(aliases_a.keys()) & set(aliases_b.keys())
        if shared_aliases:
            shared_key = sorted(shared_aliases)[0]
            if base_score < 0.62:
                base_score = 0.62
            else:
                base_score += 0.06
            reasons.append(f"Shared alias '{aliases_a[shared_key]}'")
        if base_score == 0.0 and 0.68 <= sim < 0.82:
            base_score = 0.52 + (sim - 0.68) * 1.0
            reasons.append(f"Similar name ({int(round(sim * 100))}%)")

    if base_score == 0.0:
        return None

    score = base_score
    corroborated = False

    if dist_km is not None and dist_km <= 5.0:
        score += 0.10
        corroborated = True
        reasons.append(f"Coordinates within {dist_km:.1f} km")

    if a.parent_id and a.parent_id == b.parent_id:
        score += 0.06
        corroborated = True
        reasons.append(f"Same parent location ({a.parent.name})")

    est_a = _jdn_to_year(a.get_historical_jdn('established_date'))
    est_b = _jdn_to_year(b.get_historical_jdn('established_date'))
    if est_a is not None and est_b is not None and abs(est_a - est_b) <= 2:
        score += 0.05
        corroborated = True
        reasons.append(f"Compatible established year ({est_a} vs {est_b})")

    if exact_or_alias and corroborated:
        score = max(score, 0.92)
    elif not exact_or_alias:
        score = min(score, 0.89)

    score = round(min(score, 0.99), 2)
    tier = _classify_tier(score)
    if not tier:
        return None
    return score, tier, reasons


def _score_source_pair(a, b):
    norm_a = _normalize_source_title(a.title)
    norm_b = _normalize_source_title(b.title)
    if not norm_a or not norm_b:
        return None

    reasons = []
    base_score = 0.0
    exact_title = False

    if norm_a == norm_b:
        base_score = 0.84
        exact_title = True
        reasons.append("Exact normalized title match")
    else:
        sim = _name_similarity(norm_a, norm_b)
        if sim >= 0.82:
            base_score = 0.72 + (sim - 0.82) * 0.5
            reasons.append(f"High title similarity ({int(round(sim * 100))}%)")
        elif 0.68 <= sim < 0.82:
            base_score = 0.52 + (sim - 0.68) * 1.0
            reasons.append(f"Similar title ({int(round(sim * 100))}%)")

    if base_score == 0.0:
        return None

    score = base_score
    corroborated = False

    auth_a = _strip_accents_and_punct(a.author or '')
    auth_b = _strip_accents_and_punct(b.author or '')
    if auth_a and auth_b and _name_similarity(auth_a, auth_b) >= 0.85:
        score += 0.09
        corroborated = True
        reasons.append(f"Matching author ({a.author})")

    yr_a = _extract_source_year(a)
    yr_b = _extract_source_year(b)
    if yr_a is not None and yr_b is not None and abs(yr_a - yr_b) <= 1:
        score += 0.06
        corroborated = True
        reasons.append(f"Matching year ({yr_a})")

    if a.parent_id and a.parent_id == b.parent_id:
        score += 0.05
        corroborated = True
        reasons.append(f"Same parent source ({a.parent.title})")

    url_a = (a.url or '').strip().lower()
    url_b = (b.url or '').strip().lower()
    if url_a and url_b and url_a == url_b:
        score += 0.08
        corroborated = True
        reasons.append("Matching URL")

    if exact_title and corroborated:
        score = max(score, 0.92)
    elif not exact_title:
        score = min(score, 0.89)

    score = round(min(score, 0.99), 2)
    tier = _classify_tier(score)
    if not tier:
        return None
    return score, tier, reasons


def _summarize_person(p, event_ids_by_person, citation_counts):
    return {
        'id': p.id,
        'label': p.name,
        'disambiguation': p.disambiguation or '',
        'birth_date': _format_entity_date(p, 'birth_date'),
        'death_date': _format_entity_date(p, 'death_date'),
        'aliases': [al.name for al in p.aliases.all()],
        'event_count': len(event_ids_by_person.get(p.id, ())),
        'citation_count': citation_counts.get(p.id, 0),
    }


def _summarize_location(loc, event_counts, citation_counts):
    return {
        'id': loc.id,
        'label': loc.name,
        'parent_name': loc.parent.name if loc.parent_id and loc.parent else '',
        'coordinates': loc.coordinates or '',
        'established_date': _format_entity_date(loc, 'established_date'),
        'ceased_date': _format_entity_date(loc, 'ceased_date'),
        'aliases': [al.name for al in loc.aliases.all()],
        'event_count': event_counts.get(loc.id, 0),
        'citation_count': citation_counts.get(loc.id, 0),
    }


def _summarize_source(src, event_counts, citation_counts):
    return {
        'id': src.id,
        'label': src.title,
        'author': src.author or '',
        'publication_date': src.publication_date or _format_entity_date(src, 'original_date'),
        'source_tier': src.get_source_tier_display() if hasattr(src, 'get_source_tier_display') else src.source_tier,
        'event_count': event_counts.get(src.id, 0),
        'citation_count': citation_counts.get(src.id, 0),
    }


def find_duplicates(entity_type, user, timeline_id=None, dismissed_keys=None, limit=100):
    """
    Scans editable entities of `entity_type` ('person', 'location', 'source') for
    candidate duplicates, returning grouped 'definite', 'probable', and 'possible' pairs.
    """
    etype = (entity_type or '').strip().lower()
    if etype not in SUPPORTED_DUPLICATE_TYPES:
        raise ValueError(f"Unsupported duplicate entity type: {entity_type!r}")
    if not can_use_workspace_editor(user):
        raise PermissionError("Workspace editor access required.")

    dismissed = set(dismissed_keys or ())
    entities = _load_scoped_entities(etype, user, timeline_id)

    if etype == 'person':
        meta = _preload_person_metadata(entities)
        event_ids_by_person, _, _, citation_counts = meta
        summaries = {p.id: _summarize_person(p, event_ids_by_person, citation_counts) for p in entities}
    elif etype == 'location':
        event_counts, citation_counts = _preload_location_metadata(entities)
        summaries = {loc.id: _summarize_location(loc, event_counts, citation_counts) for loc in entities}
    else:
        event_counts, citation_counts = _preload_source_metadata(entities)
        summaries = {src.id: _summarize_source(src, event_counts, citation_counts) for src in entities}

    candidates = []
    n = len(entities)
    for i in range(n):
        a = entities[i]
        for j in range(i + 1, n):
            b = entities[j]
            pair_key = _canonical_pair_key(etype, a.id, b.id)
            if pair_key in dismissed:
                continue

            if etype == 'person':
                res = _score_person_pair(a, b, meta)
            elif etype == 'location':
                res = _score_location_pair(a, b)
            else:
                res = _score_source_pair(a, b)

            if res is None:
                continue

            score, tier, reasons = res
            sum_a = summaries[a.id]
            sum_b = summaries[b.id]
            weight_a = (sum_a['event_count'] + sum_a['citation_count'], -a.id)
            weight_b = (sum_b['event_count'] + sum_b['citation_count'], -b.id)
            left_sum, right_sum = (sum_a, sum_b) if weight_a >= weight_b else (sum_b, sum_a)

            candidates.append({
                'pair_key': pair_key,
                'entity_type': etype,
                'confidence_tier': tier,
                'score': score,
                'reasons': reasons,
                'left': left_sum,
                'right': right_sum,
            })

    candidates.sort(key=lambda c: (-c['score'], c['left']['id'], c['right']['id']))
    if limit and len(candidates) > limit:
        candidates = candidates[:limit]

    grouped = {'definite': [], 'probable': [], 'possible': []}
    for cand in candidates:
        grouped[cand['confidence_tier']].append(cand)

    return {
        'entity_type': etype,
        'timeline_id': timeline_id,
        'total_scanned': len(entities),
        'counts': {
            'definite': len(grouped['definite']),
            'probable': len(grouped['probable']),
            'possible': len(grouped['possible']),
            'total': len(candidates),
        },
        **grouped,
    }
