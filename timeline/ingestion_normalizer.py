"""
Generic, domain-agnostic deterministic normalizer for passage-grouped historical
ingestion payloads (and backward-compatible flat v2 staging payloads).

Enforces fixed per-type payload schemas, dynamic location hierarchy resolution
from explicit parent links, comma-delimited chains, and existing DB records,
conservative date/precision/granularity hygiene without fabricating `-01-01`,
alias/title hygiene, relationship canonicalization, and intra-batch coalescing.
"""

import re

from .dates import astro_to_jdn, jdn_to_astro, parse_historical_date
from .duplicates import (
    _normalize_location_name,
    _normalize_person_name,
    _strip_accents_and_punct,
)
from .models import (
    DATE_PRECISION_CHOICES,
    DisputedFact,
    GENDER_CHOICES,
    PERSON_ALIAS_TYPE_CHOICES,
    PersonRelationship,
    SOURCED_NOTE_TYPE_CHOICES,
)

VALID_RECORD_TYPES = (
    'person',
    'location',
    'event',
    'sourced_note',
    'relationship',
    'dispute',
)

VALID_RELEVANCE_LEVELS = ('high', 'medium', 'low')
VALID_PRECISIONS = {c[0] for c in DATE_PRECISION_CHOICES} | {'month', 'year'}
VALID_GRANULARITIES = {'day', 'month', 'year', 'decade', 'century'}
VALID_GENDERS = {c[0] for c in GENDER_CHOICES}
VALID_ALIAS_TYPES = {c[0] for c in PERSON_ALIAS_TYPE_CHOICES}
VALID_RELATIONSHIP_TYPES = {c[0] for c in PersonRelationship.RELATIONSHIP_CHOICES}
VALID_NOTE_TYPES = {c[0] for c in SOURCED_NOTE_TYPE_CHOICES}
VALID_DISPUTE_FIELDS = {c[0] for c in DisputedFact.DISPUTED_FIELD_CHOICES}

SYMMETRIC_RELATIONSHIP_TYPES = frozenset({
    'spouse',
    'sibling',
    'relative',
    'romantic_partner',
    'rival',
    'ally',
    'friend',
    'business_partner',
    'colleague',
    'associate',
})

FIXED_PAYLOAD_SCHEMAS = {
    'person': (
        'name',
        'disambiguation',
        'description',
        'birth_date',
        'birth_date_jdn',
        'birth_date_precision',
        'birth_date_granularity',
        'death_date',
        'death_date_jdn',
        'death_date_precision',
        'death_date_granularity',
        'gender',
        'burial_location',
        'wikipedia_url',
        'aliases',
        'roles',
        'notes',
    ),
    'location': (
        'name',
        'location_type',
        'parent_location',
        'export_uid',
        'parent_export_uid',
        'description',
        'coordinates',
        'established_date',
        'established_date_jdn',
        'established_date_precision',
        'established_date_granularity',
        'ceased_date',
        'ceased_date_jdn',
        'ceased_date_precision',
        'ceased_date_granularity',
        'aliases',
        'notes',
    ),
    'event': (
        'title',
        'parent_event',
        'parent_event_id',
        'description',
        'quote_snippets',
        'quote_snippet_attachments',
        'date_text',
        'start_date',
        'start_date_jdn',
        'start_date_precision',
        'start_date_granularity',
        'start_time',
        'end_date',
        'end_date_jdn',
        'end_date_precision',
        'end_date_granularity',
        'end_time',
        'day_order',
        'is_era_band',
        'location',
        'end_location',
        'is_approximate_route',
        'participants',
        'notes',
    ),
    'relationship': (
        'from_person',
        'to_person',
        'relationship_type',
        'date_text',
        'start_date',
        'start_date_jdn',
        'start_date_precision',
        'start_date_granularity',
        'end_date',
        'end_date_jdn',
        'end_date_precision',
        'end_date_granularity',
        'notes',
    ),
    'dispute': (
        'target_type',
        'target_name',
        'field_name',
        'claim_label',
        'alternative_value',
        'notes',
    ),
    'sourced_note': (
        'target_type',
        'target_name',
        'note_type',
        'label',
        'date_context',
        'text',
    ),
}

PASSAGE_INGESTION_JSON_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "TimeWritPassageIngestionBatch",
    "type": "object",
    "required": ["passages"],
    "properties": {
        "title": {"type": ["string", "null"]},
        "theme": {"type": ["string", "null"]},
        "target_timeline": {"type": ["integer", "string", "null"]},
        "source": {
            "type": ["object", "string", "null"],
            "properties": {
                "title": {"type": "string"},
                "author": {"type": ["string", "null"]},
                "publication_date": {"type": ["string", "null"]},
                "source_tier": {"type": ["string", "null"]},
            },
        },
        "passages": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["quote", "extractions"],
                "properties": {
                    "passage_id": {"type": "string"},
                    "page_range": {"type": ["string", "null"]},
                    "source_images": {"type": "array", "items": {"type": "string"}},
                    "citation_detail": {"type": "string"},
                    "quote": {"type": "string"},
                    "passage_summary": {"type": "string"},
                    "relevance": {"type": "string", "enum": list(VALID_RELEVANCE_LEVELS)},
                    "included": {"type": "boolean"},
                    "extractions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["record_type", "payload"],
                            "properties": {
                                "record_type": {"type": "string", "enum": list(VALID_RECORD_TYPES)},
                                "name_or_title": {"type": "string"},
                                "track_as_record": {"type": "boolean"},
                                "is_inferred": {"type": "boolean"},
                                "payload": {"type": "object"},
                            },
                        },
                    },
                },
            },
        },
    },
}

_DATE_FIELDS_BY_TYPE = {
    'person': ('birth_date', 'death_date'),
    'location': ('established_date', 'ceased_date'),
    'event': ('start_date', 'end_date'),
    'relationship': ('start_date', 'end_date'),
}

_TITLE_MINOR_WORDS = frozenset({
    'a', 'an', 'and', 'as', 'at', 'but', 'by', 'for', 'from', 'in', 'into',
    'nor', 'of', 'on', 'or', 'out', 'over', 'per', 'the', 'to', 'up', 'via', 'with',
})

_PRESERVE_UPPER_TOKENS = frozenset({
    'ok', 'o.k.', 'us', 'u.s.', 'usa', 'u.s.a.', 'uk', 'u.k.',
    'bce', 'ce', 'bc', 'ad', 'ii', 'iii', 'iv', 'vi', 'vii', 'viii', 'ix', 'xi', 'xii',
})

_HONORIFIC_TITLES = frozenset({
    'marshal', 'sheriff', 'deputy', 'dr', 'doctor', 'col', 'colonel',
    'gen', 'general', 'capt', 'captain', 'lt', 'lieutenant', 'maj', 'major',
    'sgt', 'sergeant', 'judge', 'rev', 'reverend', 'mr', 'mrs', 'ms', 'miss',
    'sir', 'lord', 'lady', 'king', 'queen', 'prince', 'princess', 'emperor',
    'empress', 'imperator', 'president', 'senator', 'governor', 'mayor',
    'constable', 'prof', 'professor', 'justice', 'magistrate', 'chief',
    'coroner', 'alderman', 'esquire', 'esq', 'hon', 'honorable',
})

_SPECULATIVE_RE = re.compile(
    r'\b(?:possibly|may\s+have|might\s+have|probably|likely|perhaps|presumably|supposedly|allegedly|circa|ca\.?|c\.)\b',
    re.IGNORECASE,
)

_SEASONAL_DATE_RE = re.compile(
    r'^(?:in\s+(?:the\s+)?)?(?:(?:early|mid|late)[\s-]+(?:spring|summer|autumn|fall|winter)|early|mid|late|spring|summer|autumn|fall|winter)\s+(?:of\s+)?(\d{3,5})(?:\s+(bce?|ce|ad))?$',
    re.IGNORECASE,
)

_MODIFIED_MONTH_DATE_RE = re.compile(
    r'^(?:in\s+)?(?:early|mid|late)[\s-]+([A-Za-z]+)\s+(\d{3,5})(?:\s+(bce?|ce|ad))?$',
    re.IGNORECASE,
)

_DISJUNCTIVE_DATE_RE = re.compile(
    r'^(?:circa|ca\.?|c\.)?\s*(\d{3,5})\s*(?:or|/)\s*(\d{3,5})(?:\s+(bce?|ce|ad))?$',
    re.IGNORECASE,
)

_RANGE_YEAR_RE = re.compile(
    r'^(\d{3,5})\s*[-–—]\s*(\d{3,5})(?:\s+(bce?|ce|ad))?$',
    re.IGNORECASE,
)

_ROUTE_HINT_RE = re.compile(
    r'\b(?:route|journey|march|expedition|wagon\s+train|multi-stop|travels?|traveled|travelled|voyage|trek|trail|relocat(?:e|ed|ing|ion)|mov(?:e|ed|ing)|migrat(?:e|ed|ing|ion)|depart(?:ed|ure))\b|\bvia\s+',
    re.IGNORECASE,
)

_REL_SYNONYM_MAP = {
    'wife': 'spouse',
    'husband': 'spouse',
    'married': 'spouse',
    'spouse': 'spouse',
    'father': 'parent',
    'mother': 'parent',
    'parent': 'parent',
    'son': 'child',
    'daughter': 'child',
    'child': 'child',
    'brother': 'sibling',
    'sister': 'sibling',
    'sibling': 'sibling',
    'kin': 'relative',
    'cousin': 'relative',
    'uncle': 'relative',
    'aunt': 'relative',
    'nephew': 'relative',
    'niece': 'relative',
    'grandparent': 'relative',
    'grandchild': 'relative',
    'relative': 'relative',
    'guardian': 'guardian',
    'ward': 'ward',
    'partner': 'associate',
    'romantic partner': 'romantic_partner',
    'romantic_partner': 'romantic_partner',
    'close friend': 'friend',
    'friend': 'friend',
    'ally': 'ally',
    'rival': 'rival',
    'enemy': 'rival',
    'business partner': 'business_partner',
    'business_partner': 'business_partner',
    'coworker': 'colleague',
    'co-worker': 'colleague',
    'peer': 'colleague',
    'colleague': 'colleague',
    'acquaintance': 'associate',
    'associate': 'associate',
    'employer': 'employer',
    'boss': 'employer',
    'employee': 'employee',
    'commanding officer': 'commanding_officer',
    'commanding_officer': 'commanding_officer',
    'commander': 'commanding_officer',
    'subordinate': 'subordinate',
    'mentor': 'mentor',
    'teacher': 'mentor',
    'student': 'student',
    'apprentice': 'student',
    'attorney': 'attorney',
    'lawyer': 'attorney',
    'counsel': 'attorney',
    'client': 'client',
    'witness': 'witness',
    'other': 'other',
}


def _clean_str(val, max_len=None):
    if val is None:
        return ''
    text = str(val).strip()
    if max_len is not None and len(text) > max_len:
        return text[:max_len]
    return text


def _clean_target_name(val):
    s = _collapse_ws(val)[:255]
    return '' if s in ('', '?') else s


def _collapse_ws(val):
    return ' '.join(str(val or '').split())


_BARE_PAGE_NUM_RE = re.compile(r'^\d+$')
_BARE_PAGE_RANGE_RE = re.compile(r'^(\d+)\s*[-–—]\s*(\d+)$')


def normalize_citation_detail(raw_val, max_len=255):
    """
    Normalizes bare numeric `citation_detail` values:
      - `"24"` -> `"p. 24"`
      - `"32-33"` -> `"pp. 32–33"`
    Leaves already-prefixed or archival citations untouched.
    """
    s = '' if raw_val is None else str(raw_val).strip()
    if not s:
        return ''
    if _BARE_PAGE_NUM_RE.fullmatch(s):
        return f"p. {s}"[:max_len]
    m_rng = _BARE_PAGE_RANGE_RE.fullmatch(s)
    if m_rng:
        return f"pp. {m_rng.group(1)}–{m_rng.group(2)}"[:max_len]
    return s[:max_len]


