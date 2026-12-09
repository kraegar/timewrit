"""
Unified astronomical proleptic Gregorian date & custom calendar skin engine.

Canonical internal storage uses proleptic Gregorian dates mapped to integer
Julian Day Numbers (JDN), which supports arbitrary BCE and CE years:
  - Astronomical year  1  ==  1 CE
  - Astronomical year  0  ==  1 BCE
  - Astronomical year -1  ==  2 BCE
  - Astronomical year -43 == 44 BCE
"""

import datetime
import re

MONTH_NAMES = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
]

_DEFAULT_MONTH_LOOKUP = {}
for _idx, _mname in enumerate(MONTH_NAMES, 1):
    _DEFAULT_MONTH_LOOKUP[_mname.lower()] = _idx
    _DEFAULT_MONTH_LOOKUP[_mname[:3].lower()] = _idx
_DEFAULT_MONTH_LOOKUP['sept'] = 9

CALENDAR_PRESETS = {
    'gregorian': {
        'enabled': False,
        'name': 'Standard Gregorian (BCE/CE)',
        'preset': 'gregorian',
        'year_offset': 0,
        'hide_zero_year': True,
        'bce_label': 'BCE',
        'ce_label': 'CE',
        'show_ce_label': False,
        'months': [],
        'eras': [],
    },
    'bc_ad': {
        'enabled': True,
        'name': 'Ancient History (BC / AD)',
        'preset': 'bc_ad',
        'year_offset': 0,
        'hide_zero_year': True,
        'bce_label': 'BC',
        'ce_label': 'AD',
        'show_ce_label': False,
        'months': [],
        'eras': [],
    },
    'roman_auc': {
        'enabled': True,
        'name': 'Roman Ab Urbe Condita (AUC)',
        'preset': 'roman_auc',
        'year_offset': 753,
        'hide_zero_year': True,
        'bce_label': 'Before Founding',
        'ce_label': 'AUC',
        'show_ce_label': True,
        'months': [],
        'eras': [],
    },
    'fantasy_ages': {
        'enabled': True,
        'name': 'Chronicle Ages (1st / 2nd / 3rd Age)',
        'preset': 'fantasy_ages',
        'year_offset': 0,
        'hide_zero_year': True,
        'bce_label': 'Before Ages',
        'ce_label': '',
        'show_ce_label': True,
        'months': [],
        'eras': [
            {'name': 'First Age', 'abbr': 'FA', 'start_year': 1, 'reset_numbering': True},
            {'name': 'Second Age', 'abbr': 'SA', 'start_year': 1001, 'reset_numbering': True},
            {'name': 'Third Age', 'abbr': 'TA', 'start_year': 2001, 'reset_numbering': True},
        ],
    },
    'dalereckoning': {
        'enabled': True,
        'name': 'Calendar of Harptos (DR)',
        'preset': 'dalereckoning',
        'year_offset': 0,
        'hide_zero_year': True,
        'bce_label': 'BDR',
        'ce_label': 'DR',
        'show_ce_label': True,
        'months': [
            'Hammer', 'Alturiak', 'Ches', 'Tarsakh', 'Mirtul', 'Kythorn',
            'Flamerule', 'Eleasis', 'Eleint', 'Marpenoth', 'Uktar', 'Nightal',
        ],
        'eras': [],
    },
}


def is_astro_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_astro_month(year: int, month: int) -> int:
    if month in (1, 3, 5, 7, 8, 10, 12):
        return 31
    if month in (4, 6, 9, 11):
        return 30
    if month == 2:
        return 29 if is_astro_leap_year(year) else 28
    raise ValueError(f"Invalid month: {month}")


def astro_to_jdn(year: int, month: int, day: int) -> int:
    """Converts astronomical proleptic Gregorian (year, month, day) to integer JDN."""
    if month < 1 or month > 12:
        raise ValueError(f"Month out of range: {month}")
    max_d = days_in_astro_month(year, month)
    if day < 1 or day > max_d:
        raise ValueError(f"Day {day} out of range for {year}-{month:02d}")
    y = int(year) - (1 if month <= 2 else 0)
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + int(day) - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468 + 2440588


def jdn_to_astro(jdn: int) -> tuple[int, int, int]:
    """Converts integer JDN to astronomical proleptic Gregorian (year, month, day)."""
    z = int(jdn) - 2440588 + 719468
    era = z // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + (3 if mp < 10 else -9)
    y += 1 if m <= 2 else 0
    return (int(y), int(m), int(d))


