import copy
import datetime
import json
import os
import re

import requests
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .dates import jdn_to_date_or_none, jdn_to_iso, normalize_coarse_date_fields, parse_historical_date
from .duplicates import (
    _classify_tier,
    _haversine_km,
    _is_initial_surname_match,
    _jdn_to_year,
    _load_scoped_entities,
    _name_similarity,
    _normalize_location_name,
    _normalize_person_name,
    _parse_coordinates,
    _person_tokens,
    _strip_accents_and_punct,
)
from .ingestion_normalizer import (
    FIXED_PAYLOAD_SCHEMAS,
    PASSAGE_INGESTION_JSON_SCHEMA,
    SYMMETRIC_RELATIONSHIP_TYPES,
    VALID_ALIAS_TYPES,
    VALID_DISPUTE_FIELDS,
    VALID_GENDERS,
    VALID_GRANULARITIES,
    VALID_NOTE_TYPES,
    VALID_PRECISIONS,
    VALID_RECORD_TYPES,
    VALID_RELATIONSHIP_TYPES,
    VALID_RELEVANCE_LEVELS,
    _normalize_date_value,
    coalesce_batch_entities,
    match_dispute_to_passage_parent,
    normalize_citation_detail,
    normalize_ingestion_payload,
    normalize_record_payload,
)
from .models import (
    DisputedFact,
    EntityCitation,
    EventParticipant,
    GENDER_CHOICES,
    IngestionBatch,
    Location,
    LocationAlias,
    MergeAuditLog,
    Person,
    PersonAlias,
    PersonRelationship,
    SOURCED_NOTE_TYPE_CHOICES,
    SOURCE_TIER_CHOICES,
    Source,
    SourcedNote,
    StagedPassage,
    StagedRecord,
    Timeline,
    TimelineEvent,
)
from .permissions import (
    can_edit_entity,
    can_edit_timeline,
    can_use_workspace_editor,
    can_view_private_record,
    get_ancestor_timeline_ids,
    get_descendant_timeline_ids,
    get_editable_timeline_ids,
    is_global_researcher,
)

VALID_REVIEW_STATUSES = ('pending', 'approved', 'rejected', 'committed')
VALID_RECONCILE_ACTIONS = ('link_existing', 'enrich_existing_event', 'upgrade_relationship', 'skip_duplicate', 'create_new')
VALID_SOURCE_TIERS = {c[0] for c in SOURCE_TIER_CHOICES}

_RECORD_ORDER = {
    'location': 0,
    'person': 1,
    'event': 2,
    'relationship': 3,
    'sourced_note': 4,
    'dispute': 5,
}

_GEMINI_MODEL_RE = re.compile(r'^[a-zA-Z0-9._-]{1,80}$')
DEFAULT_GEMINI_MODEL = 'gemini-3.5-flash-lite'
_DEPRECATED_GEMINI_MODEL_MAP = {
    'gemini-2.5-flash': 'gemini-3.5-flash-lite',
    'gemini-2.5-pro': 'gemini-3.8-flash',
    'gemini-2.5-flash-lite': 'gemini-3.5-flash-lite',
}
_CODE_FENCE_RE = re.compile(r'^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$', re.DOTALL | re.IGNORECASE)


PASSAGE_EXTRACTOR_PROMPT_TEMPLATE = """# TimeWrit Passage-Grouped Historical Extraction Skill
{{TOPIC_SCOPE}}
You are extracting structured historical data from primary or secondary source material (book pages, transcripts, letters, articles, or archival records) for import into TimeWrit's Passage-Grouped JSON Staging pipeline.

Return ONLY a single valid JSON object (no markdown fences, no commentary) matching this structure:
{
  "source": {
    "title": "Exact book/article/collection title",
    "author": "Author or editor name (or null)",
    "publication_date": "Year or date string (or null)",
    "source_tier": "primary | secondary | tertiary | unspecified"
  },
  "theme": "Concise topic or chapter focus",
  "target_timeline": "Optional Timeline name or numeric ID (or null)",
  "passages": [
    {
      "passage_id": "P1",
      "page_range": "pp. 12-13",
      "source_images": ["optional_page_012.jpg"],
      "citation_detail": "ch. 2, p. 12",
      "quote": "Exact verbatim passage copied word-for-word from the source.",
      "passage_summary": "Concise 1-2 sentence summary of the passage.",
      "relevance": "high | medium | low",
      "included": true,
      "extractions": [
        {
          "record_type": "person | location | event | relationship | dispute | sourced_note",
          "name_or_title": "Canonical entity name or event title",
          "track_as_record": true,
          "is_inferred": false,
          "payload": {}
        }
      ]
    }
  ]
}

### Extraction Rules
1. **Verbatim Quotes & Pinpoint Citations:**
   - Every passage MUST include an exact word-for-word `quote` from the source and a pinpoint `citation_detail` (chapter, page, column, box/folder).
   - Set `relevance` to `"high"`, `"medium"`, or `"low"` based on how directly the passage supports the research scope (`included: false` for off-topic passages).
2. **Hierarchical Locations (`record_type: "location"`):**
   - Use canonical `"City, State/Territory"` naming (e.g., `"Pella, Iowa"` or `"Tombstone, Arizona Territory"`) or specific venue names (`"Oriental Saloon"`).
   - Always set `payload.parent_location` (e.g., `"Iowa"` or `"Tombstone, Arizona Territory"`) and emit corresponding parent `location` records so parent-child hierarchies stay intact.
   - Supported fields: `name`, `location_type`, `parent_location`, `description`, `coordinates`, `established_date`, `ceased_date`, `aliases`, `notes`.
3. **Events (`record_type: "event"`):**
   - **Point events vs. spans:** For single-day or point-in-time events, set `end_date: null` (never duplicate `start_date` into `end_date`). Only set `end_date` for true multi-day/multi-year spans.
   - **Routes:** Only set `end_location` when the event describes a journey/route/expedition; otherwise omit or set `end_location: null`.
   - **Conservative dates:** Never fabricate `-01-01` for year-only or month-only dates; use `"1881"` or `"1881-10"` and preserve the original phrasing in `date_text` (e.g., `"late October 1881"`, `"circa 1854"`).
   - Supported fields: `title`, `description`, `quote_snippets` (list of short verbatim quote strings supporting this event), `date_text`, `start_date`, `start_date_precision`, `start_date_granularity`, `end_date`, `end_date_precision`, `end_date_granularity`, `location`, `end_location`, `is_approximate_route`, `participants` (`[{"name": "...", "role": "..."}]`), `notes`.
4. **People (`record_type: "person"`) & `track_as_record`:**
   - Set `track_as_record: true` for substantive historical figures/places that belong in the canonical database.
   - Set `track_as_record: false` (`"Text / Notes Only"`) for passing mentions, unnamed/minor bystanders, or figures you only want preserved in event/note text without creating standalone records.
   - Supported fields: `name`, `disambiguation`, `description`, `birth_date`, `death_date`, `gender`, `aliases`, `roles`, `notes`.
5. **Relationships (`record_type: "relationship"`):**
   - Supported `relationship_type`: `parent`, `child`, `spouse`, `sibling`, `rival`, `ally`, `friend`, `business_partner`, `employer`, `employee`, `mentor`, `student`, `colleague`, `associate`, `other`.
   - Supported fields: `from_person`, `to_person`, `relationship_type`, `date_text`, `start_date`, `end_date`, `notes`.
6. **Epistemic Restraint (`is_inferred`, `dispute`, `sourced_note`):**
   - Never invent dates, coordinates, or facts not supported by the source text.
   - Set `is_inferred: false` for facts directly stated in the quote; set `is_inferred: true` for computed, implied, or uncertain assertions.
   - Route contested, contradictory, or uncertain claims to `record_type: "dispute"` (`target_type`, `target_name`, `field_name`, `claim_label`, `alternative_value`, `notes`) or `record_type: "sourced_note"` (`target_type`, `target_name`, `note_type`, `label`, `date_context`, `text`).
"""


def get_staging_schema_payload():
    """Returns the passage-grouped ingestion JSON schema and supported choices."""
    return {
        'schema': PASSAGE_INGESTION_JSON_SCHEMA,
        'record_types': list(VALID_RECORD_TYPES),
        'relationship_types': [c[0] for c in PersonRelationship.RELATIONSHIP_CHOICES],
        'dispute_fields': [c[0] for c in DisputedFact.DISPUTED_FIELD_CHOICES],
        'note_types': [c[0] for c in SOURCED_NOTE_TYPE_CHOICES],
        'gender_choices': [c[0] for c in GENDER_CHOICES],
        'relevance_levels': list(VALID_RELEVANCE_LEVELS),
        'extractor_prompt_template': PASSAGE_EXTRACTOR_PROMPT_TEMPLATE,
    }


def _clean_str(val, max_len=None):
    if val is None:
        return ''
    text = str(val).strip()
    if max_len is not None and len(text) > max_len:
        return text[:max_len]
    return text


_PERSON_TITLE_TOKENS = frozenset({
    'marshal', 'sheriff', 'deputy', 'dr', 'doctor', 'col', 'colonel',
    'gen', 'general', 'capt', 'captain', 'lt', 'lieutenant', 'maj', 'major',
    'sgt', 'sergeant', 'judge', 'rev', 'reverend', 'mr', 'mrs', 'ms', 'miss',
    'sir', 'lord', 'lady', 'king', 'queen', 'prince', 'princess', 'emperor',
    'empress', 'imperator', 'president', 'senator', 'governor', 'mayor',
    'constable', 'prof', 'professor',
})


def _phonetic_skeleton(word):
    w = _strip_accents_and_punct(word).replace(' ', '')
    if not w:
        return ''
    for pat, repl in (('ph', 'f'), ('ck', 'k'), ('qu', 'kw'), ('x', 'ks'), ('gh', ''), ('dg', 'j')):
        w = w.replace(pat, repl)
    if w.endswith('ey') or w.endswith('ie'):
        w = w[:-2] + 'i'
    elif w.endswith('y') and len(w) > 1:
        w = w[:-1] + 'i'
    # Collapse adjacent duplicate letters
    collapsed = []
    for ch in w:
        if not collapsed or collapsed[-1] != ch:
            collapsed.append(ch)
    if not collapsed:
        return ''
    # Keep leading character, strip non-leading vowels
    head = collapsed[0]
    tail = [ch for ch in collapsed[1:] if ch not in ('a', 'e', 'i', 'o', 'u', 'y')]
    return head + ''.join(tail)


def _is_phonetic_misspelling(alias_name, canonical_name):
    toks_a = _strip_accents_and_punct(alias_name).split()
    toks_b = _strip_accents_and_punct(canonical_name).split()
    if len(toks_a) != len(toks_b) or len(toks_a) < 2 or toks_a == toks_b:
        return False
    if any(len(t) == 1 or t in _PERSON_TITLE_TOKENS for t in toks_a):
        return False

    last_a, last_b = toks_a[-1], toks_b[-1]
    if last_a != last_b and _phonetic_skeleton(last_a) == _phonetic_skeleton(last_b) and _name_similarity(last_a, last_b) >= 0.55:
        if all(_name_similarity(ta, tb) >= 0.62 for ta, tb in zip(toks_a[:-1], toks_b[:-1])):
            return True

    for ta, tb in zip(toks_a, toks_b):
        if ta == tb:
            continue
        if abs(len(ta) - len(tb)) >= 3 and (ta.startswith(tb) or tb.startswith(ta)):
            return False
        skel_match = _phonetic_skeleton(ta) == _phonetic_skeleton(tb) and _name_similarity(ta, tb) >= 0.55
        sim_match = _name_similarity(ta, tb) >= 0.72
        if not (skel_match or sim_match):
            return False

    return _name_similarity(' '.join(toks_a), ' '.join(toks_b)) >= 0.70


def _unpack_staged_alias(raw_al):
    """Unpacks a staged alias string or dict into (clean_name, is_moniker, alias_type)."""
    if isinstance(raw_al, dict):
        clean_name = _clean_str(raw_al.get('name') or raw_al.get('alias') or raw_al.get('value'), 255)
        raw_type = _clean_str(raw_al.get('alias_type')).lower()
        is_moniker = bool(raw_al.get('is_moniker')) or raw_type == 'moniker'
        alias_type = raw_type if raw_type in VALID_ALIAS_TYPES else ('nickname' if is_moniker else 'other')
        return clean_name, is_moniker, alias_type
    return _clean_str(raw_al, 255), False, 'other'


def _classify_staged_alias(alias_name, canonical_name, record_type, is_moniker=False):
    clean_al = _clean_str(alias_name, 255)
    if not clean_al:
        return 'drop_same'
    clean_canon = _clean_str(canonical_name, 255)
    if clean_al.lower() == clean_canon.lower():
        return 'drop_same'
    toks_a = _strip_accents_and_punct(clean_al).split()
    toks_c = _strip_accents_and_punct(clean_canon).split()
    if not toks_a or toks_a == toks_c:
        return 'drop_same'

    if record_type == 'person':
        if len(toks_a) < 2:
            if is_moniker and toks_a[0] not in toks_c:
                return 'keep'
            return 'drop_bare'
        if _is_phonetic_misspelling(clean_al, clean_canon):
            return 'misspelling'
        return 'keep'

    if record_type == 'location':
        if len(toks_a) == 1 and (len(toks_a[0]) <= 2 or toks_a[0] in toks_c):
            return 'drop_bare'
        if _is_phonetic_misspelling(clean_al, clean_canon):
            return 'misspelling'
        return 'keep'

    return 'keep'


def _sanitize_staged_aliases(payload, record_type):
    if record_type not in ('person', 'location') or not isinstance(payload.get('aliases'), list):
        return
    canonical = payload.get('name') or ''
    cleaned = []
    seen = set()
    for raw_al in payload.get('aliases') or []:
        clean_al, is_moniker, alias_type = _unpack_staged_alias(raw_al)
        if not clean_al:
            continue
        cls = _classify_staged_alias(clean_al, canonical, record_type, is_moniker=is_moniker)
        if cls in ('drop_bare', 'drop_same'):
            continue
        key = clean_al.lower()
        if key not in seen:
            seen.add(key)
            if isinstance(raw_al, dict) and (is_moniker or (alias_type and alias_type != 'other')):
                entry = {'name': clean_al}
                if _clean_str(raw_al.get('alias_type')):
                    entry['alias_type'] = alias_type
                if is_moniker:
                    entry['is_moniker'] = True
                cleaned.append(entry)
            else:
                cleaned.append(clean_al)
    payload['aliases'] = cleaned


def _get_assigned_person_aliases_in_context(batch=None, user=None, exclude_person_id=None):
    """Returns normalized alias keys already assigned to other Person records in the active context."""
    qs = PersonAlias.objects.all()
    if exclude_person_id is not None:
        qs = qs.exclude(person_id=exclude_person_id)

    if batch and getattr(batch, 'timeline_id', None):
        scoped_tl_ids = get_ancestor_timeline_ids([batch.timeline_id]) | get_descendant_timeline_ids([batch.timeline_id])
        tl_p_ids = set(
            EventParticipant.objects.filter(event__timelines__id__in=scoped_tl_ids).values_list('person_id', flat=True)
        )
        owner_q = Q(person__owner_id=batch.owner_id)
        if user and getattr(user, 'is_authenticated', False):
            owner_q |= Q(person__owner=user)
        qs = qs.filter(owner_q | Q(person_id__in=[pid for pid in tl_p_ids if pid]))
    elif user and getattr(user, 'is_authenticated', False) and not is_global_researcher(user):
        editable_tl_ids = get_editable_timeline_ids(user)
        tl_p_ids = set(
            EventParticipant.objects.filter(event__timelines__id__in=editable_tl_ids).values_list('person_id', flat=True)
        )
        qs = qs.filter(Q(person__owner=user) | Q(person_id__in=[pid for pid in tl_p_ids if pid]))

    keys = set()
    for al_name in qs.values_list('name', flat=True):
        if not al_name:
            continue
        keys.add(al_name.strip().lower())
        norm = _strip_accents_and_punct(al_name)
        if norm:
            keys.add(norm)
    return keys


def validate_and_normalize_staging_payload(raw_data, default_title=None, existing_locations=None, calendar_config=None):
    """
    Validates and normalizes either a passage-grouped ingestion payload (`passages[]`)
    or a legacy flat v2 staging JSON payload (`records[]` or list).
    Raises `ValueError` on invalid input.
    """
    return normalize_ingestion_payload(
        raw_data,
        default_title=default_title,
        existing_locations=existing_locations,
        calendar_config=calendar_config,
    )


def _parse_date_year(raw_val):
    if not raw_val:
        return None
    jdn, _ = parse_historical_date(raw_val)
    return _jdn_to_year(jdn)


def _score_staged_person(payload, person):
    name = _clean_str(payload.get('name'))
    if not name:
        return None
    toks_a, no_mid_a = _person_tokens(name)
    toks_b, no_mid_b = _person_tokens(person.name)
    norm_a = ' '.join(no_mid_a)
    norm_b = ' '.join(no_mid_b)
    if not norm_a or not norm_b:
        return None

    b_yr_a = _parse_date_year(payload.get('birth_date'))
    b_yr_b = _jdn_to_year(person.get_historical_jdn('birth_date'))
    b_exact_a = (payload.get('birth_date_precision') or 'exact') == 'exact'
    b_exact_b = (person.birth_date_precision or 'exact') == 'exact'
    if b_yr_a is not None and b_yr_b is not None and b_exact_a and b_exact_b and abs(b_yr_a - b_yr_b) > 2:
        return None

    d_yr_a = _parse_date_year(payload.get('death_date'))
    d_yr_b = _jdn_to_year(person.get_historical_jdn('death_date'))
    d_exact_a = (payload.get('death_date_precision') or 'exact') == 'exact'
    d_exact_b = (person.death_date_precision or 'exact') == 'exact'
    if d_yr_a is not None and d_yr_b is not None and d_exact_a and d_exact_b and abs(d_yr_a - d_yr_b) > 2:
        return None

    aliases_a = {}
    for raw_al in (payload.get('aliases') or []):
        al_str, _, _ = _unpack_staged_alias(raw_al)
        norm_al = _normalize_person_name(al_str)
        if norm_al and len(_strip_accents_and_punct(al_str).split()) >= 2:
            aliases_a[norm_al] = al_str
    aliases_b = {
        _normalize_person_name(al.name): al.name
        for al in person.aliases.all()
        if _normalize_person_name(al.name) and len(_strip_accents_and_punct(al.name).split()) >= 2
    }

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
        reasons.append(f"Staged alias matches '{person.name}'")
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
        if shared_aliases and base_score < 0.62:
            shared_key = sorted(shared_aliases)[0]
            base_score = 0.62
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

    if exact_or_alias and corroborated:
        score = max(score, 0.92)
    elif not exact_or_alias:
        score = min(score, 0.89)

    score = round(min(score, 0.99), 2)
    tier = _classify_tier(score)
    if not tier:
        return None
    return score, tier, reasons


def _score_staged_location(payload, location):
    name = _clean_str(payload.get('name'))
    if not name:
        return None

    coords_a = _parse_coordinates(payload.get('coordinates'))
    coords_b = _parse_coordinates(location.coordinates)
    dist_km = None
    if coords_a and coords_b:
        dist_km = _haversine_km(coords_a[0], coords_a[1], coords_b[0], coords_b[1])
        if dist_km > 5.0:
            return None

    norm_a = _normalize_location_name(name)
    norm_b = _normalize_location_name(location.name)
    if not norm_a or not norm_b:
        return None

    aliases_a = {}
    for raw_al in (payload.get('aliases') or []):
        al_str, _, _ = _unpack_staged_alias(raw_al)
        norm_al = _normalize_location_name(al_str)
        if norm_al and _classify_staged_alias(al_str, name, 'location') != 'drop_bare':
            aliases_a[norm_al] = al_str
    aliases_b = {
        _normalize_location_name(al.name): al.name
        for al in location.aliases.all()
        if _normalize_location_name(al.name) and _classify_staged_alias(al.name, location.name, 'location') != 'drop_bare'
    }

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
        reasons.append(f"Staged alias matches '{location.name}'")
    else:
        sim = _name_similarity(norm_a, norm_b)
        if sim >= 0.82:
            base_score = 0.72 + (sim - 0.82) * 0.5
            reasons.append(f"High name similarity ({int(round(sim * 100))}%)")
        shared_aliases = set(aliases_a.keys()) & set(aliases_b.keys())
        if shared_aliases and base_score < 0.62:
            shared_key = sorted(shared_aliases)[0]
            base_score = 0.62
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

    est_a = _parse_date_year(payload.get('established_date'))
    est_b = _jdn_to_year(location.get_historical_jdn('established_date'))
    if est_a is not None and est_b is not None and abs(est_a - est_b) <= 2:
        score += 0.05
        corroborated = True
        reasons.append(f"Compatible established year ({est_a} vs {est_b})")

    parent_a = _clean_str(payload.get('parent_location'))
    if parent_a and getattr(location, 'parent_id', None) and getattr(location, 'parent', None):
        norm_pa = _normalize_location_name(parent_a)
        matched_ancestor = None
        curr = location.parent
        visited_anc = {location.pk}
        while curr is not None and curr.pk not in visited_anc:
            visited_anc.add(curr.pk)
            norm_pb = _normalize_location_name(curr.name)
            if norm_pa == norm_pb or _name_similarity(norm_pa, norm_pb) >= 0.85:
                matched_ancestor = curr.name
                break
            curr = curr.parent if getattr(curr, 'parent_id', None) else None
        if matched_ancestor:
            score += 0.08
            corroborated = True
            reasons.append(f"Matching parent location ({matched_ancestor})")
        else:
            # Reject namesake locations in clearly different parent jurisdictions
            return None

    if exact_or_alias and corroborated:
        score = max(score, 0.92)
    elif not exact_or_alias:
        score = min(score, 0.89)

    score = round(min(score, 0.99), 2)
    tier = _classify_tier(score)
    if not tier:
        return None
    return score, tier, reasons


def _score_staged_event(payload, event):
    title = _clean_str(payload.get('title'))
    if not title:
        return None
    norm_a = _strip_accents_and_punct(title)
    norm_b = _strip_accents_and_punct(event.title)
    if not norm_a or not norm_b:
        return None

    yr_a = _parse_date_year(payload.get('start_date'))
    yr_b = _jdn_to_year(event.get_historical_jdn('start_date'))
    if yr_a is not None and yr_b is not None and abs(yr_a - yr_b) > 5:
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
        elif 0.65 <= sim < 0.82:
            base_score = 0.50 + (sim - 0.65) * 1.1
            reasons.append(f"Similar title ({int(round(sim * 100))}%)")

    if base_score == 0.0:
        return None

    score = base_score
    corroborated = False
    if yr_a is not None and yr_b is not None and abs(yr_a - yr_b) <= 1:
        score += 0.10
        corroborated = True
        reasons.append(f"Matching start year ({yr_a})")

    loc_a = _normalize_location_name(payload.get('location') or '')
    loc_b = _normalize_location_name(event.location.name) if event.location_id and event.location else ''
    if loc_a and loc_b and _name_similarity(loc_a, loc_b) >= 0.85:
        score += 0.06
        corroborated = True
        reasons.append(f"Matching location ({event.location.name})")

    if exact_title and corroborated:
        score = max(score, 0.93)
    elif not exact_title:
        score = min(score, 0.89)

    score = round(min(score, 0.99), 2)
    tier = _classify_tier(score)
    if not tier:
        return None
    return score, tier, reasons


def _load_editable_events(user):
    qs = TimelineEvent.objects.select_related('location', 'end_location').prefetch_related('timelines').order_by('id')
    if is_global_researcher(user):
        return list(qs)
    editable_tl_ids = get_editable_timeline_ids(user)
    return list(qs.filter(Q(owner=user) | Q(timelines__id__in=editable_tl_ids)).distinct())


def _build_entity_pool(user):
    return {
        'person': _load_scoped_entities('person', user, timeline_id=None),
        'location': _load_scoped_entities('location', user, timeline_id=None),
        'event': _load_editable_events(user),
    }


def _entity_label(record_type, obj):
    if record_type == 'event':
        yr = _jdn_to_year(obj.get_historical_jdn('start_date'))
        return f"{obj.title} ({yr})" if yr is not None else obj.title
    if record_type == 'person' and obj.disambiguation:
        return f"{obj.name} ({obj.disambiguation})"
    return obj.name


def find_match_candidates(record_type, payload, entity_pool, limit=5):
    """Returns top matching existing entities for a staged person, location, or event."""
    if record_type not in ('person', 'location', 'event'):
        return []
    candidates = []
    pool = entity_pool.get(record_type, [])
    for obj in pool:
        if record_type == 'person':
            res = _score_staged_person(payload, obj)
        elif record_type == 'location':
            res = _score_staged_location(payload, obj)
        else:
            res = _score_staged_event(payload, obj)
        if res is None:
            continue
        score, tier, reasons = res
        candidates.append({
            'id': obj.id,
            'label': _entity_label(record_type, obj),
            'score': score,
            'tier': tier,
            'reasons': reasons,
        })
    candidates.sort(key=lambda c: (-c['score'], c['id']))
    return candidates[:limit] if limit else candidates


def _resolve_batch_relations(user, timeline_id=None, source_id=None):
    timeline = None
    if timeline_id not in (None, ''):
        try:
            tid = int(timeline_id)
        except (TypeError, ValueError):
            raise ValueError("Invalid timeline_id.")
        timeline = Timeline.objects.filter(pk=tid).first()
        if not timeline:
            raise LookupError("Timeline not found.")
        if not can_edit_timeline(user, timeline):
            raise PermissionError("You do not have permission to stage records for this timeline.")

    source = None
    if source_id not in (None, ''):
        try:
            sid = int(source_id)
        except (TypeError, ValueError):
            raise ValueError("Invalid source_id.")
        source = Source.objects.filter(pk=sid).first()
        if not source:
            raise LookupError("Source not found.")
        if not can_view_private_record(source, user):
            raise PermissionError("You do not have permission to use this source.")

    return timeline, source


def _resolve_target_timeline_fallback(user, raw_target):
    """Resolves `target_timeline` from an integer ID or exact editable Timeline name."""
    if raw_target in (None, ''):
        return None
    if isinstance(raw_target, int) and not isinstance(raw_target, bool):
        tl = Timeline.objects.filter(pk=raw_target).first()
        return tl if (tl and can_edit_timeline(user, tl)) else None
    raw_str = _clean_str(raw_target, 255)
    if not raw_str:
        return None
    if raw_str.isdigit():
        tl = Timeline.objects.filter(pk=int(raw_str)).first()
        return tl if (tl and can_edit_timeline(user, tl)) else None
    tl = Timeline.objects.filter(name__iexact=raw_str).first()
    return tl if (tl and can_edit_timeline(user, tl)) else None


def _resolve_source_from_meta(user, source_meta, create_if_missing=False):
    """Matches an existing accessible Source by title or creates one when `create_if_missing=True`."""
    if not isinstance(source_meta, dict):
        return None
    src_title = _clean_str(source_meta.get('title'), 255)
    if not src_title:
        return None
    for cand in Source.objects.filter(title__iexact=src_title).order_by('id'):
        if can_view_private_record(cand, user):
            return cand
    if not create_if_missing:
        return None
    tier = _clean_str(source_meta.get('source_tier')).lower()
    if tier not in VALID_SOURCE_TIERS:
        tier = 'unspecified'
    return Source.objects.create(
        title=src_title,
        author=_clean_str(source_meta.get('author'), 255) or None,
        publication_date=_clean_str(source_meta.get('publication_date'), 255) or None,
        source_tier=tier,
        owner=user,
    )


def create_staging_batch(user, raw_data, title=None, timeline_id=None, source_id=None):
    """
    Normalizes passage-grouped or legacy v2 JSON, creates an IngestionBatch +
    StagedPassage + StagedRecord rows, and pre-matches against existing DB entities.
    """
    if not can_use_workspace_editor(user):
        raise PermissionError("Editor access required.")

    timeline, source = _resolve_batch_relations(user, timeline_id=timeline_id, source_id=source_id)
    entity_pool = _build_entity_pool(user)
    cal_cfg = (timeline.calendar_config or None) if timeline else None
    normalized = validate_and_normalize_staging_payload(
        raw_data,
        default_title=title,
        existing_locations=entity_pool.get('location'),
        calendar_config=cal_cfg,
    )
    if timeline is None and normalized.get('target_timeline') not in (None, ''):
        timeline = _resolve_target_timeline_fallback(user, normalized.get('target_timeline'))
    if source is None and normalized.get('source_meta'):
        source = _resolve_source_from_meta(user, normalized.get('source_meta'), create_if_missing=False)

    batch_title = _clean_str(title, 255) or normalized['title']
    is_passage_mode = normalized.get('input_mode') == 'passage_grouped'

    with transaction.atomic():
        batch = IngestionBatch.objects.create(
            title=batch_title,
            theme=normalized.get('theme') or '',
            source=source,
            source_meta=normalized.get('source_meta') or {},
            raw_json=raw_data if isinstance(raw_data, (dict, list)) else {},
            reconcile_meta={},
            status='draft',
            timeline=timeline,
            owner=user,
        )
        staged_rows = []
        rec_order = 0
        for p_item in normalized['passages']:
            passage = StagedPassage.objects.create(
                batch=batch,
                passage_id=p_item['passage_id'],
                order=p_item['order'],
                page_range=p_item['page_range'],
                source_images=p_item['source_images'],
                citation_detail=p_item['citation_detail'],
                quote=p_item['quote'],
                passage_summary=p_item['passage_summary'],
                relevance=p_item['relevance'],
                included=p_item['included'],
            )
            for item in p_item['extractions']:
                track_as_rec = bool(item.get('track_as_record', True))
                if track_as_rec:
                    cands = find_match_candidates(item['record_type'], item['payload'], entity_pool, limit=1)
                    matched_id = cands[0]['id'] if cands and cands[0]['score'] >= 0.70 else None
                else:
                    matched_id = None
                has_parent_loc = (
                    item['record_type'] == 'location'
                    and bool(_clean_str((item.get('payload') or {}).get('parent_location'), 255))
                )
                if is_passage_mode:
                    if not passage.included:
                        init_status = 'rejected'
                    elif (not item['is_inferred'] or item.get('is_synthesized_parent') or has_parent_loc) and passage.relevance in ('high', 'medium'):
                        init_status = 'approved'
                    else:
                        init_status = 'pending'
                else:
                    init_status = 'pending'
                rec_payload = dict(item['payload'] or {})
                rec_meta = {}
                if item['record_type'] == 'event':
                    rec_meta['extracted_participants'] = list(rec_payload.get('participants') or [])
                    if init_status == 'rejected':
                        snips = list(rec_payload.get('quote_snippets') or [])
                        atts = list(rec_payload.get('quote_snippet_attachments') or [True] * len(snips))
                        rec_meta['snippet_attachment_snapshot'] = atts
                        rec_payload['quote_snippet_attachments'] = [False] * len(snips)
                staged_rows.append(
                    StagedRecord(
                        batch=batch,
                        passage=passage,
                        record_type=item['record_type'],
                        payload=rec_payload,
                        verbatim_quote=item['verbatim_quote'],
                        citation_detail=item['citation_detail'],
                        is_inferred=item['is_inferred'],
                        track_as_record=track_as_rec,
                        coalesce_key=item.get('coalesce_key') or '',
                        order=rec_order,
                        matched_entity_id=matched_id,
                        reconcile_meta=rec_meta,
                        review_status=init_status,
                    )
                )
                rec_order += 1
        StagedRecord.objects.bulk_create(staged_rows)
        created_rows = list(batch.records.all())
        nested_parent_map, _ = _build_passage_nesting_map(created_rows)
        for rec in created_rows:
            parent_rec = nested_parent_map.get(rec.id)
            if not parent_rec:
                continue
            if rec.review_status == 'approved' and _has_ignored_ancestor(rec.id, nested_parent_map):
                # Find immediate parent status to decide rejected vs pending
                eff_status = 'rejected' if parent_rec.review_status == 'rejected' else 'pending'
                meta = dict(rec.reconcile_meta or {})
                meta['nested_child_prev_status'] = 'approved'
                meta['nested_dispute_prev_status'] = 'approved'
                rec.reconcile_meta = meta
                rec.review_status = eff_status
                rec.save(update_fields=['review_status', 'reconcile_meta'])

    return batch