def smart_title_case(text):
    """Normalizes whitespace and applies clean Title Case without breaking acronyms or apostrophes."""
    cleaned = _collapse_ws(text)
    if not cleaned:
        return ''
    all_uniform = cleaned.islower() or cleaned.isupper()
    words = cleaned.split(' ')
    out = []
    last_idx = len(words) - 1
    for idx, word in enumerate(words):
        bare = word.strip('.,;:!?"\'()[]')
        bare_low = bare.lower()
        if bare_low in _PRESERVE_UPPER_TOKENS or word.lower() in _PRESERVE_UPPER_TOKENS:
            out.append(word.upper())
            continue
        if idx not in (0, last_idx) and bare_low in _TITLE_MINOR_WORDS and (all_uniform or word.islower()):
            out.append(word.lower())
            continue
        if '-' in word and not word.startswith('-'):
            parts = word.split('-')
            out.append('-'.join(
                (p[0].upper() + p[1:].lower()) if p and p.islower() else (p[0].upper() + p[1:] if p else p)
                for p in parts
            ))
            continue
        if word.islower() or word.isupper():
            # Preserve inner apostrophe casing like "Earp's" or "O'Brien"
            if "'" in word:
                apos_parts = word.split("'")
                rebuilt = [apos_parts[0].capitalize()]
                for ap in apos_parts[1:]:
                    if len(ap) == 1:
                        rebuilt.append(ap.lower())
                    else:
                        rebuilt.append(ap.capitalize() if len(apos_parts[0]) <= 2 else ap.lower())
                out.append("'".join(rebuilt))
            else:
                out.append(word[0].upper() + word[1:].lower() if len(word) > 1 else word.upper())
        else:
            out.append(word)
    return ' '.join(out)


def normalize_location_type(raw_type):
    """Standardizes location_type strings (e.g. 'city/port' -> 'city')."""
    txt = _collapse_ws(raw_type).lower()
    if not txt:
        return None
    primary = re.split(r'\s*[/|]\s*', txt)[0].strip()
    return primary[:60] if primary else None


def normalize_relationship_type(raw_type):
    txt = _collapse_ws(raw_type).lower().replace('-', ' ')
    if not txt:
        return 'associate'
    if txt in VALID_RELATIONSHIP_TYPES:
        return txt
    if txt in _REL_SYNONYM_MAP:
        return _REL_SYNONYM_MAP[txt]
    underscored = txt.replace(' ', '_')
    if underscored in VALID_RELATIONSHIP_TYPES:
        return underscored
    return 'other'


def _unpack_alias(raw_al):
    if isinstance(raw_al, dict):
        clean_name = _clean_str(raw_al.get('name') or raw_al.get('alias') or raw_al.get('value'), 255)
        raw_type = _clean_str(raw_al.get('alias_type')).lower()
        is_moniker = bool(raw_al.get('is_moniker')) or raw_type == 'moniker'
        alias_type = raw_type if raw_type in VALID_ALIAS_TYPES else ('nickname' if is_moniker else 'other')
        return clean_name, is_moniker, alias_type
    return _clean_str(raw_al, 255), False, 'other'


def _clean_aliases(raw_aliases, canonical_name, record_type, roles=None):
    if not isinstance(raw_aliases, list):
        return []
    canon_clean = _collapse_ws(canonical_name)
    canon_norm = _strip_accents_and_punct(canon_clean)
    role_norms = {_strip_accents_and_punct(r) for r in (roles or []) if _clean_str(r)}
    role_lows = {_collapse_ws(r).lower() for r in (roles or []) if _clean_str(r)}

    cleaned = []
    seen = set()
    for raw_al in raw_aliases:
        al_str, is_moniker, alias_type = _unpack_alias(raw_al)
        al_str = _collapse_ws(al_str)
        if not al_str:
            continue
        al_low = al_str.lower()
        al_norm = _strip_accents_and_punct(al_str)
        if not al_norm:
            continue
        if al_low == canon_clean.lower() or al_norm == canon_norm:
            continue
        if al_low in role_lows or al_norm in role_norms:
            continue
        toks = al_norm.split()
        if not toks:
            continue
        if record_type == 'person':
            if len(toks) == 1:
                if toks[0] in _HONORIFIC_TITLES:
                    continue
                if not (is_moniker and toks[0] not in canon_norm.split()):
                    continue
        elif record_type == 'location':
            if len(toks) == 1 and (len(toks[0]) <= 2 or toks[0] in canon_norm.split()):
                continue
        if al_low in seen:
            continue
        seen.add(al_low)
        if isinstance(raw_al, dict) and (is_moniker or (alias_type and alias_type != 'other')):
            entry = {'name': al_str}
            if _clean_str(raw_al.get('alias_type')):
                entry['alias_type'] = alias_type
            if is_moniker:
                entry['is_moniker'] = True
            cleaned.append(entry)
        else:
            cleaned.append(al_str)
    return cleaned


_TIME_STR_RE = re.compile(r'^(\d{1,2}):(\d{2})(?::(\d{2}))?$')


def _normalize_time_str(raw_val, label_for_error='time'):
    """Validates and normalizes `HH:MM` or `HH:MM:SS` strings, returning `None` when empty."""
    if raw_val in (None, ''):
        return None
    s = _collapse_ws(raw_val)
    if not s:
        return None
    m = _TIME_STR_RE.fullmatch(s)
    if not m:
        raise ValueError(f"{label_for_error} has invalid time format: {raw_val!r} (expected HH:MM or HH:MM:SS).")
    hh, mm, ss = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if hh > 23 or mm > 59 or ss > 59:
        raise ValueError(f"{label_for_error} has out-of-range time: {raw_val!r}.")
    return f"{hh:02d}:{mm:02d}:{ss:02d}" if ss else f"{hh:02d}:{mm:02d}"


def _normalize_day_order(raw_val, label_for_error='day_order'):
    """Parses optional integer `day_order`, rejecting booleans and non-integers."""
    if raw_val in (None, ''):
        return None
    if isinstance(raw_val, bool):
        raise ValueError(f"{label_for_error} must be an integer, not boolean.")
    if isinstance(raw_val, int):
        return raw_val
    s = _collapse_ws(raw_val)
    if not s:
        return None
    try:
        return int(s)
    except (TypeError, ValueError):
        raise ValueError(f"{label_for_error} has invalid integer: {raw_val!r}.")


def _clean_roles(raw_roles):
    if not isinstance(raw_roles, list):
        return []
    out = []
    seen = set()
    for item in raw_roles:
        r = _collapse_ws(item)
        if not r:
            continue
        key = r.lower()
        if key not in seen:
            seen.add(key)
            out.append(r[:100])
    return out


def _clean_participants(raw_participants):
    if not isinstance(raw_participants, list):
        return []
    out = []
    seen = set()
    for item in raw_participants:
        if isinstance(item, dict):
            pname = _collapse_ws(item.get('name'))
            prole = _collapse_ws(item.get('role')) or None
        else:
            pname = _collapse_ws(item)
            prole = None
        if not pname:
            continue
        key = (pname.lower(), (prole or '').lower())
        if key in seen:
            continue
        seen.add(key)
        out.append({'name': pname[:255], 'role': prole[:100] if prole else None})
    return out


def _clean_quote_snippets(raw_snippets, raw_attachments=None, fallback_quote=''):
    """
    Normalizes `quote_snippets` into `(snippets, attachments)` where `snippets` is a
    deduplicated list of non-empty verbatim quote strings (falling back to `[fallback_quote]`
    when absent/empty) and `attachments` is a parallel list of booleans.
    """
    items = []
    if isinstance(raw_snippets, list):
        items = raw_snippets
    elif isinstance(raw_snippets, str) and raw_snippets.strip():
        items = [raw_snippets]

    snippets = []
    derived_attach = []
    seen = set()
    for item in items:
        item_attach = True
        if isinstance(item, dict):
            txt = _clean_str(item.get('text') or item.get('quote') or item.get('snippet'))
            if 'attached' in item:
                item_attach = bool(item.get('attached'))
            elif 'attach' in item:
                item_attach = bool(item.get('attach'))
        else:
            txt = _clean_str(item)
        if not txt:
            continue
        key = txt.lower()
        if key in seen:
            continue
        seen.add(key)
        snippets.append(txt)
        derived_attach.append(item_attach)

    if not snippets:
        fb = _clean_str(fallback_quote)
        if fb:
            snippets = [fb]
            derived_attach = [True]

    if isinstance(raw_attachments, list):
        attachments = [
            bool(raw_attachments[i]) if i < len(raw_attachments) else True
            for i in range(len(snippets))
        ]
    else:
        attachments = derived_attach if len(derived_attach) == len(snippets) else [True] * len(snippets)

    return snippets, attachments


def _format_dispute_positions(raw_positions):
    """Formats non-canonical dispute `positions` lists/strings into readable claim text."""
    if isinstance(raw_positions, str):
        return _clean_str(raw_positions)
    if not isinstance(raw_positions, list):
        return ''
    parts = []
    for item in raw_positions:
        if isinstance(item, dict):
            label = _clean_str(item.get('source') or item.get('label') or item.get('author'))
            body = _clean_str(
                item.get('position')
                or item.get('claim')
                or item.get('text')
                or item.get('value')
                or item.get('summary')
                or item.get('description')
            )
            if label and body:
                parts.append(f"{label}: {body}")
            elif body or label:
                parts.append(body or label)
        else:
            s = _clean_str(item)
            if s:
                parts.append(s)
    if not parts:
        return ''
    sep = ' vs. ' if len(parts) == 2 else '; '
    return sep.join(parts)


_WORD_ORDINALS = {
    'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5,
    'sixth': 6, 'seventh': 7, 'eighth': 8, 'ninth': 9, 'tenth': 10,
    'eleventh': 11, 'twelfth': 12, 'thirteenth': 13, 'fourteenth': 14, 'fifteenth': 15,
    'sixteenth': 16, 'seventeenth': 17, 'eighteenth': 18, 'nineteenth': 19, 'twentieth': 20,
    'twenty-first': 21, 'twenty first': 21,
}

_CENTURY_PHRASE_RE = re.compile(
    r'^(?:(early|mid|late)\s*[-\s]*)?([a-z-]+|\d{1,3}(?:st|nd|rd|th))\s+(?:century|c\.?)(?:\s+(bce?|ce|ad))?$',
    re.IGNORECASE,
)


def _ordinal_suffix(n):
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def _normalize_century_words(text):
    """Converts phrases like 'early eighteenth century' to ('18th century', True)."""
    s = _collapse_ws(text)
    m = _CENTURY_PHRASE_RE.fullmatch(s)
    if not m:
        return s, False
    modifier = bool(m.group(1))
    raw_num = m.group(2).lower()
    era = f" {m.group(3)}" if m.group(3) else ''
    if raw_num in _WORD_ORDINALS:
        ord_str = _ordinal_suffix(_WORD_ORDINALS[raw_num])
        return f"{ord_str} century{era}", modifier
    if re.fullmatch(r'\d{1,3}(?:st|nd|rd|th)', raw_num):
        return f"{raw_num} century{era}", modifier
    return s, False