def date_to_jdn(d) -> int | None:
    if d is None or d == '':
        return None
    if isinstance(d, datetime.datetime):
        d = d.date()
    if isinstance(d, datetime.date):
        return d.toordinal() + 1721425
    if isinstance(d, str):
        jdn, _ = parse_historical_date(d)
        return jdn
    return None


def jdn_to_date_or_none(jdn: int | None) -> datetime.date | None:
    if jdn is None:
        return None
    year, month, day = jdn_to_astro(int(jdn))
    if 1 <= year <= 9999:
        return datetime.date(year, month, day)
    return None


def parts_to_iso(year: int, month: int, day: int) -> str:
    if year < 0:
        return f"-{abs(year):04d}-{month:02d}-{day:02d}"
    if year > 9999:
        return f"+{year:05d}-{month:02d}-{day:02d}"
    return f"{year:04d}-{month:02d}-{day:02d}"


def jdn_to_iso(jdn: int | None) -> str | None:
    if jdn is None:
        return None
    year, month, day = jdn_to_astro(int(jdn))
    return parts_to_iso(year, month, day)


def _coerce_jdn(val) -> int | None:
    if val is None or val == '':
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, (datetime.date, datetime.datetime)):
        return date_to_jdn(val)
    jdn, _ = parse_historical_date(val)
    return jdn


_VALID_COARSE_GRANULARITIES = frozenset({'day', 'month', 'year', 'decade', 'century'})
_VALID_COARSE_PRECISIONS = frozenset({'exact', 'circa', 'before', 'after', 'decade'})


def normalize_coarse_date_fields(jdn, granularity=None, precision=None, *, allow_exact_year=False):
    """
    Enforces consistency between a JDN, `granularity`, and `precision`.
    Returns `(anchored_jdn, eff_granularity, eff_precision)`:
      - Year-granularity dates anchor to YYYY-01-01 and default precision to 'circa'
        (never 'exact' unless `allow_exact_year=True`).
      - Month-granularity dates anchor to YYYY-MM-01 and default precision to 'month'
        (unless 'circa'/'before'/'after').
      - Null JDN returns `(None, None, None)`.
    """
    if jdn is None:
        return None, None, None

    gran = str(granularity or 'day').strip().lower()
    if gran not in _VALID_COARSE_GRANULARITIES:
        gran = 'day'

    y, m, _ = jdn_to_astro(int(jdn))
    if gran in ('year', 'decade', 'century'):
        jdn = astro_to_jdn(y, 1, 1)
    elif gran == 'month':
        jdn = astro_to_jdn(y, m, 1)

    prec = str(precision or '').strip().lower()
    if prec in ('circa', 'before', 'after'):
        eff_prec = prec
    elif gran == 'decade':
        eff_prec = 'decade'
    elif gran == 'century':
        eff_prec = 'circa'
    elif gran == 'year':
        eff_prec = 'exact' if (allow_exact_year and prec == 'exact') else 'circa'
    elif gran == 'month':
        eff_prec = 'month'
    elif prec in _VALID_COARSE_PRECISIONS:
        eff_prec = prec
    else:
        eff_prec = 'exact'

    return int(jdn), gran, eff_prec


def normalize_calendar_config(raw) -> dict:
    """Validates and normalizes a Timeline's optional custom calendar skin JSON."""
    if not raw or not isinstance(raw, dict):
        return {}
    enabled = bool(raw.get('enabled', False))
    preset = str(raw.get('preset') or 'gregorian').strip()[:32]
    if preset not in (*CALENDAR_PRESETS.keys(), 'custom'):
        preset = 'custom'

    name = str(raw.get('name') or '').strip()[:80]
    try:
        year_offset = int(raw.get('year_offset') or 0)
    except (TypeError, ValueError):
        year_offset = 0
    year_offset = max(-1000000, min(1000000, year_offset))

    hide_zero_year = bool(raw.get('hide_zero_year', True))
    bce_label = str(raw.get('bce_label') if raw.get('bce_label') is not None else 'BCE').strip()[:20] or 'BCE'
    ce_label = str(raw.get('ce_label') if raw.get('ce_label') is not None else 'CE').strip()[:20]
    show_ce_label = bool(raw.get('show_ce_label', False))

    raw_months = raw.get('months') or []
    months = []
    if isinstance(raw_months, list) and len(raw_months) == 12:
        cleaned = [str(m or '').strip()[:40] for m in raw_months]
        if all(cleaned):
            months = cleaned

    raw_eras = raw.get('eras') or []
    eras = []
    if isinstance(raw_eras, list):
        for item in raw_eras[:20]:
            if not isinstance(item, dict):
                continue
            ename = str(item.get('name') or '').strip()[:50]
            abbr = str(item.get('abbr') or '').strip()[:16]
            if not ename and not abbr:
                continue
            try:
                start_year = int(item.get('start_year'))
            except (TypeError, ValueError):
                continue
            eras.append({
                'name': ename or abbr,
                'abbr': abbr or ename[:6],
                'start_year': max(-1000000, min(1000000, start_year)),
                'reset_numbering': bool(item.get('reset_numbering', True)),
            })
        eras.sort(key=lambda e: e['start_year'])

    return {
        'enabled': enabled,
        'name': name,
        'preset': preset,
        'year_offset': year_offset,
        'hide_zero_year': hide_zero_year,
        'bce_label': bce_label,
        'ce_label': ce_label,
        'show_ce_label': show_ce_label,
        'months': months,
        'eras': eras,
    }