def _can_access_batch(user, batch):
    if not can_use_workspace_editor(user):
        return False
    if is_global_researcher(user) or batch.owner_id == user.id:
        return True
    if batch.timeline_id and batch.timeline and can_edit_timeline(user, batch.timeline):
        return True
    return False


def recheck_batch_matches(batch, user, record_ids=None, overwrite=False):
    """
    Re-runs canonical entity matching against current Person, Location, and
    TimelineEvent records for uncommitted staged rows in `batch`.
    """
    entity_pool = _build_entity_pool(user)
    valid_ids = {
        etype: {obj.id for obj in objs}
        for etype, objs in entity_pool.items()
    }
    qs = batch.records.exclude(review_status='committed').filter(
        record_type__in=('person', 'location', 'event')
    )
    if record_ids:
        qs = qs.filter(id__in=record_ids)

    updated_count = 0
    for rec in qs:
        if not rec.track_as_record:
            if rec.matched_entity_id is not None:
                rec.matched_entity_id = None
                rec.save(update_fields=['matched_entity_id'])
                updated_count += 1
            continue
        cands = find_match_candidates(rec.record_type, rec.payload, entity_pool, limit=1)
        best_id = cands[0]['id'] if cands and cands[0]['score'] >= 0.70 else None
        current_valid = rec.matched_entity_id in valid_ids.get(rec.record_type, set())
        if overwrite or rec.matched_entity_id is None or not current_valid:
            if rec.matched_entity_id != best_id:
                rec.matched_entity_id = best_id
                rec.save(update_fields=['matched_entity_id'])
                updated_count += 1
    return updated_count


def _sanitize_batch_reconcile_meta(raw_meta):
    if not isinstance(raw_meta, dict):
        return {}
    clean = {}
    for k in ('last_run_at', 'model', 'last_usage', 'run_history', 'total_tokens', 'total_estimated_cost_usd', 'summary', 'timeline_suggestions'):
        if k in raw_meta:
            clean[k] = raw_meta[k]
    return clean


def serialize_batch_summary(batch):
    records = list(batch.records.all())
    passages = list(batch.passages.all()) if hasattr(batch, 'passages') else []
    counts = {
        'pending': 0,
        'approved': 0,
        'rejected': 0,
        'committed': 0,
        'inferred': 0,
        'tracked_records': 0,
        'text_only_records': 0,
        'new_matches': 0,
        'existing_matches': 0,
        'passages_total': len(passages),
        'passages_included': sum(1 for p in passages if p.included),
        'relevance': {
            'high': sum(1 for p in passages if p.relevance == 'high'),
            'medium': sum(1 for p in passages if p.relevance == 'medium'),
            'low': sum(1 for p in passages if p.relevance == 'low'),
        },
        'total': len(records),
    }
    for rec in records:
        if rec.review_status in counts:
            counts[rec.review_status] += 1
        if rec.is_inferred:
            counts['inferred'] += 1
        if rec.track_as_record:
            counts['tracked_records'] += 1
        else:
            counts['text_only_records'] += 1
        if rec.record_type in ('person', 'location', 'event'):
            if rec.matched_entity_id:
                counts['existing_matches'] += 1
            else:
                counts['new_matches'] += 1
    return {
        'id': batch.id,
        'title': batch.title,
        'theme': batch.theme or '',
        'source_meta': batch.source_meta or {},
        'reconcile_meta': _sanitize_batch_reconcile_meta(batch.reconcile_meta),
        'status': batch.status,
        'timeline_id': batch.timeline_id,
        'timeline_name': str(batch.timeline) if batch.timeline_id and batch.timeline else '',
        'timeline_window_start': (batch.timeline.default_window_start or '') if batch.timeline_id and batch.timeline else '',
        'timeline_window_end': (batch.timeline.default_window_end or '') if batch.timeline_id and batch.timeline else '',
        'target_timeline_id': batch.timeline_id,
        'target_timeline_name': str(batch.timeline) if batch.timeline_id and batch.timeline else '',
        'source_id': batch.source_id,
        'source_title': str(batch.source) if batch.source_id and batch.source else '',
        'owner_id': batch.owner_id,
        'created_at': batch.created_at.isoformat() if batch.created_at else None,
        'updated_at': batch.updated_at.isoformat() if batch.updated_at else None,
        'counts': counts,
    }


def _entity_match_keys(record_type, name):
    keys = []
    if not name:
        return keys
    if record_type == 'person':
        nk = _normalize_person_name(name)
        if nk:
            keys.append(nk)
    elif record_type == 'location':
        nk = _normalize_location_name(name)
        if nk:
            keys.append(nk)
    sk = _strip_accents_and_punct(name)
    if sk and sk not in keys:
        keys.append(sk)
    return keys


def _match_record_to_passage_entity(child_rec, passage_records):
    """Matches a `sourced_note` or `dispute` to a same-passage `event`, `person`, or `location` by target_type/target_name."""
    pl = child_rec.payload or {}
    ttype = _clean_str(pl.get('target_type')).lower()
    tname = _clean_str(pl.get('target_name'), 255)
    if tname == '?':
        tname = ''
    if ttype not in ('event', 'person', 'location') or not tname:
        return None
    target_keys = set(_entity_match_keys(ttype, tname))
    if not target_keys:
        return None

    best = None
    for cand in passage_records:
        if cand.record_type != ttype:
            continue
        cpl = cand.payload or {}
        cname = cpl.get('title') if ttype == 'event' else cpl.get('name')
        cand_keys = set(_entity_match_keys(ttype, cname))
        if target_keys & cand_keys:
            if cand.track_as_record:
                return cand
            if best is None:
                best = cand
    return best


def _resolve_nested_dispute_parent(dispute_rec, passage_records):
    """Returns the matching parent StagedRecord for a `dispute` in the same passage."""
    if not dispute_rec or dispute_rec.record_type != 'dispute' or not dispute_rec.passage_id:
        return None
    parent = match_dispute_to_passage_parent(dispute_rec, passage_records)
    if parent is not None:
        return parent
    return _match_record_to_passage_entity(dispute_rec, passage_records)


def _build_passage_nesting_map(records):
    """
    Groups `records` by `passage_id` (in passage order) and returns
    `(parent_by_child_id, children_by_parent_id)` mapping nested `sourced_note`
    and `dispute` records to their parent `relationship`, `sourced_note`,
    `event`, `person`, or `location` StagedRecord (falling back to earlier
    passages in the same batch when no same-passage target matches).
    """
    by_passage = {}
    for rec in (records or []):
        if rec.passage_id:
            by_passage.setdefault(rec.passage_id, []).append(rec)

    ordered_passages = sorted(
        by_passage.items(),
        key=lambda kv: (
            getattr(kv[1][0].passage, 'order', 0) if kv[1] and kv[1][0].passage_id and kv[1][0].passage else 0,
            kv[0],
        ),
    )

    parent_by_child_id = {}
    children_by_parent_id = {}
    prior_recs = []
    for _, p_recs in ordered_passages:
        for rec in p_recs:
            parent_rec = None
            if rec.record_type == 'sourced_note':
                parent_rec = _match_record_to_passage_entity(rec, p_recs)
                if parent_rec is None and prior_recs:
                    parent_rec = _match_record_to_passage_entity(rec, prior_recs)
                if parent_rec is None and prior_recs:
                    pl = rec.payload or {}
                    ttype = _clean_str(pl.get('target_type')).lower()
                    tname = _clean_str(pl.get('target_name'), 255)
                    tkeys = set(_entity_match_keys('person', tname)) if (ttype == 'person' and tname) else set()
                    if tkeys:
                        for cand in prior_recs:
                            if cand.record_type != 'relationship':
                                continue
                            cpl = cand.payload or {}
                            fkeys = set(_entity_match_keys('person', cpl.get('from_person')))
                            if tkeys & fkeys:
                                parent_rec = cand
                                break
            elif rec.record_type == 'dispute':
                parent_rec = _resolve_nested_dispute_parent(rec, p_recs)
                if parent_rec is None and prior_recs:
                    cand_parent = _resolve_nested_dispute_parent(rec, prior_recs)
                    if cand_parent is not None:
                        d_pl = rec.payload or {}
                        d_tname = _clean_str(d_pl.get('target_name'), 255)
                        if d_tname and d_tname != '?':
                            parent_rec = cand_parent
                        elif cand_parent.record_type == 'relationship':
                            r_pl = cand_parent.payload or {}
                            d_hay = _strip_accents_and_punct(' '.join(
                                str(x) for x in (
                                    d_pl.get('claim_label') or '',
                                    d_pl.get('alternative_value') or '',
                                    d_pl.get('notes') or '',
                                    rec.verbatim_quote or '',
                                ) if x
                            ))
                            fp_k = _strip_accents_and_punct(r_pl.get('from_person') or '')
                            tp_k = _strip_accents_and_punct(r_pl.get('to_person') or '')
                            if (fp_k and fp_k in d_hay) or (tp_k and tp_k in d_hay):
                                parent_rec = cand_parent
            if parent_rec is not None and parent_rec.id != rec.id:
                parent_by_child_id[rec.id] = parent_rec
                children_by_parent_id.setdefault(parent_rec.id, []).append(rec)
        prior_recs.extend(p_recs)
    return parent_by_child_id, children_by_parent_id


_build_passage_dispute_parent_map = _build_passage_nesting_map


def _get_nested_descendants(parent_id, children_by_parent):
    """Returns all nested descendant StagedRecords of `parent_id` in breadth-first order."""
    out = []
    seen = {parent_id}
    queue = list(children_by_parent.get(parent_id, []))
    while queue:
        child = queue.pop(0)
        if child.id in seen:
            continue
        seen.add(child.id)
        out.append(child)
        queue.extend(children_by_parent.get(child.id, []))
    return out


def _has_ignored_ancestor(rec_id, parent_by_child):
    """Returns True if any ancestor of `rec_id` is not `approved` or `committed`."""
    seen = {rec_id}
    curr = parent_by_child.get(rec_id)
    while curr is not None:
        if curr.id in seen:
            break
        seen.add(curr.id)
        if curr.review_status not in ('approved', 'committed'):
            return True
        curr = parent_by_child.get(curr.id)
    return False


def _describe_nested_child_target(child_rec, parent_rec, passage_records=None):
    """Formats a clear human-readable target label for a nested `dispute` or `sourced_note`."""
    if not parent_rec:
        return None
    pl = parent_rec.payload or {}
    is_dispute = child_rec.record_type == 'dispute'

    if parent_rec.record_type == 'relationship':
        from_p = _clean_str(pl.get('from_person'), 255) or 'Person'
        to_p = _clean_str(pl.get('to_person'), 255) or 'Person'
        rel_type = _clean_str(pl.get('relationship_type')) or 'associate'
        if parent_rec.track_as_record:
            return f"Disputes relationship: {from_p} —[{rel_type}]→ {to_p}"
        return f"Disputes note on {from_p}"

    if parent_rec.record_type == 'sourced_note':
        tname = _clean_str(pl.get('target_name'), 255)
        return f"Disputes note on {tname}" if tname else "Disputes passage note"

    if parent_rec.record_type == 'event':
        etitle = _clean_str(pl.get('title'), 255) or 'Event'
        return f"Disputes event: {etitle}" if is_dispute else f"Note on event: {etitle}"

    if parent_rec.record_type in ('person', 'location'):
        ename = _clean_str(pl.get('name'), 255) or parent_rec.record_type.title()
        if parent_rec.track_as_record:
            return f"Disputes {ename}" if is_dispute else f"Note on {ename}"
        # Parent is set to Text / Notes Only: check if passage has an active event fallback
        ev_recs = [r for r in (passage_records or []) if r.record_type == 'event']
        active_ev = next((r for r in ev_recs if r.review_status in ('approved', 'committed')), None)
        if active_ev:
            ev_title = _clean_str((active_ev.payload or {}).get('title'), 255) or 'Passage Event'
            return f"Attaches to passage event: {ev_title}"
        return "Skipped — no tracked target in passage"

    return None


def _serialize_staged_record_item(
    rec,
    entity_pool,
    label_index,
    include_candidates=True,
    nested_parent_map=None,
    passage_records=None,
):
    cands = find_match_candidates(rec.record_type, rec.payload, entity_pool, limit=5) if include_candidates else []
    matched_label = None
    if rec.matched_entity_id and rec.record_type in label_index:
        matched_label = label_index[rec.record_type].get(rec.matched_entity_id)
    match_status = 'existing_match' if rec.matched_entity_id else 'new'
    parent_rec = (nested_parent_map or {}).get(rec.id)
    item = {
        'id': rec.id,
        'batch_id': rec.batch_id,
        'passage_pk': rec.passage_id,
        'passage_id': rec.passage.passage_id if rec.passage_id and rec.passage else None,
        'record_type': rec.record_type,
        'payload': rec.payload,
        'parent_location': (_clean_str((rec.payload or {}).get('parent_location'), 255) or None) if rec.record_type == 'location' else None,
        'verbatim_quote': rec.verbatim_quote,
        'citation_detail': rec.citation_detail,
        'is_inferred': rec.is_inferred,
        'track_as_record': bool(rec.track_as_record),
        'coalesce_key': rec.coalesce_key or '',
        'match_status': match_status,
        'matched_entity_id': rec.matched_entity_id,
        'matched_entity_label': matched_label,
        'match_candidates': cands,
        'reconcile_meta': rec.reconcile_meta or {},
        'review_status': rec.review_status,
        'reviewer_notes': rec.reviewer_notes,
        'nested_parent_id': parent_rec.id if parent_rec else None,
        'nested_parent_type': parent_rec.record_type if parent_rec else None,
        'nested_target_label': _describe_nested_child_target(rec, parent_rec, passage_records=passage_records) if parent_rec else None,
    }
    if rec.record_type == 'relationship':
        item['relationship_mode'] = 'relationship' if rec.track_as_record else 'note_only'
    return item


def serialize_batch(batch, user, include_candidates=True):
    summary = serialize_batch_summary(batch)
    records_list = list(batch.records.select_related('passage').all())
    if include_candidates:
        entity_pool = _build_entity_pool(user)
        label_index = {
            etype: {obj.id: _entity_label(etype, obj) for obj in objs}
            for etype, objs in entity_pool.items()
        }
    else:
        entity_pool = {'person': [], 'location': [], 'event': []}
        matched_ids = {'person': set(), 'location': set(), 'event': set()}
        for rec in records_list:
            if rec.matched_entity_id and rec.record_type in matched_ids:
                matched_ids[rec.record_type].add(rec.matched_entity_id)
        label_index = {'person': {}, 'location': {}, 'event': {}}
        if matched_ids['person']:
            for pid, obj in Person.objects.in_bulk(matched_ids['person']).items():
                label_index['person'][pid] = _entity_label('person', obj)
        if matched_ids['location']:
            for lid, obj in Location.objects.in_bulk(matched_ids['location']).items():
                label_index['location'][lid] = _entity_label('location', obj)
        if matched_ids['event']:
            for eid, obj in TimelineEvent.objects.in_bulk(matched_ids['event']).items():
                label_index['event'][eid] = _entity_label('event', obj)
    nested_parent_map, _ = _build_passage_nesting_map(records_list)
    raw_by_passage = {}
    for rec in records_list:
        raw_by_passage.setdefault(rec.passage_id, []).append(rec)
    records_out = []
    by_passage_pk = {}
    for rec in records_list:
        item = _serialize_staged_record_item(
            rec,
            entity_pool,
            label_index,
            include_candidates=include_candidates,
            nested_parent_map=nested_parent_map,
            passage_records=raw_by_passage.get(rec.passage_id),
        )
        records_out.append(item)
        by_passage_pk.setdefault(rec.passage_id, []).append(item)

    passages_out = []
    for p in batch.passages.all():
        p_exts = by_passage_pk.get(p.id, [])
        passages_out.append({
            'id': p.id,
            'passage_id': p.passage_id,
            'order': p.order,
            'page_range': p.page_range,
            'source_images': p.source_images or [],
            'citation_detail': p.citation_detail,
            'quote': p.quote,
            'passage_summary': p.passage_summary,
            'relevance': p.relevance,
            'included': bool(p.included),
            'extractions': p_exts,
        })

    # Compute live coalesced entities from current StagedRecord rows
    coalesced_input = [
        {
            'passage_id': p['passage_id'],
            'citation_detail': p['citation_detail'],
            'quote': p['quote'],
            'extractions': p['extractions'],
        }
        for p in passages_out
    ]
    coalesced = coalesce_batch_entities(coalesced_input)
    match_by_ckey = {}
    for item in records_out:
        ckey = item.get('coalesce_key')
        if ckey and item.get('matched_entity_id') and ckey not in match_by_ckey:
            match_by_ckey[ckey] = (item['matched_entity_id'], item['matched_entity_label'])
    for ent in coalesced:
        mid, mlabel = match_by_ckey.get(ent['coalesce_key'], (None, None))
        ent['match_status'] = 'existing_match' if mid else 'new'
        ent['matched_entity_id'] = mid
        ent['matched_entity_label'] = mlabel

    summary['passages'] = passages_out
    summary['coalesced_entities'] = coalesced
    summary['records'] = records_out
    if include_candidates:
        summary['existing_options'] = {
            etype: [{'id': obj.id, 'label': _entity_label(etype, obj)} for obj in objs]
            for etype, objs in entity_pool.items()
        }
    return summary


def _find_checked_events_using_location(batch, location_name, exclude_event_ids=None):
    """Returns titles of checked (approved) staged events in `batch` that reference `location_name`."""
    target_norm = _normalize_location_name(location_name)
    if not target_norm:
        return []
    excl = set(exclude_event_ids or ())
    conflicts = []
    for ev in batch.records.select_related('passage').filter(record_type='event', review_status='approved'):
        if ev.id in excl:
            continue
        if ev.passage_id and ev.passage and not ev.passage.included:
            continue
        pl = ev.payload or {}
        loc_norm = _normalize_location_name(pl.get('location') or '')
        end_norm = _normalize_location_name(pl.get('end_location') or '')
        if target_norm in (loc_norm, end_norm):
            conflicts.append(_clean_str(pl.get('title'), 255) or f"Event #{ev.id}")
    return conflicts


def _sync_person_tracking_to_staged_events(batch, person_name, is_tracked, exclude_person_id=None):
    """
    Synchronizes a staged person's `track_as_record` state with `payload.participants`
    across all uncommitted staged events in `batch` (both checked and unchecked),
    without mutating already-committed canonical DB records.
    """
    person_norm = _normalize_person_name(person_name)
    if not person_norm:
        return []

    updated_ids = []
    # Keep duplicate uncommitted person records for the same person in sync
    other_people = batch.records.filter(record_type='person').exclude(review_status='committed')
    if exclude_person_id is not None:
        other_people = other_people.exclude(id=exclude_person_id)
    for p_rec in other_people:
        p_name = _clean_str((p_rec.payload or {}).get('name'), 255)
        if _normalize_person_name(p_name) != person_norm:
            continue
        p_fields = []
        if bool(p_rec.track_as_record) != bool(is_tracked):
            p_rec.track_as_record = bool(is_tracked)
            p_fields.append('track_as_record')
        if not is_tracked:
            if p_rec.matched_entity_id is not None:
                p_rec.matched_entity_id = None
                p_fields.append('matched_entity_id')
            rmeta = dict(p_rec.reconcile_meta or {})
            if rmeta.get('action') == 'link_existing':
                rmeta['action'] = 'create_new'
                rmeta['target_id'] = None
                rmeta['target_label'] = None
                p_rec.reconcile_meta = rmeta
                p_fields.append('reconcile_meta')
        if p_fields:
            p_rec.save(update_fields=p_fields)
            updated_ids.append(p_rec.id)

    for ev_rec in batch.records.filter(record_type='event').exclude(review_status='committed'):
        ev_pl = dict(ev_rec.payload or {})
        ev_meta = dict(ev_rec.reconcile_meta or {})
        cur_parts = list(ev_pl.get('participants') or [])
        if 'extracted_participants' not in ev_meta:
            ev_meta['extracted_participants'] = list(cur_parts)
        extracted = list(ev_meta.get('extracted_participants') or [])

        changed = False
        if not is_tracked:
            filtered = []
            for pt in cur_parts:
                pt_name = pt.get('name') if isinstance(pt, dict) else pt
                if _normalize_person_name(pt_name or '') == person_norm:
                    changed = True
                else:
                    filtered.append(pt)
            if changed:
                ev_pl['participants'] = filtered
        else:
            existing_norms = {
                _normalize_person_name((pt.get('name') if isinstance(pt, dict) else pt) or '')
                for pt in cur_parts
            }
            for orig_pt in extracted:
                orig_name = orig_pt.get('name') if isinstance(orig_pt, dict) else orig_pt
                if _normalize_person_name(orig_name or '') == person_norm and person_norm not in existing_norms:
                    cur_parts.append(orig_pt if isinstance(orig_pt, dict) else {'name': orig_name, 'role': None})
                    existing_norms.add(person_norm)
                    changed = True
            if changed:
                ev_pl['participants'] = cur_parts

        if changed or 'extracted_participants' not in (ev_rec.reconcile_meta or {}):
            ev_rec.payload = ev_pl
            ev_rec.reconcile_meta = ev_meta
            ev_rec.save(update_fields=['payload', 'reconcile_meta'])
            if changed:
                updated_ids.append(ev_rec.id)

    return updated_ids


def _cascade_event_snippet_state(ev_rec, new_status):
    """
    Snapshots/unchecks nested `quote_snippet_attachments` when an event is unchecked
    (`rejected`) and restores them when re-checked (`approved`), leaving `description` intact.
    """
    if ev_rec.record_type != 'event' or ev_rec.review_status == 'committed':
        return False
    pl = dict(ev_rec.payload or {})
    meta = dict(ev_rec.reconcile_meta or {})
    snippets = list(pl.get('quote_snippets') or [])
    if not snippets and (ev_rec.verbatim_quote or '').strip():
        snippets = [ev_rec.verbatim_quote.strip()]
        pl['quote_snippets'] = snippets
    n = len(snippets)
    if n == 0:
        return False

    cur_atts = pl.get('quote_snippet_attachments')
    if not isinstance(cur_atts, list) or len(cur_atts) != n:
        cur_atts = [True] * n

    if new_status == 'rejected':
        if ev_rec.review_status != 'rejected':
            meta['snippet_attachment_snapshot'] = [bool(x) for x in cur_atts]
        pl['quote_snippet_attachments'] = [False] * n
    elif new_status == 'approved':
        snap = meta.get('snippet_attachment_snapshot')
        if isinstance(snap, list) and len(snap) == n:
            pl['quote_snippet_attachments'] = [bool(x) for x in snap]
        else:
            pl['quote_snippet_attachments'] = [True] * n
    else:
        return False

    ev_rec.payload = pl
    ev_rec.reconcile_meta = meta
    return True


def update_staged_passage(passage, user, data):
    """Updates inclusion, relevance, or summary on a StagedPassage, cascading inclusion to uncommitted records."""
    if not _can_access_batch(user, passage.batch):
        raise PermissionError("You do not have permission to edit this staged passage.")
    if passage.batch.status == 'committed':
        raise ValueError("Committed batches cannot be modified.")
    if not isinstance(data, dict):
        raise ValueError("Invalid JSON object.")

    updated_fields = []
    if 'included' in data:
        new_inc = bool(data.get('included'))
        passage.included = new_inc
        updated_fields.append('included')
        uncommitted = list(passage.extractions.exclude(review_status='committed').order_by('order', 'id'))
        nested_parent_map, _ = _build_passage_nesting_map(uncommitted)
        if new_inc:
            approved_ids = set()
            # First pass: approve top-level (non-nested) records
            for rec_item in uncommitted:
                if rec_item.id in nested_parent_map:
                    continue
                if rec_item.review_status in ('rejected', 'pending'):
                    if rec_item.record_type == 'event' and _cascade_event_snippet_state(rec_item, 'approved'):
                        rec_item.review_status = 'approved'
                        rec_item.save(update_fields=['review_status', 'payload', 'reconcile_meta'])
                    else:
                        rec_item.review_status = 'approved'
                        rec_item.save(update_fields=['review_status'])
                if rec_item.review_status == 'approved':
                    approved_ids.add(rec_item.id)
            # Second pass: restore/approve nested children whose parent is approved
            for rec_item in uncommitted:
                if rec_item.id not in nested_parent_map:
                    continue
                parent_rec = nested_parent_map[rec_item.id]
                if parent_rec.review_status != 'approved' and parent_rec.id not in approved_ids:
                    continue
                meta = dict(rec_item.reconcile_meta or {})
                prev_snap = meta.get('nested_child_prev_status') or meta.get('nested_dispute_prev_status')
                if prev_snap in (None, 'approved') and rec_item.review_status in ('rejected', 'pending'):
                    rec_item.review_status = 'approved'
                    rec_item.save(update_fields=['review_status'])
        else:
            for rec_item in uncommitted:
                if rec_item.id in nested_parent_map and rec_item.review_status != 'rejected':
                    meta = dict(rec_item.reconcile_meta or {})
                    meta['nested_child_prev_status'] = rec_item.review_status
                    meta['nested_dispute_prev_status'] = rec_item.review_status
                    rec_item.reconcile_meta = meta
                    rec_item.review_status = 'rejected'
                    rec_item.save(update_fields=['review_status', 'reconcile_meta'])
                elif rec_item.record_type == 'event' and _cascade_event_snippet_state(rec_item, 'rejected'):
                    rec_item.review_status = 'rejected'
                    rec_item.save(update_fields=['review_status', 'payload', 'reconcile_meta'])
                elif rec_item.review_status != 'rejected':
                    rec_item.review_status = 'rejected'
                    rec_item.save(update_fields=['review_status'])

    if 'relevance' in data:
        rel = _clean_str(data.get('relevance')).lower()
        if rel not in VALID_RELEVANCE_LEVELS:
            raise ValueError("relevance must be 'high', 'medium', or 'low'.")
        passage.relevance = rel
        updated_fields.append('relevance')

    if 'passage_summary' in data:
        passage.passage_summary = _clean_str(data.get('passage_summary'))
        updated_fields.append('passage_summary')

    if updated_fields:
        passage.save(update_fields=updated_fields)
    return passage