def _normalize_date_value(
    raw_date,
    raw_jdn=None,
    raw_precision=None,
    raw_granularity=None,
    *,
    date_text=None,
    calendar_config=None,
    strict_unparseable=True,
    label_for_error='date',
):
    """
    Conservatively parses a date value without fabricating `-01-01` or stamping
    coarse/uncertain dates as `exact`.
    Returns `(clean_str_or_none, jdn_or_none, precision_or_none, granularity_or_none, inferred_flag)`.
    """
    inferred_flag = False
    if raw_jdn is not None and (isinstance(raw_jdn, bool) or not isinstance(raw_jdn, int)):
        raise ValueError(f"{label_for_error} has invalid integer jdn: {raw_jdn!r}.")

    raw_gran_clean = _clean_str(raw_granularity).lower()
    if raw_gran_clean and raw_gran_clean not in VALID_GRANULARITIES:
        raise ValueError(f"{label_for_error} has invalid granularity: {raw_gran_clean!r}.")

    raw_prec_clean = _clean_str(raw_precision).lower()

    if raw_date in (None, ''):
        if raw_jdn is not None:
            return None, raw_jdn, (raw_prec_clean or 'exact'), (raw_gran_clean or 'day'), inferred_flag
        return None, None, None, None, inferred_flag

    s = _collapse_ws(raw_date)
    dtext = _collapse_ws(date_text or '')

    # Normalize word-ordinal centuries (e.g. "early eighteenth century" -> "18th century")
    s_cent, cent_mod = _normalize_century_words(s)
    if s_cent != s:
        s = s_cent
        if cent_mod:
            inferred_flag = True

    # Detect uncertainty prefixes
    prefix_prec = 'circa' if cent_mod else None
    if re.match(r'^(?:c\.|ca\.|circa|about|approx\.?|around)\s+', s, re.IGNORECASE):
        prefix_prec = 'circa'
    elif re.match(r'^(?:bef\.|before|by|prior\s+to)\s+', s, re.IGNORECASE):
        prefix_prec = 'before'
    elif re.match(r'^(?:aft\.|after|since)\s+', s, re.IGNORECASE):
        prefix_prec = 'after'

    # Strip fabricated -01-01 if granularity/precision/date_text indicates year-only
    m_jan1 = re.fullmatch(
        r'((?:(?:c\.|ca\.|circa|about|approx\.?|around|bef\.|before|by|prior\s+to|aft\.|after|since)\s+)?)([+-]?\d{1,6})-01-01',
        s,
        re.IGNORECASE,
    )
    if m_jan1 and raw_gran_clean != 'day':
        pref_part = m_jan1.group(1) or ''
        yr_only = m_jan1.group(2)
        dtext_is_year_only = bool(dtext and re.fullmatch(r'(?:c\.|ca\.|circa|about)?\s*\d{3,5}(?:\s*(?:bce?|ce|ad))?', dtext, re.IGNORECASE))
        if raw_gran_clean == 'year' or raw_prec_clean == 'year' or dtext_is_year_only:
            yr_str = str(int(yr_only)) if not yr_only.startswith('-') else yr_only
            s = f"{pref_part}{yr_str}"

    # Disjunctive year: "1839 or 1840", "1839/1840" -> anchor to first year, circa, year granularity
    m_disj = _DISJUNCTIVE_DATE_RE.fullmatch(s)
    if m_disj:
        y1 = m_disj.group(1)
        era = f" {m_disj.group(3)}" if m_disj.group(3) else ''
        anchor_str = f"{y1}{era}"
        jdn, _ = parse_historical_date(anchor_str, calendar_config=calendar_config)
        if raw_jdn is not None and jdn is not None and raw_jdn != jdn:
            raise ValueError(f"{label_for_error} has mismatched date ({s!r} -> JDN {jdn}) and jdn ({raw_jdn}).")
        return anchor_str, jdn, 'circa', 'year', True

    # Seasonal / sub-year prose: "summer 1875", "early 1881" -> anchor to year, circa, year granularity
    m_seas = _SEASONAL_DATE_RE.fullmatch(s)
    if m_seas:
        y1 = m_seas.group(1)
        era = f" {m_seas.group(2)}" if m_seas.group(2) else ''
        anchor_str = f"{y1}{era}"
        jdn, _ = parse_historical_date(anchor_str, calendar_config=calendar_config)
        if raw_jdn is not None and jdn is not None and raw_jdn != jdn:
            raise ValueError(f"{label_for_error} has mismatched date ({s!r} -> JDN {jdn}) and jdn ({raw_jdn}).")
        return anchor_str, jdn, 'circa', 'year', True

    # Sub-month modifier: "late October 1881", "early May 1877" -> month granularity, circa
    m_mod_mo = _MODIFIED_MONTH_DATE_RE.fullmatch(s)
    if m_mod_mo:
        era_part = f" {m_mod_mo.group(3)}" if m_mod_mo.group(3) else ''
        month_yr_str = f"{m_mod_mo.group(1)} {m_mod_mo.group(2)}{era_part}"
        jdn, inferred_gran = parse_historical_date(month_yr_str, calendar_config=calendar_config)
        if jdn is not None and inferred_gran == 'month':
            if raw_jdn is not None and raw_jdn != jdn:
                raise ValueError(f"{label_for_error} has mismatched date ({s!r} -> JDN {jdn}) and jdn ({raw_jdn}).")
            y, mo, _ = jdn_to_astro(jdn)
            clean_out = f"{y:04d}-{mo:02d}" if (y > 0 and not m_mod_mo.group(3)) else month_yr_str
            return clean_out, jdn, 'circa', 'month', True

    # Range like "1861-1865" -> handled as anchor start year unless handled by caller
    m_rng = _RANGE_YEAR_RE.fullmatch(s)
    if m_rng and len(m_rng.group(2)) >= 3:
        y1 = m_rng.group(1)
        era = f" {m_rng.group(3)}" if m_rng.group(3) else ''
        anchor_str = f"{y1}{era}"
        jdn, _ = parse_historical_date(anchor_str, calendar_config=calendar_config)
        return anchor_str, jdn, 'circa', 'year', True

    s_parse = re.sub(r'^(?:in\s+(?:the\s+)?|on\s+)', '', s, flags=re.IGNORECASE).strip()
    jdn, inferred_gran = parse_historical_date(s_parse, calendar_config=calendar_config)
    if jdn is None:
        if strict_unparseable:
            raise ValueError(f"{label_for_error} has unparseable date: {raw_date!r}.")
        return None, None, None, None, True

    if raw_jdn is not None and raw_jdn != jdn:
        raise ValueError(f"{label_for_error} has mismatched date ({raw_date!r} -> JDN {jdn}) and jdn ({raw_jdn}).")

    # Determine effective granularity
    if inferred_gran and inferred_gran != 'day':
        eff_gran = inferred_gran
    elif raw_gran_clean in VALID_GRANULARITIES:
        eff_gran = raw_gran_clean
    else:
        eff_gran = inferred_gran or 'day'

    # Determine effective precision (never stamp coarse or uncertain dates as 'exact')
    if prefix_prec:
        eff_prec = prefix_prec
    elif raw_prec_clean in ('circa', 'before', 'after'):
        eff_prec = raw_prec_clean
    elif eff_gran == 'decade':
        eff_prec = 'decade'
    elif eff_gran == 'century':
        eff_prec = 'circa'
    elif eff_gran == 'year':
        eff_prec = 'circa'
    elif eff_gran == 'month':
        eff_prec = 'month'
    elif raw_prec_clean in VALID_PRECISIONS:
        eff_prec = raw_prec_clean
    else:
        eff_prec = 'exact'

    # Normalize output date string without inventing -01-01
    clean_out = s
    if eff_gran == 'year' and raw_gran_clean != 'day':
        if re.fullmatch(r'[+-]?\d{1,6}-01-01', s_parse):
            y, _, _ = jdn_to_astro(jdn)
            clean_out = f"-{abs(y):04d}" if y <= 0 else str(y)
    elif eff_gran == 'day' and re.search(r'[A-Za-z]', s) and not re.search(r'\b(?:bce?|ce|ad)\b', s, re.IGNORECASE):
        y, m, d = jdn_to_astro(jdn)
        if y > 0:
            clean_out = f"{y:04d}-{m:02d}-{d:02d}"
    elif eff_gran == 'month' and re.search(r'[A-Za-z]', s) and not re.search(r'\b(?:bce?|ce|ad)\b', s, re.IGNORECASE):
        y, m, _ = jdn_to_astro(jdn)
        if y > 0:
            clean_out = f"{y:04d}-{m:02d}"

    return clean_out, jdn, eff_prec, eff_gran, inferred_flag


def _extract_dates_from_date_text(date_text, calendar_config=None):
    """
    Conservatively extracts `(raw_start, raw_end, force_inferred)` from a prose
    `date_text` string (single date, span, parenthetical anchor, or relative prose).
    Never guesses unstated dates.
    """
    txt = _collapse_ws(date_text)
    if not txt:
        return None, None, False

    def _can_parse(candidate):
        _, jdn, _, _, _ = _normalize_date_value(
            candidate,
            calendar_config=calendar_config,
            strict_unparseable=False,
        )
        return jdn is not None

    def _resolve_endpoint(part):
        p_clean = _collapse_ws(part)
        if not p_clean:
            return None, False
        if _can_parse(p_clean):
            return p_clean, False
        for m in re.finditer(r'\(([^()]+)\)', p_clean):
            inner = _collapse_ws(m.group(1))
            if _can_parse(inner):
                return inner, True
        return None, True

    # 1. Whole string parses directly as a single date
    if _can_parse(txt):
        return txt, None, False

    # 2. Check leading uncertainty prefix so it propagates to both span endpoints
    m_pref = re.match(r'^((?:c\.|ca\.|circa|about|approx\.?|around)\s+)(.+)$', txt, re.IGNORECASE)
    prefix = m_pref.group(1) if m_pref else ''
    body = m_pref.group(2).strip() if m_pref else txt

    # 3. Try splitting span on en/em-dash, 'to'/'through'/'until', spaced hyphen, or year-hyphen-year
    span_parts = None
    for pat in (r'\s*[–—]\s*', r'\s+(?:to|through|until)\s+', r'\s+-\s+'):
        parts = re.split(pat, body, maxsplit=1, flags=re.IGNORECASE)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            span_parts = (parts[0].strip(), parts[1].strip())
            break
    if not span_parts:
        m_yh = re.fullmatch(r'(\d{3,5})\s*-\s*(\d{3,5}(?:\s*(?:bce?|ce|ad))?)', body, re.IGNORECASE)
        if m_yh:
            span_parts = (m_yh.group(1), m_yh.group(2))
    if not span_parts:
        and_parts = re.split(r'\s+and\s+', body, maxsplit=1, flags=re.IGNORECASE)
        if len(and_parts) == 2 and _can_parse(and_parts[0]) and _can_parse(and_parts[1]):
            span_parts = (and_parts[0].strip(), and_parts[1].strip())

    if span_parts:
        left_raw = f"{prefix}{span_parts[0]}" if prefix and not re.match(r'^(?:c\.|ca\.|circa|about)', span_parts[0], re.IGNORECASE) else span_parts[0]
        right_raw = f"{prefix}{span_parts[1]}" if prefix and not re.match(r'^(?:c\.|ca\.|circa|about)', span_parts[1], re.IGNORECASE) else span_parts[1]
        s_res, s_inf = _resolve_endpoint(left_raw)
        e_res, e_inf = _resolve_endpoint(right_raw)
        return s_res, e_res, (s_inf or e_inf)

    # 4. Unsplit string: inspect parenthetical groups (e.g. "Civil War (1862–1865)" or "six years after 1848 (circa 1854)")
    for m in re.finditer(r'\(([^()]+)\)', txt):
        inner = _collapse_ws(m.group(1))
        if inner:
            s_in, e_in, _ = _extract_dates_from_date_text(inner, calendar_config=calendar_config)
            if s_in or e_in:
                return s_in, e_in, True

    # 5. Purely relative/unparseable prose (e.g. "eight months after 1839") -> keep date_text only
    return None, None, True


def _normalize_source_meta(raw_source):
    if isinstance(raw_source, dict):
        return {
            'title': _collapse_ws(raw_source.get('title')),
            'author': _collapse_ws(raw_source.get('author')) or None,
            'publication_date': _collapse_ws(raw_source.get('publication_date')) or None,
            'source_tier': _collapse_ws(raw_source.get('source_tier')).lower() or None,
        }
    if isinstance(raw_source, str) and raw_source.strip():
        return {'title': _collapse_ws(raw_source), 'author': None, 'publication_date': None, 'source_tier': None}
    return {}