def _active_cal(calendar_config) -> dict | None:
    if not isinstance(calendar_config, dict) or not calendar_config.get('enabled'):
        return None
    return normalize_calendar_config(calendar_config)


def _month_lookup_for_cal(cal: dict | None) -> dict[str, int]:
    lookup = dict(_DEFAULT_MONTH_LOOKUP)
    if cal and len(cal.get('months') or []) == 12:
        for idx, mname in enumerate(cal['months'], 1):
            clean = mname.strip().lower()
            if clean:
                lookup[clean] = idx
                if len(clean) >= 3 and clean[:3] not in lookup:
                    lookup[clean[:3]] = idx
    return lookup


def _display_year_to_astro(year_val: int, era_token: str | None, cal: dict | None) -> int | None:
    """Maps a parsed year + optional era/epoch token to astronomical Gregorian year."""
    tok_raw = (era_token or '').strip()
    tok = re.sub(r'\.', '', tok_raw).lower()
    offset = cal.get('year_offset', 0) if cal else 0
    hide_zero = cal.get('hide_zero_year', True) if cal else True

    if cal and cal.get('eras') and tok:
        for era in cal['eras']:
            if tok in (era['abbr'].lower(), era['name'].lower()):
                shifted = (era['start_year'] + year_val - 1) if era.get('reset_numbering', True) else year_val
                return shifted - offset

    bce_toks = {'bce', 'bc'}
    ce_toks = {'ce', 'ad'}
    if cal:
        if cal.get('bce_label'):
            bce_toks.add(re.sub(r'\.', '', cal['bce_label']).strip().lower())
        if cal.get('ce_label'):
            ce_toks.add(re.sub(r'\.', '', cal['ce_label']).strip().lower())

    if tok in bce_toks:
        if hide_zero and year_val <= 0:
            return None
        shifted = (1 - year_val) if hide_zero else -abs(year_val)
        return shifted - offset

    if tok in ce_toks:
        return year_val - offset

    if tok:
        return None

    # No explicit era token: apply year_offset if custom calendar active
    return year_val - offset