def update_staged_record(record, user, data):
    """Incrementally updates review_status, track_as_record, payload, matched_entity_id, or notes on a StagedRecord."""
    if not _can_access_batch(user, record.batch):
        raise PermissionError("You do not have permission to edit this staged record.")
    if record.review_status == 'committed':
        raise ValueError("Committed records cannot be modified.")
    if not isinstance(data, dict):
        raise ValueError("Invalid JSON object.")

    updated_fields = []
    prev_track = bool(record.track_as_record)

    # Guard: prevent unchecking or setting a Location to Text / Notes Only while a checked event uses it
    if record.record_type == 'location':
        unchecking = (
            'review_status' in data
            and _clean_str(data.get('review_status')).lower() == 'rejected'
            and record.review_status == 'approved'
        )
        setting_text_only = (
            'track_as_record' in data
            and not bool(data.get('track_as_record'))
            and record.track_as_record
        )
        if unchecking or setting_text_only:
            loc_name = _clean_str((record.payload or {}).get('name'), 255)
            conflicts = _find_checked_events_using_location(record.batch, loc_name)
            if conflicts:
                raise ValueError(
                    f"Cannot remove {loc_name} as a location while it is used in {', '.join(conflicts)}."
                )

    if 'review_status' in data:
        status = _clean_str(data.get('review_status')).lower()
        if status not in ('pending', 'approved', 'rejected'):
            raise ValueError("review_status must be 'pending', 'approved', or 'rejected'.")
        if status == 'approved' and record.record_type in ('dispute', 'sourced_note') and record.passage_id:
            p_recs = list(record.batch.records.filter(passage_id=record.passage_id))
            nested_parent_map, _ = _build_passage_nesting_map(p_recs)
            if record.id in nested_parent_map and _has_ignored_ancestor(record.id, nested_parent_map):
                raise ValueError("Enable the parent item before including this nested note or dispute.")
        if record.record_type == 'event' and _cascade_event_snippet_state(record, status):
            for f in ('payload', 'reconcile_meta'):
                if f not in updated_fields:
                    updated_fields.append(f)
        record.review_status = status
        updated_fields.append('review_status')
        if status == 'approved' and record.passage_id and record.passage and not record.passage.included:
            record.passage.included = True
            record.passage.save(update_fields=['included'])

    if 'relationship_mode' in data and record.record_type == 'relationship':
        rmode = _clean_str(data.get('relationship_mode')).lower()
        if rmode not in ('relationship', 'note_only'):
            raise ValueError("relationship_mode must be 'relationship' or 'note_only'.")
        data = dict(data)
        data['track_as_record'] = (rmode == 'relationship')

    if 'track_as_record' in data:
        record.track_as_record = bool(data.get('track_as_record'))
        updated_fields.append('track_as_record')
        if not record.track_as_record:
            if record.matched_entity_id is not None:
                record.matched_entity_id = None
                updated_fields.append('matched_entity_id')
            if 'reconcile_meta' not in data:
                existing_meta = dict(record.reconcile_meta or {})
                if existing_meta.get('action') == 'link_existing':
                    existing_meta['action'] = 'create_new'
                    existing_meta['target_id'] = None
                    existing_meta['target_label'] = None
                    record.reconcile_meta = existing_meta
                    updated_fields.append('reconcile_meta')

    if 'payload' in data:
        payload = data.get('payload')
        if not isinstance(payload, dict):
            raise ValueError("payload must be a JSON object.")
        merged_input = dict(payload)
        if 'sourced_notes' in merged_input and 'notes' not in merged_input:
            merged_input['notes'] = merged_input.get('sourced_notes')
        if 'sourced_notes' in data and 'notes' not in merged_input:
            merged_input['notes'] = data.get('sourced_notes')
        if record.record_type == 'event':
            existing_pl = record.payload or {}
            if 'quote_snippets' not in merged_input and existing_pl.get('quote_snippets') is not None:
                merged_input['quote_snippets'] = existing_pl.get('quote_snippets')
            if 'quote_snippet_attachments' not in merged_input and existing_pl.get('quote_snippet_attachments') is not None:
                merged_input['quote_snippet_attachments'] = existing_pl.get('quote_snippet_attachments')
        cal_cfg = (
            (record.batch.timeline.calendar_config or None)
            if (record.batch and record.batch.timeline_id and record.batch.timeline)
            else None
        )
        clean_pl, _, _ = normalize_record_payload(
            record.record_type,
            merged_input,
            verbatim_quote=record.verbatim_quote,
            is_inferred=record.is_inferred,
            track_as_record=record.track_as_record,
            calendar_config=cal_cfg,
            strict_dates=True,
            preserve_end_location=True,
            idx=record.id or 1,
        )
        record.payload = clean_pl
        if 'payload' not in updated_fields:
            updated_fields.append('payload')

    if 'parent_location' in data and record.record_type == 'location':
        updated_payload = dict(record.payload or {})
        updated_payload['parent_location'] = _clean_str(data.get('parent_location'), 255) or None
        record.payload = updated_payload
        if 'payload' not in updated_fields:
            updated_fields.append('payload')

    if 'matched_entity_id' in data:
        raw_mid = data.get('matched_entity_id')
        if raw_mid in (None, '', 0, '0'):
            record.matched_entity_id = None
        else:
            if not record.track_as_record:
                raise ValueError("Cannot link a 'Text / Notes Only' record to an existing entity. Enable 'Track as Record' first.")
            if record.record_type not in ('person', 'location', 'event'):
                raise ValueError("matched_entity_id is only supported for person, location, and event records.")
            try:
                mid = int(raw_mid)
            except (TypeError, ValueError):
                raise ValueError("matched_entity_id must be a positive integer or null.")
            model_cls = {'person': Person, 'location': Location, 'event': TimelineEvent}[record.record_type]
            target = model_cls.objects.filter(pk=mid).first()
            if not target:
                raise LookupError(f"Matched {record.record_type} #{mid} not found.")
            if not can_edit_entity(user, target):
                raise PermissionError(f"You do not have permission to link to {record.record_type} #{mid}.")
            record.matched_entity_id = mid
        if 'matched_entity_id' not in updated_fields:
            updated_fields.append('matched_entity_id')

        if 'reconcile_meta' not in data and record.matched_entity_id is None:
            existing_meta = dict(record.reconcile_meta or {})
            if existing_meta.get('action') in ('link_existing', 'enrich_existing_event'):
                existing_meta['action'] = 'create_new'
                existing_meta['target_id'] = None
                existing_meta['target_label'] = None
                record.reconcile_meta = existing_meta
                updated_fields.append('reconcile_meta')

    if 'reconcile_meta' in data:
        raw_meta = data.get('reconcile_meta')
        if raw_meta is None:
            record.reconcile_meta = {}
        elif not isinstance(raw_meta, dict):
            raise ValueError("reconcile_meta must be a JSON object or null.")
        else:
            clean_meta = dict(record.reconcile_meta or {})
            if 'action' in raw_meta:
                act = _clean_str(raw_meta.get('action')).lower()
                if act and act not in VALID_RECONCILE_ACTIONS:
                    raise ValueError(f"Invalid reconcile action: {act}")
                clean_meta['action'] = act
            if 'enrich_as' in raw_meta:
                eas = _clean_str(raw_meta.get('enrich_as')).lower()
                if eas in ('sourced_note', 'dispute', ''):
                    clean_meta['enrich_as'] = eas or 'sourced_note'
            if 'target_id' in raw_meta:
                clean_meta['target_id'] = raw_meta.get('target_id')
            if 'target_label' in raw_meta:
                clean_meta['target_label'] = _clean_str(raw_meta.get('target_label'), 255) or None
            if 'reason' in raw_meta:
                clean_meta['reason'] = _clean_str(raw_meta.get('reason'), 300)
            if 'apply_enrichment' in raw_meta:
                clean_meta['apply_enrichment'] = bool(raw_meta.get('apply_enrichment'))
            if 'enrich_fields' in raw_meta and isinstance(raw_meta.get('enrich_fields'), dict):
                clean_meta['enrich_fields'] = dict(raw_meta.get('enrich_fields'))
            if 'add_aliases' in raw_meta and isinstance(raw_meta.get('add_aliases'), list):
                if record.record_type == 'person':
                    assigned_keys = _get_assigned_person_aliases_in_context(
                        record.batch, user, exclude_person_id=record.matched_entity_id
                    )
                    target_person = (
                        Person.objects.filter(pk=record.matched_entity_id).first()
                        if record.matched_entity_id else None
                    )
                    canon_name = target_person.name if target_person else _clean_str((record.payload or {}).get('name'), 255)
                    filtered_aliases = []
                    seen_al = set()
                    for raw_al in raw_meta.get('add_aliases'):
                        clean_al, is_moniker, _ = _unpack_staged_alias(raw_al)
                        if not clean_al:
                            continue
                        if _classify_staged_alias(clean_al, canon_name, 'person', is_moniker=is_moniker) != 'keep':
                            continue
                        norm_k = _strip_accents_and_punct(clean_al)
                        if clean_al.lower() in assigned_keys or (norm_k and norm_k in assigned_keys):
                            continue
                        if clean_al.lower() not in seen_al:
                            seen_al.add(clean_al.lower())
                            filtered_aliases.append({'name': clean_al, 'is_moniker': True} if isinstance(raw_al, dict) and is_moniker else clean_al)
                    clean_meta['add_aliases'] = filtered_aliases
                else:
                    clean_meta['add_aliases'] = [_clean_str(a, 255) for a in raw_meta.get('add_aliases') if _clean_str(a, 255)]
            if 'parent_location_id' in raw_meta:
                clean_meta['parent_location_id'] = raw_meta.get('parent_location_id')
            if 'overwrite_parent' in raw_meta:
                clean_meta['overwrite_parent'] = bool(raw_meta.get('overwrite_parent'))
            if 'upgraded_relationship_type' in raw_meta:
                urt = _clean_str(raw_meta.get('upgraded_relationship_type')).lower()
                if urt in VALID_RELATIONSHIP_TYPES:
                    clean_meta['upgraded_relationship_type'] = urt
            if 'staged_disputes' in raw_meta and isinstance(raw_meta.get('staged_disputes'), list):
                cleaned_disputes = []
                for item in raw_meta.get('staged_disputes'):
                    if not isinstance(item, dict):
                        continue
                    fname = _clean_str(item.get('field_name'), 50)
                    alt_val = _clean_str(item.get('alternative_value'))
                    if not fname or fname not in VALID_DISPUTE_FIELDS:
                        fname = 'other'
                    if not alt_val:
                        continue
                    cleaned_disputes.append({
                        'field_name': fname,
                        'claim_label': _clean_str(item.get('claim_label'), 120) or 'Alternative Claim',
                        'alternative_value': alt_val,
                        'notes': _clean_str(item.get('notes'), 500) or '',
                    })
                clean_meta['staged_disputes'] = cleaned_disputes
            record.reconcile_meta = clean_meta
        updated_fields.append('reconcile_meta')

    if 'reviewer_notes' in data:
        record.reviewer_notes = _clean_str(data.get('reviewer_notes'))
        updated_fields.append('reviewer_notes')

    if 'verbatim_quote' in data:
        record.verbatim_quote = _clean_str(data.get('verbatim_quote'))
        updated_fields.append('verbatim_quote')

    if 'citation_detail' in data:
        record.citation_detail = _clean_str(data.get('citation_detail'), 255)
        updated_fields.append('citation_detail')

    if 'is_inferred' in data:
        record.is_inferred = bool(data.get('is_inferred'))
        updated_fields.append('is_inferred')

    if updated_fields:
        record.save(update_fields=updated_fields)

    if 'review_status' in data and record.record_type in ('person', 'location', 'event', 'relationship', 'sourced_note') and record.passage_id:
        p_recs = list(record.batch.records.filter(passage_id=record.passage_id))
        _, children_by_parent = _build_passage_nesting_map(p_recs)
        if record.review_status in ('rejected', 'pending'):
            for desc in _get_nested_descendants(record.id, children_by_parent):
                if desc.review_status == 'committed':
                    continue
                if desc.review_status != 'rejected':
                    d_meta = dict(desc.reconcile_meta or {})
                    d_meta['nested_child_prev_status'] = desc.review_status
                    d_meta['nested_dispute_prev_status'] = desc.review_status
                    desc.reconcile_meta = d_meta
                    desc.review_status = 'rejected'
                    desc.save(update_fields=['review_status', 'reconcile_meta'])
        elif record.review_status == 'approved':
            restored_ids = {record.id}
            for desc in _get_nested_descendants(record.id, children_by_parent):
                if desc.review_status == 'committed':
                    restored_ids.add(desc.id)
                    continue
                d_meta = dict(desc.reconcile_meta or {})
                prev_snap = d_meta.get('nested_child_prev_status') or d_meta.get('nested_dispute_prev_status')
                if prev_snap == 'approved' and desc.review_status != 'approved':
                    desc.review_status = 'approved'
                    desc.save(update_fields=['review_status'])
                    restored_ids.add(desc.id)

    if record.record_type == 'person' and 'track_as_record' in data and bool(record.track_as_record) != prev_track:
        _sync_person_tracking_to_staged_events(
            record.batch,
            (record.payload or {}).get('name') or '',
            bool(record.track_as_record),
            exclude_person_id=record.id,
        )
    return record


def _normalize_staged_date_meta(raw_date, raw_precision=None, raw_granularity=None, calendar_config=None):
    """
    Parses a historical date string (including seasonal/circa/before/after phrases)
    and returns `(jdn, granularity, precision)`.
    Ensures coarse/placeholder dates (`year`, `month`, `decade`, `century`) are not
    marked `exact`.
    """
    if not raw_date:
        return None, 'day', 'exact'
    _, jdn, eff_prec, eff_gran, _ = _normalize_date_value(
        raw_date,
        raw_precision=raw_precision,
        raw_granularity=raw_granularity,
        calendar_config=calendar_config,
        strict_unparseable=False,
    )
    if jdn is None:
        return None, 'day', 'exact'
    norm_jdn, norm_gran, norm_prec = normalize_coarse_date_fields(jdn, eff_gran, eff_prec)
    return norm_jdn, (norm_gran or 'day'), (norm_prec or 'exact')


def _apply_parsed_date(obj, field_name, raw_date, raw_precision=None, calendar_config=None, raw_granularity=None):
    """Parses a historical date string and sets DateField + *_jdn + *_precision + *_granularity."""
    if not raw_date:
        return
    jdn, eff_gran, eff_prec = _normalize_staged_date_meta(
        raw_date,
        raw_precision=raw_precision,
        raw_granularity=raw_granularity,
        calendar_config=calendar_config,
    )
    if jdn is None:
        return
    setattr(obj, f'{field_name}_jdn', jdn)
    setattr(obj, field_name, jdn_to_date_or_none(jdn))
    setattr(obj, f'{field_name}_granularity', eff_gran)
    setattr(obj, f'{field_name}_precision', eff_prec)


def _attach_citation(obj, field_name, source, citation_detail):
    if not source or not obj or not obj.pk:
        return
    ct = ContentType.objects.get_for_model(obj.__class__)
    detail = normalize_citation_detail(citation_detail, max_len=255)
    cit, created = EntityCitation.objects.get_or_create(
        content_type=ct,
        object_id=obj.pk,
        field_name=field_name[:50] or 'description',
        source=source,
        defaults={'citation_detail': detail},
    )
    if not created and detail and not cit.citation_detail:
        cit.citation_detail = detail
        cit.save(update_fields=['citation_detail'])


def _normalize_note_whitespace(text):
    return ' '.join((text or '').split())


def _find_duplicate_sourced_note(obj, source, citation_detail, text):
    norm_text = _normalize_note_whitespace(text)
    if not norm_text or not obj or not obj.pk:
        return None
    norm_detail = _normalize_note_whitespace(normalize_citation_detail(citation_detail, max_len=255))
    ct = ContentType.objects.get_for_model(obj.__class__)
    for existing in SourcedNote.objects.filter(
        content_type=ct,
        object_id=obj.pk,
        source=source,
    ).order_by('id'):
        if (
            _normalize_note_whitespace(existing.text) == norm_text
            and _normalize_note_whitespace(normalize_citation_detail(existing.citation_detail, max_len=255)) == norm_detail
        ):
            return existing
    return None


def _build_passage_meta(rec, batch):
    if not rec or not getattr(rec, 'passage_id', None) or not getattr(rec, 'passage', None):
        return {}
    p = rec.passage
    return {
        'passage_id': p.passage_id or '',
        'citation_detail': rec.citation_detail or p.citation_detail or '',
        'page_range': p.page_range or '',
        'full_quote': (p.quote or '').strip(),
        'batch_id': batch.id if batch else None,
    }


def _get_or_create_deduped_sourced_note(
    obj,
    *,
    source,
    citation_detail,
    text,
    note_type='quote',
    label=None,
    date_context=None,
    owner=None,
    staged_passage=None,
    passage_meta=None,
):
    clean_text = (text or '').strip()
    if not clean_text or not obj or not obj.pk:
        return None, False
    norm_detail_val = normalize_citation_detail(citation_detail, max_len=255)
    existing = _find_duplicate_sourced_note(obj, source, norm_detail_val, clean_text)
    if existing is not None:
        backfill_fields = []
        if staged_passage is not None and getattr(existing, 'staged_passage_id', None) is None:
            existing.staged_passage = staged_passage
            backfill_fields.append('staged_passage')
        if passage_meta and not getattr(existing, 'passage_meta', None):
            existing.passage_meta = passage_meta
            backfill_fields.append('passage_meta')
        if backfill_fields:
            existing.save(update_fields=backfill_fields)
        return existing, False
    ct = ContentType.objects.get_for_model(obj.__class__)
    note = SourcedNote.objects.create(
        content_type=ct,
        object_id=obj.pk,
        note_type=note_type,
        label=_clean_str(label, 100) or None,
        date_context=_clean_str(date_context, 100) or None,
        text=clean_text,
        source=source,
        citation_detail=norm_detail_val or None,
        staged_passage=staged_passage,
        passage_meta=passage_meta or {},
        owner=owner,
    )
    return note, True


_VERBATIM_QUOTE_LABELS = {
    'person': 'Biographical Mention',
    'location': 'Place Mention',
    'event': 'Event Quote',
    'relationship': 'Relationship Mention',
    'dispute': 'Competing Account',
    'sourced_note': 'Source Excerpt',
}


def _attach_verbatim_quote_note(obj, rec, batch, user):
    quote = (rec.verbatim_quote or '').strip()
    if not quote or not obj or not obj.pk:
        return None, False
    return _get_or_create_deduped_sourced_note(
        obj,
        source=batch.source,
        citation_detail=rec.citation_detail,
        text=quote,
        note_type='quote',
        label=_VERBATIM_QUOTE_LABELS.get(rec.record_type, 'Source Mention'),
        owner=user,
        staged_passage=rec.passage,
        passage_meta=_build_passage_meta(rec, batch),
    )


def _attach_event_snippet_quote_notes(ev, rec, batch, user):
    """
    Creates `SourcedNote(note_type='quote')` records on `ev` ONLY for checked
    `quote_snippets` (falling back to `verbatim_quote` when `quote_snippets` is
    absent/empty), storing full-passage provenance for event detail back-links.
    """
    if not ev or not ev.pk:
        return 0
    pl = rec.payload or {}
    snippets = list(pl.get('quote_snippets') or [])
    attachments = pl.get('quote_snippet_attachments')

    if not snippets and (rec.verbatim_quote or '').strip():
        snippets = [rec.verbatim_quote.strip()]
        if attachments is None:
            attachments = [True]

    if not snippets:
        return 0

    if not isinstance(attachments, list):
        attachments = [True] * len(snippets)

    p_meta = _build_passage_meta(rec, batch)
    created_count = 0
    for idx, raw_snip in enumerate(snippets):
        if idx < len(attachments) and not attachments[idx]:
            continue
        snip_text = _clean_str(raw_snip)
        if not snip_text:
            continue
        _, created = _get_or_create_deduped_sourced_note(
            ev,
            source=batch.source,
            citation_detail=rec.citation_detail,
            text=snip_text,
            note_type='quote',
            label='Event Quote',
            date_context=_clean_str(pl.get('start_date'), 100) or None,
            owner=user,
            staged_passage=rec.passage,
            passage_meta=p_meta,
        )
        if created:
            created_count += 1
    return created_count


def _resolve_named_entity(model_cls, name, resolved_map, etype):
    key = _strip_accents_and_punct(name)
    if not key:
        return None
    if key in resolved_map.get(etype, {}):
        return resolved_map[etype][key]
    lookup_field = 'title__iexact' if model_cls is TimelineEvent else 'name__iexact'
    obj = model_cls.objects.filter(**{lookup_field: name.strip()}).first()
    if obj:
        resolved_map.setdefault(etype, {})[key] = obj
    return obj


_PARENT_QUALIFIER_STOPWORDS = frozenset({'territory', 'state', 'county', 'province', 'of', 'the'})


def _match_parent_location_in_candidates(candidates, parent_name, exclude_loc_id=None):
    target_lower = parent_name.lower()
    target_key = _strip_accents_and_punct(parent_name)
    target_leaf = parent_name.split('>')[-1].strip() if '>' in parent_name else parent_name.split(',')[0].strip()
    target_leaf_key = _strip_accents_and_punct(target_leaf)
    qual_tokens = set()
    if ',' in parent_name and '>' not in parent_name:
        qual_tokens = set(_strip_accents_and_punct(parent_name.split(',', 1)[1]).split()) - _PARENT_QUALIFIER_STOPWORDS

    filtered = [loc for loc in candidates if loc is not None and loc.pk != exclude_loc_id]

    # Priority 1: exact name or full hierarchy string match
    for loc in filtered:
        loc_str = str(loc)
        if (
            loc.name.strip().lower() == target_lower
            or _strip_accents_and_punct(loc.name) == target_key
            or loc_str.strip().lower() == target_lower
            or _strip_accents_and_punct(loc_str) == target_key
        ):
            return loc

    # Priority 2: LocationAlias match
    for loc in filtered:
        for al in loc.aliases.all():
            if not al.name:
                continue
            if al.name.strip().lower() == target_lower or _strip_accents_and_punct(al.name) == target_key:
                return loc

    # Priority 3: leaf segment after '>' match (e.g. "Tombstone, Arizona Territory" -> "Arizona > Cochise County > Tombstone")
    leaf_matches = []
    for loc in filtered:
        raw_path = loc.name if '>' in loc.name else (str(loc) if loc.parent_id else loc.name)
        if '>' not in raw_path:
            continue
        ancestor_part, leaf_seg = raw_path.rsplit('>', 1)
        leaf_key = _strip_accents_and_punct(leaf_seg.strip())
        if not leaf_key:
            continue
        if leaf_key == target_key or (target_leaf_key and leaf_key == target_leaf_key):
            anc_tokens = set(_strip_accents_and_punct(ancestor_part).split())
            overlap = len(qual_tokens & anc_tokens) if qual_tokens else 0
            leaf_matches.append((-overlap, loc.pk, loc))

    if leaf_matches:
        leaf_matches.sort(key=lambda item: (item[0], item[1]))
        return leaf_matches[0][2]

    return None


def _infer_parent_location_name(loc_name, explicit_parent=None):
    """Returns explicit `parent_location` or infers it from `"City, State/Territory"` naming."""
    clean_explicit = _clean_str(explicit_parent, 255)
    if clean_explicit:
        return clean_explicit
    clean_name = _clean_str(loc_name, 255)
    if not clean_name or ',' not in clean_name:
        return None
    parts = [' '.join(seg.split()) for seg in clean_name.split(',') if ' '.join(seg.split())]
    if len(parts) < 2:
        return None
    inferred = ', '.join(parts[1:])[:255]
    if len(inferred) < 2 or _strip_accents_and_punct(inferred) == _strip_accents_and_punct(clean_name):
        return None
    return inferred


def _resolve_parent_location(parent_name=None, parent_id=None, resolved_map=None, exclude_loc_id=None, parent_export_uid=None):
    """Resolves a parent Location by ID, export_uid, exact name, LocationAlias, or '>' leaf segment."""
    if parent_export_uid and resolved_map and resolved_map.get('location_uid'):
        uid_match = resolved_map['location_uid'].get(_clean_str(parent_export_uid, 120))
        if uid_match is not None and uid_match.pk != exclude_loc_id:
            return uid_match

    if parent_id not in (None, '', 0, '0'):
        try:
            pid = int(parent_id)
        except (TypeError, ValueError):
            pid = None
        if pid is not None and pid != exclude_loc_id:
            found = Location.objects.filter(pk=pid).first()
            if found:
                return found

    clean_name = _clean_str(parent_name, 255)
    if not clean_name:
        return None

    if resolved_map and resolved_map.get('location'):
        loc_map = resolved_map['location']
        direct = loc_map.get(_strip_accents_and_punct(clean_name))
        if direct is not None and direct.pk != exclude_loc_id:
            return direct
        unique_locs = list({obj.pk: obj for obj in loc_map.values() if obj is not None}.values())
        matched = _match_parent_location_in_candidates(unique_locs, clean_name, exclude_loc_id=exclude_loc_id)
        if matched:
            return matched

    qs = Location.objects.select_related('parent').prefetch_related('aliases').order_by('id')
    if exclude_loc_id is not None:
        qs = qs.exclude(pk=exclude_loc_id)
    return _match_parent_location_in_candidates(list(qs), clean_name, exclude_loc_id=exclude_loc_id)


def _assign_location_parent(loc, parent_loc, overwrite=False):
    """Assigns `parent_loc` to `loc.parent` without overwriting an existing parent unless `overwrite=True`."""
    if parent_loc is None or parent_loc.pk == loc.pk:
        return False
    if loc.parent_id is not None and not overwrite:
        return False
    if loc.parent_id == parent_loc.pk:
        return False
    old_parent_id = loc.parent_id
    loc.parent = parent_loc
    try:
        loc.clean()
    except ValidationError:
        loc.parent_id = old_parent_id
        return False
    loc.save(update_fields=['parent'])
    return True


def _apply_location_enrichment(loc, meta, cal_cfg, payload=None, resolved_map=None):
    """Applies blank-only field enrichments, parent venue link, and clean aliases to a canonical Location."""
    enrich_fields = meta.get('enrich_fields') if isinstance(meta.get('enrich_fields'), dict) else {}
    updated_fields = []
    if enrich_fields.get('description') and not (loc.description or '').strip():
        loc.description = _clean_str(enrich_fields['description'])
        updated_fields.append('description')
    if enrich_fields.get('coordinates') and not (loc.coordinates or '').strip():
        loc.coordinates = _clean_str(enrich_fields['coordinates'], 255)
        updated_fields.append('coordinates')
    for df in ('established_date', 'ceased_date'):
        if enrich_fields.get(df) and loc.get_historical_jdn(df) is None:
            _apply_parsed_date(
                loc,
                df,
                enrich_fields[df],
                enrich_fields.get(f'{df}_precision'),
                cal_cfg,
                raw_granularity=enrich_fields.get(f'{df}_granularity'),
            )
            if loc.get_historical_jdn(df) is not None:
                updated_fields.extend([df, f'{df}_jdn', f'{df}_precision', f'{df}_granularity'])

    if updated_fields:
        loc.save(update_fields=list(dict.fromkeys(updated_fields)))

    parent_loc = _resolve_parent_location(
        parent_name=(payload or {}).get('parent_location'),
        parent_id=meta.get('parent_location_id'),
        resolved_map=resolved_map,
        exclude_loc_id=loc.pk,
        parent_export_uid=(payload or {}).get('parent_export_uid'),
    )
    _assign_location_parent(loc, parent_loc, overwrite=bool(meta.get('overwrite_parent')))

    for al in (meta.get('add_aliases') or []):
        clean_al = _clean_str(al, 255)
        if clean_al and _classify_staged_alias(clean_al, loc.name, 'location') == 'keep':
            LocationAlias.objects.get_or_create(location=loc, name=clean_al)


def _snapshot_entity_for_merge(entity_type, obj):
    """Captures a lightweight before/after snapshot of a canonical entity for MergeAuditLog."""
    if obj is None:
        return {}
    if entity_type == 'person':
        return {
            'id': obj.pk,
            'name': obj.name,
            'disambiguation': obj.disambiguation,
            'description': obj.description,
            'birth_date': jdn_to_iso(obj.get_historical_jdn('birth_date')),
            'birth_date_precision': obj.birth_date_precision,
            'birth_date_granularity': obj.birth_date_granularity,
            'death_date': jdn_to_iso(obj.get_historical_jdn('death_date')),
            'death_date_precision': obj.death_date_precision,
            'death_date_granularity': obj.death_date_granularity,
            'aliases': sorted(obj.aliases.values_list('name', flat=True)),
            'timelines': sorted(obj.timelines.values_list('id', flat=True)),
        }
    if entity_type == 'location':
        return {
            'id': obj.pk,
            'name': obj.name,
            'parent_id': obj.parent_id,
            'coordinates': obj.coordinates,
            'description': obj.description,
            'established_date': jdn_to_iso(obj.get_historical_jdn('established_date')),
            'established_date_precision': obj.established_date_precision,
            'established_date_granularity': obj.established_date_granularity,
            'ceased_date': jdn_to_iso(obj.get_historical_jdn('ceased_date')),
            'ceased_date_precision': obj.ceased_date_precision,
            'ceased_date_granularity': obj.ceased_date_granularity,
            'aliases': sorted(obj.aliases.values_list('name', flat=True)),
            'timelines': sorted(obj.timelines.values_list('id', flat=True)),
        }
    # event
    return {
        'id': obj.pk,
        'title': obj.title,
        'description': obj.description,
        'start_date': jdn_to_iso(obj.get_historical_jdn('start_date')),
        'start_date_precision': obj.start_date_precision,
        'start_date_granularity': obj.start_date_granularity,
        'end_date': jdn_to_iso(obj.get_historical_jdn('end_date')),
        'end_date_precision': obj.end_date_precision,
        'end_date_granularity': obj.end_date_granularity,
        'location_id': obj.location_id,
        'end_location_id': obj.end_location_id,
        'is_approximate_route': bool(obj.is_approximate_route),
        'participants': sorted(obj.participants.values_list('person_id', flat=True)),
        'timelines': sorted(obj.timelines.values_list('id', flat=True)),
    }


def _snapshots_equivalent(before_snap, after_snap):
    """Returns True when before/after snapshots are both empty or identical."""
    if not before_snap and not after_snap:
        return True
    return before_snap == after_snap


def _record_staging_merge_audit_log(entity_type, obj, rec, batch, user, before_snap, summary=None):
    after_snap = _snapshot_entity_for_merge(entity_type, obj)
    if _snapshots_equivalent(before_snap, after_snap):
        return None
    surv_label = _entity_label(entity_type, obj)
    rec_name = _clean_str((rec.payload or {}).get('title' if entity_type == 'event' else 'name'), 200) or f'#{rec.id}'
    return MergeAuditLog.objects.create(
        entity_type=entity_type,
        survivor_id=obj.pk,
        survivor_label=surv_label[:255],
        absorbed_id=rec.id,
        absorbed_label=f"Staged #{rec.id}: {rec_name}"[:255],
        snapshot_json={
            'source': 'staging_commit',
            'batch_id': batch.id,
            'staged_record_id': rec.id,
            'before': before_snap,
            'after': after_snap,
        },
        summary=summary or {'batch_id': batch.id, 'staged_record_id': rec.id},
        merged_by=user if (user and getattr(user, 'is_authenticated', False)) else None,
    )


def _route_date_conflict_to_dispute(obj, field_name, raw_val, raw_prec, raw_gran, cal_cfg, batch, rec, user):
    """
    Checks whether `raw_val` conflicts with an existing non-blank date on `obj`.
    If it is a compatible coarse-to-fine refinement, applies it; if it conflicts,
    creates a deduped `DisputedFact` instead of overwriting the canonical date.
    """
    if not raw_val:
        return
    inc_jdn, eff_gran, eff_prec = _normalize_staged_date_meta(
        raw_val,
        raw_precision=raw_prec,
        raw_granularity=raw_gran,
        calendar_config=cal_cfg,
    )
    if inc_jdn is None:
        return
    ex_jdn = obj.get_historical_jdn(field_name)
    if ex_jdn is None:
        _apply_parsed_date(obj, field_name, raw_val, raw_prec, cal_cfg, raw_granularity=raw_gran)
        obj.save(update_fields=[field_name, f'{field_name}_jdn', f'{field_name}_precision', f'{field_name}_granularity'])
        _attach_citation(obj, field_name, batch.source, rec.citation_detail)
        return
    if ex_jdn == inc_jdn:
        return
    ex_gran = getattr(obj, f'{field_name}_granularity', 'day') or 'day'
    # Allow coarse-to-fine refinement only when the existing year matches the incoming year
    if _jdn_to_year(ex_jdn) == _jdn_to_year(inc_jdn) and _GRANULARITY_RANK.get(eff_gran, 3) > _GRANULARITY_RANK.get(ex_gran, 3):
        _apply_parsed_date(obj, field_name, raw_val, raw_prec, cal_cfg, raw_granularity=raw_gran)
        obj.save(update_fields=[field_name, f'{field_name}_jdn', f'{field_name}_precision', f'{field_name}_granularity'])
        _attach_citation(obj, field_name, batch.source, rec.citation_detail)
        return
    _get_or_create_deduped_disputed_fact(
        obj,
        field_name=field_name,
        alternative_value=_clean_str(raw_val),
        source=batch.source,
        claim_label='Competing Account',
        citation_detail=rec.citation_detail,
        notes=_clean_str(rec.verbatim_quote, 300) or None,
        owner=user,
    )