def normalize_record_payload(
    record_type,
    raw_payload,
    *,
    verbatim_quote='',
    is_inferred=False,
    track_as_record=True,
    calendar_config=None,
    strict_dates=True,
    preserve_end_location=False,
    idx=1,
):
    """
    Normalizes a single extraction dict into a fixed-schema payload, returning
    `(clean_payload, eff_is_inferred, eff_track_as_record)`.
    """
    if record_type not in VALID_RECORD_TYPES:
        raise ValueError(f"Record #{idx} has invalid record_type {record_type!r}.")
    if not isinstance(raw_payload, dict):
        raise ValueError(f"Record #{idx} ({record_type}) must have a JSON object 'payload'.")

    p = dict(raw_payload)

    # Hoist track_as_record if mistakenly nested inside payload
    if 'track_as_record' in p and track_as_record is True:
        track_as_record = bool(p.get('track_as_record'))

    claim_from_name_or_title = False
    # Map common input aliases before enforcing fixed schema keys
    if record_type in ('person', 'location') and not _clean_str(p.get('name')) and _clean_str(p.get('name_or_title')):
        p['name'] = p.get('name_or_title')
    elif record_type == 'event' and not _clean_str(p.get('title')) and _clean_str(p.get('name_or_title')):
        p['title'] = p.get('name_or_title')
    elif record_type == 'event' and not _clean_str(p.get('title')) and _clean_str(p.get('name')):
        p['title'] = p.get('name')
    elif record_type == 'sourced_note':
        tname = _clean_target_name(p.get('target_name')) or _clean_target_name(p.get('target'))
        p['target_name'] = tname
        if not _clean_str(p.get('label')):
            p['label'] = p.get('title') or p.get('topic') or p.get('name_or_title') or ''
        if not _clean_str(p.get('date_context')) and _clean_str(p.get('date_text') or p.get('date')):
            p['date_context'] = p.get('date_text') or p.get('date')
        raw_note_text = (
            p.get('text')
            or p.get('note')
            or p.get('content')
            or p.get('body')
            or p.get('description')
            or p.get('summary')
            or ''
        )
        if isinstance(raw_note_text, list):
            raw_note_text = '\n'.join(_clean_str(x) for x in raw_note_text if _clean_str(x))
        p['text'] = raw_note_text
    elif record_type == 'dispute':
        tname = _clean_target_name(p.get('target_name')) or _clean_target_name(p.get('target'))
        p['target_name'] = tname
        if not _clean_str(p.get('claim_label')):
            explicit_label = p.get('topic') or p.get('title') or p.get('label')
            if _clean_str(explicit_label):
                p['claim_label'] = explicit_label
            elif _clean_str(p.get('name_or_title')):
                p['claim_label'] = p.get('name_or_title')
                claim_from_name_or_title = True
            else:
                p['claim_label'] = ''
        if not _clean_str(p.get('field_name')) and _clean_str(p.get('field') or p.get('disputed_field')):
            p['field_name'] = p.get('field') or p.get('disputed_field')
        formatted_positions = _format_dispute_positions(p.get('positions'))
        if not _clean_str(p.get('alternative_value')):
            p['alternative_value'] = (
                p.get('claim')
                or p.get('competing_claim')
                or p.get('alternative_claim')
                or p.get('value')
                or p.get('content')
                or p.get('summary')
                or formatted_positions
                or p.get('description')
                or p.get('notes')
                or verbatim_quote
                or ''
            )
        if formatted_positions:
            alt_now = _clean_str(p.get('alternative_value'))
            notes_now = _clean_str(p.get('notes'))
            if formatted_positions != alt_now and formatted_positions not in notes_now:
                p['notes'] = f"{notes_now}\n{formatted_positions}".strip() if notes_now else formatted_positions

    if record_type == 'location' and not _clean_str(p.get('location_type')) and _clean_str(p.get('type')):
        p['location_type'] = p.get('type')
    if record_type == 'relationship' and not _clean_str(p.get('relationship_type')) and _clean_str(p.get('type')):
        p['relationship_type'] = p.get('type')
    if record_type in ('event', 'relationship') and not _clean_str(p.get('date_text')) and _clean_str(p.get('date')):
        p['date_text'] = p.get('date')

    eff_inferred = bool(is_inferred)
    notes_str = _clean_str(p.get('notes'))
    if notes_str and _SPECULATIVE_RE.search(notes_str):
        eff_inferred = True

    # Validate required fields
    if record_type == 'person':
        name = _collapse_ws(p.get('name'))
        if not name:
            raise ValueError(f"Record #{idx} (person) requires a non-empty payload.name.")
        roles = _clean_roles(p.get('roles'))
        aliases = _clean_aliases(p.get('aliases'), name, 'person', roles=roles)
        gender = _clean_str(p.get('gender')).lower() or None
        if gender and gender not in VALID_GENDERS:
            gender = 'unknown'
        out = {
            'name': name[:255],
            'disambiguation': _collapse_ws(p.get('disambiguation'))[:255] or None,
            'description': _clean_str(p.get('description')) or None,
            'birth_date': None,
            'birth_date_jdn': None,
            'birth_date_precision': None,
            'birth_date_granularity': None,
            'death_date': None,
            'death_date_jdn': None,
            'death_date_precision': None,
            'death_date_granularity': None,
            'gender': gender,
            'burial_location': _collapse_ws(p.get('burial_location'))[:255] or None,
            'wikipedia_url': _clean_str(p.get('wikipedia_url'), 200) or None,
            'aliases': aliases,
            'roles': roles,
            'notes': notes_str or None,
        }
        seasonal_notes = []
        for df in ('birth_date', 'death_date'):
            raw_df_val = p.get(df)
            if raw_df_val and _SEASONAL_DATE_RE.fullmatch(_collapse_ws(raw_df_val)):
                seasonal_notes.append(f"{df.replace('_', ' ').title()}: {_collapse_ws(raw_df_val)}")
            val, jdn, prec, gran, inf = _normalize_date_value(
                raw_df_val,
                raw_jdn=p.get(f'{df}_jdn'),
                raw_precision=p.get(f'{df}_precision'),
                raw_granularity=p.get(f'{df}_granularity'),
                calendar_config=calendar_config,
                strict_unparseable=strict_dates,
                label_for_error=f"Record #{idx} ({record_type}) {df}",
            )
            out[df] = val
            out[f'{df}_jdn'] = jdn
            out[f'{df}_precision'] = prec
            out[f'{df}_granularity'] = gran
            if inf:
                eff_inferred = True
        if seasonal_notes:
            existing_notes = out.get('notes') or ''
            additions = [sn for sn in seasonal_notes if sn.lower() not in existing_notes.lower()]
            if additions:
                out['notes'] = f"{existing_notes}\n" + '; '.join(additions) if existing_notes else '; '.join(additions)
        return out, eff_inferred, bool(track_as_record)

    if record_type == 'location':
        name = _collapse_ws(p.get('name'))
        if not name:
            raise ValueError(f"Record #{idx} (location) requires a non-empty payload.name.")
        parent_loc = _collapse_ws(p.get('parent_location'))[:255] or None
        if parent_loc and _strip_accents_and_punct(parent_loc) == _strip_accents_and_punct(name):
            raise ValueError(f"Record #{idx} (location) cannot set parent_location to itself ({name!r}).")
        exp_uid = _clean_str(p.get('export_uid'), 120) or None
        p_uid = _clean_str(p.get('parent_export_uid'), 120) or None
        if exp_uid and p_uid and exp_uid == p_uid:
            raise ValueError(f"Record #{idx} (location) cannot set parent_export_uid to itself ({exp_uid!r}).")
        out = {
            'name': name[:255],
            'location_type': normalize_location_type(p.get('location_type')),
            'parent_location': parent_loc,
            'export_uid': exp_uid,
            'parent_export_uid': p_uid,
            'description': _clean_str(p.get('description')) or None,
            'coordinates': _collapse_ws(p.get('coordinates'))[:255] or None,
            'established_date': None,
            'established_date_jdn': None,
            'established_date_precision': None,
            'established_date_granularity': None,
            'ceased_date': None,
            'ceased_date_jdn': None,
            'ceased_date_precision': None,
            'ceased_date_granularity': None,
            'aliases': _clean_aliases(p.get('aliases'), name, 'location'),
            'notes': notes_str or None,
        }
        seasonal_notes = []
        for df in ('established_date', 'ceased_date'):
            raw_df_val = p.get(df)
            if raw_df_val and _SEASONAL_DATE_RE.fullmatch(_collapse_ws(raw_df_val)):
                seasonal_notes.append(f"{df.replace('_', ' ').title()}: {_collapse_ws(raw_df_val)}")
            val, jdn, prec, gran, inf = _normalize_date_value(
                raw_df_val,
                raw_jdn=p.get(f'{df}_jdn'),
                raw_precision=p.get(f'{df}_precision'),
                raw_granularity=p.get(f'{df}_granularity'),
                calendar_config=calendar_config,
                strict_unparseable=strict_dates,
                label_for_error=f"Record #{idx} ({record_type}) {df}",
            )
            out[df] = val
            out[f'{df}_jdn'] = jdn
            out[f'{df}_precision'] = prec
            out[f'{df}_granularity'] = gran
            if inf:
                eff_inferred = True
        if seasonal_notes:
            existing_notes = out.get('notes') or ''
            additions = [sn for sn in seasonal_notes if sn.lower() not in existing_notes.lower()]
            if additions:
                out['notes'] = f"{existing_notes}\n" + '; '.join(additions) if existing_notes else '; '.join(additions)
        return out, eff_inferred, bool(track_as_record)

    if record_type == 'event':
        raw_title = _collapse_ws(p.get('title'))
        if not raw_title:
            raise ValueError(f"Record #{idx} (event) requires a non-empty payload.title.")
        title = smart_title_case(raw_title)[:255]
        desc = _clean_str(p.get('description')) or _clean_str(p.get('summary')) or None
        date_text = _collapse_ws(p.get('date_text')) or None
        raw_start = p.get('start_date')
        raw_end = p.get('end_date')

        # Extract start/end anchors from date_text when structured start_date is absent
        if not raw_start and date_text:
            ext_s, ext_e, dt_inf = _extract_dates_from_date_text(date_text, calendar_config=calendar_config)
            if ext_s:
                raw_start = ext_s
            if not raw_end and ext_e:
                raw_end = ext_e
            if dt_inf:
                eff_inferred = True

        # Preserve explicit month/day hints from date_text when start_date is a coarse year or YYYY-01-01 placeholder
        start_jdn_override = p.get('start_date_jdn')
        start_gran_override = p.get('start_date_granularity')
        if raw_start and date_text and _clean_str(start_gran_override).lower() in ('', 'year'):
            s_raw_chk = _collapse_ws(raw_start)
            is_coarse_placeholder = bool(
                re.fullmatch(r'[+-]?\d{1,6}(?:\s*(?:bce?|ce|ad))?', s_raw_chk, re.IGNORECASE)
                or re.fullmatch(r'[+-]?\d{1,6}-01-01', s_raw_chk)
            )
            if is_coarse_placeholder:
                _, raw_jdn_chk, _, _, _ = _normalize_date_value(
                    s_raw_chk, calendar_config=calendar_config, strict_unparseable=False
                )
                ext_s, _, dt_inf = _extract_dates_from_date_text(date_text, calendar_config=calendar_config)
                cand_str = ext_s or date_text
                _, cand_jdn, _, cand_gran, cand_inf = _normalize_date_value(
                    cand_str, calendar_config=calendar_config, strict_unparseable=False
                )
                if (
                    raw_jdn_chk is not None
                    and cand_jdn is not None
                    and cand_gran in ('month', 'day')
                    and jdn_to_astro(cand_jdn)[0] == jdn_to_astro(raw_jdn_chk)[0]
                ):
                    raw_start = cand_str
                    start_jdn_override = None
                    start_gran_override = None
                    if dt_inf or cand_inf:
                        eff_inferred = True

        # Preserve prose date strings in date_text when start_date contains non-ISO prose
        if raw_start and not date_text:
            s_raw = _collapse_ws(raw_start)
            if _DISJUNCTIVE_DATE_RE.fullmatch(s_raw) or _SEASONAL_DATE_RE.fullmatch(s_raw) or (
                not re.fullmatch(r'[+-]?\d{1,6}(?:-\d{1,2}(?:-\d{1,2})?)?', s_raw)
            ):
                date_text = s_raw

        # Handle year range in start_date like "1861-1865" if end_date wasn't given
        if isinstance(raw_start, str) and not raw_end:
            m_rng = _RANGE_YEAR_RE.fullmatch(_collapse_ws(raw_start))
            if m_rng and len(m_rng.group(2)) >= 3:
                era = f" {m_rng.group(3)}" if m_rng.group(3) else ''
                raw_start = f"{m_rng.group(1)}{era}"
                raw_end = f"{m_rng.group(2)}{era}"
                if not date_text:
                    date_text = _collapse_ws(p.get('start_date'))

        if date_text and _SPECULATIVE_RE.search(date_text):
            eff_inferred = True

        s_val, s_jdn, s_prec, s_gran, s_inf = _normalize_date_value(
            raw_start,
            raw_jdn=start_jdn_override,
            raw_precision=p.get('start_date_precision'),
            raw_granularity=start_gran_override,
            date_text=date_text,
            calendar_config=calendar_config,
            strict_unparseable=strict_dates,
            label_for_error=f"Record #{idx} (event) start_date",
        )
        e_val, e_jdn, e_prec, e_gran, e_inf = _normalize_date_value(
            raw_end,
            raw_jdn=p.get('end_date_jdn'),
            raw_precision=p.get('end_date_precision'),
            raw_granularity=p.get('end_date_granularity'),
            date_text=date_text,
            calendar_config=calendar_config,
            strict_unparseable=strict_dates,
            label_for_error=f"Record #{idx} (event) end_date",
        )
        if s_inf or e_inf:
            eff_inferred = True

        # Keep single-occurrence events as point events (end_date: None)
        if e_val and ((s_val and e_val == s_val) or (s_jdn is not None and e_jdn is not None and e_jdn == s_jdn)):
            e_val = None
            e_jdn = None
            e_prec = None
            e_gran = None

        loc_name = _collapse_ws(p.get('location'))[:255] or None
        raw_end_loc = p.get('end_location') or p.get('destination') or p.get('to_location')
        end_loc_name = _collapse_ws(raw_end_loc)[:255] or None
        explicit_route = p.get('is_approximate_route')

        if explicit_route is False and not preserve_end_location:
            is_approx_route = False
            end_loc_name = None
        elif end_loc_name and loc_name and _strip_accents_and_punct(loc_name) == _strip_accents_and_punct(end_loc_name):
            end_loc_name = None
            is_approx_route = False
        elif end_loc_name:
            is_approx_route = bool(explicit_route) if explicit_route is not None else True
        elif explicit_route is True or _ROUTE_HINT_RE.search(f"{title} {desc or ''}"):
            is_approx_route = bool(explicit_route) if explicit_route is not None else False
        else:
            is_approx_route = False

        snippets, snippet_attachments = _clean_quote_snippets(
            p.get('quote_snippets'),
            p.get('quote_snippet_attachments'),
            fallback_quote=verbatim_quote,
        )

        parent_event = _collapse_ws(p.get('parent_event') or p.get('parent') or '')[:255] or None
        if parent_event and _strip_accents_and_punct(parent_event) == _strip_accents_and_punct(title):
            parent_event = None
        raw_parent_id = p.get('parent_event_id')
        parent_event_id = None
        if raw_parent_id not in (None, '', False) and not isinstance(raw_parent_id, bool):
            try:
                pid_int = int(raw_parent_id)
                if pid_int > 0:
                    parent_event_id = pid_int
            except (TypeError, ValueError):
                parent_event_id = None

        start_time = _normalize_time_str(p.get('start_time'), label_for_error=f"Record #{idx} (event) start_time")
        end_time = _normalize_time_str(p.get('end_time'), label_for_error=f"Record #{idx} (event) end_time")
        day_order = _normalize_day_order(p.get('day_order'), label_for_error=f"Record #{idx} (event) day_order")
        is_era_band = bool(p.get('is_era_band'))

        out = {
            'title': title,
            'parent_event': parent_event,
            'parent_event_id': parent_event_id,
            'description': desc,
            'quote_snippets': snippets,
            'quote_snippet_attachments': snippet_attachments,
            'date_text': date_text,
            'start_date': s_val,
            'start_date_jdn': s_jdn,
            'start_date_precision': s_prec,
            'start_date_granularity': s_gran,
            'start_time': start_time,
            'end_date': e_val,
            'end_date_jdn': e_jdn,
            'end_date_precision': e_prec,
            'end_date_granularity': e_gran,
            'end_time': end_time,
            'day_order': day_order,
            'is_era_band': is_era_band,
            'location': loc_name,
            'end_location': end_loc_name,
            'is_approximate_route': is_approx_route,
            'participants': _clean_participants(p.get('participants')),
            'notes': notes_str or None,
        }
        return out, eff_inferred, bool(track_as_record)

    if record_type == 'relationship':
        from_p = _collapse_ws(p.get('from_person'))[:255]
        to_p = _collapse_ws(p.get('to_person'))[:255]
        if not from_p or not to_p:
            raise ValueError(f"Record #{idx} (relationship) requires payload.from_person and payload.to_person.")
        rel_type = normalize_relationship_type(p.get('relationship_type'))
        s_txt = _collapse_ws(p.get('start_date_text'))
        e_txt = _collapse_ws(p.get('end_date_text'))
        date_text = _collapse_ws(p.get('date_text')) or None
        if not date_text and (s_txt or e_txt):
            date_text = f"{s_txt} – {e_txt}" if (s_txt and e_txt) else (s_txt or e_txt)
        if date_text and _SPECULATIVE_RE.search(date_text):
            eff_inferred = True

        raw_start = p.get('start_date')
        raw_end = p.get('end_date')
        if not raw_start and s_txt:
            raw_start, _, s_dt_inf = _extract_dates_from_date_text(s_txt, calendar_config=calendar_config)
            if s_dt_inf:
                eff_inferred = True
        if not raw_end and e_txt:
            raw_end, _, e_dt_inf = _extract_dates_from_date_text(e_txt, calendar_config=calendar_config)
            if e_dt_inf:
                eff_inferred = True
        if not raw_start and not s_txt and date_text:
            raw_start, ext_e, dt_inf = _extract_dates_from_date_text(date_text, calendar_config=calendar_config)
            if not raw_end and ext_e:
                raw_end = ext_e
            if dt_inf:
                eff_inferred = True
        if raw_start and not date_text:
            s_raw = _collapse_ws(raw_start)
            if _DISJUNCTIVE_DATE_RE.fullmatch(s_raw) or _SEASONAL_DATE_RE.fullmatch(s_raw) or (
                not re.fullmatch(r'[+-]?\d{1,6}(?:-\d{1,2}(?:-\d{1,2})?)?', s_raw)
            ):
                date_text = s_raw

        s_val, s_jdn, s_prec, s_gran, s_inf = _normalize_date_value(
            raw_start,
            raw_jdn=p.get('start_date_jdn'),
            raw_precision=p.get('start_date_precision'),
            raw_granularity=p.get('start_date_granularity'),
            date_text=date_text,
            calendar_config=calendar_config,
            strict_unparseable=strict_dates,
            label_for_error=f"Record #{idx} (relationship) start_date",
        )
        e_val, e_jdn, e_prec, e_gran, e_inf = _normalize_date_value(
            raw_end,
            raw_jdn=p.get('end_date_jdn'),
            raw_precision=p.get('end_date_precision'),
            raw_granularity=p.get('end_date_granularity'),
            date_text=date_text,
            calendar_config=calendar_config,
            strict_unparseable=strict_dates,
            label_for_error=f"Record #{idx} (relationship) end_date",
        )
        if s_inf or e_inf:
            eff_inferred = True
        out = {
            'from_person': from_p,
            'to_person': to_p,
            'relationship_type': rel_type,
            'date_text': date_text,
            'start_date': s_val,
            'start_date_jdn': s_jdn,
            'start_date_precision': s_prec,
            'start_date_granularity': s_gran,
            'end_date': e_val,
            'end_date_jdn': e_jdn,
            'end_date_precision': e_prec,
            'end_date_granularity': e_gran,
            'notes': notes_str or None,
        }
        return out, eff_inferred, bool(track_as_record)

    if record_type == 'dispute':
        alt_val = _clean_str(p.get('alternative_value'))
        if not alt_val:
            raise ValueError(f"Record #{idx} (dispute) requires payload.alternative_value.")
        ttype = _clean_str(p.get('target_type')).lower() or 'event'
        if ttype not in ('person', 'location', 'event'):
            ttype = 'event'
        fname = _clean_str(p.get('field_name')).lower() or 'claim'
        if fname not in VALID_DISPUTE_FIELDS:
            fname = 'claim'
        raw_cl = _collapse_ws(p.get('claim_label'))
        claim_label = (smart_title_case(raw_cl) if claim_from_name_or_title else raw_cl)[:120] or None
        out = {
            'target_type': ttype,
            'target_name': _clean_target_name(p.get('target_name')),
            'field_name': fname,
            'claim_label': claim_label,
            'alternative_value': alt_val,
            'notes': notes_str or None,
        }
        return out, eff_inferred, bool(track_as_record)

    # sourced_note
    text = _clean_str(p.get('text')) or _clean_str(verbatim_quote)
    if not text:
        raise ValueError(f"Record #{idx} (sourced_note) requires payload.text or verbatim_quote.")
    ttype = _clean_str(p.get('target_type')).lower() or 'event'
    if ttype not in ('person', 'location', 'event'):
        ttype = 'event'
    ntype = _clean_str(p.get('note_type')).lower() or 'fact'
    if ntype not in VALID_NOTE_TYPES:
        ntype = 'fact'
    out = {
        'target_type': ttype,
        'target_name': _clean_target_name(p.get('target_name')),
        'note_type': ntype,
        'label': _collapse_ws(p.get('label'))[:100] or None,
        'date_context': _collapse_ws(p.get('date_context'))[:100] or None,
        'text': text,
    }
    return out, eff_inferred, bool(track_as_record)