def parse_historical_date(val, calendar_config=None) -> tuple[int | None, str | None]:
    """
    Parses canonical ISO strings (CE & BCE), partial dates, human BCE/CE dates,
    or custom calendar strings into ``(jdn, inferred_granularity)``.
    Returns ``(None, None)`` if blank or invalid.
    """
    if val is None or val == '':
        return None, None
    if isinstance(val, bool):
        return None, None
    if isinstance(val, (datetime.date, datetime.datetime)):
        return date_to_jdn(val), 'day'
    if isinstance(val, int):
        return val, 'day'

    s = str(val).strip()
    if not s:
        return None, None

    # 1. Canonical astronomical ISO (always standard proleptic astronomical year):
    #    1881-10-26, -0043-03-15, 0000-01-01, +10191-01-01
    m = re.fullmatch(r'([+-]?\d{1,6})-(\d{1,2})-(\d{1,2})', s)
    if m and not re.search(r'[A-Za-z]', s):
        try:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            return astro_to_jdn(y, mo, d), 'day'
        except ValueError:
            return None, None

    # Partial astronomical ISO YYYY-MM or -YYYY-MM
    m = re.fullmatch(r'([+-]?\d{1,6})-(\d{1,2})', s)
    if m:
        try:
            y, mo = int(m.group(1)), int(m.group(2))
            return astro_to_jdn(y, mo, 1), 'month'
        except ValueError:
            return None, None

    cal = _active_cal(calendar_config)

    # Signed or padded integer astronomical year (e.g. "-43", "0000", "1881")
    if re.fullmatch(r'[+-]\d{1,6}', s) or (s.isdigit() and len(s) == 4 and int(s) == 0):
        try:
            y = int(s)
            return astro_to_jdn(y, 1, 1), 'year'
        except ValueError:
            return None, None

    # Plain unsigned integer year (e.g. "1881" or "44" with active year_offset)
    if re.fullmatch(r'\d{1,6}', s):
        y = int(s) - (cal.get('year_offset', 0) if cal else 0)
        try:
            return astro_to_jdn(y, 1, 1), 'year'
        except ValueError:
            return None, None

    # Strip leading uncertainty keywords if user typed "c. 44 BCE" or "by April 1878" into a date box
    clean_s = re.sub(
        r'^(?:c\.|ca\.|circa|about|approx\.?|around|bef\.|before|by|prior\s+to|aft\.|after|since)\s+',
        '',
        s,
        flags=re.I,
    ).strip()

    # Decade format: "1880s", "40s BCE"
    m = re.fullmatch(r'(\d{1,6})s(?:\s+([A-Za-z][A-Za-z0-9.\s-]{0,30}))?', clean_s, flags=re.I)
    if m:
        y_raw = int(m.group(1))
        y = _display_year_to_astro(y_raw, m.group(2), cal)
        if y is not None:
            try:
                return astro_to_jdn(y, 1, 1), 'decade'
            except ValueError:
                return None, None

    # Century format: "19th century", "19th c.", "5th century BCE", "5th c. BCE"
    m = re.fullmatch(
        r'(\d{1,3})(?:st|nd|rd|th)\s+(?:century|c\.?)(?:\s+([A-Za-z][A-Za-z0-9.\s-]{0,30}))?',
        clean_s,
        flags=re.I,
    )
    if m:
        c_num = int(m.group(1))
        if c_num >= 1:
            era_tok = m.group(2)
            tok_norm = re.sub(r'\.', '', (era_tok or '')).strip().lower()
            if tok_norm in {'bce', 'bc'}:
                y = _display_year_to_astro(c_num * 100, era_tok, cal)
            else:
                y = _display_year_to_astro((c_num - 1) * 100 + 1, era_tok, cal)
            if y is not None:
                try:
                    return astro_to_jdn(y, 1, 1), 'century'
                except ValueError:
                    return None, None

    # Numeric date + era suffix: "44-03-15 BCE", "44-03 BCE", "44 BCE", "Year 3019 TA"
    clean_s_no_yr = re.sub(r'^year\s+', '', clean_s, flags=re.I).strip()
    m = re.fullmatch(r'(\d{1,6})(?:-(\d{1,2})(?:-(\d{1,2}))?)?\s+([A-Za-z][A-Za-z0-9.\s-]{0,30})', clean_s_no_yr)
    if m:
        y_raw = int(m.group(1))
        mo = int(m.group(2)) if m.group(2) else 1
        d = int(m.group(3)) if m.group(3) else 1
        gran = 'day' if m.group(3) else ('month' if m.group(2) else 'year')
        y = _display_year_to_astro(y_raw, m.group(4), cal)
        if y is not None:
            try:
                return astro_to_jdn(y, mo, d), gran
            except ValueError:
                return None, None

    # Named month formats: "March 15, 44 BCE", "15 March 44 BCE", "March 44 BCE", "15 Hammer 1492 DR"
    month_lookup = _month_lookup_for_cal(cal)

    # Pattern A: "<Month> <Day>, <Year>[ <Era>]" or "<Month> <Year>[ <Era>]"
    m = re.fullmatch(
        r'([A-Za-z\u00C0-\u024F\'-]+)\s+(?:(\d{1,2})\s*,?\s+)?(\d{1,6})(?:\s+([A-Za-z][A-Za-z0-9.\s-]{0,30}))?',
        clean_s_no_yr,
    )
    if m and m.group(1).lower() in month_lookup:
        mo = month_lookup[m.group(1).lower()]
        d = int(m.group(2)) if m.group(2) else 1
        gran = 'day' if m.group(2) else 'month'
        y = _display_year_to_astro(int(m.group(3)), m.group(4), cal)
        if y is not None:
            try:
                return astro_to_jdn(y, mo, d), gran
            except ValueError:
                return None, None

    # Pattern B: "<Day> <Month> <Year>[ <Era>]"
    m = re.fullmatch(
        r'(\d{1,2})\s+([A-Za-z\u00C0-\u024F\'-]+),?\s+(\d{1,6})(?:\s+([A-Za-z][A-Za-z0-9.\s-]{0,30}))?',
        clean_s_no_yr,
    )
    if m and m.group(2).lower() in month_lookup:
        mo = month_lookup[m.group(2).lower()]
        d = int(m.group(1))
        y = _display_year_to_astro(int(m.group(3)), m.group(4), cal)
        if y is not None:
            try:
                return astro_to_jdn(y, mo, d), 'day'
            except ValueError:
                return None, None

    return None, None