def _commit_location(rec, batch, user, resolved_map, cal_cfg, extra_records=None, attach_notes=True):
    p = rec.payload or {}
    meta = rec.reconcile_meta or {}
    apply_enrich = bool(meta.get('apply_enrichment', True))
    name = _clean_str(p.get('name'), 255)
    created_new = False
    if rec.matched_entity_id:
        loc = Location.objects.filter(pk=rec.matched_entity_id).first()
        if not loc:
            raise LookupError(f"Matched location #{rec.matched_entity_id} no longer exists.")
        if not can_edit_entity(user, loc):
            raise PermissionError(f"No permission to edit matched location #{loc.id}.")
        before_snap = _snapshot_entity_for_merge('location', loc)
        if apply_enrich:
            _apply_location_enrichment(loc, meta, cal_cfg, payload=p, resolved_map=resolved_map)
        for df in ('established_date', 'ceased_date'):
            if p.get(df):
                _route_date_conflict_to_dispute(
                    loc, df, p.get(df), p.get(f'{df}_precision'), p.get(f'{df}_granularity'),
                    cal_cfg, batch, rec, user,
                )
    else:
        before_snap = None
        loc = Location(
            name=name,
            description=_clean_str(p.get('description')) or None,
            coordinates=_clean_str(p.get('coordinates'), 255) or None,
            owner=user,
        )
        _apply_parsed_date(
            loc,
            'established_date',
            p.get('established_date'),
            p.get('established_date_precision'),
            cal_cfg,
            raw_granularity=p.get('established_date_granularity'),
        )
        _apply_parsed_date(
            loc,
            'ceased_date',
            p.get('ceased_date'),
            p.get('ceased_date_precision'),
            cal_cfg,
            raw_granularity=p.get('ceased_date_granularity'),
        )
        loc.save()
        created_new = True
        parent_loc = _resolve_parent_location(
            parent_name=p.get('parent_location'),
            parent_id=meta.get('parent_location_id') if apply_enrich else None,
            resolved_map=resolved_map,
            exclude_loc_id=loc.pk,
            parent_export_uid=p.get('parent_export_uid'),
        )
        _assign_location_parent(loc, parent_loc, overwrite=False)

    all_recs = [rec] + list(extra_records or [])
    for r_item in all_recs:
        rp = r_item.payload or {}
        can_attach_notes = attach_notes and r_item.review_status == 'approved'
        quote_lower = (r_item.verbatim_quote or '').lower()
        for alias_name in (rp.get('aliases') or []):
            clean_al = _clean_str(alias_name, 255)
            cls = _classify_staged_alias(clean_al, loc.name, 'location')
            if cls == 'keep':
                LocationAlias.objects.get_or_create(location=loc, name=clean_al)
            elif cls == 'misspelling' and can_attach_notes:
                if clean_al.lower() not in quote_lower:
                    _get_or_create_deduped_sourced_note(
                        loc,
                        source=batch.source,
                        citation_detail=r_item.citation_detail,
                        text=f'Source spelling variant: "{clean_al}"',
                        note_type='quote',
                        label='Source Spelling Variant',
                        owner=user,
                    )
        _attach_citation(loc, 'description', batch.source, r_item.citation_detail)
        if can_attach_notes and _clean_str(rp.get('notes')):
            _get_or_create_deduped_sourced_note(
                loc,
                source=batch.source,
                citation_detail=r_item.citation_detail,
                text=_clean_str(rp.get('notes')),
                note_type='fact',
                label='Extracted Note',
                owner=user,
            )
        if r_item is not rec and rp.get('description') and not (loc.description or '').strip():
            loc.description = _clean_str(rp.get('description'))
            loc.save(update_fields=['description'])

    _attach_staged_disputes_from_meta(loc, rec, batch, user)
    if batch.timeline_id:
        loc.timelines.add(batch.timeline)
    if before_snap is not None:
        _record_staging_merge_audit_log('location', loc, rec, batch, user, before_snap)
    resolved_map['location'][_strip_accents_and_punct(name)] = loc
    resolved_map['location'][_strip_accents_and_punct(loc.name)] = loc
    exp_uid = _clean_str(p.get('export_uid'), 120)
    if exp_uid:
        resolved_map.setdefault('location_uid', {})[exp_uid] = loc
    return loc, created_new


def _apply_person_enrichment(person, meta, cal_cfg, batch=None, user=None):
    """Applies blank-only biographical enrichments and clean aliases to a canonical Person."""
    enrich_fields = meta.get('enrich_fields') if isinstance(meta.get('enrich_fields'), dict) else {}
    updated_fields = []
    if enrich_fields.get('description') and not (person.description or '').strip():
        person.description = _clean_str(enrich_fields['description'])
        updated_fields.append('description')
    for df in ('birth_date', 'death_date'):
        if enrich_fields.get(df) and person.get_historical_jdn(df) is None:
            _apply_parsed_date(
                person,
                df,
                enrich_fields[df],
                enrich_fields.get(f'{df}_precision'),
                cal_cfg,
                raw_granularity=enrich_fields.get(f'{df}_granularity'),
            )
            if person.get_historical_jdn(df) is not None:
                updated_fields.extend([df, f'{df}_jdn', f'{df}_precision', f'{df}_granularity'])

    if updated_fields:
        person.save(update_fields=list(dict.fromkeys(updated_fields)))

    raw_add_aliases = meta.get('add_aliases') or []
    if raw_add_aliases:
        assigned_keys = _get_assigned_person_aliases_in_context(batch, user, exclude_person_id=person.pk)
        for raw_al in raw_add_aliases:
            clean_al, is_moniker, alias_type = _unpack_staged_alias(raw_al)
            if not clean_al:
                continue
            if _classify_staged_alias(clean_al, person.name, 'person', is_moniker=is_moniker) != 'keep':
                continue
            norm_k = _strip_accents_and_punct(clean_al)
            if clean_al.lower() in assigned_keys or (norm_k and norm_k in assigned_keys):
                continue
            PersonAlias.objects.get_or_create(person=person, name=clean_al, defaults={'alias_type': alias_type})
            assigned_keys.add(clean_al.lower())
            if norm_k:
                assigned_keys.add(norm_k)


def _commit_person(rec, batch, user, resolved_map, cal_cfg, extra_records=None, attach_notes=True):
    p = rec.payload or {}
    meta = rec.reconcile_meta or {}
    apply_enrich = bool(meta.get('apply_enrichment', True))
    name = _clean_str(p.get('name'), 255)
    created_new = False
    if rec.matched_entity_id:
        person = Person.objects.filter(pk=rec.matched_entity_id).first()
        if not person:
            raise LookupError(f"Matched person #{rec.matched_entity_id} no longer exists.")
        if not can_edit_entity(user, person):
            raise PermissionError(f"No permission to edit matched person #{person.id}.")
        before_snap = _snapshot_entity_for_merge('person', person)
        if apply_enrich:
            _apply_person_enrichment(person, meta, cal_cfg, batch=batch, user=user)
        person_extra_fields = []
        inc_burial = _clean_str(p.get('burial_location'), 255)
        if inc_burial and not (person.burial_location or '').strip():
            person.burial_location = inc_burial
            person_extra_fields.append('burial_location')
        inc_wiki = _clean_str(p.get('wikipedia_url'), 200)
        if inc_wiki and not (person.wikipedia_url or '').strip():
            person.wikipedia_url = inc_wiki
            person_extra_fields.append('wikipedia_url')
        inc_gender = _clean_str(p.get('gender')).lower()
        if inc_gender in VALID_GENDERS and inc_gender != 'unknown' and (person.gender in (None, '', 'unknown')):
            person.gender = inc_gender
            person_extra_fields.append('gender')
        if person_extra_fields:
            person.save(update_fields=person_extra_fields)
        for df in ('birth_date', 'death_date'):
            if p.get(df):
                _route_date_conflict_to_dispute(
                    person, df, p.get(df), p.get(f'{df}_precision'), p.get(f'{df}_granularity'),
                    cal_cfg, batch, rec, user,
                )
    else:
        before_snap = None
        gender = _clean_str(p.get('gender')).lower()
        if gender not in VALID_GENDERS:
            gender = 'unknown'
        person = Person(
            name=name,
            disambiguation=_clean_str(p.get('disambiguation'), 255) or None,
            description=_clean_str(p.get('description')) or None,
            gender=gender,
            burial_location=_clean_str(p.get('burial_location'), 255) or None,
            wikipedia_url=_clean_str(p.get('wikipedia_url'), 200) or None,
            owner=user,
        )
        _apply_parsed_date(
            person,
            'birth_date',
            p.get('birth_date'),
            p.get('birth_date_precision'),
            cal_cfg,
            raw_granularity=p.get('birth_date_granularity'),
        )
        _apply_parsed_date(
            person,
            'death_date',
            p.get('death_date'),
            p.get('death_date_precision'),
            cal_cfg,
            raw_granularity=p.get('death_date_granularity'),
        )
        person.save()
        created_new = True

    all_recs = [rec] + list(extra_records or [])
    assigned_keys = _get_assigned_person_aliases_in_context(batch, user, exclude_person_id=person.pk)
    for r_item in all_recs:
        rp = r_item.payload or {}
        can_attach_notes = attach_notes and r_item.review_status == 'approved'
        quote_lower = (r_item.verbatim_quote or '').lower()
        for alias_item in (rp.get('aliases') or []):
            clean_al, is_moniker, alias_type = _unpack_staged_alias(alias_item)
            cls = _classify_staged_alias(clean_al, person.name, 'person', is_moniker=is_moniker)
            if cls == 'keep':
                norm_k = _strip_accents_and_punct(clean_al)
                if clean_al.lower() in assigned_keys or (norm_k and norm_k in assigned_keys):
                    continue
                PersonAlias.objects.get_or_create(person=person, name=clean_al, defaults={'alias_type': alias_type})
                assigned_keys.add(clean_al.lower())
                if norm_k:
                    assigned_keys.add(norm_k)
            elif cls == 'misspelling' and can_attach_notes:
                if clean_al.lower() not in quote_lower:
                    _get_or_create_deduped_sourced_note(
                        person,
                        source=batch.source,
                        citation_detail=r_item.citation_detail,
                        text=f'Source spelling variant: "{clean_al}"',
                        note_type='quote',
                        label='Source Spelling Variant',
                        owner=user,
                    )
        _attach_citation(person, 'description', batch.source, r_item.citation_detail)
        if can_attach_notes and _clean_str(rp.get('notes')):
            _get_or_create_deduped_sourced_note(
                person,
                source=batch.source,
                citation_detail=r_item.citation_detail,
                text=_clean_str(rp.get('notes')),
                note_type='fact',
                label='Extracted Note',
                owner=user,
            )
        if r_item is not rec and rp.get('description') and not (person.description or '').strip():
            person.description = _clean_str(rp.get('description'))
            person.save(update_fields=['description'])

    _attach_staged_disputes_from_meta(person, rec, batch, user)
    if batch.timeline_id:
        person.timelines.add(batch.timeline)
    if before_snap is not None:
        _record_staging_merge_audit_log('person', person, rec, batch, user, before_snap)
    resolved_map['person'][_strip_accents_and_punct(name)] = person
    resolved_map['person'][_strip_accents_and_punct(person.name)] = person
    return person, created_new


_GRANULARITY_RANK = {'century': 1, 'decade': 2, 'year': 3, 'month': 4, 'day': 5}
_PRECISION_RANK = {'decade': 1, 'circa': 2, 'before': 2, 'after': 2, 'year': 2, 'month': 2, 'exact': 3}


def _should_upgrade_date(existing_jdn, existing_gran, existing_prec, incoming_jdn, incoming_gran, incoming_prec):
    if incoming_jdn is None:
        return False
    if existing_jdn is None:
        return True
    inc_g = _GRANULARITY_RANK.get(incoming_gran or 'day', 3)
    ex_g = _GRANULARITY_RANK.get(existing_gran or 'day', 3)
    if inc_g > ex_g:
        return True
    if inc_g < ex_g:
        return False
    inc_p = _PRECISION_RANK.get(incoming_prec or 'exact', 3)
    ex_p = _PRECISION_RANK.get(existing_prec or 'exact', 3)
    return inc_p > ex_p


def _maybe_upgrade_event_dates(ev, payload, cal_cfg, source=None, citation_detail=None):
    """Upgrades start_date / end_date on `ev` when blank or incoming has finer granularity or higher precision."""
    if not ev or not isinstance(payload, dict):
        return False
    updated_fields = []
    raw_start = payload.get('start_date')
    if raw_start:
        inc_jdn, eff_gran, eff_prec = _normalize_staged_date_meta(
            raw_start,
            raw_precision=payload.get('start_date_precision'),
            raw_granularity=payload.get('start_date_granularity'),
            calendar_config=cal_cfg,
        )
        if inc_jdn is not None:
            if _should_upgrade_date(
                ev.get_historical_jdn('start_date'),
                ev.start_date_granularity,
                ev.start_date_precision,
                inc_jdn,
                eff_gran,
                eff_prec,
            ):
                ev.start_date_jdn = inc_jdn
                ev.start_date = jdn_to_date_or_none(inc_jdn)
                ev.start_date_granularity = eff_gran
                ev.start_date_precision = eff_prec
                updated_fields.extend(['start_date', 'start_date_jdn', 'start_date_granularity', 'start_date_precision'])
                _attach_citation(ev, 'start_date', source, citation_detail)

    raw_end = payload.get('end_date')
    if raw_end and _clean_str(raw_end) != _clean_str(raw_start):
        inc_end_jdn, eff_end_gran, eff_end_prec = _normalize_staged_date_meta(
            raw_end,
            raw_precision=payload.get('end_date_precision'),
            raw_granularity=payload.get('end_date_granularity'),
            calendar_config=cal_cfg,
        )
        if inc_end_jdn is not None and inc_end_jdn != ev.get_historical_jdn('start_date'):
            if _should_upgrade_date(
                ev.get_historical_jdn('end_date'),
                ev.end_date_granularity,
                ev.end_date_precision,
                inc_end_jdn,
                eff_end_gran,
                eff_end_prec,
            ):
                ev.end_date_jdn = inc_end_jdn
                ev.end_date = jdn_to_date_or_none(inc_end_jdn)
                ev.end_date_granularity = eff_end_gran
                ev.end_date_precision = eff_end_prec
                updated_fields.extend(['end_date', 'end_date_jdn', 'end_date_granularity', 'end_date_precision'])
                _attach_citation(ev, 'end_date', source, citation_detail)

    if updated_fields:
        ev.save(update_fields=list(dict.fromkeys(updated_fields)))
        return True
    return False


def _resolve_or_promote_location(
    loc_name,
    batch,
    user,
    resolved_map,
    cal_cfg,
    untracked_locs=None,
    batch_uncommitted_entities=None,
    committed_locations=None,
    promotion_stats=None,
    _visiting=None,
):
    """
    Resolves a Location by name from `resolved_map` or DB, promotes an unselected
    tracked `StagedRecord` in the same batch (preserving hierarchy/notes/citations),
    or infers `parent_location` from `City, State` before fallback creation.
    Returns None if the location is in `untracked_locs`.
    """
    clean_name = _clean_str(loc_name, 255)
    if not clean_name:
        return None
    existing = _resolve_named_entity(Location, clean_name, resolved_map, 'location')
    if existing:
        return existing
    norm_loc = _normalize_location_name(clean_name)
    if norm_loc in (untracked_locs or set()):
        return None

    uncommitted_locs = (batch_uncommitted_entities or {}).get('location') or {}
    strip_key = _strip_accents_and_punct(clean_name)
    staged_rec = uncommitted_locs.get(strip_key) or uncommitted_locs.get(norm_loc)
    if staged_rec is not None:
        visiting = _visiting if _visiting is not None else set()
        if staged_rec.id not in visiting:
            visiting.add(staged_rec.id)
            sp = staged_rec.payload or {}
            parent_name = _clean_str(sp.get('parent_location'), 255)
            if parent_name:
                _resolve_or_promote_location(
                    parent_name,
                    batch,
                    user,
                    resolved_map,
                    cal_cfg,
                    untracked_locs=untracked_locs,
                    batch_uncommitted_entities=batch_uncommitted_entities,
                    committed_locations=committed_locations,
                    promotion_stats=promotion_stats,
                    _visiting=visiting,
                )
            loc_obj, is_new = _commit_location(staged_rec, batch, user, resolved_map, cal_cfg, attach_notes=False)
            if committed_locations is not None:
                committed_locations.append((loc_obj, staged_rec))
            staged_rec.matched_entity_id = loc_obj.pk
            staged_rec.review_status = 'committed'
            staged_rec.save(update_fields=['review_status', 'matched_entity_id'])
            if promotion_stats is not None:
                promotion_stats['committed'] += 1
                if is_new:
                    promotion_stats['created'] += 1
                else:
                    promotion_stats['enriched'] += 1
            for k in list(uncommitted_locs.keys()):
                if uncommitted_locs[k].id == staged_rec.id:
                    uncommitted_locs.pop(k, None)
            return loc_obj

    loc_obj = Location.objects.create(name=clean_name, owner=user)
    if batch.timeline_id:
        loc_obj.timelines.add(batch.timeline)
    resolved_map['location'][strip_key] = loc_obj
    inferred_parent = _infer_parent_location_name(clean_name)
    if inferred_parent:
        parent_loc = _resolve_or_create_parent_location(
            parent_name=inferred_parent,
            batch=batch,
            user=user,
            resolved_map=resolved_map,
            cal_cfg=cal_cfg,
            exclude_loc_id=loc_obj.pk,
            untracked_locs=untracked_locs,
            batch_uncommitted_entities=batch_uncommitted_entities,
            committed_locations=committed_locations,
            promotion_stats=promotion_stats,
            _visiting=_visiting,
        )
        if parent_loc:
            _assign_location_parent(loc_obj, parent_loc, overwrite=False)
    return loc_obj


def _resolve_or_promote_person(
    pname,
    batch,
    user,
    resolved_map,
    cal_cfg,
    untracked_people=None,
    batch_uncommitted_entities=None,
    promotion_stats=None,
):
    """
    Resolves a Person by name from `resolved_map` or DB, or promotes an unselected
    tracked `StagedRecord` in the same batch before falling back to creation.
    Returns None if the person is in `untracked_people`.
    """
    clean_name = _clean_str(pname, 255)
    if not clean_name:
        return None
    existing = _resolve_named_entity(Person, clean_name, resolved_map, 'person')
    if existing:
        return existing
    norm_person = _normalize_person_name(clean_name)
    if norm_person in (untracked_people or set()):
        return None

    uncommitted_people = (batch_uncommitted_entities or {}).get('person') or {}
    strip_key = _strip_accents_and_punct(clean_name)
    staged_rec = uncommitted_people.get(strip_key) or uncommitted_people.get(norm_person)
    if staged_rec is not None:
        p_obj, is_new = _commit_person(staged_rec, batch, user, resolved_map, cal_cfg, attach_notes=False)
        staged_rec.matched_entity_id = p_obj.pk
        staged_rec.review_status = 'committed'
        staged_rec.save(update_fields=['review_status', 'matched_entity_id'])
        if promotion_stats is not None:
            promotion_stats['committed'] += 1
            if is_new:
                promotion_stats['created'] += 1
            else:
                promotion_stats['enriched'] += 1
        for k in list(uncommitted_people.keys()):
            if uncommitted_people[k].id == staged_rec.id:
                uncommitted_people.pop(k, None)
        return p_obj

    p_obj = Person.objects.create(name=clean_name, owner=user)
    if batch.timeline_id:
        p_obj.timelines.add(batch.timeline)
    resolved_map['person'][strip_key] = p_obj
    return p_obj


def _fill_blank_event_locations(
    ev,
    p,
    batch,
    user,
    resolved_map,
    cal_cfg,
    untracked_locs=None,
    batch_uncommitted_entities=None,
    committed_locations=None,
    promotion_stats=None,
):
    """Fills blank `location` / `end_location` on an existing TimelineEvent from staged payload."""
    updated_fields = []
    loc_name = _clean_str(p.get('location'), 255)
    if ev.location_id is None and loc_name:
        loc_obj = _resolve_or_promote_location(
            loc_name,
            batch,
            user,
            resolved_map,
            cal_cfg,
            untracked_locs=untracked_locs,
            batch_uncommitted_entities=batch_uncommitted_entities,
            committed_locations=committed_locations,
            promotion_stats=promotion_stats,
        )
        if loc_obj is not None:
            ev.location = loc_obj
            updated_fields.append('location')

    end_loc_name = _clean_str(p.get('end_location'), 255)
    if ev.end_location_id is None and end_loc_name:
        end_loc_obj = _resolve_or_promote_location(
            end_loc_name,
            batch,
            user,
            resolved_map,
            cal_cfg,
            untracked_locs=untracked_locs,
            batch_uncommitted_entities=batch_uncommitted_entities,
            committed_locations=committed_locations,
            promotion_stats=promotion_stats,
        )
        if end_loc_obj is not None and (ev.location_id is None or end_loc_obj.pk != ev.location_id):
            ev.end_location = end_loc_obj
            updated_fields.append('end_location')
            if 'is_approximate_route' in p and p['is_approximate_route'] is not None:
                ev.is_approximate_route = bool(p['is_approximate_route'])
            else:
                ev.is_approximate_route = True
            updated_fields.append('is_approximate_route')

    if updated_fields:
        ev.save(update_fields=list(dict.fromkeys(updated_fields)))
    return bool(updated_fields)


def _parse_time_field(raw_val):
    if raw_val in (None, ''):
        return None
    if isinstance(raw_val, datetime.time):
        return raw_val
    s = _clean_str(raw_val)
    if not s:
        return None
    parts = s.split(':')
    if len(parts) not in (2, 3):
        return None
    try:
        hh = int(parts[0])
        mm = int(parts[1])
        ss = int(parts[2]) if len(parts) == 3 else 0
        return datetime.time(hh, mm, ss)
    except (TypeError, ValueError):
        return None


def _assign_event_parent(ev, parent_ev):
    """Assigns `ev.parent = parent_ev` only if it does not introduce a cycle or self-reference."""
    if not ev or not ev.pk or not parent_ev or not parent_ev.pk or parent_ev.pk == ev.pk:
        return False
    curr = parent_ev
    visited = {ev.pk}
    while curr is not None:
        if curr.pk in visited:
            return False
        visited.add(curr.pk)
        curr = curr.parent if curr.parent_id else None
    ev.parent = parent_ev
    ev.save(update_fields=['parent'])
    return True


def _resolve_event_parent(payload, resolved_map, user):
    if not isinstance(payload, dict):
        return None
    raw_pid = payload.get('parent_event_id')
    if raw_pid not in (None, '', False) and not isinstance(raw_pid, bool):
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            pid = None
        if pid and pid > 0:
            cand = TimelineEvent.objects.filter(pk=pid).first()
            if cand and can_edit_entity(user, cand):
                return cand
    parent_title = _clean_str(payload.get('parent_event'), 255)
    if parent_title:
        return _resolve_named_entity(TimelineEvent, parent_title, resolved_map, 'event')
    return None


def _commit_event(
    rec,
    batch,
    user,
    resolved_map,
    cal_cfg,
    untracked_keys=None,
    batch_uncommitted_entities=None,
    committed_locations=None,
    promotion_stats=None,
):
    p = rec.payload or {}
    title = _clean_str(p.get('title'), 255)
    created_new = False
    before_snap = None
    untracked_people = (untracked_keys or {}).get('person') or set()
    untracked_locs = (untracked_keys or {}).get('location') or set()

    if rec.matched_entity_id:
        ev = TimelineEvent.objects.filter(pk=rec.matched_entity_id).first()
        if not ev:
            raise LookupError(f"Matched event #{rec.matched_entity_id} no longer exists.")
        if not can_edit_entity(user, ev):
            raise PermissionError(f"No permission to edit matched event #{ev.id}.")
        before_snap = _snapshot_entity_for_merge('event', ev)
        if (rec.reconcile_meta or {}).get('action') == 'enrich_existing_event':
            _maybe_upgrade_event_dates(ev, p, cal_cfg, source=batch.source, citation_detail=rec.citation_detail)
        if p.get('start_date'):
            _route_date_conflict_to_dispute(
                ev, 'start_date', p.get('start_date'), p.get('start_date_precision'), p.get('start_date_granularity'),
                cal_cfg, batch, rec, user,
            )
        if p.get('end_date') and _clean_str(p.get('end_date')) != _clean_str(p.get('start_date')):
            _route_date_conflict_to_dispute(
                ev, 'end_date', p.get('end_date'), p.get('end_date_precision'), p.get('end_date_granularity'),
                cal_cfg, batch, rec, user,
            )
        _fill_blank_event_locations(
            ev, p, batch, user, resolved_map, cal_cfg,
            untracked_locs=untracked_locs,
            batch_uncommitted_entities=batch_uncommitted_entities,
            committed_locations=committed_locations,
            promotion_stats=promotion_stats,
        )
        if p.get('location') and ev.location_id and ev.location:
            if _normalize_location_name(p['location']) != _normalize_location_name(ev.location.name):
                _get_or_create_deduped_disputed_fact(
                    ev,
                    field_name='location',
                    alternative_value=_clean_str(p['location']),
                    source=batch.source,
                    claim_label='Competing Account',
                    citation_detail=rec.citation_detail,
                    notes=_clean_str(rec.verbatim_quote, 300) or None,
                    owner=user,
                )
        ev_extra_fields = []
        inc_st = _parse_time_field(p.get('start_time'))
        if inc_st is not None and ev.start_time is None:
            ev.start_time = inc_st
            ev_extra_fields.append('start_time')
        inc_et = _parse_time_field(p.get('end_time'))
        if inc_et is not None and ev.end_time is None:
            ev.end_time = inc_et
            ev_extra_fields.append('end_time')
        inc_do = p.get('day_order')
        if isinstance(inc_do, int) and not isinstance(inc_do, bool) and ev.day_order is None:
            ev.day_order = inc_do
            ev_extra_fields.append('day_order')
        if bool(p.get('is_era_band')) and not ev.is_era_band:
            ev.is_era_band = True
            ev_extra_fields.append('is_era_band')
        if ev_extra_fields:
            ev.save(update_fields=ev_extra_fields)
        if ev.parent_id is None:
            parent_ev = _resolve_event_parent(p, resolved_map, user)
            if parent_ev is not None:
                _assign_event_parent(ev, parent_ev)
    else:
        loc_obj = None
        loc_name = _clean_str(p.get('location'), 255)
        if loc_name:
            loc_obj = _resolve_or_promote_location(
                loc_name,
                batch,
                user,
                resolved_map,
                cal_cfg,
                untracked_locs=untracked_locs,
                batch_uncommitted_entities=batch_uncommitted_entities,
                committed_locations=committed_locations,
                promotion_stats=promotion_stats,
            )
        end_loc_obj = None
        end_loc_name = _clean_str(p.get('end_location'), 255)
        if end_loc_name:
            end_loc_obj = _resolve_or_promote_location(
                end_loc_name,
                batch,
                user,
                resolved_map,
                cal_cfg,
                untracked_locs=untracked_locs,
                batch_uncommitted_entities=batch_uncommitted_entities,
                committed_locations=committed_locations,
                promotion_stats=promotion_stats,
            )

        if end_loc_obj is None:
            is_approx_route = False
        elif 'is_approximate_route' in p and p['is_approximate_route'] is not None:
            is_approx_route = bool(p['is_approximate_route'])
        else:
            is_approx_route = True

        ev = TimelineEvent(
            title=title,
            description=_clean_str(p.get('description')) or '',
            start_time=_parse_time_field(p.get('start_time')),
            end_time=_parse_time_field(p.get('end_time')),
            day_order=p.get('day_order') if (isinstance(p.get('day_order'), int) and not isinstance(p.get('day_order'), bool)) else None,
            is_era_band=bool(p.get('is_era_band')),
            location=loc_obj,
            end_location=end_loc_obj,
            is_approximate_route=is_approx_route,
            owner=user,
        )
        raw_start = p.get('start_date')
        raw_end = p.get('end_date')
        _apply_parsed_date(
            ev,
            'start_date',
            raw_start,
            p.get('start_date_precision'),
            cal_cfg,
            raw_granularity=p.get('start_date_granularity'),
        )
        if raw_end and _clean_str(raw_end) != _clean_str(raw_start):
            _apply_parsed_date(
                ev,
                'end_date',
                raw_end,
                p.get('end_date_precision'),
                cal_cfg,
                raw_granularity=p.get('end_date_granularity'),
            )
            if (
                ev.start_date_jdn is not None
                and ev.end_date_jdn is not None
                and ev.end_date_jdn == ev.start_date_jdn
            ):
                ev.end_date = None
                ev.end_date_jdn = None
                ev.end_date_precision = 'exact'
                ev.end_date_granularity = 'day'
        ev.save()
        created_new = True
        parent_ev = _resolve_event_parent(p, resolved_map, user)
        if parent_ev is not None:
            _assign_event_parent(ev, parent_ev)

    if batch.timeline_id:
        ev.timelines.add(batch.timeline)

    untracked_mentions = []
    for part in (p.get('participants') or []):
        if isinstance(part, dict):
            pname = _clean_str(part.get('name'), 255)
            prole = _clean_str(part.get('role'), 100)
        else:
            pname = _clean_str(part, 255)
            prole = ''
        if not pname:
            continue
        if _normalize_person_name(pname) in untracked_people:
            mention_label = f"{pname} ({prole})" if prole else pname
            if mention_label not in untracked_mentions:
                untracked_mentions.append(mention_label)
            continue
        p_obj = _resolve_or_promote_person(
            pname,
            batch,
            user,
            resolved_map,
            cal_cfg,
            untracked_people=untracked_people,
            batch_uncommitted_entities=batch_uncommitted_entities,
            promotion_stats=promotion_stats,
        )
        if not p_obj:
            continue
        EventParticipant.objects.get_or_create(
            event=ev,
            person=p_obj,
            defaults={'role': prole, 'source': batch.source},
        )

    if untracked_mentions:
        _get_or_create_deduped_sourced_note(
            ev,
            source=batch.source,
            citation_detail=rec.citation_detail,
            text="Mentioned (untracked): " + ", ".join(untracked_mentions),
            note_type='note',
            label='Mentioned Figures',
            owner=user,
            staged_passage=rec.passage,
            passage_meta=_build_passage_meta(rec, batch),
        )

    _attach_citation(ev, 'description', batch.source, rec.citation_detail)
    ev_notes = _clean_str(p.get('notes'))
    if ev_notes and ev_notes != (ev.description or '').strip():
        _get_or_create_deduped_sourced_note(
            ev,
            source=batch.source,
            citation_detail=rec.citation_detail,
            text=ev_notes,
            note_type='fact',
            label='Extracted Note',
            owner=user,
        )
    _attach_staged_disputes_from_meta(ev, rec, batch, user)
    if before_snap is not None:
        _record_staging_merge_audit_log('event', ev, rec, batch, user, before_snap)
    resolved_map['event'][_strip_accents_and_punct(title)] = ev
    resolved_map['event'][_strip_accents_and_punct(ev.title)] = ev
    return ev, created_new