def _compute_coalesce_key(record_type, payload):
    if record_type == 'person':
        norm = _normalize_person_name(payload.get('name') or '')
        return f"person:{norm}" if norm else ''
    if record_type == 'location':
        norm = _normalize_location_name(payload.get('name') or '')
        return f"location:{norm}" if norm else ''
    return ''


def _location_exists_in_db(name, existing_locations):
    if not existing_locations or not name:
        return False
    target_low = name.strip().lower()
    target_key = _strip_accents_and_punct(name)
    target_leaf = name.split('>')[-1].strip() if '>' in name else name.split(',')[0].strip()
    target_leaf_key = _strip_accents_and_punct(target_leaf)
    for loc in existing_locations:
        loc_name = getattr(loc, 'name', '') or ''
        if loc_name.strip().lower() == target_low or _strip_accents_and_punct(loc_name) == target_key:
            return True
        loc_str = str(loc)
        if loc_str.strip().lower() == target_low or _strip_accents_and_punct(loc_str) == target_key:
            return True
        if '>' in loc_name:
            leaf = loc_name.split('>')[-1].strip()
            if _strip_accents_and_punct(leaf) in (target_key, target_leaf_key):
                return True
        aliases_mgr = getattr(loc, 'aliases', None)
        if aliases_mgr is not None:
            try:
                for al in aliases_mgr.all():
                    if al.name and (al.name.strip().lower() == target_low or _strip_accents_and_punct(al.name) == target_key):
                        return True
            except Exception:
                pass
    return False