def _resolve_display_year(astro_year: int, calendar_config=None) -> tuple[int, str, bool]:
    """
    Returns ``(display_year, suffix_label, is_before_epoch)`` for an astronomical year
    under optional ``calendar_config``.
    """
    cal = _active_cal(calendar_config)
    if not cal:
        if astro_year <= 0:
            return (1 - astro_year, 'BCE', True)
        return (astro_year, '', False)

    shifted = astro_year + cal.get('year_offset', 0)
    eras = cal.get('eras') or []
    hide_zero = cal.get('hide_zero_year', True)

    if eras:
        chosen = None
        for era in eras:
            if shifted >= era['start_year']:
                chosen = era
        if chosen is not None:
            disp_y = (shifted - chosen['start_year'] + 1) if chosen.get('reset_numbering', True) else shifted
            suffix = chosen.get('abbr') or chosen.get('name') or ''
            return (disp_y, suffix if cal.get('show_ce_label', True) else '', False)

    if shifted <= 0:
        disp_y = (1 - shifted) if hide_zero else shifted
        return (disp_y, cal.get('bce_label', 'BCE'), True)

    suffix = cal.get('ce_label', '') if cal.get('show_ce_label', False) else ''
    return (shifted, suffix, False)


def _month_name(month: int, calendar_config=None) -> str:
    cal = _active_cal(calendar_config)
    if cal and len(cal.get('months') or []) == 12:
        return cal['months'][month - 1]
    return MONTH_NAMES[month - 1]


def format_year_short(val, calendar_config=None) -> str:
    jdn = _coerce_jdn(val)
    if jdn is None:
        return ''
    year, _, _ = jdn_to_astro(jdn)
    disp_y, suffix, _ = _resolve_display_year(year, calendar_config)
    return f"{disp_y} {suffix}".strip()


def format_historical_date(val, precision='exact', granularity='day', calendar_config=None) -> str:
    """
    Formats a JDN, ``datetime.date``, or canonical ISO string with precision,
    granularity, BCE support, and optional custom calendar skin.
    """
    jdn = _coerce_jdn(val)
    if jdn is None:
        return ''

    year, month, day = jdn_to_astro(jdn)
    disp_y, suffix, is_before = _resolve_display_year(year, calendar_config)
    suffix_part = f" {suffix}" if suffix else ""

    granularity = granularity or 'day'
    if granularity == 'day' and precision in ('year', 'month'):
        granularity = precision
    if precision == 'decade' or granularity == 'decade':
        decade = (abs(disp_y) // 10) * 10
        if disp_y < 0 and not is_before:
            base = f"-{decade}s{suffix_part}"
        else:
            base = f"{decade}s{suffix_part}"
        if precision == 'circa':
            return f"c. {base}"
        if precision == 'before':
            return f"bef. {base}"
        if precision == 'after':
            return f"aft. {base}"
        return base

    if granularity == 'century':
        c_num = ((max(1, abs(disp_y)) - 1) // 100) + 1
        if 11 <= (c_num % 100) <= 13:
            ord_suf = 'th'
        else:
            ord_suf = {1: 'st', 2: 'nd', 3: 'rd'}.get(c_num % 10, 'th')
        base = f"{c_num}{ord_suf} c.{suffix_part}"
    elif granularity == 'year':
        base = f"{disp_y}{suffix_part}"
    elif granularity == 'month':
        m_name = _month_name(month, calendar_config)
        base = f"{m_name} {disp_y}{suffix_part}"
    else:
        m_name = _month_name(month, calendar_config)
        base = f"{m_name} {day}, {disp_y}{suffix_part}"

    if precision == 'circa':
        return f"c. {base}"
    if precision == 'before':
        return f"bef. {base}"
    if precision == 'after':
        return f"aft. {base}"
    return base


def compute_age_jdn(birth_jdn: int | None, target_jdn: int | None) -> int | None:
    """Computes whole elapsed years between ``birth_jdn`` and ``target_jdn`` (works across BCE/CE)."""
    if birth_jdn is None or target_jdn is None:
        return None
    by, bm, bd = jdn_to_astro(int(birth_jdn))
    ty, tm, td = jdn_to_astro(int(target_jdn))
    age = ty - by - (1 if (tm, td) < (bm, bd) else 0)
    return age if age >= 0 else None