def _commit_relationship(
    rec,
    batch,
    user,
    resolved_map,
    cal_cfg,
    rel_context=None,
    untracked_keys=None,
    batch_uncommitted_entities=None,
    promotion_stats=None,
):
    p = rec.payload or {}
    meta = rec.reconcile_meta or {}
    untracked_people = (untracked_keys or {}).get('person') or set()

    if not rec.track_as_record:
        from_name = _clean_str(p.get('from_person'), 255)
        to_name = _clean_str(p.get('to_person'), 255)
        rel_type = _clean_str(p.get('relationship_type')).lower() or 'associate'
        if rel_type not in VALID_RELATIONSHIP_TYPES:
            rel_type = 'other'
        rel_type_label = rel_type.replace('_', ' ')
        from_p = _resolve_or_promote_person(
            from_name,
            batch,
            user,
            resolved_map,
            cal_cfg,
            untracked_people=untracked_people,
            batch_uncommitted_entities=batch_uncommitted_entities,
            promotion_stats=promotion_stats,
        )
        if not from_p and from_name:
            from_p = _resolve_named_entity(Person, from_name, resolved_map, 'person')
            if not from_p:
                from_p = Person.objects.create(name=from_name, owner=user)
                if batch.timeline_id:
                    from_p.timelines.add(batch.timeline)
                resolved_map['person'][_strip_accents_and_punct(from_name)] = from_p
        if not from_p:
            return None, False

        notes_val = _clean_str(p.get('notes'))
        quote_val = (rec.verbatim_quote or '').strip()
        if notes_val:
            note_text = f"{from_name} — {to_name} ({rel_type_label}): {notes_val}"
        else:
            note_text = quote_val or f"{from_name} — {to_name} ({rel_type_label})"
        note_label = f"Relationship: {to_name} ({rel_type_label})"[:100] if to_name else "Relationship Note"
        date_ctx = _clean_str(p.get('date_text') or p.get('start_date'), 100) or None
        note, note_created = _get_or_create_deduped_sourced_note(
            from_p,
            source=batch.source,
            citation_detail=rec.citation_detail,
            text=note_text,
            note_type='note',
            label=note_label,
            date_context=date_ctx,
            owner=user,
            staged_passage=rec.passage,
            passage_meta=_build_passage_meta(rec, batch),
        )
        if rel_context is not None:
            rel_context['mode'] = 'note_only'
            rel_context['note'] = note
            rel_context['from_person'] = from_p
            rel_context['person_ids'] = (from_p.pk, None)
        return from_p, note_created

    if meta.get('action') == 'upgrade_relationship' and rec.matched_entity_id and meta.get('apply_enrichment', True):
        rel = PersonRelationship.objects.select_related('from_person', 'to_person').filter(pk=rec.matched_entity_id).first()
        if not rel:
            raise LookupError(f"Matched relationship #{rec.matched_entity_id} no longer exists.")
        if not (can_edit_entity(user, rel.from_person) or can_edit_entity(user, rel.to_person)):
            raise PermissionError(f"No permission to edit matched relationship #{rel.id}.")
        updated_fields = []
        new_type = _clean_str(meta.get('upgraded_relationship_type')).lower()
        if new_type in VALID_RELATIONSHIP_TYPES and rel.relationship_type != new_type:
            rel.relationship_type = new_type
            updated_fields.append('relationship_type')
        enrich_fields = meta.get('enrich_fields') if isinstance(meta.get('enrich_fields'), dict) else {}
        for df in ('start_date', 'end_date'):
            val = enrich_fields.get(df) or p.get(df)
            if val and rel.get_historical_jdn(df) is None:
                prec_val = enrich_fields.get(f'{df}_precision') or p.get(f'{df}_precision')
                gran_val = enrich_fields.get(f'{df}_granularity') or p.get(f'{df}_granularity')
                _apply_parsed_date(rel, df, val, prec_val, cal_cfg, raw_granularity=gran_val)
                if rel.get_historical_jdn(df) is not None:
                    updated_fields.extend([df, f'{df}_jdn', f'{df}_precision', f'{df}_granularity'])
        notes_val = enrich_fields.get('notes') or p.get('notes')
        if notes_val and not (rel.notes or '').strip():
            rel.notes = _clean_str(notes_val)
            updated_fields.append('notes')
        if batch.source and rel.source_id is None:
            rel.source = batch.source
            updated_fields.append('source')
        norm_upgrade_cit = normalize_citation_detail(rec.citation_detail, max_len=255)
        if norm_upgrade_cit and not (rel.citation_detail or '').strip():
            rel.citation_detail = norm_upgrade_cit
            updated_fields.append('citation_detail')
        if updated_fields:
            rel.save(update_fields=list(dict.fromkeys(updated_fields)), sync_inverse=True)
        else:
            rel.save(sync_inverse=True)
        if rel_context is not None:
            rel_context['mode'] = 'relationship'
            rel_context['note'] = None
            rel_context['from_person'] = rel.from_person
            rel_context['person_ids'] = (rel.from_person_id, rel.to_person_id)
        return rel.from_person, False

    from_name = _clean_str(p.get('from_person'), 255)
    to_name = _clean_str(p.get('to_person'), 255)
    rel_type = _clean_str(p.get('relationship_type')).lower() or 'associate'
    if rel_type not in VALID_RELATIONSHIP_TYPES:
        rel_type = 'other'

    def _ensure_rel_person(pname):
        if not pname:
            return None
        p_obj = _resolve_or_promote_person(
            pname,
            batch,
            user,
            resolved_map,
            cal_cfg,
            untracked_people=untracked_people,
            batch_uncommitted_entities=batch_uncommitted_entities,
            promotion_stats=promotion_stats,
        )
        if not p_obj:
            p_obj = _resolve_named_entity(Person, pname, resolved_map, 'person')
            if not p_obj:
                p_obj = Person.objects.create(name=pname, owner=user)
                if batch.timeline_id:
                    p_obj.timelines.add(batch.timeline)
                resolved_map['person'][_strip_accents_and_punct(pname)] = p_obj
        return p_obj

    from_p = _ensure_rel_person(from_name)
    if not from_p:
        return None, False
    to_p = _ensure_rel_person(to_name)
    if not to_p or from_p.pk == to_p.pk:
        return None, False

    inc_s_jdn = None
    if p.get('start_date'):
        inc_s_jdn, _, _ = _normalize_staged_date_meta(
            p.get('start_date'),
            raw_precision=p.get('start_date_precision'),
            raw_granularity=p.get('start_date_granularity'),
            calendar_config=cal_cfg,
        )
    inc_e_jdn = None
    if p.get('end_date'):
        inc_e_jdn, _, _ = _normalize_staged_date_meta(
            p.get('end_date'),
            raw_precision=p.get('end_date_precision'),
            raw_granularity=p.get('end_date_granularity'),
            calendar_config=cal_cfg,
        )

    inv_rel_type = PersonRelationship.get_inverse_type(rel_type)
    rel_q = Q(from_person=from_p, to_person=to_p, relationship_type=rel_type) | Q(
        from_person=to_p, to_person=from_p, relationship_type=inv_rel_type
    )
    existing_rel = (
        PersonRelationship.objects.filter(
            rel_q,
            start_date_jdn=inc_s_jdn,
            end_date_jdn=inc_e_jdn,
        )
        .order_by('id')
        .first()
    )
    if existing_rel is None and (inc_s_jdn is not None or inc_e_jdn is not None):
        existing_rel = (
            PersonRelationship.objects.filter(
                rel_q,
                start_date_jdn__isnull=True,
                end_date_jdn__isnull=True,
            )
            .order_by('id')
            .first()
        )
    elif existing_rel is None and inc_s_jdn is None and inc_e_jdn is None:
        existing_rel = PersonRelationship.objects.filter(rel_q).order_by('id').first()

    norm_cit_detail = normalize_citation_detail(rec.citation_detail, max_len=255)
    if existing_rel:
        updated_fields = []
        for df in ('start_date', 'end_date'):
            val = p.get(df)
            if val and existing_rel.get_historical_jdn(df) is None:
                _apply_parsed_date(
                    existing_rel,
                    df,
                    val,
                    p.get(f'{df}_precision'),
                    cal_cfg,
                    raw_granularity=p.get(f'{df}_granularity'),
                )
                if existing_rel.get_historical_jdn(df) is not None:
                    updated_fields.extend([df, f'{df}_jdn', f'{df}_precision', f'{df}_granularity'])
        notes_val = _clean_str(p.get('notes'))
        if notes_val and not (existing_rel.notes or '').strip():
            existing_rel.notes = notes_val
            updated_fields.append('notes')
        if batch.source and existing_rel.source_id is None:
            existing_rel.source = batch.source
            updated_fields.append('source')
        if norm_cit_detail and not (existing_rel.citation_detail or '').strip():
            existing_rel.citation_detail = norm_cit_detail
            updated_fields.append('citation_detail')
        if updated_fields:
            existing_rel.save(update_fields=list(dict.fromkeys(updated_fields)), sync_inverse=True)
        else:
            # Ensure reciprocal row exists and metadata is synced even when no scalar fields changed
            existing_rel.save(sync_inverse=True)
        if rel_context is not None:
            rel_context['mode'] = 'relationship'
            rel_context['note'] = None
            rel_context['from_person'] = existing_rel.from_person
            rel_context['person_ids'] = (existing_rel.from_person_id, existing_rel.to_person_id)
        return existing_rel.from_person, False

    rel = PersonRelationship(
        from_person=from_p,
        to_person=to_p,
        relationship_type=rel_type,
        notes=_clean_str(p.get('notes')) or None,
        source=batch.source,
        citation_detail=norm_cit_detail or None,
    )
    _apply_parsed_date(
        rel,
        'start_date',
        p.get('start_date'),
        p.get('start_date_precision'),
        cal_cfg,
        raw_granularity=p.get('start_date_granularity'),
    )
    _apply_parsed_date(
        rel,
        'end_date',
        p.get('end_date'),
        p.get('end_date_precision'),
        cal_cfg,
        raw_granularity=p.get('end_date_granularity'),
    )
    rel.save(sync_inverse=True)
    if rel_context is not None:
        rel_context['mode'] = 'relationship'
        rel_context['note'] = None
        rel_context['from_person'] = from_p
        rel_context['person_ids'] = (from_p.pk, to_p.pk)
    return from_p, True


def _passage_context_fallback_target(
    rec,
    resolved_map,
    batch,
    user,
    passage_event_map=None,
    passage_person_map=None,
    passage_location_map=None,
    passage_rel_map=None,
    preferred_type=None,
    untracked_keys=None,
):
    """Resolves a fallback target entity from the same passage's committed or staged entities."""
    if not rec or not rec.passage_id:
        return None
    pid = rec.passage_id
    pref = _clean_str(preferred_type).lower()
    if pref == 'person':
        ordered_maps = (passage_person_map, passage_rel_map, passage_event_map, passage_location_map)
        ordered_types = ('person', 'relationship', 'event', 'location')
    elif pref == 'location':
        ordered_maps = (passage_location_map, passage_event_map, passage_person_map, passage_rel_map)
        ordered_types = ('location', 'event', 'person', 'relationship')
    elif pref == 'relationship':
        ordered_maps = (passage_rel_map, passage_person_map, passage_event_map, passage_location_map)
        ordered_types = ('relationship', 'person', 'event', 'location')
    else:
        ordered_maps = (passage_event_map, passage_person_map, passage_location_map, passage_rel_map)
        ordered_types = ('event', 'person', 'relationship', 'location')

    for pmap in ordered_maps:
        if pmap and pid in pmap and pmap[pid]:
            return pmap[pid]

    untracked_people = (untracked_keys or {}).get('person') or set()
    untracked_locs = (untracked_keys or {}).get('location') or set()

    # Inspect same-passage StagedRecords as a last resort
    p_recs = list(batch.records.filter(passage_id=pid).order_by('order', 'id'))
    for rt_pref in ordered_types:
        for cand in p_recs:
            if cand.record_type != rt_pref:
                continue
            if rt_pref in ('person', 'location') and not cand.track_as_record:
                continue
            cpl = cand.payload or {}
            if rt_pref == 'event':
                ename = _clean_str(cpl.get('title'), 255)
                if ename:
                    obj = _resolve_named_entity(TimelineEvent, ename, resolved_map, 'event')
                    if obj:
                        return obj
            elif rt_pref == 'person':
                pname = _clean_str(cpl.get('name'), 255)
                if pname and _normalize_person_name(pname) not in untracked_people:
                    obj = _resolve_named_entity(Person, pname, resolved_map, 'person')
                    if obj:
                        return obj
            elif rt_pref == 'relationship':
                from_p = _clean_str(cpl.get('from_person'), 255)
                if from_p and _normalize_person_name(from_p) not in untracked_people:
                    obj = _resolve_named_entity(Person, from_p, resolved_map, 'person')
                    if not obj:
                        obj = Person.objects.create(name=from_p, owner=user)
                        if batch.timeline_id:
                            obj.timelines.add(batch.timeline)
                        resolved_map['person'][_strip_accents_and_punct(from_p)] = obj
                    return obj
            elif rt_pref == 'location':
                lname = _clean_str(cpl.get('name'), 255)
                if lname and _normalize_location_name(lname) not in untracked_locs:
                    obj = _resolve_named_entity(Location, lname, resolved_map, 'location')
                    if obj:
                        return obj
    return None


def _resolve_target_entity(
    p,
    resolved_map,
    batch,
    user,
    untracked_keys=None,
    passage_event_map=None,
    passage_person_map=None,
    passage_location_map=None,
    passage_rel_map=None,
    rec=None,
):
    ttype = _clean_str(p.get('target_type')).lower() or 'event'
    tname = _clean_str(p.get('target_name'), 255)
    if tname == '?':
        tname = ''
    untracked_people = (untracked_keys or {}).get('person') or set()
    untracked_locs = (untracked_keys or {}).get('location') or set()

    if ttype == 'person':
        obj = _resolve_named_entity(Person, tname, resolved_map, 'person') if tname else None
        if obj:
            return obj
        if tname and _normalize_person_name(tname) in untracked_people:
            fb = _passage_context_fallback_target(
                rec, resolved_map, batch, user,
                passage_event_map=passage_event_map,
                passage_person_map=passage_person_map,
                passage_location_map=passage_location_map,
                passage_rel_map=passage_rel_map,
                preferred_type='person',
                untracked_keys=untracked_keys,
            )
            if fb:
                return fb
            return None
        if tname:
            obj = Person.objects.create(name=tname, owner=user)
            if batch.timeline_id:
                obj.timelines.add(batch.timeline)
            resolved_map['person'][_strip_accents_and_punct(tname)] = obj
            return obj
    elif ttype == 'location':
        obj = _resolve_named_entity(Location, tname, resolved_map, 'location') if tname else None
        if obj:
            return obj
        if tname and _normalize_location_name(tname) in untracked_locs:
            fb = _passage_context_fallback_target(
                rec, resolved_map, batch, user,
                passage_event_map=passage_event_map,
                passage_person_map=passage_person_map,
                passage_location_map=passage_location_map,
                passage_rel_map=passage_rel_map,
                preferred_type='location',
                untracked_keys=untracked_keys,
            )
            if fb:
                return fb
            return None
        if tname:
            obj = Location.objects.create(name=tname, owner=user)
            if batch.timeline_id:
                obj.timelines.add(batch.timeline)
            resolved_map['location'][_strip_accents_and_punct(tname)] = obj
            return obj
    elif ttype == 'relationship':
        if rec and getattr(rec, 'passage_id', None) and passage_rel_map and rec.passage_id in passage_rel_map:
            return passage_rel_map[rec.passage_id]
        if tname:
            lead_name = tname
            for sep in ('—', '->'):
                if sep in lead_name:
                    lead_name = lead_name.split(sep, 1)[0].strip()
                    break
            if lead_name and _normalize_person_name(lead_name) not in untracked_people:
                obj = _resolve_named_entity(Person, lead_name, resolved_map, 'person')
                if obj:
                    return obj
        return _passage_context_fallback_target(
            rec, resolved_map, batch, user,
            passage_event_map=passage_event_map,
            passage_person_map=passage_person_map,
            passage_location_map=passage_location_map,
            passage_rel_map=passage_rel_map,
            preferred_type='relationship',
            untracked_keys=untracked_keys,
        )
    else:
        obj = _resolve_named_entity(TimelineEvent, tname, resolved_map, 'event') if tname else None
        if obj:
            return obj
        if tname:
            obj = TimelineEvent.objects.create(title=tname, owner=user)
            if batch.timeline_id:
                obj.timelines.add(batch.timeline)
            resolved_map['event'][_strip_accents_and_punct(tname)] = obj
            return obj

    return _passage_context_fallback_target(
        rec, resolved_map, batch, user,
        passage_event_map=passage_event_map,
        passage_person_map=passage_person_map,
        passage_location_map=passage_location_map,
        passage_rel_map=passage_rel_map,
        preferred_type=ttype,
        untracked_keys=untracked_keys,
    )


def _commit_sourced_note(
    rec,
    batch,
    user,
    resolved_map,
    untracked_keys=None,
    passage_event_map=None,
    passage_person_map=None,
    passage_location_map=None,
    passage_rel_map=None,
):
    p = rec.payload or {}
    target = _resolve_target_entity(
        p, resolved_map, batch, user,
        untracked_keys=untracked_keys,
        passage_event_map=passage_event_map,
        passage_person_map=passage_person_map,
        passage_location_map=passage_location_map,
        passage_rel_map=passage_rel_map,
        rec=rec,
    )
    if not target:
        return None, False
    note_type = _clean_str(p.get('note_type')).lower() or 'fact'
    if note_type not in VALID_NOTE_TYPES:
        note_type = 'fact'
    text = _clean_str(p.get('text')) or (rec.verbatim_quote or '').strip()
    note, created = _get_or_create_deduped_sourced_note(
        target,
        source=batch.source,
        citation_detail=rec.citation_detail,
        text=text,
        note_type=note_type,
        label=_clean_str(p.get('label'), 100) or None,
        date_context=_clean_str(p.get('date_context'), 100) or None,
        owner=user,
        staged_passage=rec.passage,
        passage_meta=_build_passage_meta(rec, batch),
    )
    return note, created


def _attach_staged_disputes_from_meta(target, rec, batch, user):
    """Commits any `reconcile_meta.staged_disputes` entries via `_get_or_create_deduped_disputed_fact`."""
    if target is None or rec is None:
        return
    meta = rec.reconcile_meta or {}
    staged_disputes = meta.get('staged_disputes')
    if not isinstance(staged_disputes, list):
        return
    for item in staged_disputes:
        if not isinstance(item, dict):
            continue
        alt_val = _clean_str(item.get('alternative_value'))
        if not alt_val:
            continue
        fname = _clean_str(item.get('field_name'), 50)
        if not fname or fname not in VALID_DISPUTE_FIELDS:
            fname = 'other'
        _get_or_create_deduped_disputed_fact(
            target,
            field_name=fname,
            alternative_value=alt_val,
            source=batch.source,
            claim_label=_clean_str(item.get('claim_label'), 120) or 'Alternative Claim',
            citation_detail=rec.citation_detail,
            notes=_clean_str(item.get('notes'), 500) or _clean_str(rec.verbatim_quote, 300) or None,
            owner=user,
        )


def _get_or_create_deduped_disputed_fact(
    target,
    *,
    field_name,
    alternative_value,
    source,
    claim_label=None,
    citation_detail=None,
    notes=None,
    disputed_note=None,
    owner=None,
):
    """Creates a DisputedFact unless an identical claim from the same source already exists."""
    clean_alt = _clean_str(alternative_value)
    if not clean_alt or not target or not target.pk:
        return None, False
    ct = ContentType.objects.get_for_model(target.__class__)
    norm_alt = _normalize_note_whitespace(clean_alt).lower()
    for existing in DisputedFact.objects.filter(
        content_type=ct,
        object_id=target.pk,
        field_name=field_name,
        source=source,
    ).order_by('id'):
        if _normalize_note_whitespace(existing.alternative_value).lower() == norm_alt:
            if disputed_note is not None and existing.disputed_note_id is None:
                existing.disputed_note = disputed_note
                existing.save(update_fields=['disputed_note'])
            return existing, False
    df = DisputedFact.objects.create(
        content_type=ct,
        object_id=target.pk,
        field_name=field_name,
        claim_label=_clean_str(claim_label, 120) or None,
        disputed_note=disputed_note,
        alternative_value=clean_alt,
        source=source,
        citation_detail=normalize_citation_detail(citation_detail, max_len=255) or None,
        notes=_clean_str(notes) or None,
        owner=owner,
    )
    return df, True


def _commit_dispute(
    rec,
    batch,
    user,
    resolved_map,
    untracked_keys=None,
    passage_event_map=None,
    passage_person_map=None,
    passage_location_map=None,
    passage_rel_map=None,
    parent_info=None,
):
    p = rec.payload or {}
    target = None
    disputed_note = None
    claim_label = _clean_str(p.get('claim_label'), 120) or None
    notes = _clean_str(p.get('notes')) or None

    if parent_info:
        target = parent_info.get('target')
        if parent_info.get('mode') in ('note_only', 'sourced_note') and parent_info.get('note') is not None:
            disputed_note = parent_info['note']
        rel_summary = _clean_str(parent_info.get('summary'))
        if parent_info.get('mode') == 'relationship' and rel_summary:
            if not claim_label:
                claim_label = rel_summary[:120]
            if not notes:
                notes = rel_summary
            elif rel_summary.lower() not in notes.lower():
                notes = f"{rel_summary}\n{notes}"

    if not target:
        target = _resolve_target_entity(
            p, resolved_map, batch, user,
            untracked_keys=untracked_keys,
            passage_event_map=passage_event_map,
            passage_person_map=passage_person_map,
            passage_location_map=passage_location_map,
            passage_rel_map=passage_rel_map,
            rec=rec,
        )
    if not target:
        tname = _clean_str(p.get('target_name'), 255)
        ttype = _clean_str(p.get('target_type')).lower()
        untracked_people = (untracked_keys or {}).get('person') or set()
        untracked_locs = (untracked_keys or {}).get('location') or set()
        if (
            (ttype == 'person' and _normalize_person_name(tname) in untracked_people)
            or (ttype == 'location' and _normalize_location_name(tname) in untracked_locs)
        ):
            return None, False
        raise ValueError(f"Could not resolve target entity for staged dispute #{rec.id}.")
    field_name = _clean_str(p.get('field_name')).lower() or 'claim'
    if field_name not in VALID_DISPUTE_FIELDS:
        field_name = 'claim'
    _, created = _get_or_create_deduped_disputed_fact(
        target,
        field_name=field_name,
        alternative_value=p.get('alternative_value'),
        source=batch.source,
        claim_label=claim_label,
        citation_detail=rec.citation_detail,
        notes=notes,
        disputed_note=disputed_note,
        owner=user,
    )
    return target, created


def _enrich_existing_event(
    rec,
    batch,
    user,
    resolved_map,
    cal_cfg=None,
    untracked_keys=None,
    passage_event_map=None,
    passage_person_map=None,
    passage_location_map=None,
    passage_rel_map=None,
):
    """Attaches a staged event's quote/citation or dispute to an existing TimelineEvent without duplicating it."""
    p = rec.payload or {}
    meta = rec.reconcile_meta or {}
    ev = TimelineEvent.objects.filter(pk=rec.matched_entity_id).first()
    if not ev:
        raise LookupError(f"Matched event #{rec.matched_entity_id} no longer exists.")
    if not can_edit_entity(user, ev):
        raise PermissionError(f"No permission to edit matched event #{ev.id}.")

    before_snap = _snapshot_entity_for_merge('event', ev)
    if batch.timeline_id:
        ev.timelines.add(batch.timeline)

    target_for_annotation = ev
    explicit_ttype = _clean_str(meta.get('target_type') or p.get('target_type')).lower()
    if explicit_ttype in ('person', 'location', 'relationship'):
        resolved_target = _resolve_target_entity(
            {
                'target_type': explicit_ttype,
                'target_name': meta.get('target_name') or p.get('target_name') or '',
            },
            resolved_map,
            batch,
            user,
            untracked_keys=untracked_keys,
            passage_event_map=passage_event_map,
            passage_person_map=passage_person_map,
            passage_location_map=passage_location_map,
            passage_rel_map=passage_rel_map,
            rec=rec,
        )
        if resolved_target is not None:
            target_for_annotation = resolved_target

    enrich_as = _clean_str(meta.get('enrich_as')).lower() or 'sourced_note'
    note_created_inline = False
    handled_note_inline = False

    if enrich_as == 'dispute':
        field_name = _clean_str(meta.get('dispute_field')).lower()
        if field_name not in VALID_DISPUTE_FIELDS:
            field_name = 'start_date' if p.get('start_date') else 'claim'
        alt_val = _clean_str(meta.get('dispute_alternative_value')) or _clean_str(p.get('start_date')) or _clean_str(p.get('description')) or _clean_str(p.get('title'))
        _get_or_create_deduped_disputed_fact(
            target_for_annotation,
            field_name=field_name,
            alternative_value=alt_val,
            source=batch.source,
            claim_label=_clean_str(p.get('title'), 120) or 'Reconciled Alternative Account',
            citation_detail=rec.citation_detail,
            notes=_clean_str(meta.get('reason')) or _clean_str(p.get('description')) or None,
            owner=user,
        )
    else:
        _maybe_upgrade_event_dates(ev, p, cal_cfg, source=batch.source, citation_detail=rec.citation_detail)
        _fill_blank_event_locations(
            ev, p, batch, user, resolved_map, cal_cfg,
            untracked_locs=(untracked_keys or {}).get('location'),
        )
        if p.get('quote_snippets') and target_for_annotation is ev:
            snip_created = _attach_event_snippet_quote_notes(ev, rec, batch, user)
            note_created_inline = snip_created > 0
            handled_note_inline = True
        else:
            quote_text = (rec.verbatim_quote or '').strip()
            note_text = quote_text or _clean_str(p.get('description')) or _clean_str(p.get('title'))
            if note_text:
                _, note_created_inline = _get_or_create_deduped_sourced_note(
                    target_for_annotation,
                    source=batch.source,
                    citation_detail=rec.citation_detail,
                    text=note_text,
                    note_type='quote' if quote_text else 'fact',
                    label=_clean_str(p.get('title'), 100) or 'Reconciled Event Account',
                    date_context=_clean_str(p.get('start_date'), 100) or None,
                    owner=user,
                    staged_passage=rec.passage,
                    passage_meta=_build_passage_meta(rec, batch),
                )
                handled_note_inline = True

    _attach_citation(ev, 'description', batch.source, rec.citation_detail)
    _record_staging_merge_audit_log('event', ev, rec, batch, user, before_snap)
    title = _clean_str(p.get('title'), 255)
    if title:
        resolved_map['event'][_strip_accents_and_punct(title)] = ev
    resolved_map['event'][_strip_accents_and_punct(ev.title)] = ev
    return ev, note_created_inline, handled_note_inline


def _sort_location_records_parent_first(location_records):
    """Topologically orders staged location records so referenced parents commit before children."""
    if len(location_records) <= 1:
        return list(location_records)

    by_id = {rec.id: rec for rec in location_records}
    uid_to_rec_id = {}
    name_to_rec_id = {}
    for rec in sorted(location_records, key=lambda r: r.id):
        p = rec.payload or {}
        exp_uid = _clean_str(p.get('export_uid'), 120)
        if exp_uid:
            uid_to_rec_id.setdefault(exp_uid, rec.id)
        raw_name = _clean_str(p.get('name'), 255)
        keys = set()
        if raw_name:
            keys.add(_strip_accents_and_punct(raw_name))
            if '>' in raw_name:
                keys.add(_strip_accents_and_punct(raw_name.split('>')[-1].strip()))
        for raw_al in (p.get('aliases') or []):
            al_str, _, _ = _unpack_staged_alias(raw_al)
            if al_str and _classify_staged_alias(al_str, raw_name, 'location') != 'drop_bare':
                keys.add(_strip_accents_and_punct(al_str))
        keys.discard('')
        for k in keys:
            name_to_rec_id.setdefault(k, rec.id)

    children_of = {rec.id: [] for rec in location_records}
    in_degree = {rec.id: 0 for rec in location_records}

    for rec in location_records:
        p = rec.payload or {}
        parent_uid = _clean_str(p.get('parent_export_uid'), 120)
        parent_name = _infer_parent_location_name(p.get('name'), p.get('parent_location')) or ''
        parent_rec_id = uid_to_rec_id.get(parent_uid) if parent_uid else None
        if not parent_rec_id and parent_name:
            p_keys = [_strip_accents_and_punct(parent_name)]
            if '>' in parent_name:
                p_keys.append(_strip_accents_and_punct(parent_name.split('>')[-1].strip()))
            elif ',' in parent_name:
                p_keys.append(_strip_accents_and_punct(parent_name.split(',')[0].strip()))
            for pk in p_keys:
                if pk and pk in name_to_rec_id:
                    parent_rec_id = name_to_rec_id[pk]
                    break
        if parent_rec_id and parent_rec_id != rec.id:
            children_of[parent_rec_id].append(rec.id)
            in_degree[rec.id] += 1

    ready = sorted(rid for rid, deg in in_degree.items() if deg == 0)
    ordered = []
    seen = set()
    while ready:
        rid = ready.pop(0)
        seen.add(rid)
        ordered.append(by_id[rid])
        for child_id in children_of[rid]:
            in_degree[child_id] -= 1
            if in_degree[child_id] == 0:
                ready.append(child_id)
                ready.sort()

    if len(ordered) < len(location_records):
        for rec in sorted(location_records, key=lambda r: r.id):
            if rec.id not in seen:
                ordered.append(rec)
    return ordered