def _resolve_location_hierarchies(passages, existing_locations=None, is_flat_mode=False):
    """
    Dynamically splits 3+ comma-delimited location chains (e.g.
    "Tombstone, Cochise County, Arizona Territory" -> "Tombstone" ->
    "Cochise County, Arizona Territory" -> "Arizona Territory"), rewrites in-batch
    references, and synthesizes any missing parent location records in top-down order.
    """
    rename_map = {}

    def _split_three_plus_chain(raw_name):
        parts = [_collapse_ws(seg) for seg in str(raw_name or '').split(',') if _collapse_ws(seg)]
        if len(parts) < 3:
            return raw_name, None
        leaf = parts[0]
        parent_chain = ', '.join(parts[1:])
        return leaf, parent_chain

    # 1. Inspect location records for 3+ segment comma chains
    for p_obj in passages:
        for ext in p_obj['extractions']:
            if ext['record_type'] != 'location':
                continue
            pl = ext['payload']
            orig_name = pl['name']
            if ',' in orig_name:
                parts = [_collapse_ws(seg) for seg in orig_name.split(',') if _collapse_ws(seg)]
                if len(parts) >= 3:
                    leaf, parent_chain = _split_three_plus_chain(orig_name)
                    if leaf and parent_chain:
                        rename_map[_strip_accents_and_punct(orig_name)] = leaf
                        pl['name'] = leaf
                        if not pl.get('parent_location'):
                            pl['parent_location'] = parent_chain
                        ext['coalesce_key'] = _compute_coalesce_key('location', pl)

    # 2. Rewrite in-batch references if any 3+ segment location was split
    if rename_map:
        for p_obj in passages:
            for ext in p_obj['extractions']:
                pl = ext['payload']
                rt = ext['record_type']
                if rt == 'event':
                    for lf in ('location', 'end_location'):
                        val = pl.get(lf)
                        if val and _strip_accents_and_punct(val) in rename_map:
                            pl[lf] = rename_map[_strip_accents_and_punct(val)]
                elif rt in ('sourced_note', 'dispute') and pl.get('target_type') == 'location':
                    tname = pl.get('target_name')
                    if tname and _strip_accents_and_punct(tname) in rename_map:
                        pl['target_name'] = rename_map[_strip_accents_and_punct(tname)]
                elif rt == 'location':
                    ploc = pl.get('parent_location')
                    if ploc and _strip_accents_and_punct(ploc) in rename_map:
                        pl['parent_location'] = rename_map[_strip_accents_and_punct(ploc)]

    # 3. Collect all known locations in the batch
    batch_loc_keys = set()
    batch_loc_uids = set()
    for p_obj in passages:
        for ext in p_obj['extractions']:
            if ext['record_type'] != 'location':
                continue
            pl = ext['payload']
            k = _strip_accents_and_punct(pl['name'])
            if k:
                batch_loc_keys.add(k)
            if pl.get('export_uid'):
                batch_loc_uids.add(pl['export_uid'])

    # Link 2-segment "City, Region" to Region if Region already exists in batch or DB and parent_location is None
    for p_obj in passages:
        for ext in p_obj['extractions']:
            if ext['record_type'] != 'location':
                continue
            pl = ext['payload']
            if not pl.get('parent_location') and ',' in pl['name']:
                parts = [_collapse_ws(seg) for seg in pl['name'].split(',') if _collapse_ws(seg)]
                if len(parts) == 2:
                    region = parts[1]
                    reg_key = _strip_accents_and_punct(region)
                    if reg_key in batch_loc_keys or _location_exists_in_db(region, existing_locations):
                        pl['parent_location'] = region

    # 4. Synthesize missing parent_location records recursively (top-down order)
    def _ensure_parent_for(parent_name, source_passage, inherited_inferred, from_comma_split):
        p_key = _strip_accents_and_punct(parent_name)
        if not p_key or p_key in batch_loc_keys or _location_exists_in_db(parent_name, existing_locations):
            return
        # Check if parent_name itself is a 2+ comma chain like "Cochise County, Arizona Territory"
        parts = [_collapse_ws(seg) for seg in parent_name.split(',') if _collapse_ws(seg)]
        grandparent = None
        if len(parts) >= 2:
            grandparent = ', '.join(parts[1:])
        batch_loc_keys.add(p_key)
        if grandparent:
            _ensure_parent_for(grandparent, source_passage, True, True)

        synth_payload, _, _ = normalize_record_payload(
            'location',
            {
                'name': parent_name,
                'parent_location': grandparent,
            },
            verbatim_quote=source_passage['quote'],
            is_inferred=bool(inherited_inferred or from_comma_split),
            track_as_record=True,
            strict_dates=False,
        )
        synth_ext = {
            'record_type': 'location',
            'payload': synth_payload,
            'verbatim_quote': source_passage['quote'],
            'citation_detail': source_passage['citation_detail'],
            'is_inferred': bool(inherited_inferred or from_comma_split),
            'is_synthesized_parent': True,
            'track_as_record': True,
            'coalesce_key': _compute_coalesce_key('location', synth_payload),
            'passage_id': source_passage['passage_id'],
        }
        # In flat mode, append at the end of the last passage so indices of original records never shift
        target_passage = passages[-1] if is_flat_mode else source_passage
        target_passage['extractions'].append(synth_ext)

    # Snapshot existing location extractions before iterating so newly added parents don't re-trigger
    loc_refs = []
    for p_obj in passages:
        for ext in list(p_obj['extractions']):
            if ext['record_type'] == 'location':
                loc_refs.append((p_obj, ext))

    for p_obj, ext in loc_refs:
        pl = ext['payload']
        p_uid = pl.get('parent_export_uid')
        if p_uid and p_uid in batch_loc_uids:
            continue
        p_name = pl.get('parent_location')
        if not p_name:
            continue
        from_comma = bool(rename_map and _strip_accents_and_punct(pl['name']) in set(_strip_accents_and_punct(v) for v in rename_map.values()))
        _ensure_parent_for(p_name, p_obj, ext['is_inferred'], from_comma)

    # 5. Annotate remaining 2-segment "City, State/Territory" locations with inferred parent_location
    #    after parent synthesis so commit-time hierarchy resolution links or creates the parent cleanly
    #    without inflating staged record counts.
    for p_obj in passages:
        for ext in p_obj['extractions']:
            if ext['record_type'] != 'location':
                continue
            pl = ext['payload']
            if not pl.get('parent_location') and ',' in pl['name']:
                parts = [_collapse_ws(seg) for seg in pl['name'].split(',') if _collapse_ws(seg)]
                if len(parts) == 2:
                    region = parts[1]
                    if len(region) >= 2 and _strip_accents_and_punct(region) != _strip_accents_and_punct(pl['name']):
                        pl['parent_location'] = region


def _dedup_and_symmetrize_relationships(passages):
    """
    Deduplicates equivalent (from_person, to_person, relationship_type, start_date, end_date)
    phases and reciprocal inverse edges across the batch, and synthesizes symmetrical
    `parent` links when married parents are present.
    """
    seen_rels = set()
    seen_parent_child_pairs = set()
    spouse_of = {}
    parent_children = []

    for p_obj in passages:
        kept = []
        for ext in p_obj['extractions']:
            if ext['record_type'] != 'relationship':
                kept.append(ext)
                continue
            pl = ext['payload']
            fk = _normalize_person_name(pl['from_person'])
            tk = _normalize_person_name(pl['to_person'])
            rtype = pl['relationship_type']
            if not fk or not tk or fk == tk:
                continue
            s_key = pl.get('start_date_jdn') if pl.get('start_date_jdn') is not None else (_collapse_ws(pl.get('start_date')) or None)
            e_key = pl.get('end_date_jdn') if pl.get('end_date_jdn') is not None else (_collapse_ws(pl.get('end_date')) or None)
            inv_type = PersonRelationship.get_inverse_type(rtype)
            if rtype in SYMMETRIC_RELATIONSHIP_TYPES:
                pair = tuple(sorted((fk, tk)))
                dedup_key = (pair[0], pair[1], rtype, s_key, e_key)
                if dedup_key in seen_rels:
                    continue
                seen_rels.add(dedup_key)
                seen_rels.add((fk, tk, rtype, s_key, e_key))
                seen_rels.add((tk, fk, rtype, s_key, e_key))
            else:
                if (fk, tk, rtype, s_key, e_key) in seen_rels or (tk, fk, inv_type, s_key, e_key) in seen_rels:
                    continue
                seen_rels.add((fk, tk, rtype, s_key, e_key))
                seen_rels.add((tk, fk, inv_type, s_key, e_key))
            kept.append(ext)

            if rtype == 'spouse':
                notes_low = (pl.get('notes') or '').lower()
                if 'divorce' not in notes_low and 'former' not in notes_low and 'step' not in notes_low:
                    spouse_of.setdefault(fk, []).append((tk, pl['to_person']))
                    spouse_of.setdefault(tk, []).append((fk, pl['from_person']))
            elif rtype == 'parent':
                seen_parent_child_pairs.add((fk, tk))
                parent_children.append((p_obj, ext, fk, tk, pl['to_person']))
            elif rtype == 'child':
                seen_parent_child_pairs.add((tk, fk))
                parent_children.append((p_obj, ext, tk, fk, pl['from_person']))
        p_obj['extractions'] = kept

    # Symmetze parent links for married couples
    for p_obj, src_ext, parent_k, child_k, child_name in parent_children:
        spouses = spouse_of.get(parent_k) or []
        if len(spouses) != 1:
            continue
        other_k, other_name = spouses[0]
        if other_k == child_k:
            continue
        if (other_k, child_k) in seen_parent_child_pairs:
            continue
        seen_parent_child_pairs.add((other_k, child_k))
        src_pl = src_ext['payload']
        s_key = src_pl.get('start_date_jdn') if src_pl.get('start_date_jdn') is not None else (_collapse_ws(src_pl.get('start_date')) or None)
        e_key = src_pl.get('end_date_jdn') if src_pl.get('end_date_jdn') is not None else (_collapse_ws(src_pl.get('end_date')) or None)
        seen_rels.add((other_k, child_k, 'parent', s_key, e_key))
        seen_rels.add((child_k, other_k, 'child', s_key, e_key))
        synth_payload, _, _ = normalize_record_payload(
            'relationship',
            {
                'from_person': other_name,
                'to_person': child_name,
                'relationship_type': 'parent',
                'date_text': src_pl.get('date_text'),
                'start_date': src_pl.get('start_date'),
                'start_date_precision': src_pl.get('start_date_precision'),
                'start_date_granularity': src_pl.get('start_date_granularity'),
                'end_date': src_pl.get('end_date'),
                'end_date_precision': src_pl.get('end_date_precision'),
                'end_date_granularity': src_pl.get('end_date_granularity'),
                'notes': src_pl.get('notes'),
            },
            verbatim_quote=src_ext['verbatim_quote'],
            is_inferred=True,
            track_as_record=src_ext.get('track_as_record', True),
            strict_dates=False,
        )
        p_obj['extractions'].append({
            'record_type': 'relationship',
            'payload': synth_payload,
            'verbatim_quote': src_ext['verbatim_quote'],
            'citation_detail': src_ext['citation_detail'],
            'is_inferred': True,
            'track_as_record': src_ext.get('track_as_record', True),
            'coalesce_key': '',
            'passage_id': p_obj['passage_id'],
        })