def _resolve_or_create_parent_location(
    parent_name=None,
    parent_id=None,
    *,
    batch=None,
    user=None,
    resolved_map=None,
    cal_cfg=None,
    exclude_loc_id=None,
    parent_export_uid=None,
    untracked_locs=None,
    batch_uncommitted_entities=None,
    committed_locations=None,
    promotion_stats=None,
    _visiting=None,
    _visiting_names=None,
):
    """
    Resolves a parent Location from DB/resolved_map, promotes a matching staged record,
    or creates the parent Location cleanly when a known parent jurisdiction is absent.
    """
    parent_loc = _resolve_parent_location(
        parent_name=parent_name,
        parent_id=parent_id,
        resolved_map=resolved_map,
        exclude_loc_id=exclude_loc_id,
        parent_export_uid=parent_export_uid,
    )
    if parent_loc is not None:
        return parent_loc

    clean_parent = _clean_str(parent_name, 255)
    if not clean_parent or user is None:
        return None
    norm_parent = _normalize_location_name(clean_parent)
    if norm_parent in (untracked_locs or set()):
        return None

    strip_key = _strip_accents_and_punct(clean_parent)
    if not strip_key:
        return None

    uncommitted_locs = (batch_uncommitted_entities or {}).get('location') or {}
    if strip_key in uncommitted_locs or norm_parent in uncommitted_locs:
        promoted = _resolve_or_promote_location(
            clean_parent,
            batch,
            user,
            resolved_map,
            cal_cfg,
            untracked_locs=untracked_locs,
            batch_uncommitted_entities=batch_uncommitted_entities,
            committed_locations=committed_locations,
            promotion_stats=promotion_stats,
            _visiting=_visiting,
        )
        if promoted is not None and promoted.pk != exclude_loc_id:
            return promoted

    visiting_names = _visiting_names if _visiting_names is not None else set()
    if strip_key in visiting_names:
        return None
    visiting_names.add(strip_key)

    parent_loc = Location.objects.create(name=clean_parent, owner=user)
    if batch is not None and getattr(batch, 'timeline_id', None):
        parent_loc.timelines.add(batch.timeline)
    if resolved_map is not None:
        resolved_map.setdefault('location', {})[strip_key] = parent_loc

    grandparent_name = _infer_parent_location_name(clean_parent)
    if grandparent_name:
        grandparent_loc = _resolve_or_create_parent_location(
            parent_name=grandparent_name,
            batch=batch,
            user=user,
            resolved_map=resolved_map,
            cal_cfg=cal_cfg,
            exclude_loc_id=parent_loc.pk,
            untracked_locs=untracked_locs,
            batch_uncommitted_entities=batch_uncommitted_entities,
            committed_locations=committed_locations,
            promotion_stats=promotion_stats,
            _visiting=_visiting,
            _visiting_names=visiting_names,
        )
        if grandparent_loc:
            _assign_location_parent(parent_loc, grandparent_loc, overwrite=False)

    return parent_loc if parent_loc.pk != exclude_loc_id else None


def _run_location_parent_pass(
    committed_locations,
    resolved_map,
    *,
    batch=None,
    user=None,
    cal_cfg=None,
    untracked_locs=None,
    batch_uncommitted_entities=None,
    promotion_stats=None,
):
    for loc_obj, loc_rec in committed_locations:
        lp = loc_rec.payload or {}
        lmeta = loc_rec.reconcile_meta or {}
        apply_enrich = bool(lmeta.get('apply_enrichment', True))
        if loc_obj.parent_id is not None and not (apply_enrich and lmeta.get('overwrite_parent')):
            continue
        eff_parent_name = _infer_parent_location_name(lp.get('name') or loc_obj.name, lp.get('parent_location'))
        if eff_parent_name or lp.get('parent_export_uid') or (apply_enrich and lmeta.get('parent_location_id')):
            if user is not None:
                parent_loc = _resolve_or_create_parent_location(
                    parent_name=eff_parent_name,
                    parent_id=lmeta.get('parent_location_id') if apply_enrich else None,
                    batch=batch,
                    user=user,
                    resolved_map=resolved_map,
                    cal_cfg=cal_cfg,
                    exclude_loc_id=loc_obj.pk,
                    parent_export_uid=lp.get('parent_export_uid'),
                    untracked_locs=untracked_locs,
                    batch_uncommitted_entities=batch_uncommitted_entities,
                    committed_locations=committed_locations,
                    promotion_stats=promotion_stats,
                )
            else:
                parent_loc = _resolve_parent_location(
                    parent_name=eff_parent_name,
                    parent_id=lmeta.get('parent_location_id') if apply_enrich else None,
                    resolved_map=resolved_map,
                    exclude_loc_id=loc_obj.pk,
                    parent_export_uid=lp.get('parent_export_uid'),
                )
            _assign_location_parent(
                loc_obj,
                parent_loc,
                overwrite=bool(apply_enrich and lmeta.get('overwrite_parent')),
            )


def commit_batch(batch, user, record_ids=None):
    """
    Atomically commits checked/approved StagedRecord rows in `batch`, coalescing
    repeated entities, respecting `track_as_record`, recording MergeAuditLog
    snapshots on matched merges, routing conflicts to DisputedFact, deduplicating
    SourcedNotes, and binding all committed entities to `batch.timeline`.
    """
    if not _can_access_batch(user, batch):
        raise PermissionError("You do not have permission to commit this staging batch.")
    if batch.timeline_id and not can_edit_timeline(user, batch.timeline):
        raise PermissionError("You do not have permission to commit into this timeline.")

    cal_cfg = (batch.timeline.calendar_config or None) if batch.timeline_id and batch.timeline else None

    with transaction.atomic():
        if record_ids is not None:
            clean_ids = [int(rid) for rid in record_ids]
            raw_approved = list(
                batch.records.select_related('passage')
                .filter(id__in=clean_ids)
                .exclude(review_status='committed')
            )
        else:
            raw_approved = [
                r for r in batch.records.select_related('passage').filter(review_status='approved')
                if r.passage_id is None or r.passage.included
            ]

        if raw_approved and batch.source_id is None and (batch.source_meta or {}).get('title'):
            auto_src = _resolve_source_from_meta(user, batch.source_meta, create_if_missing=True)
            if auto_src:
                batch.source = auto_src
                batch.save(update_fields=['source', 'updated_at'])

        loc_records = _sort_location_records_parent_first(
            [r for r in raw_approved if r.record_type == 'location']
        )
        person_records = sorted(
            [r for r in raw_approved if r.record_type == 'person'],
            key=lambda r: (r.order, r.id),
        )
        other_records = sorted(
            [r for r in raw_approved if r.record_type not in ('location', 'person')],
            key=lambda r: (_RECORD_ORDER.get(r.record_type, 99), r.order, r.id),
        )

        resolved_map = {'person': {}, 'location': {}, 'location_uid': {}, 'event': {}}
        untracked_keys = {'person': set(), 'location': set()}
        passage_event_map = {}
        passage_person_map = {}
        passage_location_map = {}
        passage_rel_map = {}
        committed_parent_info = {}
        committed_record_ids = set()
        all_batch_records = list(batch.records.all())
        nested_parent_map, _ = _build_passage_nesting_map(all_batch_records)
        passage_event_has_snippets = set()
        created_count = 0
        enriched_count = 0
        notes_attached = 0
        committed_locations = []
        committed_events = []
        batch_event_quote_participants = []
        deferred_untracked_recs = []

        for prev_ev_rec in batch.records.filter(review_status='committed', record_type='event').exclude(matched_entity_id__isnull=True):
            eq = _normalize_note_whitespace(prev_ev_rec.verbatim_quote)
            if eq:
                ed = _normalize_note_whitespace(prev_ev_rec.citation_detail)
                pids = set(
                    EventParticipant.objects.filter(event_id=prev_ev_rec.matched_entity_id).values_list('person_id', flat=True)
                )
                if pids:
                    batch_event_quote_participants.append((eq, ed, pids))

        # 1. Commit coalesced Locations (parent-first)
        loc_groups = {}
        loc_group_order = []
        for rec in loc_records:
            gkey = rec.coalesce_key or f"loc:{rec.id}"
            if gkey not in loc_groups:
                loc_groups[gkey] = []
                loc_group_order.append(gkey)
            loc_groups[gkey].append(rec)

        for gkey in loc_group_order:
            group = loc_groups[gkey]
            effective_track = any(r.track_as_record for r in group)
            if not effective_track:
                for r_item in group:
                    lname = _clean_str((r_item.payload or {}).get('name'), 255)
                    if lname:
                        untracked_keys['location'].add(_normalize_location_name(lname))
                    committed_record_ids.add(r_item.id)
                    deferred_untracked_recs.append(r_item)
                continue
            primary = next((r for r in group if r.matched_entity_id), group[0])
            extras = [r for r in group if r is not primary]
            target, is_new = _commit_location(primary, batch, user, resolved_map, cal_cfg, extra_records=extras)
            committed_locations.append((target, primary))
            if is_new:
                created_count += 1
            else:
                enriched_count += 1
            for r_item in group:
                if r_item.passage_id:
                    passage_location_map.setdefault(r_item.passage_id, target)
                r_item.matched_entity_id = target.pk
                if r_item.review_status == 'approved' and (r_item.verbatim_quote or '').strip():
                    _, note_created = _attach_verbatim_quote_note(target, r_item, batch, user)
                    if note_created:
                        notes_attached += 1
                r_item.review_status = 'committed'
                r_item.save(update_fields=['review_status', 'matched_entity_id'])
                committed_record_ids.add(r_item.id)

        # 2. Commit coalesced Persons
        person_groups = {}
        person_group_order = []
        for rec in person_records:
            gkey = rec.coalesce_key or f"per:{rec.id}"
            if gkey not in person_groups:
                person_groups[gkey] = []
                person_group_order.append(gkey)
            person_groups[gkey].append(rec)

        for gkey in person_group_order:
            group = person_groups[gkey]
            effective_track = any(r.track_as_record for r in group)
            if not effective_track:
                for r_item in group:
                    pname = _clean_str((r_item.payload or {}).get('name'), 255)
                    if pname:
                        untracked_keys['person'].add(_normalize_person_name(pname))
                    committed_record_ids.add(r_item.id)
                    deferred_untracked_recs.append(r_item)
                continue
            primary = next((r for r in group if r.matched_entity_id), group[0])
            extras = [r for r in group if r is not primary]
            target, is_new = _commit_person(primary, batch, user, resolved_map, cal_cfg, extra_records=extras)
            if is_new:
                created_count += 1
            else:
                enriched_count += 1
            for r_item in group:
                if r_item.passage_id:
                    passage_person_map.setdefault(r_item.passage_id, target)
                r_item.matched_entity_id = target.pk
                if r_item.review_status == 'approved' and (r_item.verbatim_quote or '').strip():
                    _, note_created = _attach_verbatim_quote_note(target, r_item, batch, user)
                    if note_created:
                        notes_attached += 1
                r_item.review_status = 'committed'
                r_item.save(update_fields=['review_status', 'matched_entity_id'])
                committed_record_ids.add(r_item.id)

        # Build lookup of unselected (pending/rejected) person & location records in the same batch
        batch_uncommitted_entities = {'location': {}, 'location_uid': {}, 'person': {}}
        promotion_stats = {'committed': 0, 'created': 0, 'enriched': 0, 'notes_attached': 0}
        approved_id_set = {r.id for r in raw_approved}
        remaining_entity_recs = (
            batch.records.select_related('passage')
            .filter(record_type__in=('location', 'person'), review_status__in=('pending', 'rejected'))
            .exclude(id__in=approved_id_set)
            .order_by('order', 'id')
        )
        for u_rec in remaining_entity_recs:
            up = u_rec.payload or {}
            uname = _clean_str(up.get('name'), 255)
            if not uname:
                continue
            if not u_rec.track_as_record:
                if u_rec.record_type == 'location':
                    norm_u = _normalize_location_name(uname)
                    if _strip_accents_and_punct(uname) not in resolved_map['location']:
                        untracked_keys['location'].add(norm_u)
                else:
                    norm_u = _normalize_person_name(uname)
                    if _strip_accents_and_punct(uname) not in resolved_map['person']:
                        untracked_keys['person'].add(norm_u)
                continue
            if u_rec.record_type == 'location':
                skey = _strip_accents_and_punct(uname)
                nkey = _normalize_location_name(uname)
                if skey:
                    batch_uncommitted_entities['location'].setdefault(skey, u_rec)
                if nkey:
                    batch_uncommitted_entities['location'].setdefault(nkey, u_rec)
                exp_uid = _clean_str(up.get('export_uid'), 120)
                if exp_uid:
                    batch_uncommitted_entities['location_uid'].setdefault(exp_uid, u_rec)
            else:
                skey = _strip_accents_and_punct(uname)
                nkey = _normalize_person_name(uname)
                if skey:
                    batch_uncommitted_entities['person'].setdefault(skey, u_rec)
                if nkey:
                    batch_uncommitted_entities['person'].setdefault(nkey, u_rec)

        if committed_locations:
            _run_location_parent_pass(
                committed_locations,
                resolved_map,
                batch=batch,
                user=user,
                cal_cfg=cal_cfg,
                untracked_locs=untracked_keys['location'],
                batch_uncommitted_entities=batch_uncommitted_entities,
                promotion_stats=promotion_stats,
            )

        # 3. Commit Events, Relationships, SourcedNotes, Disputes
        for rec in other_records:
            skip_auto_quote_note = False
            target = None
            is_new = False
            if rec.record_type == 'event':
                rec_action = (rec.reconcile_meta or {}).get('action')
                if rec_action == 'enrich_existing_event' and rec.matched_entity_id:
                    target, note_created_inline, handled_inline = _enrich_existing_event(
                        rec,
                        batch,
                        user,
                        resolved_map,
                        cal_cfg=cal_cfg,
                        untracked_keys=untracked_keys,
                        passage_event_map=passage_event_map,
                        passage_person_map=passage_person_map,
                        passage_location_map=passage_location_map,
                        passage_rel_map=passage_rel_map,
                    )
                    is_new = False
                    if note_created_inline:
                        notes_attached += 1
                    if handled_inline:
                        skip_auto_quote_note = True
                else:
                    target, is_new = _commit_event(
                        rec,
                        batch,
                        user,
                        resolved_map,
                        cal_cfg,
                        untracked_keys=untracked_keys,
                        batch_uncommitted_entities=batch_uncommitted_entities,
                        committed_locations=committed_locations,
                        promotion_stats=promotion_stats,
                    )
                    notes_attached += _attach_event_snippet_quote_notes(target, rec, batch, user)
                    skip_auto_quote_note = True
                rec.matched_entity_id = target.pk
                committed_events.append((target, rec))
                if rec.passage_id:
                    passage_event_map.setdefault(rec.passage_id, target)
                    if isinstance((rec.payload or {}).get('quote_snippets'), list) and len((rec.payload or {}).get('quote_snippets')) > 0:
                        passage_event_has_snippets.add(rec.passage_id)
                ev_q = _normalize_note_whitespace(rec.verbatim_quote)
                if ev_q:
                    ev_d = _normalize_note_whitespace(rec.citation_detail)
                    part_ids = set(EventParticipant.objects.filter(event=target).values_list('person_id', flat=True))
                    for part in ((rec.payload or {}).get('participants') or []):
                        pname = _clean_str(part.get('name') if isinstance(part, dict) else part, 255)
                        pobj = resolved_map.get('person', {}).get(_strip_accents_and_punct(pname)) if pname else None
                        if pobj and pobj.pk:
                            part_ids.add(pobj.pk)
                    if part_ids:
                        batch_event_quote_participants.append((ev_q, ev_d, part_ids))
            elif rec.record_type == 'relationship':
                rel_ctx = {}
                target, is_new = _commit_relationship(
                    rec,
                    batch,
                    user,
                    resolved_map,
                    cal_cfg,
                    rel_context=rel_ctx,
                    untracked_keys=untracked_keys,
                    batch_uncommitted_entities=batch_uncommitted_entities,
                    promotion_stats=promotion_stats,
                )
                r_pl = rec.payload or {}
                from_p_name = _clean_str(r_pl.get('from_person'), 255)
                to_p_name = _clean_str(r_pl.get('to_person'), 255)
                rel_type_val = _clean_str(r_pl.get('relationship_type')) or 'associate'
                rel_summary = f"Relationship: {from_p_name} —[{rel_type_val}]→ {to_p_name}" if (from_p_name and to_p_name) else ''
                if target is not None and rec.passage_id:
                    passage_rel_map.setdefault(rec.passage_id, target)
                    passage_person_map.setdefault(rec.passage_id, target)
                committed_parent_info[rec.id] = {
                    'type': 'relationship',
                    'mode': rel_ctx.get('mode') or ('relationship' if rec.track_as_record else 'note_only'),
                    'target': rel_ctx.get('from_person') or target,
                    'note': rel_ctx.get('note'),
                    'summary': rel_summary,
                }
                if rel_ctx.get('mode') == 'note_only':
                    skip_auto_quote_note = True
                    if is_new:
                        notes_attached += 1
                        is_new = False
                rel_pids = rel_ctx.get('person_ids')
                rel_q = _normalize_note_whitespace(rec.verbatim_quote)
                rel_d = _normalize_note_whitespace(rec.citation_detail)
                if rel_q and rel_pids and len(rel_pids) == 2 and rel_pids[1] is not None:
                    from_pid, to_pid = rel_pids
                    if any(
                        eq == rel_q and ed == rel_d and from_pid in pids and to_pid in pids
                        for eq, ed, pids in batch_event_quote_participants
                    ):
                        skip_auto_quote_note = True
            elif rec.record_type == 'sourced_note':
                parent_rec = nested_parent_map.get(rec.id)
                if parent_rec and parent_rec.id not in committed_record_ids and parent_rec.review_status != 'committed':
                    if rec.review_status != 'rejected':
                        rec.review_status = 'rejected'
                        rec.save(update_fields=['review_status'])
                    continue
                target, is_new = _commit_sourced_note(
                    rec, batch, user, resolved_map,
                    untracked_keys=untracked_keys,
                    passage_event_map=passage_event_map,
                    passage_person_map=passage_person_map,
                    passage_location_map=passage_location_map,
                    passage_rel_map=passage_rel_map,
                )
                if target is not None:
                    committed_parent_info[rec.id] = {
                        'type': 'sourced_note',
                        'mode': 'sourced_note',
                        'target': target.content_object,
                        'note': target,
                        'summary': '',
                    }
                    committed_record_ids.add(rec.id)
            else:  # dispute
                parent_rec = nested_parent_map.get(rec.id)
                if parent_rec and parent_rec.id not in committed_record_ids and parent_rec.review_status != 'committed':
                    if rec.review_status != 'rejected':
                        rec.review_status = 'rejected'
                        rec.save(update_fields=['review_status'])
                    continue
                p_info = committed_parent_info.get(parent_rec.id) if parent_rec else None
                target, is_new = _commit_dispute(
                    rec, batch, user, resolved_map,
                    untracked_keys=untracked_keys,
                    passage_event_map=passage_event_map,
                    passage_person_map=passage_person_map,
                    passage_location_map=passage_location_map,
                    passage_rel_map=passage_rel_map,
                    parent_info=p_info,
                )

            if is_new:
                created_count += 1
            elif target is not None:
                enriched_count += 1

            if target is not None and not skip_auto_quote_note and rec.record_type != 'sourced_note' and (rec.verbatim_quote or '').strip():
                _, note_created = _attach_verbatim_quote_note(target, rec, batch, user)
                if note_created:
                    notes_attached += 1

            committed_record_ids.add(rec.id)
            rec.review_status = 'committed'
            rec.save(update_fields=['review_status', 'matched_entity_id'])

        for ev_obj, ev_rec in committed_events:
            if ev_obj.parent_id is None:
                p_ev = _resolve_event_parent(ev_rec.payload or {}, resolved_map, user)
                if p_ev is not None:
                    _assign_event_parent(ev_obj, p_ev)

        if promotion_stats['committed'] > 0:
            created_count += promotion_stats['created']
            enriched_count += promotion_stats['enriched']
            notes_attached += promotion_stats['notes_attached']
            if committed_locations:
                _run_location_parent_pass(
                    committed_locations,
                    resolved_map,
                    batch=batch,
                    user=user,
                    cal_cfg=cal_cfg,
                    untracked_locs=untracked_keys['location'],
                    batch_uncommitted_entities=batch_uncommitted_entities,
                    promotion_stats=promotion_stats,
                )

        # 4. Finalize untracked person/location records (keep text in passage event notes if available, no standalone record)
        for u_rec in deferred_untracked_recs:
            if u_rec.passage_id and u_rec.passage_id in passage_event_map and u_rec.passage_id not in passage_event_has_snippets:
                ev_target = passage_event_map[u_rec.passage_id]
                if (u_rec.verbatim_quote or '').strip():
                    _, note_created = _attach_verbatim_quote_note(ev_target, u_rec, batch, user)
                    if note_created:
                        notes_attached += 1
            u_rec.review_status = 'committed'
            u_rec.matched_entity_id = None
            u_rec.save(update_fields=['review_status', 'matched_entity_id'])

        remaining_open = batch.records.filter(review_status__in=['pending', 'approved']).count()
        batch.status = 'committed' if remaining_open == 0 else 'draft'
        batch.save(update_fields=['status', 'updated_at'])

        rejected_count = batch.records.filter(review_status='rejected').count()
        pending_count = batch.records.filter(review_status='pending').count()
        skipped_count = pending_count + rejected_count

    if raw_approved or promotion_stats['committed'] > 0:
        cache.clear()

    return {
        'committed_count': len(raw_approved) + promotion_stats['committed'],
        'created': created_count,
        'enriched': enriched_count,
        'sourced_notes_attached': notes_attached,
        'skipped_count': skipped_count,
        'rejected_count': rejected_count,
        'pending_count': pending_count,
        'batch_status': batch.status,
    }


def _strip_json_fences(raw_text):
    text = (raw_text or '').strip()
    m = _CODE_FENCE_RE.match(text)
    if m:
        return m.group(1).strip()
    return text


def _normalize_gemini_model(model=None):
    clean_model = (model or '').strip()
    if not clean_model:
        clean_model = (
            getattr(settings, 'GEMINI_MODEL', '') or os.environ.get('GEMINI_MODEL', '') or DEFAULT_GEMINI_MODEL
        ).strip()
    clean_model = _DEPRECATED_GEMINI_MODEL_MAP.get(clean_model.lower(), clean_model)
    if not _GEMINI_MODEL_RE.fullmatch(clean_model):
        raise ValueError("Invalid Gemini model identifier.")
    return clean_model


def _resolve_llm_credentials(api_key=None, model=None):
    clean_key = (api_key or '').strip()
    if not clean_key:
        clean_key = (
            getattr(settings, 'GEMINI_API_KEY', '') or os.environ.get('GEMINI_API_KEY', '')
        ).strip()
    if not clean_key:
        raise ValueError(
            "No Gemini API key configured. Enter your Google AI Studio API key in the "
            "AI Semantic Review settings (or set GEMINI_API_KEY on the server) to run AI Semantic Review."
        )

    clean_model = _normalize_gemini_model(model)
    return clean_key, clean_model


_GEMINI_PRICING_PER_1M = {
    'gemini-3.5-flash-lite': (0.30, 2.50),
    'gemini-3.8-flash': (0.75, 3.75),
    'gemini-4-hydrogen': (0.75, 3.75),
    'gemini-2.5-flash-lite': (0.10, 0.40),
    'gemini-2.5-flash': (0.30, 2.50),
    'gemini-2.5-pro': (1.25, 10.00),
    'gemini-2.0-flash': (0.10, 0.40),
    'gemini-1.5-flash': (0.075, 0.30),
    'gemini-1.5-pro': (1.25, 5.00),
    'hydrogen': (0.75, 3.75),
}
_DEFAULT_GEMINI_RATES = (0.30, 2.50)


def estimate_gemini_usage(model, usage_metadata):
    """Computes token counts and estimated USD cost from Gemini usageMetadata."""
    meta = usage_metadata if isinstance(usage_metadata, dict) else {}
    in_tok = int(meta.get('promptTokenCount') or 0)
    out_tok = int(meta.get('candidatesTokenCount') or 0)
    think_tok = int(meta.get('thoughtsTokenCount') or 0)
    total_tok = int(meta.get('totalTokenCount') or (in_tok + out_tok + think_tok))

    model_l = (model or '').strip().lower()
    rates = _GEMINI_PRICING_PER_1M.get(model_l)
    if rates is None:
        best_prefix = ''
        for prefix, pair in _GEMINI_PRICING_PER_1M.items():
            if model_l.startswith(prefix) and len(prefix) > len(best_prefix):
                best_prefix = prefix
                rates = pair
    in_rate, out_rate = rates or _DEFAULT_GEMINI_RATES
    cost = (in_tok / 1_000_000.0) * in_rate + ((out_tok + think_tok) / 1_000_000.0) * out_rate
    return {
        'model': model,
        'input_tokens': in_tok,
        'output_tokens': out_tok,
        'thinking_tokens': think_tok,
        'total_tokens': total_tok,
        'estimated_cost_usd': round(cost, 6),
    }


def _call_gemini_json(api_key, model, system_prompt, user_text, timeout=60):
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "systemInstruction": {
            "parts": [{"text": system_prompt}],
        },
        "contents": [
            {
                "role": "user",
                "parts": [{"text": user_text}],
            }
        ],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1,
        },
    }

    try:
        resp = requests.post(
            endpoint,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            json=body,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to reach Gemini API: {exc.__class__.__name__}") from exc

    if resp.status_code != 200:
        err_msg = f"Gemini API returned HTTP {resp.status_code}"
        try:
            err_json = resp.json()
            api_err = (err_json.get('error') or {}).get('message')
            if api_err:
                err_msg = f"{err_msg}: {api_err}"
        except Exception:
            pass
        raise RuntimeError(err_msg)

    try:
        resp_data = resp.json()
        candidates = resp_data.get('candidates') or []
        parts = ((candidates[0].get('content') or {}).get('parts') or []) if candidates else []
        raw_text = ''.join(part.get('text', '') for part in parts if isinstance(part, dict))
    except Exception as exc:
        raise RuntimeError("Unexpected response structure from Gemini API.") from exc

    if not raw_text.strip():
        raise RuntimeError("Gemini API returned an empty response.")

    try:
        parsed = json.loads(_strip_json_fences(raw_text))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Gemini returned invalid JSON: {exc.msg}") from exc

    usage = estimate_gemini_usage(model, resp_data.get('usageMetadata'))
    return parsed, usage


STAGING_RECONCILE_PROMPT = """You are a careful historical semantic review assistant for TimeWrit.
Given a JSON object containing `staged_records` and existing canonical records (`existing_people`, `existing_locations`, `existing_events`, and optionally `existing_relationships` / `existing_sourced_notes`), perform semantic checks on EVERY item in `staged_records` and return structured JSON recommendations:
- Potential alias/duplicate merges against existing DB records
- Conflicting dates, locations, or claims (`DisputedFact` candidates via `enrich_existing_event` with `enrich_as: "dispute"`)
- `is_inferred` verification (`recommended_is_inferred`: boolean when an assertion is speculative/computed or directly stated)
- Missing `parent_location_id` or `timeline_suggestions`

ACTIONS:
1. "link_existing": Use for `person` or `location` staged records (with `track_as_record: true`) that refer to an existing canonical person/location ID in `existing_people` / `existing_locations` (maiden/married names, nicknames, abbreviations, or disambiguated entries). Set `target_id` to the matched canonical ID.
   - IMPORTANT: If a staged record has `track_as_record: false` ("Text / Notes Only"), do NOT propose `link_existing` and keep `target_id: null`; use `create_new` (or `skip_duplicate` if already captured) and mention in `reason` if you recommend promoting it to a tracked record.
   - Canonical Enrichment: If the matched canonical record lists `missing_fields` (currently blank/null) and the staged record supplies verified values for any of those fields, include them in `enrich_fields` (ONLY for fields in `missing_fields`).
   - Alias Proposals: Include genuine alternative names in `add_aliases` (never bare single given names/surnames unless explicitly a moniker, and never one-off misspellings).
   - Venue Hierarchy: If a `location` record is a specific venue inside an existing canonical municipality in `existing_locations`, set `parent_location_id` to that municipality's ID.
2. "enrich_existing_event": Use for `event` staged records describing an event already in `existing_events`. Recommend attaching as `sourced_note` (`enrich_as: "sourced_note"`) or, if the staged date/location/claim conflicts with the canonical event, as `dispute` (`enrich_as: "dispute"`, plus `dispute_field` and `dispute_alternative_value`).
3. "upgrade_relationship": Use for `relationship` staged records matching an existing `id` in `existing_relationships` (checking bidirectionally for symmetric types) where the staged source provides a more specific `relationship_type` or fills missing `start_date`/`end_date`/`notes`.
4. "skip_duplicate": Use for `relationship` or `sourced_note` staged records already represented in `existing_relationships` or `existing_sourced_notes`.
5. "create_new": Use when the staged record is genuinely new. Optionally provide `suggested_name` or `parent_location_id`.

OUTPUT FORMAT (return ONLY valid JSON, no markdown fences):
{
  "timeline_suggestions": ["Optional short suggestion about target timeline scope"],
  "recommendations": [
    {
      "record_id": 123,
      "reconcile_action": "link_existing | enrich_existing_event | upgrade_relationship | skip_duplicate | create_new",
      "target_id": 45,
      "enrich_as": "sourced_note | dispute",
      "dispute_field": "start_date",
      "dispute_alternative_value": "1881-10-27",
      "enrich_fields": {"birth_date": "1855-01-01"},
      "add_aliases": ["Alternative Name"],
      "parent_location_id": null,
      "upgraded_relationship_type": null,
      "suggested_name": null,
      "recommended_is_inferred": null,
      "confidence": 0.92,
      "reason": "Short 1-sentence rationale."
    }
  ]
}
"""


def _build_reconcile_context(batch, user, uncommitted_records):
    cal_cfg = (batch.timeline.calendar_config or None) if batch.timeline_id and batch.timeline else None

    staged_out = []
    staged_jdns = []
    has_relationship = False
    has_sourced_note = False

    for rec in uncommitted_records:
        p = rec.payload or {}
        if rec.record_type == 'relationship':
            has_relationship = True
        elif rec.record_type == 'sourced_note':
            has_sourced_note = True
        for dk in ('start_date', 'end_date', 'birth_date', 'death_date'):
            raw_d = p.get(dk)
            if raw_d:
                jdn, _ = parse_historical_date(raw_d, calendar_config=cal_cfg)
                if jdn is not None:
                    staged_jdns.append(jdn)
        staged_out.append({
            'id': rec.id,
            'record_type': rec.record_type,
            'payload': p,
            'verbatim_quote': _clean_str(rec.verbatim_quote, 300),
            'citation_detail': _clean_str(rec.citation_detail, 120),
            'is_inferred': bool(rec.is_inferred),
            'track_as_record': bool(rec.track_as_record),
            'current_matched_entity_id': rec.matched_entity_id,
        })

    min_jdn = (min(staged_jdns) - 3653) if staged_jdns else None
    max_jdn = (max(staged_jdns) + 3653) if staged_jdns else None

    scoped_tl_ids = None
    if batch.timeline_id:
        scoped_tl_ids = get_ancestor_timeline_ids([batch.timeline_id]) | get_descendant_timeline_ids([batch.timeline_id])
        if not is_global_researcher(user):
            editable_tl_ids = get_editable_timeline_ids(user)
            scoped_tl_ids = (scoped_tl_ids & editable_tl_ids) | {batch.timeline_id}

    events_qs = TimelineEvent.objects.select_related('location').prefetch_related('participants__person').order_by('id')
    if scoped_tl_ids is not None:
        events_qs = events_qs.filter(timelines__id__in=scoped_tl_ids).distinct()
    elif not is_global_researcher(user):
        editable_tl_ids = get_editable_timeline_ids(user)
        events_qs = events_qs.filter(Q(owner=user) | Q(timelines__id__in=editable_tl_ids)).distinct()

    all_events = list(events_qs)
    overlapping_events = []
    other_events = []
    for ev in all_events:
        s_jdn = ev.get_historical_jdn('start_date')
        e_jdn = ev.get_historical_jdn('end_date') or s_jdn
        if min_jdn is not None and max_jdn is not None and s_jdn is not None:
            if e_jdn >= min_jdn and s_jdn <= max_jdn:
                overlapping_events.append(ev)
            else:
                other_events.append(ev)
        else:
            overlapping_events.append(ev)
    selected_events = (overlapping_events + other_events)[:120]

    context_people_ids = set()
    context_location_ids = set()
    events_out = []
    for ev in selected_events:
        if ev.location_id:
            context_location_ids.add(ev.location_id)
        part_names = []
        for ep in ev.participants.all():
            if ep.person_id and ep.person:
                context_people_ids.add(ep.person_id)
                part_names.append(ep.person.name)
        ev_item = {'id': ev.id, 'title': ev.title}
        s_iso = jdn_to_iso(ev.get_historical_jdn('start_date'))
        e_iso = jdn_to_iso(ev.get_historical_jdn('end_date'))
        if s_iso:
            ev_item['start_date'] = s_iso
        if e_iso:
            ev_item['end_date'] = e_iso
        if ev.location_id and ev.location:
            ev_item['location_name'] = ev.location.name
        if part_names:
            ev_item['participants'] = part_names
        events_out.append(ev_item)

    all_people = _load_scoped_entities('person', user, timeline_id=None)
    staged_person_keys = set()
    for rec in uncommitted_records:
        rp = rec.payload or {}
        if rec.record_type == 'person':
            k = _strip_accents_and_punct(rp.get('name') or '')
            if k:
                staged_person_keys.add(k)
        elif rec.record_type == 'relationship':
            for pk_field in ('from_person', 'to_person'):
                k = _strip_accents_and_punct(rp.get(pk_field) or '')
                if k:
                    staged_person_keys.add(k)
    for p in all_people:
        if _strip_accents_and_punct(p.name) in staged_person_keys:
            context_people_ids.add(p.id)
        elif any(_strip_accents_and_punct(al.name) in staged_person_keys for al in p.aliases.all() if al.name):
            context_people_ids.add(p.id)

    prioritized_people = [p for p in all_people if p.id in context_people_ids] + [p for p in all_people if p.id not in context_people_ids]
    selected_people = prioritized_people[:200]
    people_out = []
    for person in selected_people:
        p_item = {'id': person.id, 'name': person.name}
        aliases = [al.name for al in person.aliases.all() if al.name]
        if aliases:
            p_item['aliases'] = aliases
        byr = _jdn_to_year(person.get_historical_jdn('birth_date'))
        dyr = _jdn_to_year(person.get_historical_jdn('death_date'))
        if byr is not None:
            p_item['birth_year'] = byr
        if dyr is not None:
            p_item['death_year'] = dyr
        missing_p = []
        if person.get_historical_jdn('birth_date') is None:
            missing_p.append('birth_date')
        if person.get_historical_jdn('death_date') is None:
            missing_p.append('death_date')
        if not (person.description or '').strip():
            missing_p.append('description')
        if missing_p:
            p_item['missing_fields'] = missing_p
        people_out.append(p_item)

    all_locations = _load_scoped_entities('location', user, timeline_id=None)
    staged_loc_texts = [
        f"{_clean_str((rec.payload or {}).get('name'))} {_clean_str((rec.payload or {}).get('parent_location'))} {_clean_str((rec.payload or {}).get('description'))}".lower()
        for rec in uncommitted_records
        if rec.record_type == 'location'
    ]
    for loc in all_locations:
        loc_city = loc.name.split(',')[0].strip().lower()
        if ',' in loc.name and len(loc_city) >= 4:
            pat = re.compile(r'\b' + re.escape(loc_city) + r'\b')
            if any(pat.search(txt) for txt in staged_loc_texts):
                context_location_ids.add(loc.id)

    prioritized_locs = [l for l in all_locations if l.id in context_location_ids] + [l for l in all_locations if l.id not in context_location_ids]
    selected_locs = prioritized_locs[:150]
    locations_out = []
    for loc in selected_locs:
        l_item = {'id': loc.id, 'name': loc.name}
        aliases = [al.name for al in loc.aliases.all() if al.name]
        if aliases:
            l_item['aliases'] = aliases
        if loc.parent_id:
            l_item['parent_id'] = loc.parent_id
        missing_l = []
        if not (loc.description or '').strip():
            missing_l.append('description')
        if not (loc.coordinates or '').strip():
            missing_l.append('coordinates')
        if loc.get_historical_jdn('established_date') is None:
            missing_l.append('established_date')
        if loc.get_historical_jdn('ceased_date') is None:
            missing_l.append('ceased_date')
        if loc.parent_id is None:
            missing_l.append('parent')
        if missing_l:
            l_item['missing_fields'] = missing_l
        locations_out.append(l_item)

    # Annotate staged locations with parent municipality hints (e.g. "Van Buren jail" -> "Van Buren, Arkansas")
    for s_item in staged_out:
        if s_item['record_type'] != 'location':
            continue
        sp = s_item['payload'] or {}
        s_name = _clean_str(sp.get('name'))
        s_parent_name = _clean_str(sp.get('parent_location'))
        s_desc = _clean_str(sp.get('description'))
        s_norm = _normalize_location_name(s_name)
        if s_parent_name:
            matched_parent = _match_parent_location_in_candidates(selected_locs, s_parent_name)
            if matched_parent:
                s_item['suggested_parent_location'] = {'id': matched_parent.id, 'name': matched_parent.name}
                continue
        combined = f"{s_name} {s_parent_name} {s_desc}".lower()
        for loc in selected_locs:
            if _normalize_location_name(loc.name) == s_norm:
                continue
            if ',' not in loc.name:
                continue
            city_part = loc.name.split(',')[0].strip().lower()
            if len(city_part) >= 4 and re.search(r'\b' + re.escape(city_part) + r'\b', combined):
                s_item['suggested_parent_location'] = {'id': loc.id, 'name': loc.name}
                break

    context_payload = {
        'timeline_name': str(batch.timeline) if batch.timeline_id and batch.timeline else None,
        'staged_records': staged_out,
        'existing_people': people_out,
        'existing_locations': locations_out,
        'existing_events': events_out,
    }

    rel_index = {}
    if has_relationship and selected_people:
        sel_p_ids = [p.id for p in selected_people]
        rels_list = list(
            PersonRelationship.objects.select_related('from_person', 'to_person')
            .filter(Q(from_person_id__in=sel_p_ids) | Q(to_person_id__in=sel_p_ids))
            .order_by('id')[:150]
        )
        person_name_keys = {}
        for person in selected_people:
            keys = {_strip_accents_and_punct(person.name)}
            for al in person.aliases.all():
                if al.name:
                    keys.add(_strip_accents_and_punct(al.name))
            keys.discard('')
            person_name_keys[person.id] = keys

        rels_out = []
        for r in rels_list:
            rel_index[r.id] = r
            r_item = {
                'id': r.id,
                'from': r.from_person.name,
                'type': r.relationship_type,
                'to': r.to_person.name,
                'symmetric': r.relationship_type in SYMMETRIC_RELATIONSHIP_TYPES,
            }
            rs_iso = jdn_to_iso(r.get_historical_jdn('start_date'))
            re_iso = jdn_to_iso(r.get_historical_jdn('end_date'))
            if rs_iso:
                r_item['start_date'] = rs_iso
            if re_iso:
                r_item['end_date'] = re_iso
            rels_out.append(r_item)
        context_payload['existing_relationships'] = rels_out

        # Flag bidirectional matches on staged symmetric relationships
        for s_item in staged_out:
            if s_item['record_type'] != 'relationship':
                continue
            sp = s_item['payload'] or {}
            s_type = _clean_str(sp.get('relationship_type')).lower()
            s_from_k = _strip_accents_and_punct(sp.get('from_person') or '')
            s_to_k = _strip_accents_and_punct(sp.get('to_person') or '')
            if not s_from_k or not s_to_k:
                continue
            for r in rels_list:
                f_keys = person_name_keys.get(r.from_person_id) or {_strip_accents_and_punct(r.from_person.name)}
                t_keys = person_name_keys.get(r.to_person_id) or {_strip_accents_and_punct(r.to_person.name)}
                direct_match = (s_from_k in f_keys and s_to_k in t_keys)
                reverse_match = (
                    (s_type in SYMMETRIC_RELATIONSHIP_TYPES or r.relationship_type in SYMMETRIC_RELATIONSHIP_TYPES)
                    and (s_from_k in t_keys and s_to_k in f_keys)
                )
                if direct_match or reverse_match:
                    s_item['existing_relationship_match'] = {
                        'id': r.id,
                        'from': r.from_person.name,
                        'to': r.to_person.name,
                        'type': r.relationship_type,
                        'reversed': bool(reverse_match and not direct_match),
                    }
                    break

    if has_sourced_note:
        notes_out = []
        note_filters = Q()
        if selected_events:
            ev_ct = ContentType.objects.get_for_model(TimelineEvent)
            note_filters |= Q(content_type=ev_ct, object_id__in=[e.id for e in selected_events])
        if selected_people:
            p_ct = ContentType.objects.get_for_model(Person)
            note_filters |= Q(content_type=p_ct, object_id__in=[p.id for p in selected_people])
        if selected_locs:
            l_ct = ContentType.objects.get_for_model(Location)
            note_filters |= Q(content_type=l_ct, object_id__in=[l.id for l in selected_locs])
        if note_filters:
            for sn in SourcedNote.objects.select_related('content_type').filter(note_filters).order_by('id')[:100]:
                notes_out.append({
                    'target_type': sn.content_type.model,
                    'target_id': sn.object_id,
                    'label': sn.label or '',
                    'text': _clean_str(sn.text, 120),
                })
        context_payload['existing_sourced_notes'] = notes_out

    entity_index = {
        'person': {p.id: p for p in all_people},
        'location': {l.id: l for l in all_locations},
        'event': {e.id: e for e in all_events},
        'relationship': rel_index,
    }
    return context_payload, entity_index


def _sanitize_enrich_fields(raw_fields, record_type, target_obj):
    """Returns only allowed fields that are currently blank/null on `target_obj`."""
    if not isinstance(raw_fields, dict) or target_obj is None:
        return {}
    cleaned = {}
    if record_type == 'person':
        if raw_fields.get('description') and not (target_obj.description or '').strip():
            cleaned['description'] = _clean_str(raw_fields['description'])
        for df in ('birth_date', 'death_date'):
            if raw_fields.get(df) and target_obj.get_historical_jdn(df) is None:
                cleaned[df] = _clean_str(raw_fields[df], 64)
                raw_p = _clean_str(raw_fields.get(f'{df}_precision')).lower()
                if raw_p in VALID_PRECISIONS or raw_p in ('year', 'month'):
                    cleaned[f'{df}_precision'] = raw_p
    elif record_type == 'location':
        if raw_fields.get('description') and not (target_obj.description or '').strip():
            cleaned['description'] = _clean_str(raw_fields['description'])
        if raw_fields.get('coordinates') and not (target_obj.coordinates or '').strip():
            cleaned['coordinates'] = _clean_str(raw_fields['coordinates'], 255)
        for df in ('established_date', 'ceased_date'):
            if raw_fields.get(df) and target_obj.get_historical_jdn(df) is None:
                cleaned[df] = _clean_str(raw_fields[df], 64)
                raw_p = _clean_str(raw_fields.get(f'{df}_precision')).lower()
                if raw_p in VALID_PRECISIONS or raw_p in ('year', 'month'):
                    cleaned[f'{df}_precision'] = raw_p
    elif record_type == 'relationship':
        if raw_fields.get('notes') and not (target_obj.notes or '').strip():
            cleaned['notes'] = _clean_str(raw_fields['notes'])
        for df in ('start_date', 'end_date'):
            if raw_fields.get(df) and target_obj.get_historical_jdn(df) is None:
                cleaned[df] = _clean_str(raw_fields[df], 64)
                raw_p = _clean_str(raw_fields.get(f'{df}_precision')).lower()
                if raw_p in VALID_PRECISIONS or raw_p in ('year', 'month'):
                    cleaned[f'{df}_precision'] = raw_p
    return cleaned


def _sanitize_add_aliases(raw_aliases, record_type, target_obj, batch=None, user=None):
    if not isinstance(raw_aliases, list) or target_obj is None or record_type not in ('person', 'location'):
        return []
    existing_lower = {al.name.strip().lower() for al in target_obj.aliases.all() if al.name}
    existing_lower.add((target_obj.name or '').strip().lower())
    assigned_other = (
        _get_assigned_person_aliases_in_context(batch, user, exclude_person_id=target_obj.pk)
        if record_type == 'person' else set()
    )
    out = []
    seen = set()
    for raw_al in raw_aliases:
        clean_al, is_moniker, _ = _unpack_staged_alias(raw_al)
        if not clean_al:
            continue
        key = clean_al.lower()
        norm_k = _strip_accents_and_punct(clean_al)
        if key in existing_lower or key in seen:
            continue
        if record_type == 'person' and (key in assigned_other or (norm_k and norm_k in assigned_other)):
            continue
        if _classify_staged_alias(clean_al, target_obj.name, record_type, is_moniker=is_moniker) == 'keep':
            seen.add(key)
            out.append({'name': clean_al, 'is_moniker': True} if isinstance(raw_al, dict) and is_moniker else clean_al)
    return out


def reconcile_batch_with_llm(batch, user, api_key=None, model=None):
    """
    Runs an LLM-assisted reconciliation pass over uncommitted StagedRecords in `batch`,
    persisting proposed resolutions (`matched_entity_id` and `reconcile_meta`) without
    auto-committing.
    """
    if not _can_access_batch(user, batch):
        raise PermissionError("You do not have permission to reconcile this staging batch.")
    if batch.status == 'committed':
        raise ValueError("Committed batches cannot be reconciled.")

    uncommitted = list(batch.records.exclude(review_status='committed').order_by('id'))
    if not uncommitted:
        raise ValueError("No uncommitted staged records to reconcile.")

    clean_key, clean_model = _resolve_llm_credentials(api_key=api_key, model=model)
    context_payload, entity_index = _build_reconcile_context(batch, user, uncommitted)

    parsed, usage = _call_gemini_json(
        api_key=clean_key,
        model=clean_model,
        system_prompt=STAGING_RECONCILE_PROMPT,
        user_text=json.dumps(context_payload, ensure_ascii=False),
        timeout=60,
    )

    raw_recs = parsed.get('recommendations') if isinstance(parsed, dict) else None
    if not isinstance(raw_recs, list):
        raise ValueError("LLM reconciliation response must include a 'recommendations' list.")

    rec_by_id = {rec.id: rec for rec in uncommitted}
    summary = {
        'reconciled_count': 0,
        'link_existing': 0,
        'enrich_existing_event': 0,
        'upgrade_relationship': 0,
        'skip_duplicate': 0,
        'create_new': 0,
        'usage': usage,
    }

    with transaction.atomic():
        for item in raw_recs:
            if not isinstance(item, dict):
                continue
            try:
                rid = int(item.get('record_id'))
            except (TypeError, ValueError):
                continue
            rec = rec_by_id.get(rid)
            if not rec:
                continue

            action = _clean_str(item.get('reconcile_action') or item.get('action')).lower()
            if action not in VALID_RECONCILE_ACTIONS:
                continue

            raw_tid = item.get('target_id')
            target_id = None
            target_label = None
            target_obj = None
            if raw_tid not in (None, '', 0, '0'):
                try:
                    cand_id = int(raw_tid)
                except (TypeError, ValueError):
                    cand_id = None
                if cand_id is not None:
                    lookup_type = (
                        'event' if action == 'enrich_existing_event'
                        else 'relationship' if action == 'upgrade_relationship'
                        else rec.record_type
                    )
                    cand_obj = entity_index.get(lookup_type, {}).get(cand_id)
                    if cand_obj:
                        if lookup_type == 'relationship':
                            can_edit = can_edit_entity(user, cand_obj.from_person) or can_edit_entity(user, cand_obj.to_person)
                        else:
                            can_edit = can_edit_entity(user, cand_obj)
                        if can_edit:
                            target_id = cand_id
                            target_obj = cand_obj
                            if lookup_type == 'relationship':
                                target_label = f"{cand_obj.from_person.name} -> {cand_obj.to_person.name} ({cand_obj.relationship_type})"
                            else:
                                target_label = _entity_label(lookup_type, cand_obj)

            enrich_as = None
            dispute_field = None
            dispute_alternative_value = None
            enrich_fields = {}
            add_aliases = []
            parent_location_id = None
            parent_location_label = None
            upgraded_relationship_type = None

            if action == 'link_existing':
                if rec.track_as_record and rec.record_type in ('person', 'location', 'event') and target_id is not None:
                    rec.matched_entity_id = target_id
                    if rec.record_type in ('person', 'location'):
                        enrich_fields = _sanitize_enrich_fields(item.get('enrich_fields'), rec.record_type, target_obj)
                        add_aliases = _sanitize_add_aliases(
                            item.get('add_aliases'), rec.record_type, target_obj, batch=batch, user=user
                        )
                else:
                    action = 'create_new'
                    rec.matched_entity_id = None
                    target_id = None
                    target_label = None
            elif action == 'enrich_existing_event':
                if rec.record_type == 'event' and target_id is not None:
                    rec.matched_entity_id = target_id
                    eas = _clean_str(item.get('enrich_as')).lower()
                    enrich_as = 'dispute' if eas == 'dispute' else 'sourced_note'
                    if enrich_as == 'dispute':
                        df = _clean_str(item.get('dispute_field')).lower()
                        dispute_field = df if df in VALID_DISPUTE_FIELDS else 'claim'
                        dispute_alternative_value = _clean_str(item.get('dispute_alternative_value'), 300) or None
                else:
                    action = 'create_new'
                    rec.matched_entity_id = None
                    target_id = None
                    target_label = None
            elif action == 'upgrade_relationship':
                if rec.record_type == 'relationship' and target_id is not None:
                    rec.matched_entity_id = target_id
                    urt = _clean_str(item.get('upgraded_relationship_type')).lower()
                    if urt in VALID_RELATIONSHIP_TYPES:
                        upgraded_relationship_type = urt
                    enrich_fields = _sanitize_enrich_fields(item.get('enrich_fields'), 'relationship', target_obj)
                else:
                    action = 'create_new'
                    rec.matched_entity_id = None
                    target_id = None
                    target_label = None
            else:
                rec.matched_entity_id = None

            if not rec.track_as_record:
                rec.matched_entity_id = None
                if action == 'link_existing':
                    action = 'create_new'
                    target_id = None
                    target_label = None

            if rec.record_type == 'location' and action in ('link_existing', 'create_new'):
                raw_pid = item.get('parent_location_id')
                if raw_pid not in (None, '', 0, '0'):
                    try:
                        pid = int(raw_pid)
                    except (TypeError, ValueError):
                        pid = None
                    if pid is not None and pid != target_id:
                        p_loc = entity_index.get('location', {}).get(pid)
                        if p_loc and can_edit_entity(user, p_loc):
                            parent_location_id = pid
                            parent_location_label = _entity_label('location', p_loc)

            try:
                conf = float(item.get('confidence')) if item.get('confidence') is not None else None
            except (TypeError, ValueError):
                conf = None
            if conf is not None:
                conf = round(max(0.0, min(1.0, conf)), 2)

            has_enrichment = bool(
                enrich_fields or add_aliases or parent_location_id or upgraded_relationship_type
            )
            rec_inferred = item.get('recommended_is_inferred')
            meta = {
                'action': action,
                'target_id': target_id,
                'target_label': target_label,
                'enrich_as': enrich_as,
                'dispute_field': dispute_field,
                'dispute_alternative_value': dispute_alternative_value,
                'enrich_fields': enrich_fields,
                'add_aliases': add_aliases,
                'parent_location_id': parent_location_id,
                'parent_location_label': parent_location_label,
                'upgraded_relationship_type': upgraded_relationship_type,
                'apply_enrichment': True if has_enrichment else False,
                'suggested_name': _clean_str(item.get('suggested_name'), 255) or None,
                'recommended_is_inferred': bool(rec_inferred) if isinstance(rec_inferred, bool) else None,
                'confidence': conf,
                'reason': _clean_str(item.get('reason'), 300),
            }
            rec.reconcile_meta = meta
            rec.save(update_fields=['matched_entity_id', 'reconcile_meta'])
            summary['reconciled_count'] += 1
            summary[action] += 1

        raw_tl_sugg = parsed.get('timeline_suggestions') if isinstance(parsed, dict) else None
        tl_suggestions = (
            [_clean_str(s, 300) for s in raw_tl_sugg if _clean_str(s, 300)]
            if isinstance(raw_tl_sugg, list) else []
        )
        summary['timeline_suggestions'] = tl_suggestions

        prev_batch_meta = dict(batch.reconcile_meta or {})
        history = list(prev_batch_meta.get('run_history') or [])
        history.append({
            'run_at': timezone.now().isoformat(),
            'model': clean_model,
            'usage': usage,
            'reconciled_count': summary['reconciled_count'],
        })
        batch.reconcile_meta = {
            'last_run_at': history[-1]['run_at'],
            'model': clean_model,
            'last_usage': usage,
            'run_history': history[-20:],
            'total_tokens': sum(int((h.get('usage') or {}).get('total_tokens') or 0) for h in history),
            'total_estimated_cost_usd': round(sum(float((h.get('usage') or {}).get('estimated_cost_usd') or 0.0) for h in history), 6),
            'summary': {
                k: summary[k]
                for k in ('reconciled_count', 'link_existing', 'enrich_existing_event', 'upgrade_relationship', 'skip_duplicate', 'create_new')
            },
            'timeline_suggestions': tl_suggestions,
        }
        batch.save(update_fields=['reconcile_meta', 'updated_at'])

    return summary


NOTE_SYNTHESIS_PROMPT = """You are a rigorous historical research assistant for TimeWrit.
Given an entity (`person`, `location`, or `timelineevent`) and its existing `notes` (which may include overlapping raw staged quotes and existing facts), consolidate overlapping raw quotes into concise, chronological `fact` notes.

RULES:
1. Ground EVERY synthesized fact strictly in the supplied `notes`. Do NOT invent dates, names, places, or sources.
2. Merge redundant or overlapping quotes covering the same event/fact into a single clear, concise factual statement, ordered chronologically where dates are known.
3. Preserve provenance: for each synthesized fact, carry forward the primary supporting `source_id` (from the supplied notes, or null if unsourced) and `citation_detail` (e.g., `"p. 42"`, or `""` if none).
4. Keep `label` short and topical (e.g., `"Career"`, `"Tombstone"`, `"Eyewitness Account"`, `"Residence"`), and `date_context` concise (e.g., `"1881"` or `"Oct. 26, 1881"`, or `""`).
5. Return ONLY valid JSON (no markdown fences, no commentary):
{
  "synthesized_notes": [
    {
      "label": "Topic",
      "date_context": "1881",
      "text": "Concise factual statement.",
      "source_id": 12,
      "citation_detail": "p. 42"
    }
  ]
}
"""


def synthesize_entity_notes_with_llm(entity_type, entity_id, user, api_key=None, model=None):
    """
    Calls Gemini (defaulting to `gemini-3.5-flash-lite`) to consolidate an entity's
    SourcedNote entries into chronological `fact` previews without writing to the DB.
    """
    if not can_use_workspace_editor(user):
        raise PermissionError("Editor access required.")

    model_map = {
        'person': Person,
        'location': Location,
        'timelineevent': TimelineEvent,
        'event': TimelineEvent,
    }
    etype_clean = _clean_str(entity_type).lower()
    model_cls = model_map.get(etype_clean)
    if not model_cls:
        raise ValueError("entity_type must be 'person', 'location', or 'timelineevent'.")

    try:
        eid = int(entity_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid entity_id.")

    obj = model_cls.objects.filter(pk=eid).first()
    if not obj:
        raise LookupError("Entity not found.")
    if not can_edit_entity(user, obj):
        raise PermissionError("You do not have permission to edit this entity.")

    ct = ContentType.objects.get_for_model(model_cls)
    notes = list(
        SourcedNote.objects.filter(content_type=ct, object_id=obj.pk)
        .select_related('source')
        .order_by('sequence', 'id')
    )
    if not notes:
        raise ValueError("No sourced notes available to synthesize.")

    allowed_sources = {}
    notes_payload = []
    for n in notes:
        if n.source_id and n.source:
            allowed_sources[n.source_id] = n.source.title
        notes_payload.append({
            'id': n.id,
            'note_type': n.note_type or 'fact',
            'label': n.label or '',
            'date_context': n.date_context or '',
            'text': n.text or '',
            'source_id': n.source_id,
            'source_title': n.source.title if n.source_id and n.source else None,
            'citation_detail': n.citation_detail or '',
        })

    clean_key, clean_model = _resolve_llm_credentials(api_key=api_key, model=model or DEFAULT_GEMINI_MODEL)
    entity_name = getattr(obj, 'name', None) or getattr(obj, 'title', '') or str(obj)
    user_payload = {
        'entity_type': etype_clean,
        'entity_name': entity_name,
        'notes': notes_payload,
    }

    parsed, usage = _call_gemini_json(
        api_key=clean_key,
        model=clean_model,
        system_prompt=NOTE_SYNTHESIS_PROMPT,
        user_text=json.dumps(user_payload, ensure_ascii=False),
        timeout=60,
    )

    raw_items = parsed.get('synthesized_notes') if isinstance(parsed, dict) else None
    if not isinstance(raw_items, list):
        raise ValueError("LLM synthesis response must include a 'synthesized_notes' list.")

    cleaned = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        text = _clean_str(item.get('text'))
        if not text:
            continue
        raw_sid = item.get('source_id')
        sid = None
        if raw_sid not in (None, '', 0, '0'):
            try:
                cand_sid = int(raw_sid)
                if cand_sid in allowed_sources:
                    sid = cand_sid
            except (TypeError, ValueError):
                sid = None
        cleaned.append({
            'note_type': 'fact',
            'label': _clean_str(item.get('label'), 100),
            'date_context': _clean_str(item.get('date_context'), 100),
            'text': text,
            'source_id': sid,
            'source_title': allowed_sources.get(sid) if sid else None,
            'citation_detail': _clean_str(item.get('citation_detail'), 255),
        })

    return {
        'synthesized_notes': cleaned,
        'usage': usage,
        'model': clean_model,
    }


_ISO_DATE_STRICT_RE = re.compile(r'^-?\d{4}(?:-\d{2}(?:-\d{2})?)?$')
_DATE_PAIRS_BY_TYPE = {
    'event': ('start_date', 'end_date'),
    'person': ('birth_date', 'death_date'),
    'location': ('established_date', 'ceased_date'),
    'relationship': ('start_date', 'end_date'),
}
_VALID_FINAL_PASS_PRECISIONS = ('exact', 'circa', 'before', 'after')
_VALID_FINAL_PASS_CATEGORIES = (
    'precision_mismatch',
    'selection_contradiction',
    'alias_or_dispute',
    'location_specificity',
)


def _coerce_record_id(raw_id):
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        return raw_id
    s = _clean_str(raw_id)
    if s.isdigit():
        return int(s)
    return raw_id


def _validation_record_label(rec):
    rtype = rec.get('record_type') or ''
    p = rec.get('payload') or {}
    if rtype in ('person', 'location'):
        return _clean_str(p.get('name'), 255) or f"{rtype.title()} #{rec.get('id')}"
    if rtype == 'event':
        return _clean_str(p.get('title'), 255) or f"Event #{rec.get('id')}"
    if rtype == 'relationship':
        fp = _clean_str(p.get('from_person'), 120) or '?'
        tp = _clean_str(p.get('to_person'), 120) or '?'
        rt = _clean_str(p.get('relationship_type'), 60) or 'associate'
        return f"{fp} —[{rt}]→ {tp}"
    if rtype == 'dispute':
        return _clean_str(p.get('claim_label') or p.get('target_name'), 255) or f"Dispute #{rec.get('id')}"
    if rtype == 'sourced_note':
        return _clean_str(p.get('label') or p.get('target_name'), 255) or f"Note #{rec.get('id')}"
    return f"Record #{rec.get('id')}"


def _extract_staging_validation_state(records_data=None, passages_data=None, batch=None):
    """
    Normalizes staging records and passages from client-submitted JSON or DB batch
    and determines which records are currently checked/active.
    """
    records = []
    if isinstance(records_data, list):
        for idx, raw in enumerate(records_data, start=1):
            if not isinstance(raw, dict):
                continue
            item = copy.deepcopy(raw)
            if 'id' not in item or item['id'] is None:
                item['id'] = idx
            else:
                item['id'] = _coerce_record_id(item['id'])
            if not isinstance(item.get('payload'), dict):
                item['payload'] = {}
            if not isinstance(item.get('reconcile_meta'), dict):
                item['reconcile_meta'] = {}
            item['record_type'] = _clean_str(item.get('record_type')).lower()
            item['review_status'] = _clean_str(item.get('review_status') or 'pending').lower()
            item['track_as_record'] = item.get('track_as_record', True) is not False
            records.append(item)
    elif batch is not None:
        qs = batch.records.select_related('passage').order_by('order', 'id')
        for rec in qs:
            records.append({
                'id': rec.id,
                'batch_id': rec.batch_id,
                'passage_pk': rec.passage_id,
                'passage_id': rec.passage.passage_id if rec.passage_id and rec.passage else None,
                'record_type': rec.record_type,
                'payload': copy.deepcopy(rec.payload or {}),
                'verbatim_quote': rec.verbatim_quote or '',
                'citation_detail': rec.citation_detail or '',
                'is_inferred': bool(rec.is_inferred),
                'track_as_record': bool(rec.track_as_record),
                'coalesce_key': rec.coalesce_key or '',
                'matched_entity_id': rec.matched_entity_id,
                'reconcile_meta': copy.deepcopy(rec.reconcile_meta or {}),
                'review_status': rec.review_status,
                'reviewer_notes': rec.reviewer_notes or '',
            })

    passages_included = {}
    passages_quotes = {}
    if isinstance(passages_data, list):
        for p in passages_data:
            if not isinstance(p, dict):
                continue
            pid = p.get('id')
            if pid is not None:
                passages_included[_coerce_record_id(pid)] = p.get('included', True) is not False
                passages_quotes[_coerce_record_id(pid)] = _clean_str(p.get('quote'))
    elif batch is not None:
        for p in batch.passages.all():
            passages_included[p.id] = bool(p.included)
            passages_quotes[p.id] = p.quote or ''

    by_id = {r['id']: r for r in records}

    def _is_active(rec):
        if rec.get('review_status') != 'approved':
            return False
        p_pk = rec.get('passage_pk')
        if p_pk is not None and p_pk in passages_included and not passages_included[p_pk]:
            return False
        seen = {rec['id']}
        curr = rec
        while curr.get('nested_parent_id') is not None:
            pid = _coerce_record_id(curr.get('nested_parent_id'))
            if pid in seen or pid not in by_id:
                break
            seen.add(pid)
            parent = by_id[pid]
            if parent.get('review_status') not in ('approved', 'committed'):
                return False
            curr = parent
        return True

    active_records = [r for r in records if _is_active(r)]
    return records, active_records, passages_quotes


def _apply_patch_to_record_dict(rec, patch):
    """Applies a single finding patch to an in-memory record dict."""
    if not isinstance(patch, dict):
        return
    rec_updates = patch.get('record_updates') or {}
    for k, v in rec_updates.items():
        if k == 'review_status':
            rec['review_status'] = v
        elif k == 'track_as_record':
            rec['track_as_record'] = bool(v)
        elif k == 'relationship_mode':
            rec['relationship_mode'] = v
            rec['track_as_record'] = (v != 'note_only')
        elif k == 'is_inferred':
            rec['is_inferred'] = bool(v)
        elif k == 'matched_entity_id':
            rec['matched_entity_id'] = v

    payload_updates = patch.get('payload_updates') or {}
    if payload_updates:
        pl = dict(rec.get('payload') or {})
        for k, v in payload_updates.items():
            pl[k] = v
        rec['payload'] = pl

    dispute = patch.get('dispute')
    if isinstance(dispute, dict) and dispute.get('alternative_value'):
        meta = dict(rec.get('reconcile_meta') or {})
        existing = list(meta.get('staged_disputes') or [])
        existing.append(dispute)
        meta['staged_disputes'] = existing
        rec['reconcile_meta'] = meta


def _expected_granularity_for_iso(raw_val, current_gran):
    s = _clean_str(raw_val)
    if not s or not _ISO_DATE_STRICT_RE.fullmatch(s):
        return None
    unsigned = s[1:] if s.startswith('-') else s
    parts = unsigned.split('-')
    if len(parts) == 1:
        if current_gran in ('year', 'decade', 'century'):
            return None
        return 'year'
    if len(parts) == 2:
        if current_gran == 'month':
            return None
        return 'month'
    if len(parts) == 3:
        if current_gran == 'day':
            return None
        return 'day'
    return None


def validate_staging_selection(records_data=None, passages_data=None, batch=None, user=None):
    """
    Stage A deterministic Python validation and repair pass over the current
    (possibly mutated) staging state. Returns findings + in-memory repaired_records.
    """
    if batch is not None and user is not None and not _can_access_batch(user, batch):
        raise PermissionError("You do not have permission to validate this staging batch.")

    cal_cfg = (batch.timeline.calendar_config or None) if (batch and batch.timeline_id and batch.timeline) else None
    records, active_records, _ = _extract_staging_validation_state(
        records_data=records_data,
        passages_data=passages_data,
        batch=batch,
    )

    findings = []
    finding_seq = 0

    def _add_finding(
        *,
        category,
        severity,
        safe_auto_fix,
        rec,
        title,
        message,
        fix_label=None,
        patch=None,
    ):
        nonlocal finding_seq
        finding_seq += 1
        findings.append({
            'id': f"py-{finding_seq}",
            'stage': 'deterministic',
            'category': category,
            'severity': severity,
            'safe_auto_fix': bool(safe_auto_fix),
            'record_id': rec.get('id'),
            'record_type': rec.get('record_type'),
            'record_label': _validation_record_label(rec),
            'title': title,
            'message': message,
            'fix_label': fix_label,
            'patch': patch,
        })

    # Build entity coverage indices across batch
    active_tracked_locs = set()
    active_tracked_people = set()
    inactive_or_untracked_locs = {}
    inactive_or_untracked_people = {}

    for rec in records:
        rtype = rec.get('record_type')
        name = _clean_str((rec.get('payload') or {}).get('name'), 255)
        if not name:
            continue
        is_active = rec.get('review_status') in ('approved', 'committed') and rec in active_records
        if rtype == 'location':
            norm = _normalize_location_name(name)
            if not norm:
                continue
            if is_active and rec.get('track_as_record', True):
                active_tracked_locs.add(norm)
            elif rec.get('review_status') != 'committed':
                inactive_or_untracked_locs.setdefault(norm, rec)
        elif rtype == 'person':
            norm = _normalize_person_name(name)
            if not norm:
                continue
            if is_active and rec.get('track_as_record', True):
                active_tracked_people.add(norm)
            elif rec.get('review_status') != 'committed':
                inactive_or_untracked_people.setdefault(norm, rec)

    # Also include already-committed records in active coverage
    for rec in records:
        if rec.get('review_status') == 'committed' and rec.get('track_as_record', True):
            name = _clean_str((rec.get('payload') or {}).get('name'), 255)
            if rec.get('record_type') == 'location' and name:
                active_tracked_locs.add(_normalize_location_name(name))
            elif rec.get('record_type') == 'person' and name:
                active_tracked_people.add(_normalize_person_name(name))

    # 1. Selection Cascades: Checked events -> locations (and transitive parents)
    flagged_loc_ids = set()
    loc_queue = []
    for rec in active_records:
        rtype = rec.get('record_type')
        p = rec.get('payload') or {}
        if rtype == 'event':
            for field_name in ('location', 'end_location'):
                loc_name = _clean_str(p.get(field_name), 255)
                norm = _normalize_location_name(loc_name)
                if not norm or norm in active_tracked_locs:
                    continue
                target_loc = inactive_or_untracked_locs.get(norm)
                if target_loc and target_loc['id'] not in flagged_loc_ids:
                    flagged_loc_ids.add(target_loc['id'])
                    loc_queue.append(target_loc)
                    _add_finding(
                        category='selection_cascade',
                        severity='warning',
                        safe_auto_fix=True,
                        rec=target_loc,
                        title='Unchecked location referenced by checked event',
                        message=(
                            f"Checked event '{_validation_record_label(rec)}' references location "
                            f"'{loc_name}', which is currently unchecked or Text-Only."
                        ),
                        fix_label='Include & Track Location',
                        patch={
                            'record_id': target_loc['id'],
                            'action': 'approve_record',
                            'record_updates': {'review_status': 'approved', 'track_as_record': True},
                            'payload_updates': {},
                        },
                    )
        elif rtype == 'location' and rec.get('track_as_record', True):
            loc_queue.append(rec)

    seen_parent_checks = set()
    while loc_queue:
        curr_loc = loc_queue.pop(0)
        if curr_loc['id'] in seen_parent_checks:
            continue
        seen_parent_checks.add(curr_loc['id'])
        parent_name = _clean_str((curr_loc.get('payload') or {}).get('parent_location'), 255)
        norm_p = _normalize_location_name(parent_name)
        if not norm_p or norm_p in active_tracked_locs:
            continue
        parent_rec = inactive_or_untracked_locs.get(norm_p)
        if parent_rec and parent_rec['id'] not in flagged_loc_ids:
            flagged_loc_ids.add(parent_rec['id'])
            loc_queue.append(parent_rec)
            _add_finding(
                category='selection_cascade',
                severity='warning',
                safe_auto_fix=True,
                rec=parent_rec,
                title='Unchecked parent location',
                message=(
                    f"Location '{_validation_record_label(curr_loc)}' references parent location "
                    f"'{parent_name}', which is currently unchecked or Text-Only."
                ),
                fix_label='Include & Track Parent Location',
                patch={
                    'record_id': parent_rec['id'],
                    'action': 'approve_record',
                    'record_updates': {'review_status': 'approved', 'track_as_record': True},
                    'payload_updates': {},
                },
            )

    # 2. Selection Cascades & Bidirectional/Inverse Checks on Relationships
    seen_sym_rels = {}
    seen_directed_rels = {}

    for rec in active_records:
        if rec.get('record_type') != 'relationship':
            continue
        p = rec.get('payload') or {}
        from_name = _clean_str(p.get('from_person'), 255)
        to_name = _clean_str(p.get('to_person'), 255)
        from_norm = _normalize_person_name(from_name)
        to_norm = _normalize_person_name(to_name)
        rel_type = _clean_str(p.get('relationship_type')).lower() or 'associate'
        if rel_type not in VALID_RELATIONSHIP_TYPES:
            rel_type = 'other'
        is_tracked_rel = rec.get('track_as_record', True)

        # Self-referential check
        if from_norm and to_norm and from_norm == to_norm:
            _add_finding(
                category='relationship',
                severity='error',
                safe_auto_fix=True,
                rec=rec,
                title='Self-referential relationship',
                message=f"Relationship '{_validation_record_label(rec)}' links '{from_name}' to themselves.",
                fix_label='Skip Self-Relationship',
                patch={
                    'record_id': rec['id'],
                    'action': 'reject_duplicate',
                    'record_updates': {'review_status': 'rejected'},
                    'payload_updates': {},
                },
            )
            continue

        # Endpoint selection cascade (only for tracked relationships)
        if is_tracked_rel:
            from_missing = bool(from_norm and from_norm not in active_tracked_people and from_norm in inactive_or_untracked_people)
            to_missing = bool(to_norm and to_norm not in active_tracked_people and to_norm in inactive_or_untracked_people)
            if from_missing or to_missing:
                if not from_missing and to_missing:
                    _add_finding(
                        category='selection_cascade',
                        severity='warning',
                        safe_auto_fix=True,
                        rec=rec,
                        title='Relationship target is unchecked or Text-Only',
                        message=(
                            f"Target person '{to_name}' is unchecked or Text-Only. "
                            f"Downgrade this relationship to a Sourced Note on '{from_name}' to avoid an orphan link."
                        ),
                        fix_label='Downgrade to Note Only',
                        patch={
                            'record_id': rec['id'],
                            'action': 'downgrade_relationship',
                            'record_updates': {'track_as_record': False, 'relationship_mode': 'note_only'},
                            'payload_updates': {},
                        },
                    )
                else:
                    missing_names = [nm for flag, nm in ((from_missing, from_name), (to_missing, to_name)) if flag]
                    _add_finding(
                        category='selection_cascade',
                        severity='error',
                        safe_auto_fix=False,
                        rec=rec,
                        title='Orphan relationship endpoint(s)',
                        message=(
                            f"Endpoint(s) {', '.join(missing_names)} are unchecked or Text-Only. "
                            "Include the person record(s) or skip this relationship."
                        ),
                        fix_label='Skip Orphan Relationship',
                        patch={
                            'record_id': rec['id'],
                            'action': 'reject_orphan',
                            'record_updates': {'review_status': 'rejected'},
                            'payload_updates': {},
                        },
                    )

            # Symmetric duplicate / asymmetric check
            if from_norm and to_norm:
                if rel_type in SYMMETRIC_RELATIONSHIP_TYPES:
                    sym_key = (min(from_norm, to_norm), max(from_norm, to_norm), rel_type)
                    if sym_key in seen_sym_rels:
                        _add_finding(
                            category='relationship',
                            severity='warning',
                            safe_auto_fix=True,
                            rec=rec,
                            title='Duplicate symmetric relationship',
                            message=(
                                f"Symmetric '{rel_type}' relationship between '{from_name}' and '{to_name}' "
                                "duplicates an earlier selected relationship in this batch."
                            ),
                            fix_label='Skip Duplicate',
                            patch={
                                'record_id': rec['id'],
                                'action': 'reject_duplicate',
                                'record_updates': {'review_status': 'rejected'},
                                'payload_updates': {},
                            },
                        )
                    else:
                        seen_sym_rels[sym_key] = rec
                else:
                    inv_type = PersonRelationship.INVERSE_TYPES.get(rel_type, rel_type)
                    rev_inv_key = (to_norm, from_norm, inv_type)
                    rev_same_key = (to_norm, from_norm, rel_type)
                    if inv_type != rel_type and rev_inv_key in seen_directed_rels:
                        _add_finding(
                            category='relationship',
                            severity='warning',
                            safe_auto_fix=True,
                            rec=rec,
                            title='Redundant inverse relationship',
                            message=(
                                f"'{from_name} —[{rel_type}]→ {to_name}' is the automatic inverse of "
                                f"an already-selected '{inv_type}' relationship. TimeWrit syncs inverses automatically."
                            ),
                            fix_label='Skip Redundant Inverse',
                            patch={
                                'record_id': rec['id'],
                                'action': 'reject_duplicate',
                                'record_updates': {'review_status': 'rejected'},
                                'payload_updates': {},
                            },
                        )
                    elif inv_type != rel_type and rev_same_key in seen_directed_rels:
                        _add_finding(
                            category='relationship',
                            severity='error',
                            safe_auto_fix=False,
                            rec=rec,
                            title='Contradictory inverse relationship',
                            message=(
                                f"Both '{from_name} —[{rel_type}]→ {to_name}' and "
                                f"'{to_name} —[{rel_type}]→ {from_name}' are selected."
                            ),
                            fix_label=None,
                            patch=None,
                        )
                    seen_directed_rels[(from_norm, to_norm, rel_type)] = rec

    # 3. Date Format, Granularity & Point-Event Spans
    for rec in active_records:
        rtype = rec.get('record_type')
        date_fields = _DATE_PAIRS_BY_TYPE.get(rtype)
        if not date_fields:
            continue
        p = rec.get('payload') or {}
        parsed_jdns = {}

        for df in date_fields:
            raw_val = p.get(df)
            if raw_val in (None, ''):
                continue
            val_str = _clean_str(raw_val)
            if not _ISO_DATE_STRICT_RE.fullmatch(val_str):
                _add_finding(
                    category='date_hygiene',
                    severity='error',
                    safe_auto_fix=False,
                    rec=rec,
                    title=f"Invalid {df.replace('_', ' ')} format",
                    message=f"{df} '{val_str}' must be YYYY, YYYY-MM, or YYYY-MM-DD (optional leading '-' for BCE).",
                    fix_label=None,
                    patch=None,
                )
                continue

            jdn, _ = parse_historical_date(val_str, calendar_config=cal_cfg)
            if jdn is None:
                _add_finding(
                    category='date_hygiene',
                    severity='error',
                    safe_auto_fix=False,
                    rec=rec,
                    title=f"Invalid calendar {df.replace('_', ' ')}",
                    message=f"{df} '{val_str}' is not a valid calendar date.",
                    fix_label=None,
                    patch=None,
                )
                continue
            parsed_jdns[df] = jdn

            cur_gran = _clean_str(p.get(f'{df}_granularity')).lower()
            expected_gran = _expected_granularity_for_iso(val_str, cur_gran)
            if expected_gran:
                _add_finding(
                    category='date_hygiene',
                    severity='warning',
                    safe_auto_fix=True,
                    rec=rec,
                    title=f"Granularity mismatch on {df.replace('_', ' ')}",
                    message=f"{df} '{val_str}' has granularity '{cur_gran or 'unset'}'; expected '{expected_gran}'.",
                    fix_label=f"Set granularity to {expected_gran}",
                    patch={
                        'record_id': rec['id'],
                        'action': 'update_payload',
                        'record_updates': {},
                        'payload_updates': {f'{df}_granularity': expected_gran},
                    },
                )

        start_f, end_f = date_fields
        start_val = _clean_str(p.get(start_f))
        end_val = _clean_str(p.get(end_f))

        # Point-event span check: end_date == start_date on events
        if rtype == 'event' and start_val and end_val:
            same_str = start_val == end_val
            same_jdn = (
                start_f in parsed_jdns
                and end_f in parsed_jdns
                and parsed_jdns[start_f] == parsed_jdns[end_f]
                and _clean_str(p.get('start_date_granularity') or 'day') == _clean_str(p.get('end_date_granularity') or 'day')
            )
            if same_str or same_jdn:
                _add_finding(
                    category='date_hygiene',
                    severity='warning',
                    safe_auto_fix=True,
                    rec=rec,
                    title='Point event duplicates start_date into end_date',
                    message=f"Event '{_validation_record_label(rec)}' has end_date equal to start_date ({start_val}); point events should have end_date: null.",
                    fix_label='Clear end date',
                    patch={
                        'record_id': rec['id'],
                        'action': 'update_payload',
                        'record_updates': {},
                        'payload_updates': {
                            'end_date': None,
                            'end_date_jdn': None,
                            'end_date_precision': 'exact',
                            'end_date_granularity': 'day',
                        },
                    },
                )

        # Chronological span check: start <= end
        if start_f in parsed_jdns and end_f in parsed_jdns and parsed_jdns[end_f] < parsed_jdns[start_f]:
            _add_finding(
                category='date_hygiene',
                severity='error',
                safe_auto_fix=False,
                rec=rec,
                title='Inverted date span',
                message=f"{end_f} ({end_val}) is earlier than {start_f} ({start_val}).",
                fix_label=None,
                patch=None,
            )

    # Produce repaired_records by applying all safe_auto_fix patches in memory
    repaired_records = copy.deepcopy(records)
    repaired_by_id = {r['id']: r for r in repaired_records}
    for f in findings:
        if f.get('safe_auto_fix') and isinstance(f.get('patch'), dict):
            target = repaired_by_id.get(f['patch'].get('record_id'))
            if target is not None:
                _apply_patch_to_record_dict(target, f['patch'])

    error_count = sum(1 for f in findings if f['severity'] == 'error')
    warning_count = sum(1 for f in findings if f['severity'] == 'warning')
    info_count = sum(1 for f in findings if f['severity'] == 'info')
    auto_fixable_count = sum(1 for f in findings if f['safe_auto_fix'] and f.get('patch'))

    return {
        'findings': findings,
        'repaired_records': repaired_records,
        'summary': {
            'checked_count': len(active_records),
            'total_findings': len(findings),
            'error_count': error_count,
            'warning_count': warning_count,
            'info_count': info_count,
            'auto_fixable_count': auto_fixable_count,
        },
    }


STAGING_FINAL_PASS_PROMPT = """You are a rigorous historiographical final-pass reviewer for TimeWrit.
You receive `active_records` (the checked/selected items after deterministic Python repair), `unchecked_summary` (items excluded or set to Text-Only), and `passage_quotes` (the verbatim source quotes).

Review ONLY for semantic issues Python cannot reliably judge:
1. `precision_mismatch`: `exact` vs. `circa` / `before` / `after` precision mismatches against quote wording (e.g. "about 1854", "around October", "roughly", "probably" marked `exact`, or an explicit exact date in the quote marked `circa`).
2. `selection_contradiction`: Timeline or evidentiary contradictions caused by partial selection/unchecking of related records or quotes.
3. `alias_or_dispute`: Subtle alias/entity conflicts or competing claims that should be routed to a `DisputedFact` (`action: "add_dispute"`) rather than silent overwrite.
4. `location_specificity`: Location hierarchy or venue specificity mismatches among checked items (e.g., an event saying "Oriental Saloon" in the quote but tagged only with a broad state/country when a more specific venue/city is available, or vice versa).

Return ONLY valid JSON (no markdown fences):
{
  "findings": [
    {
      "record_id": 123,
      "category": "precision_mismatch | selection_contradiction | alias_or_dispute | location_specificity",
      "severity": "warning | info | error",
      "safe_auto_fix": false,
      "title": "Short issue title",
      "message": "Concise 1-2 sentence explanation grounded in the quote/context.",
      "fix_label": "Short button label (e.g. 'Set precision to circa')",
      "patch": {
        "record_id": 123,
        "action": "update_payload | add_dispute | approve_record | downgrade_relationship",
        "payload_updates": {},
        "record_updates": {},
        "dispute": null
      }
    }
  ]
}
"""


def _sanitize_final_pass_ai_findings(raw_findings, records_by_id):
    cleaned = []
    seq = 0
    if not isinstance(raw_findings, list):
        return cleaned

    for item in raw_findings:
        if not isinstance(item, dict):
            continue
        rid = _coerce_record_id(item.get('record_id'))
        rec = records_by_id.get(rid)
        if not rec:
            continue
        rtype = rec.get('record_type')
        allowed_fields = set(FIXED_PAYLOAD_SCHEMAS.get(rtype, ()))

        cat = _clean_str(item.get('category')).lower()
        if cat not in _VALID_FINAL_PASS_CATEGORIES:
            cat = 'precision_mismatch'
        sev = _clean_str(item.get('severity')).lower()
        if sev not in ('error', 'warning', 'info'):
            sev = 'warning'

        title = _clean_str(item.get('title'), 140)
        message = _clean_str(item.get('message'), 500)
        if not title or not message:
            continue

        raw_patch = item.get('patch')
        clean_patch = None
        if isinstance(raw_patch, dict):
            p_rid = _coerce_record_id(raw_patch.get('record_id') or rid)
            target_rec = records_by_id.get(p_rid)
            if target_rec:
                t_type = target_rec.get('record_type')
                t_allowed = set(FIXED_PAYLOAD_SCHEMAS.get(t_type, ()))
                p_action = _clean_str(raw_patch.get('action')).lower() or 'update_payload'

                clean_payload_updates = {}
                raw_pu = raw_patch.get('payload_updates')
                if isinstance(raw_pu, dict):
                    for k, v in raw_pu.items():
                        if k not in t_allowed:
                            continue
                        if k.endswith('_precision'):
                            pv = _clean_str(v).lower()
                            if pv in _VALID_FINAL_PASS_PRECISIONS:
                                clean_payload_updates[k] = pv
                        elif k.endswith('_granularity'):
                            gv = _clean_str(v).lower()
                            if gv in VALID_GRANULARITIES:
                                clean_payload_updates[k] = gv
                        else:
                            clean_payload_updates[k] = v

                clean_rec_updates = {}
                raw_ru = raw_patch.get('record_updates')
                if isinstance(raw_ru, dict):
                    if 'review_status' in raw_ru and raw_ru['review_status'] in ('approved', 'rejected', 'pending'):
                        clean_rec_updates['review_status'] = raw_ru['review_status']
                    if 'track_as_record' in raw_ru:
                        clean_rec_updates['track_as_record'] = bool(raw_ru['track_as_record'])
                    if 'is_inferred' in raw_ru:
                        clean_rec_updates['is_inferred'] = bool(raw_ru['is_inferred'])

                clean_dispute = None
                raw_disp = raw_patch.get('dispute')
                if isinstance(raw_disp, dict):
                    alt_val = _clean_str(raw_disp.get('alternative_value'), 500)
                    if alt_val:
                        fname = _clean_str(raw_disp.get('field_name'), 50)
                        if fname not in VALID_DISPUTE_FIELDS:
                            fname = 'other'
                        clean_dispute = {
                            'field_name': fname,
                            'claim_label': _clean_str(raw_disp.get('claim_label'), 120) or 'Final Pass AI Review',
                            'alternative_value': alt_val,
                            'notes': _clean_str(raw_disp.get('notes'), 500) or '',
                        }

                if clean_payload_updates or clean_rec_updates or clean_dispute:
                    clean_patch = {
                        'record_id': p_rid,
                        'action': p_action,
                        'payload_updates': clean_payload_updates,
                        'record_updates': clean_rec_updates,
                    }
                    if clean_dispute:
                        clean_patch['dispute'] = clean_dispute

        seq += 1
        safe_fix = bool(item.get('safe_auto_fix')) and clean_patch is not None and not clean_patch.get('dispute')
        cleaned.append({
            'id': f"ai-{seq}",
            'stage': 'ai',
            'category': cat,
            'severity': sev,
            'safe_auto_fix': safe_fix,
            'record_id': rid,
            'record_type': rtype,
            'record_label': _validation_record_label(rec),
            'title': title,
            'message': message,
            'fix_label': _clean_str(item.get('fix_label'), 60) or ('Apply Fix' if clean_patch else None),
            'patch': clean_patch,
        })
    return cleaned


def final_pass_review_staging(
    records_data=None,
    passages_data=None,
    batch=None,
    user=None,
    api_key=None,
    model=None,
):
    """
    Two-stage pre-commit hygiene pass:
      1. Runs Stage A deterministic Python validation/repair on the mutated staging state.
      2. Runs Stage B semantic AI review on the post-Python-repair active records,
         falling back cleanly to Stage A results if no API key is configured or LLM fails.
    """
    py_result = validate_staging_selection(
        records_data=records_data,
        passages_data=passages_data,
        batch=batch,
        user=user,
    )
    python_findings = py_result['findings']
    repaired_records = py_result['repaired_records']

    _, active_repaired, passage_quotes = _extract_staging_validation_state(
        records_data=repaired_records,
        passages_data=passages_data,
        batch=batch,
    )

    if not active_repaired:
        return {
            'llm_executed': False,
            'fallback_reason': 'No checked derivations to review with AI.',
            'python_findings': python_findings,
            'ai_findings': [],
            'findings': python_findings,
            'repaired_records': repaired_records,
            'usage': None,
            'summary': py_result['summary'],
        }

    try:
        clean_key, clean_model = _resolve_llm_credentials(api_key=api_key, model=model or DEFAULT_GEMINI_MODEL)
    except ValueError:
        return {
            'llm_executed': False,
            'fallback_reason': 'No Gemini API key configured. Showing deterministic Python validation results.',
            'python_findings': python_findings,
            'ai_findings': [],
            'findings': python_findings,
            'repaired_records': repaired_records,
            'usage': None,
            'summary': py_result['summary'],
        }

    active_ids = {r['id'] for r in active_repaired}
    unchecked_summary = [
        {
            'id': r['id'],
            'record_type': r.get('record_type'),
            'label': _validation_record_label(r),
            'review_status': r.get('review_status'),
            'track_as_record': r.get('track_as_record', True),
        }
        for r in repaired_records
        if r['id'] not in active_ids
    ][:40]

    active_context = []
    for r in active_repaired[:60]:
        active_context.append({
            'id': r['id'],
            'record_type': r.get('record_type'),
            'passage_id': r.get('passage_id'),
            'is_inferred': bool(r.get('is_inferred')),
            'track_as_record': r.get('track_as_record', True),
            'citation_detail': r.get('citation_detail') or '',
            'verbatim_quote': _clean_str(r.get('verbatim_quote'), 500),
            'payload': r.get('payload') or {},
        })

    llm_payload = {
        'active_records': active_context,
        'unchecked_summary': unchecked_summary,
        'passage_quotes': {str(k): _clean_str(v, 500) for k, v in list(passage_quotes.items())[:25] if v},
    }

    try:
        parsed, usage = _call_gemini_json(
            api_key=clean_key,
            model=clean_model,
            system_prompt=STAGING_FINAL_PASS_PROMPT,
            user_text=json.dumps(llm_payload, ensure_ascii=False),
            timeout=60,
        )
    except (RuntimeError, ValueError) as exc:
        return {
            'llm_executed': False,
            'fallback_reason': f'AI review unavailable ({exc}). Showing deterministic Python validation results.',
            'python_findings': python_findings,
            'ai_findings': [],
            'findings': python_findings,
            'repaired_records': repaired_records,
            'usage': None,
            'summary': py_result['summary'],
        }

    records_by_id = {r['id']: r for r in repaired_records}
    raw_ai_findings = parsed.get('findings') if isinstance(parsed, dict) else []
    ai_findings = _sanitize_final_pass_ai_findings(raw_ai_findings, records_by_id)
    combined = python_findings + ai_findings

    summary = dict(py_result['summary'])
    summary['ai_findings'] = len(ai_findings)
    summary['total_findings'] = len(combined)
    summary['error_count'] = sum(1 for f in combined if f['severity'] == 'error')
    summary['warning_count'] = sum(1 for f in combined if f['severity'] == 'warning')
    summary['info_count'] = sum(1 for f in combined if f['severity'] == 'info')
    summary['auto_fixable_count'] = sum(1 for f in combined if f['safe_auto_fix'] and f.get('patch'))

    return {
        'llm_executed': True,
        'fallback_reason': None,
        'python_findings': python_findings,
        'ai_findings': ai_findings,
        'findings': combined,
        'repaired_records': repaired_records,
        'usage': usage,
        'model': clean_model,
        'summary': summary,
    }