def coalesce_batch_entities(passages):
    """
    Coalesces repeated `person` and `location` assertions across passages in a batch:
    - `track_as_record`: True wins if any passage marks it True
    - `is_inferred`: True wins if any passage marks it True
    - `aliases` and `roles`: case-insensitive union
    - `notes`: distinct notes concatenated cleanly
    - `provenance`: per-passage list preserving individual track_as_record & is_inferred flags
    """
    entities = {}
    order_keys = []

    for p_obj in passages:
        pid = p_obj.get('passage_id') or ''
        p_cit = p_obj.get('citation_detail') or ''
        p_quote = p_obj.get('quote') or ''
        for ext in p_obj.get('extractions', []):
            rtype = ext.get('record_type')
            if rtype not in ('person', 'location'):
                continue
            pl = ext.get('payload') or {}
            ckey = ext.get('coalesce_key') or _compute_coalesce_key(rtype, pl)
            if not ckey:
                continue
            prov_item = {
                'passage_id': pid,
                'citation_detail': ext.get('citation_detail') or p_cit,
                'quote': ext.get('verbatim_quote') or p_quote,
                'track_as_record': bool(ext.get('track_as_record', True)),
                'is_inferred': bool(ext.get('is_inferred', False)),
            }
            if ckey not in entities:
                order_keys.append(ckey)
                merged_pl = dict(pl)
                merged_pl['aliases'] = list(pl.get('aliases') or [])
                if rtype == 'person':
                    merged_pl['roles'] = list(pl.get('roles') or [])
                entities[ckey] = {
                    'coalesce_key': ckey,
                    'record_type': rtype,
                    'name': pl.get('name') or '',
                    'track_as_record': bool(ext.get('track_as_record', True)),
                    'is_inferred': bool(ext.get('is_inferred', False)),
                    'payload': merged_pl,
                    'provenance': [prov_item],
                }
            else:
                ent = entities[ckey]
                ent['track_as_record'] = ent['track_as_record'] or bool(ext.get('track_as_record', True))
                ent['is_inferred'] = ent['is_inferred'] or bool(ext.get('is_inferred', False))
                ent['provenance'].append(prov_item)
                cur = ent['payload']

                # Fill blank scalar fields without overwriting earlier values
                for k, v in pl.items():
                    if k in ('aliases', 'roles', 'notes'):
                        continue
                    if cur.get(k) in (None, '') and v not in (None, ''):
                        cur[k] = v

                # Union aliases
                existing_al = {
                    (_unpack_alias(a)[0].lower())
                    for a in (cur.get('aliases') or [])
                    if _unpack_alias(a)[0]
                }
                for a in (pl.get('aliases') or []):
                    a_str, _, _ = _unpack_alias(a)
                    if a_str and a_str.lower() not in existing_al:
                        existing_al.add(a_str.lower())
                        cur['aliases'].append(a)

                # Union roles (person)
                if rtype == 'person':
                    existing_roles = {r.lower() for r in (cur.get('roles') or [])}
                    for r in (pl.get('roles') or []):
                        if r and r.lower() not in existing_roles:
                            existing_roles.add(r.lower())
                            cur['roles'].append(r)

                # Concatenate distinct notes
                new_note = _clean_str(pl.get('notes'))
                if new_note:
                    cur_notes = _clean_str(cur.get('notes'))
                    existing_parts = [part.strip().lower() for part in cur_notes.split('\n') if part.strip()]
                    if new_note.lower() not in existing_parts:
                        cur['notes'] = f"{cur_notes}\n{new_note}".strip() if cur_notes else new_note

    return [entities[k] for k in order_keys]


def _validate_location_cycles(records):
    loc_items = [r for r in records if r.get('record_type') == 'location']
    if not loc_items:
        return
    key_to_idx = {}
    for idx, rec in enumerate(loc_items):
        p = rec.get('payload') or {}
        uid = _clean_str(p.get('export_uid'), 120)
        name_key = _strip_accents_and_punct(_clean_str(p.get('name'), 255))
        if uid:
            key_to_idx[f"uid:{uid}"] = idx
        if name_key:
            key_to_idx.setdefault(f"name:{name_key}", idx)

    parent_idx = {}
    for idx, rec in enumerate(loc_items):
        p = rec.get('payload') or {}
        p_uid = _clean_str(p.get('parent_export_uid'), 120)
        p_name = _clean_str(p.get('parent_location'), 255)
        target = None
        if p_uid and f"uid:{p_uid}" in key_to_idx:
            target = key_to_idx[f"uid:{p_uid}"]
        elif p_name:
            target = key_to_idx.get(f"name:{_strip_accents_and_punct(p_name)}")
        if target is not None:
            if target == idx:
                raise ValueError(f"Location '{p.get('name')}' cannot be its own parent.")
            parent_idx[idx] = target

    for start in list(parent_idx.keys()):
        seen = set()
        curr = start
        while curr in parent_idx:
            if curr in seen:
                loc_name = (loc_items[start].get('payload') or {}).get('name') or f"#{start}"
                raise ValueError(f"Circular parent location hierarchy detected at '{loc_name}'.")
            seen.add(curr)
            curr = parent_idx[curr]


def _hoist_outer_extraction_fields(item, raw_payload, rtype, idx):
    """
    Validates `raw_payload` is a dict, hoists outer `name_or_title` / `name` / `title`
    into a copy of `raw_payload` when missing inside, and extracts any `related_entities`
    list for downstream `sourced_note` / `dispute` target resolution.
    """
    if not isinstance(raw_payload, dict):
        raise ValueError(f"Record #{idx} ({rtype}) must have a JSON object 'payload'.")
    pl = dict(raw_payload)
    outer_name = _collapse_ws(item.get('name_or_title') or item.get('name') or item.get('title'))
    if outer_name and not _clean_str(pl.get('name_or_title')):
        pl['name_or_title'] = outer_name

    raw_rel = pl.get('related_entities')
    if raw_rel is None:
        raw_rel = item.get('related_entities')
    if raw_rel is None:
        subj = pl.get('entity') or pl.get('subject') or item.get('entity') or item.get('subject')
        if subj:
            raw_rel = [subj]
    related = []
    if isinstance(raw_rel, list):
        related = [_collapse_ws(x) for x in raw_rel if _collapse_ws(x)]
    elif isinstance(raw_rel, str) and _collapse_ws(raw_rel):
        related = [_collapse_ws(raw_rel)]
    return pl, related


_REL_KEYWORD_RE = re.compile(
    r'\b(?:wife|husband|spouse|married|marriage|partner|relationship|friend|ally|rival|sibling|brother|sister|parent|father|mother|child|son|daughter|colleague|associate)\b',
    re.IGNORECASE,
)


def _item_attr(item, key, default=None):
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _text_mentions_person(hay_norm, hay_tokens, person_name):
    pk = _strip_accents_and_punct(person_name)
    if not pk:
        return False
    if pk in hay_norm:
        return True
    p_tokens = [t for t in pk.split() if len(t) >= 3]
    return any(t in hay_tokens for t in p_tokens)


def match_dispute_to_passage_parent(dispute_item, passage_items):
    """
    Deterministically matches a `dispute` extraction/record to a same-passage
    `relationship` or `sourced_note` item when appropriate, returning the
    matching parent item or `None`.
    """
    if _item_attr(dispute_item, 'record_type') != 'dispute':
        return None
    d_pl = _item_attr(dispute_item, 'payload') or {}
    d_target_name = _clean_target_name(d_pl.get('target_name'))
    d_target_key = _strip_accents_and_punct(d_target_name)
    d_hay_raw = ' '.join(
        str(x) for x in (
            d_target_name,
            d_pl.get('claim_label') or '',
            d_pl.get('alternative_value') or '',
            d_pl.get('notes') or '',
            _item_attr(dispute_item, 'verbatim_quote') or '',
        ) if x
    )
    d_hay = _strip_accents_and_punct(d_hay_raw)
    d_tokens = set(d_hay.split())

    rels = [x for x in (passage_items or []) if _item_attr(x, 'record_type') == 'relationship']
    events = [x for x in (passage_items or []) if _item_attr(x, 'record_type') == 'event']
    notes = [x for x in (passage_items or []) if _item_attr(x, 'record_type') == 'sourced_note']

    event_title_keys = {
        _strip_accents_and_punct((_item_attr(ev, 'payload') or {}).get('title') or '')
        for ev in events
    } - {''}

    best_rel = None
    best_rel_score = 0
    for rel in rels:
        r_pl = _item_attr(rel, 'payload') or {}
        from_p = _clean_str(r_pl.get('from_person'), 255)
        to_p = _clean_str(r_pl.get('to_person'), 255)
        rel_type = _clean_str(r_pl.get('relationship_type')).lower()
        fk = _strip_accents_and_punct(from_p)
        tk = _strip_accents_and_punct(to_p)
        if not fk and not tk:
            continue

        mentions_from = _text_mentions_person(d_hay, d_tokens, from_p)
        mentions_to = _text_mentions_person(d_hay, d_tokens, to_p)
        rel_kw = bool(_REL_KEYWORD_RE.search(d_hay_raw)) or (
            rel_type and rel_type.replace('_', ' ') in d_hay
        )

        score = 0
        if mentions_from and mentions_to:
            score = 3
        elif d_target_key and d_target_key in (fk, tk) and (
            rel_kw or (len(rels) == 1 and d_target_key not in event_title_keys)
        ):
            score = 2
        elif len(rels) == 1 and not d_target_key and not events:
            score = 1

        if score > best_rel_score:
            best_rel_score = score
            best_rel = rel

    if best_rel is not None and best_rel_score >= 1:
        return best_rel

    # Check same-passage sourced_note items
    best_note = None
    best_note_score = 0
    for sn in notes:
        sn_pl = _item_attr(sn, 'payload') or {}
        sn_target_key = _strip_accents_and_punct(_clean_target_name(sn_pl.get('target_name')))
        sn_label_key = _strip_accents_and_punct(sn_pl.get('label') or '')
        sn_label_tokens = {t for t in sn_label_key.split() if len(t) >= 3}

        score = 0
        if d_target_key and sn_target_key and d_target_key == sn_target_key:
            if sn_label_tokens and (sn_label_tokens & d_tokens):
                score = 3
            elif len(notes) == 1 and not events and not rels:
                score = 2
        elif len(notes) == 1 and not d_target_key and not events and not rels:
            score = 1

        if score > best_note_score:
            best_note_score = score
            best_note = sn

    return best_note if best_note_score >= 1 else None


def _resolve_note_and_dispute_targets(passages, existing_locations=None):
    """
    Populates missing `target_name` / `target_type` on `sourced_note` and `dispute`
    extractions from `_related_entities`, matching same-passage `relationship` /
    `sourced_note` items, or falling back to the passage's primary event/person/location,
    then strips `_related_entities`.
    """
    batch_index = {}
    passage_index = {}
    passage_fallback = {}

    for p_obj in passages:
        pid = p_obj.get('passage_id') or ''
        p_map = passage_index.setdefault(pid, {})
        first_event = None
        first_tracked_person = None
        first_tracked_loc = None
        first_rel_from_person = None
        first_any_person = None
        first_any_loc = None
        for ext in p_obj.get('extractions', []):
            rt = ext.get('record_type')
            pl = ext.get('payload') or {}
            if rt == 'relationship':
                from_p = _clean_str(pl.get('from_person'), 255)
                if from_p and first_rel_from_person is None:
                    first_rel_from_person = ('person', from_p)
                continue
            if rt not in ('person', 'location', 'event'):
                continue
            cname = pl.get('title') if rt == 'event' else pl.get('name')
            if not cname:
                continue
            key = _strip_accents_and_punct(cname)
            tracked = bool(ext.get('track_as_record', True))
            entry = (rt, cname, tracked)
            if key:
                if key not in p_map or (tracked and not p_map[key][2]):
                    p_map[key] = entry
                if key not in batch_index or (tracked and not batch_index[key][2]):
                    batch_index[key] = entry
            if rt == 'event' and first_event is None:
                first_event = ('event', cname)
            elif rt == 'person':
                if first_any_person is None:
                    first_any_person = ('person', cname)
                if tracked and first_tracked_person is None:
                    first_tracked_person = ('person', cname)
            elif rt == 'location':
                if first_any_loc is None:
                    first_any_loc = ('location', cname)
                if tracked and first_tracked_loc is None:
                    first_tracked_loc = ('location', cname)
        passage_fallback[pid] = (
            first_event
            or first_tracked_person
            or first_rel_from_person
            or first_tracked_loc
            or first_any_person
            or first_any_loc
        )

    prior_exts = []
    prior_rels = []
    for p_obj in passages:
        pid = p_obj.get('passage_id') or ''
        p_map = passage_index.get(pid, {})
        p_exts = p_obj.get('extractions', [])
        p_rels = [e for e in p_exts if e.get('record_type') == 'relationship']
        for ext in p_exts:
            related = ext.pop('_related_entities', None) or []
            rt = ext.get('record_type')
            if rt not in ('sourced_note', 'dispute'):
                continue
            pl = ext.get('payload') or {}
            if _clean_target_name(pl.get('target_name')):
                continue

            chosen = None
            # 1. Match related_entities against same-passage or batch entities (tracked preferred)
            best_tracked = None
            best_any = None
            for cand in related:
                ck = _strip_accents_and_punct(cand)
                if not ck:
                    continue
                hit = p_map.get(ck) or batch_index.get(ck)
                if hit:
                    if hit[2] and best_tracked is None:
                        best_tracked = (hit[0], hit[1])
                    elif best_any is None:
                        best_any = (hit[0], hit[1])
            chosen = best_tracked or best_any

            # 2. Match dispute to same-passage or prior-passage relationship / sourced_note, or sourced_note to relationship
            if not chosen and rt == 'dispute':
                parent_ext = match_dispute_to_passage_parent(ext, p_exts)
                if parent_ext is None and prior_exts:
                    prior_parent = match_dispute_to_passage_parent(ext, prior_exts)
                    if prior_parent is not None:
                        # Only accept cross-passage parent when there is an explicit entity/person signal
                        p_pl_chk = prior_parent.get('payload') or {}
                        d_hay_chk = _strip_accents_and_punct(' '.join(
                            str(x) for x in (
                                pl.get('claim_label') or '',
                                pl.get('alternative_value') or '',
                                pl.get('notes') or '',
                                ext.get('verbatim_quote') or '',
                            ) if x
                        ))
                        d_toks_chk = set(d_hay_chk.split())
                        if prior_parent.get('record_type') == 'relationship':
                            fp_chk = _clean_str(p_pl_chk.get('from_person'), 255)
                            tp_chk = _clean_str(p_pl_chk.get('to_person'), 255)
                            if (fp_chk and _text_mentions_person(d_hay_chk, d_toks_chk, fp_chk)) or (
                                tp_chk and _text_mentions_person(d_hay_chk, d_toks_chk, tp_chk)
                            ):
                                parent_ext = prior_parent
                        elif prior_parent.get('record_type') == 'sourced_note':
                            sn_t_chk = _clean_target_name(p_pl_chk.get('target_name'))
                            if sn_t_chk and _text_mentions_person(d_hay_chk, d_toks_chk, sn_t_chk):
                                parent_ext = prior_parent
                if parent_ext:
                    p_pl = parent_ext.get('payload') or {}
                    if parent_ext.get('record_type') == 'relationship':
                        from_p = _clean_str(p_pl.get('from_person'), 255)
                        if from_p:
                            chosen = ('person', from_p)
                    elif parent_ext.get('record_type') == 'sourced_note':
                        sn_tname = _clean_target_name(p_pl.get('target_name'))
                        sn_ttype = _clean_str(p_pl.get('target_type')).lower() or 'event'
                        if sn_tname:
                            chosen = (sn_ttype, sn_tname)
            elif not chosen and rt == 'sourced_note' and (p_rels or prior_rels):
                note_hay_raw = ' '.join(
                    str(x) for x in (
                        pl.get('label') or '',
                        pl.get('text') or '',
                        ext.get('verbatim_quote') or '',
                    ) if x
                )
                note_hay = _strip_accents_and_punct(note_hay_raw)
                note_tokens = set(note_hay.split())
                for rel in (p_rels + prior_rels):
                    r_pl = rel.get('payload') or {}
                    from_p = _clean_str(r_pl.get('from_person'), 255)
                    to_p = _clean_str(r_pl.get('to_person'), 255)
                    if from_p and _text_mentions_person(note_hay, note_tokens, from_p) and (
                        not to_p or _text_mentions_person(note_hay, note_tokens, to_p)
                    ):
                        chosen = ('person', from_p)
                        break

            # 3. If related_entities didn't match a staged entity, use first related_entity name
            if not chosen and related:
                first_rel = related[0]
                ttype = 'location' if _location_exists_in_db(first_rel, existing_locations) else 'person'
                chosen = (ttype, first_rel[:255])

            # 4. Fallback to primary event / tracked person / relationship from_person / tracked location in same passage
            if not chosen:
                chosen = passage_fallback.get(pid)

            # 5. Last resort: scan batch_index for any entity name mentioned in text/quote
            if not chosen and batch_index:
                hay = _strip_accents_and_punct(' '.join(
                    str(x) for x in (
                        pl.get('claim_label') or '',
                        pl.get('alternative_value') or '',
                        pl.get('label') or '',
                        pl.get('text') or '',
                        pl.get('notes') or '',
                        ext.get('verbatim_quote') or '',
                    ) if x
                ))
                for key, entry in batch_index.items():
                    if key and key in hay:
                        chosen = (entry[0], entry[1])
                        break

            if chosen:
                pl['target_type'] = chosen[0]
                pl['target_name'] = chosen[1]

        prior_exts.extend(p_exts)
        prior_rels.extend(p_rels)


def normalize_ingestion_payload(raw_data, default_title=None, existing_locations=None, calendar_config=None):
    """
    Normalizes either a passage-grouped payload (`passages[]`) or a legacy flat v2
    payload (`records[]` or list) into a canonical structure containing:
    `title`, `theme`, `source_meta`, `target_timeline`, `input_mode`,
    `passages`, `records` (flattened), and `coalesced_entities`.
    """
    if isinstance(raw_data, dict) and 'passages' in raw_data:
        input_mode = 'passage_grouped'
        raw_passages = raw_data.get('passages')
        if not isinstance(raw_passages, list) or not raw_passages:
            raise ValueError("'passages' must be a non-empty list of passage objects.")

        source_meta = _normalize_source_meta(raw_data.get('source'))
        theme = _collapse_ws(raw_data.get('theme'))[:255]
        target_timeline = raw_data.get('target_timeline')
        title = (
            _clean_str(raw_data.get('title'), 255)
            or theme
            or _clean_str(source_meta.get('title'), 255)
            or _clean_str(default_title, 255)
            or 'Passage Ingestion Batch'
        )

        passages = []
        rec_counter = 0
        for p_idx, p_item in enumerate(raw_passages, start=1):
            if not isinstance(p_item, dict):
                raise ValueError(f"Passage #{p_idx} must be a JSON object.")
            pid = _collapse_ws(p_item.get('passage_id'))[:120] or f"P{p_idx}"
            page_range = _collapse_ws(p_item.get('page_range'))[:120]
            raw_imgs = p_item.get('source_images') or []
            if not isinstance(raw_imgs, list):
                raw_imgs = [raw_imgs]
            source_images = [_collapse_ws(img)[:255] for img in raw_imgs if _collapse_ws(img)]
            cit_detail = normalize_citation_detail(p_item.get('citation_detail'))
            raw_quote = p_item.get('quote') if p_item.get('quote') is not None else p_item.get('verbatim_quote')
            quote = '' if raw_quote is None else str(raw_quote).strip()
            summary = _clean_str(p_item.get('passage_summary') or p_item.get('summary'))
            relevance = _clean_str(p_item.get('relevance')).lower() or 'medium'
            if relevance not in VALID_RELEVANCE_LEVELS:
                relevance = 'medium'
            included = bool(p_item.get('included', True))

            raw_exts = p_item.get('extractions') if 'extractions' in p_item else (p_item.get('records') or [])
            if not isinstance(raw_exts, list):
                raise ValueError(f"Passage {pid} 'extractions' must be a list.")

            norm_exts = []
            for ext in raw_exts:
                rec_counter += 1
                if not isinstance(ext, dict):
                    raise ValueError(f"Extraction #{rec_counter} in passage {pid} must be a JSON object.")
                rtype = _clean_str(ext.get('record_type')).lower()
                raw_pl, related_ents = _hoist_outer_extraction_fields(ext, ext.get('payload'), rtype, rec_counter)
                ext_quote = ext.get('verbatim_quote') if ext.get('verbatim_quote') is not None else quote
                ext_cit = ext.get('citation_detail') if ext.get('citation_detail') is not None else cit_detail
                clean_pl, eff_inf, eff_track = normalize_record_payload(
                    rtype,
                    raw_pl,
                    verbatim_quote='' if ext_quote is None else str(ext_quote).strip(),
                    is_inferred=bool(ext.get('is_inferred', False)),
                    track_as_record=bool(ext.get('track_as_record', True)),
                    calendar_config=calendar_config,
                    strict_dates=False,
                    idx=rec_counter,
                )
                norm_exts.append({
                    'record_type': rtype,
                    'payload': clean_pl,
                    'verbatim_quote': '' if ext_quote is None else str(ext_quote).strip(),
                    'citation_detail': normalize_citation_detail(ext_cit),
                    'is_inferred': eff_inf,
                    'track_as_record': eff_track,
                    'coalesce_key': _compute_coalesce_key(rtype, clean_pl),
                    'passage_id': pid,
                    '_related_entities': related_ents,
                })

            passages.append({
                'passage_id': pid,
                'order': p_idx - 1,
                'page_range': page_range,
                'source_images': source_images,
                'citation_detail': cit_detail,
                'quote': quote,
                'passage_summary': summary,
                'relevance': relevance,
                'included': included,
                'extractions': norm_exts,
            })

    else:
        input_mode = 'flat_v2'
        if isinstance(raw_data, list):
            title = _clean_str(default_title, 255) or 'Staged JSON Import'
            raw_records = raw_data
            source_meta = {}
            theme = ''
            target_timeline = None
        elif isinstance(raw_data, dict):
            title = _clean_str(raw_data.get('title') or default_title, 255) or 'Staged JSON Import'
            raw_records = raw_data.get('records')
            source_meta = _normalize_source_meta(raw_data.get('source'))
            theme = _collapse_ws(raw_data.get('theme'))[:255]
            target_timeline = raw_data.get('target_timeline')
        else:
            raise ValueError("Staging JSON must be an object with 'passages' or 'records', or a JSON array of records.")

        if not isinstance(raw_records, list) or not raw_records:
            raise ValueError("'records' must be a non-empty list of staged record objects.")

        passage_map = {}
        passages = []
        for idx, item in enumerate(raw_records, start=1):
            if not isinstance(item, dict):
                raise ValueError(f"Record #{idx} must be a JSON object.")
            rtype = _clean_str(item.get('record_type')).lower()
            raw_pl, related_ents = _hoist_outer_extraction_fields(item, item.get('payload'), rtype, idx)
            raw_vq = item.get('verbatim_quote')
            verbatim_quote = '' if raw_vq is None else str(raw_vq).strip()
            raw_cd = item.get('citation_detail')
            citation_detail = normalize_citation_detail(raw_cd)

            clean_pl, eff_inf, eff_track = normalize_record_payload(
                rtype,
                raw_pl,
                verbatim_quote=verbatim_quote,
                is_inferred=bool(item.get('is_inferred', False)),
                track_as_record=bool(item.get('track_as_record', True)),
                calendar_config=calendar_config,
                strict_dates=True,
                idx=idx,
            )

            pkey = (citation_detail, verbatim_quote)
            if pkey not in passage_map:
                pid = f"P{len(passages) + 1}"
                p_obj = {
                    'passage_id': pid,
                    'order': len(passages),
                    'page_range': citation_detail,
                    'source_images': [],
                    'citation_detail': citation_detail,
                    'quote': verbatim_quote,
                    'passage_summary': '',
                    'relevance': 'medium',
                    'included': True,
                    'extractions': [],
                }
                passage_map[pkey] = p_obj
                passages.append(p_obj)
            else:
                p_obj = passage_map[pkey]

            p_obj['extractions'].append({
                'record_type': rtype,
                'payload': clean_pl,
                'verbatim_quote': verbatim_quote,
                'citation_detail': citation_detail,
                'is_inferred': eff_inf,
                'track_as_record': eff_track,
                'coalesce_key': _compute_coalesce_key(rtype, clean_pl),
                'passage_id': p_obj['passage_id'],
                '_related_entities': related_ents,
            })

    _resolve_location_hierarchies(
        passages,
        existing_locations=existing_locations,
        is_flat_mode=(input_mode == 'flat_v2'),
    )
    _resolve_note_and_dispute_targets(passages, existing_locations=existing_locations)
    _dedup_and_symmetrize_relationships(passages)

    flat_records = []
    for p_obj in passages:
        for ext in p_obj['extractions']:
            flat_records.append(ext)

    _validate_location_cycles(flat_records)
    coalesced = coalesce_batch_entities(passages)

    return {
        'title': title,
        'theme': theme,
        'source_meta': source_meta,
        'target_timeline': target_timeline,
        'input_mode': input_mode,
        'passages': passages,
        'records': flat_records,
        'coalesced_entities': coalesced,
    }
