(function () {
  'use strict';

  window.TW = window.TW || {};

  const MONTHS = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
  ];

  const DEFAULT_MONTH_MAP = {};
  MONTHS.forEach((m, idx) => {
    DEFAULT_MONTH_MAP[m.toLowerCase()] = idx + 1;
    DEFAULT_MONTH_MAP[m.slice(0, 3).toLowerCase()] = idx + 1;
  });
  DEFAULT_MONTH_MAP.sept = 9;

  const CALENDAR_PRESETS = {
    gregorian: {
      enabled: false,
      name: 'Standard Gregorian (BCE/CE)',
      preset: 'gregorian',
      year_offset: 0,
      hide_zero_year: true,
      bce_label: 'BCE',
      ce_label: 'CE',
      show_ce_label: false,
      months: [],
      eras: [],
    },
    bc_ad: {
      enabled: true,
      name: 'Ancient History (BC / AD)',
      preset: 'bc_ad',
      year_offset: 0,
      hide_zero_year: true,
      bce_label: 'BC',
      ce_label: 'AD',
      show_ce_label: false,
      months: [],
      eras: [],
    },
    roman_auc: {
      enabled: true,
      name: 'Roman Ab Urbe Condita (AUC)',
      preset: 'roman_auc',
      year_offset: 753,
      hide_zero_year: true,
      bce_label: 'Before Founding',
      ce_label: 'AUC',
      show_ce_label: true,
      months: [],
      eras: [],
    },
    fantasy_ages: {
      enabled: true,
      name: 'Chronicle Ages (1st / 2nd / 3rd Age)',
      preset: 'fantasy_ages',
      year_offset: 0,
      hide_zero_year: true,
      bce_label: 'Before Ages',
      ce_label: '',
      show_ce_label: true,
      months: [],
      eras: [
        { name: 'First Age', abbr: 'FA', start_year: 1, reset_numbering: true },
        { name: 'Second Age', abbr: 'SA', start_year: 1001, reset_numbering: true },
        { name: 'Third Age', abbr: 'TA', start_year: 2001, reset_numbering: true },
      ],
    },
    dalereckoning: {
      enabled: true,
      name: 'Calendar of Harptos (DR)',
      preset: 'dalereckoning',
      year_offset: 0,
      hide_zero_year: true,
      bce_label: 'BDR',
      ce_label: 'DR',
      show_ce_label: true,
      months: [
        'Hammer', 'Alturiak', 'Ches', 'Tarsakh', 'Mirtul', 'Kythorn',
        'Flamerule', 'Eleasis', 'Eleint', 'Marpenoth', 'Uktar', 'Nightal',
      ],
      eras: [],
    },
  };

  function getActiveCalendarConfig() {
    const selectedIds = (window.TW.api?.getSelectedTimelines?.() || []).map(Number);
    const metaList = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    for (const id of selectedIds) {
      const tl = metaList.find(t => Number(t.id) === id);
      if (tl && tl.calendar_config && tl.calendar_config.enabled) {
        return tl.calendar_config;
      }
    }
    return null;
  }

  function _daysInAstroMonth(year, month) {
    if ([1, 3, 5, 7, 8, 10, 12].includes(month)) return 31;
    if ([4, 6, 9, 11].includes(month)) return 30;
    if (month === 2) {
      const leap = (year % 4 === 0) && (year % 100 !== 0 || year % 400 === 0);
      return leap ? 29 : 28;
    }
    return 0;
  }

  function parseHistoricalIso(isoStr) {
    if (!isoStr) return null;
    const raw = String(isoStr).trim().split('T')[0];
    const m = raw.match(/^([+-]?\d{1,6})-(\d{1,2})-(\d{1,2})$/);
    if (!m) return null;
    const year = parseInt(m[1], 10);
    const month = parseInt(m[2], 10);
    const day = parseInt(m[3], 10);
    const maxD = _daysInAstroMonth(year, month);
    if (!maxD || day < 1 || day > maxD) return null;
    return { year, month, day };
  }

  function partsToIso(year, month, day) {
    const mm = String(month).padStart(2, '0');
    const dd = String(day).padStart(2, '0');
    if (year < 0) return `-${String(Math.abs(year)).padStart(4, '0')}-${mm}-${dd}`;
    if (year > 9999) return `+${String(year).padStart(5, '0')}-${mm}-${dd}`;
    return `${String(year).padStart(4, '0')}-${mm}-${dd}`;
  }

  function _displayYearToAstro(yearVal, eraToken, cal) {
    const tok = String(eraToken || '').replace(/\./g, '').trim().toLowerCase();
    const offset = cal ? Number(cal.year_offset || 0) : 0;
    const hideZero = cal ? (cal.hide_zero_year !== false) : true;

    if (cal && Array.isArray(cal.eras) && tok) {
      for (const era of cal.eras) {
        const abbr = String(era.abbr || '').toLowerCase();
        const ename = String(era.name || '').toLowerCase();
        if (tok === abbr || tok === ename) {
          const shifted = era.reset_numbering !== false ? (Number(era.start_year) + yearVal - 1) : yearVal;
          return shifted - offset;
        }
      }
    }

    const bceToks = new Set(['bce', 'bc']);
    const ceToks = new Set(['ce', 'ad']);
    if (cal) {
      if (cal.bce_label) bceToks.add(String(cal.bce_label).replace(/\./g, '').trim().toLowerCase());
      if (cal.ce_label) ceToks.add(String(cal.ce_label).replace(/\./g, '').trim().toLowerCase());
    }

    if (bceToks.has(tok)) {
      if (hideZero && yearVal <= 0) return null;
      const shifted = hideZero ? (1 - yearVal) : -Math.abs(yearVal);
      return shifted - offset;
    }
    if (ceToks.has(tok)) return yearVal - offset;
    if (tok) return null;
    return yearVal - offset;
  }

  function parseUserDateInput(rawStr, calOverride = undefined) {
    if (rawStr === null || rawStr === undefined) return null;
    const s = String(rawStr).trim();
    if (!s) return null;

    // 1. Canonical astronomical ISO (always exact proleptic Gregorian)
    const exactIso = parseHistoricalIso(s);
    if (exactIso) {
      return { ...exactIso, iso: partsToIso(exactIso.year, exactIso.month, exactIso.day), inferredGranularity: 'day' };
    }
    const partialIso = s.match(/^([+-]?\d{1,6})-(\d{1,2})$/);
    if (partialIso) {
      const y = parseInt(partialIso[1], 10);
      const mo = parseInt(partialIso[2], 10);
      if (mo >= 1 && mo <= 12) {
        return { year: y, month: mo, day: 1, iso: partsToIso(y, mo, 1), inferredGranularity: 'month' };
      }
      return null;
    }

    const cal = calOverride !== undefined ? calOverride : getActiveCalendarConfig();
    const activeCal = (cal && cal.enabled) ? cal : null;

    if (/^[+-]\d{1,6}$/.test(s) || s === '0000' || s === '0') {
      const y = parseInt(s, 10);
      return { year: y, month: 1, day: 1, iso: partsToIso(y, 1, 1), inferredGranularity: 'year' };
    }
    if (/^\d{1,6}$/.test(s)) {
      const y = parseInt(s, 10) - (activeCal ? Number(activeCal.year_offset || 0) : 0);
      return { year: y, month: 1, day: 1, iso: partsToIso(y, 1, 1), inferredGranularity: 'year' };
    }

    const cleanS = s.replace(/^(?:c\.|ca\.|circa|bef\.|before|aft\.|after)\s+/i, '').trim();
    const noYearWord = cleanS.replace(/^year\s+/i, '').trim();

    let m = noYearWord.match(/^(\d{1,6})(?:-(\d{1,2})(?:-(\d{1,2}))?)?\s+([A-Za-z][A-Za-z0-9.\s-]{0,30})$/);
    if (m) {
      const yRaw = parseInt(m[1], 10);
      const mo = m[2] ? parseInt(m[2], 10) : 1;
      const d = m[3] ? parseInt(m[3], 10) : 1;
      const gran = m[3] ? 'day' : (m[2] ? 'month' : 'year');
      const y = _displayYearToAstro(yRaw, m[4], activeCal);
      if (y !== null && _daysInAstroMonth(y, mo) >= d && d >= 1) {
        return { year: y, month: mo, day: d, iso: partsToIso(y, mo, d), inferredGranularity: gran };
      }
    }

    const monthLookup = { ...DEFAULT_MONTH_MAP };
    if (activeCal && Array.isArray(activeCal.months) && activeCal.months.length === 12) {
      activeCal.months.forEach((mn, idx) => {
        const clean = String(mn || '').trim().toLowerCase();
        if (clean) {
          monthLookup[clean] = idx + 1;
          if (clean.length >= 3 && !monthLookup[clean.slice(0, 3)]) {
            monthLookup[clean.slice(0, 3)] = idx + 1;
          }
        }
      });
    }

    m = noYearWord.match(/^([A-Za-z\u00C0-\u024F'-]+)\s+(?:(\d{1,2})\s*,?\s+)?(\d{1,6})(?:\s+([A-Za-z][A-Za-z0-9.\s-]{0,30}))?$/);
    if (m && monthLookup[m[1].toLowerCase()]) {
      const mo = monthLookup[m[1].toLowerCase()];
      const d = m[2] ? parseInt(m[2], 10) : 1;
      const gran = m[2] ? 'day' : 'month';
      const y = _displayYearToAstro(parseInt(m[3], 10), m[4], activeCal);
      if (y !== null && _daysInAstroMonth(y, mo) >= d && d >= 1) {
        return { year: y, month: mo, day: d, iso: partsToIso(y, mo, d), inferredGranularity: gran };
      }
    }

    m = noYearWord.match(/^(\d{1,2})\s+([A-Za-z\u00C0-\u024F'-]+),?\s+(\d{1,6})(?:\s+([A-Za-z][A-Za-z0-9.\s-]{0,30}))?$/);
    if (m && monthLookup[m[2].toLowerCase()]) {
      const mo = monthLookup[m[2].toLowerCase()];
      const d = parseInt(m[1], 10);
      const y = _displayYearToAstro(parseInt(m[3], 10), m[4], activeCal);
      if (y !== null && _daysInAstroMonth(y, mo) >= d && d >= 1) {
        return { year: y, month: mo, day: d, iso: partsToIso(y, mo, d), inferredGranularity: 'day' };
      }
    }

    return null;
  }

  function isoToJsDate(isoStr) {
    const p = parseHistoricalIso(isoStr);
    if (!p) return null;
    const d = new Date(0);
    d.setUTCFullYear(p.year, p.month - 1, p.day);
    d.setUTCHours(12, 0, 0, 0);
    return d;
  }

  function isoToTimeMs(isoStr) {
    const d = isoToJsDate(isoStr);
    return d ? d.getTime() : NaN;
  }

  function jsDateToIso(jsDate) {
    if (!jsDate || Number.isNaN(jsDate.getTime())) return null;
    return partsToIso(jsDate.getUTCFullYear(), jsDate.getUTCMonth() + 1, jsDate.getUTCDate());
  }

  function addDaysToIso(isoStr, deltaDays) {
    const d = isoToJsDate(isoStr);
    if (!d) return null;
    d.setUTCDate(d.getUTCDate() + Number(deltaDays || 0));
    return jsDateToIso(d);
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function renderMarkdown(text) {
    if (!text) return '';
    const html = typeof marked !== 'undefined'
      ? marked.parse(String(text), { breaks: true, gfm: true })
      : escapeHtml(text).replace(/\n/g, '<br>');
    return typeof DOMPurify !== 'undefined' ? DOMPurify.sanitize(html) : html;
  }

  function _resolveDisplayYear(astroYear, cal) {
    if (!cal || !cal.enabled) {
      if (astroYear <= 0) return { dispYear: 1 - astroYear, suffix: 'BCE', isBefore: true, eraName: '' };
      return { dispYear: astroYear, suffix: '', isBefore: false, eraName: '' };
    }
    const shifted = astroYear + Number(cal.year_offset || 0);
    const hideZero = cal.hide_zero_year !== false;
    const eras = Array.isArray(cal.eras) ? cal.eras : [];
    if (eras.length) {
      let chosen = null;
      for (const era of eras) {
        if (shifted >= Number(era.start_year)) chosen = era;
      }
      if (chosen) {
        const dispYear = chosen.reset_numbering !== false ? (shifted - Number(chosen.start_year) + 1) : shifted;
        const suffix = cal.show_ce_label !== false ? (chosen.abbr || chosen.name || '') : '';
        return { dispYear, suffix, isBefore: false, eraName: chosen.name || chosen.abbr || '' };
      }
    }
    if (shifted <= 0) {
      const dispYear = hideZero ? (1 - shifted) : shifted;
      return { dispYear, suffix: cal.bce_label || 'BCE', isBefore: true, eraName: '' };
    }
    const suffix = cal.show_ce_label ? (cal.ce_label || '') : '';
    return { dispYear: shifted, suffix, isBefore: false, eraName: cal.name || '' };
  }

  function _monthName(month, cal) {
    if (cal && cal.enabled && Array.isArray(cal.months) && cal.months.length === 12) {
      return cal.months[month - 1] || MONTHS[month - 1];
    }
    return MONTHS[month - 1] || '';
  }

  function formatDate(isoStr, precision = 'exact', granularity = 'day', calOverride = undefined) {
    if (!isoStr) return '';
    const parsed = parseHistoricalIso(isoStr) || parseUserDateInput(isoStr, calOverride);
    if (!parsed) return String(isoStr);
    const { year, month, day } = parsed;
    const cal = calOverride !== undefined ? calOverride : getActiveCalendarConfig();
    const { dispYear, suffix, isBefore } = _resolveDisplayYear(year, cal);
    const suffixPart = suffix ? ` ${suffix}` : '';

    let effPrec = precision || 'exact';
    let effGran = granularity || parsed.inferredGranularity || 'day';
    if (effGran === 'day' && (effPrec === 'year' || effPrec === 'month')) {
      effGran = effPrec;
    }

    let base;
    if (effPrec === 'decade' || effGran === 'decade') {
      const decade = Math.floor(Math.abs(dispYear) / 10) * 10;
      base = (dispYear < 0 && !isBefore) ? `-${decade}s${suffixPart}` : `${decade}s${suffixPart}`;
    } else if (effGran === 'century') {
      const cNum = Math.floor((Math.max(1, Math.abs(dispYear)) - 1) / 100) + 1;
      const mod100 = cNum % 100;
      const ordSuf = (mod100 >= 11 && mod100 <= 13) ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' }[cNum % 10] || 'th');
      base = `${cNum}${ordSuf} c.${suffixPart}`;
    } else if (effGran === 'year') {
      base = `${dispYear}${suffixPart}`;
    } else if (effGran === 'month') {
      base = `${_monthName(month, cal)} ${dispYear}${suffixPart}`.trim();
    } else {
      base = `${_monthName(month, cal)} ${day}, ${dispYear}${suffixPart}`.trim();
    }

    if (effPrec === 'circa') return `c. ${base}`;
    if (effPrec === 'before') return `bef. ${base}`;
    if (effPrec === 'after') return `aft. ${base}`;
    return base;
  }

  function formatAxisLabel(dateObj, scale, isMajor = false, calOverride = undefined) {
    if (!dateObj) return '';
    let y; let m; let d; let hh; let mm;
    if (typeof dateObj.year === 'function' && typeof dateObj.month === 'function') {
      y = dateObj.year();
      m = dateObj.month() + 1;
      d = dateObj.date();
      hh = dateObj.hour();
      mm = dateObj.minute();
    } else {
      const dt = dateObj instanceof Date ? dateObj : new Date(dateObj);
      if (Number.isNaN(dt.getTime())) return '';
      y = dt.getFullYear();
      m = dt.getMonth() + 1;
      d = dt.getDate();
      hh = dt.getHours();
      mm = dt.getMinutes();
    }
    const cal = calOverride !== undefined ? calOverride : getActiveCalendarConfig();
    const { dispYear, suffix, eraName } = _resolveDisplayYear(y, cal);
    const suffixPart = suffix ? ` ${suffix}` : '';
    const monthFull = _monthName(m, cal);
    const monthShort = monthFull.slice(0, 3);

    if (isMajor) {
      if (scale === 'year') return (cal && cal.enabled && eraName && !suffix) ? eraName : '';
      if (scale === 'month' || scale === 'week') return `${dispYear}${suffixPart}`;
      if (scale === 'day' || scale === 'weekday') return `${monthFull} ${dispYear}${suffixPart}`;
      return `${monthShort} ${d}, ${dispYear}${suffixPart}`;
    }

    if (scale === 'year') return `${dispYear}${suffixPart}`;
    if (scale === 'month') return monthShort;
    if (scale === 'week') return `${monthShort} ${d}`;
    if (scale === 'day' || scale === 'weekday') return d === 1 ? `${d} ${monthShort}` : `${d}`;
    if (scale === 'hour') return `${String(hh).padStart(2, '0')}:00`;
    if (scale === 'minute' || scale === 'second') return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;
    return `${dispYear}${suffixPart}`;
  }

  function computeAgeAtDate(birthIso, eventIso) {
    const b = parseHistoricalIso(birthIso);
    const e = parseHistoricalIso(eventIso);
    if (!b || !e) return null;
    let age = e.year - b.year;
    if (e.month < b.month || (e.month === b.month && e.day < b.day)) {
      age -= 1;
    }
    return age >= 0 ? age : null;
  }

  function astroToJdn(year, month, day) {
    const y = Number(year) - (month <= 2 ? 1 : 0);
    const era = Math.floor(y / 400);
    const yoe = y - era * 400;
    const doy = Math.floor((153 * (month + (month > 2 ? -3 : 9)) + 2) / 5) + Number(day) - 1;
    const doe = yoe * 365 + Math.floor(yoe / 4) - Math.floor(yoe / 100) + doy;
    return era * 146097 + doe - 719468 + 2440588;
  }

  function isoToJdn(isoStr) {
    const p = parseHistoricalIso(isoStr);
    if (!p) return null;
    return astroToJdn(p.year, p.month, p.day);
  }

  function jsDateToJdn(jsDate) {
    if (!jsDate || Number.isNaN(jsDate.getTime())) return null;
    return astroToJdn(jsDate.getUTCFullYear(), jsDate.getUTCMonth() + 1, jsDate.getUTCDate());
  }

  function formatTimeRange(startTime, endTime) {
    const st = startTime ? String(startTime).slice(0, 5) : '';
    const et = endTime ? String(endTime).slice(0, 5) : '';
    if (st && et) return `${st}–${et}`;
    return st || et || '';
  }

  function compareEventsChronologically(a, b) {
    const aJdn = a.start_date_jdn !== undefined && a.start_date_jdn !== null ? Number(a.start_date_jdn) : isoToJdn(a.start_date || a.start);
    const bJdn = b.start_date_jdn !== undefined && b.start_date_jdn !== null ? Number(b.start_date_jdn) : isoToJdn(b.start_date || b.start);
    if (aJdn !== bJdn) {
      if (aJdn === null) return 1;
      if (bJdn === null) return -1;
      return aJdn - bJdn;
    }
    const aTime = a.start_time ? String(a.start_time) : '';
    const bTime = b.start_time ? String(b.start_time) : '';
    if (aTime !== bTime) {
      if (!aTime) return 1;
      if (!bTime) return -1;
      return aTime.localeCompare(bTime);
    }
    const aOrd = a.day_order !== null && a.day_order !== undefined ? Number(a.day_order) : null;
    const bOrd = b.day_order !== null && b.day_order !== undefined ? Number(b.day_order) : null;
    if (aOrd !== bOrd) {
      if (aOrd === null) return 1;
      if (bOrd === null) return -1;
      return aOrd - bOrd;
    }
    const aTitle = String(a.event_title || a.title || a.content || '');
    const bTitle = String(b.event_title || b.title || b.content || '');
    const tCmp = aTitle.localeCompare(bTitle);
    if (tCmp !== 0) return tCmp;
    return Number(a.id || 0) - Number(b.id || 0);
  }

  function formatAliasTooltip(displayName, canonicalName, validFrom, validTo, extra = '') {
    const parts = [];
    if (displayName && canonicalName && displayName !== canonicalName) {
      parts.push(`Canonical: ${canonicalName}`);
      if (validFrom || validTo) {
        const fromLabel = validFrom ? formatDate(validFrom) : '…';
        const toLabel = validTo ? formatDate(validTo) : '…';
        parts.push(`Alias used: ${fromLabel} – ${toLabel}`);
      }
    }
    if (extra) parts.push(extra);
    return parts.join(' · ');
  }

  function formatCanonicalAliasTooltip(canonicalName, aliasName, validFrom, validTo, extra = '') {
    const parts = [];
    if (aliasName && canonicalName && aliasName !== canonicalName) {
      parts.push(`Historical alias: ${aliasName}`);
      if (validFrom || validTo) {
        const fromLabel = validFrom ? formatDate(validFrom) : '…';
        const toLabel = validTo ? formatDate(validTo) : '…';
        parts.push(`(${fromLabel} – ${toLabel})`);
      }
    }
    if (extra) parts.push(extra);
    return parts.join(' · ');
  }

  function formatAgeBadge(age, precision = 'exact', label = null) {
    if (label) return label;
    if (age === null || age === undefined) return '';
    if (precision === 'circa' || precision === 'decade') return `c. age ${age}`;
    if (precision === 'before') return `age ≥${age}`;
    if (precision === 'after') return `age ≤${age}`;
    return `age ${age}`;
  }

  function wireHistoricalDateInputs(rootEl = document) {
    if (!rootEl || typeof rootEl.querySelectorAll !== 'function') return;
    rootEl.querySelectorAll('input[data-hist-date]').forEach(inp => {
      if (inp.dataset.histWired) return;
      inp.dataset.histWired = '1';
      let hint = inp.parentElement?.querySelector(`.tw-date-preview[data-for="${inp.name || inp.id || ''}"]`);
      if (!hint && !inp.classList.contains('m-bk-start') && !inp.classList.contains('m-bk-end') && !inp.classList.contains('m-alias-from') && !inp.classList.contains('m-alias-to')) {
        hint = document.createElement('div');
        hint.className = 'tw-date-preview';
        hint.style.cssText = 'font-size:10.5px;color:var(--text-muted);min-height:14px;margin-top:2px;';
        inp.insertAdjacentElement('afterend', hint);
      }
      const update = () => {
        const raw = (inp.value || '').trim();
        if (!raw) {
          inp.style.borderColor = '';
          if (hint) hint.textContent = '';
          return;
        }
        const parsed = parseUserDateInput(raw);
        if (!parsed) {
          inp.style.borderColor = 'var(--rose)';
          if (hint) {
            hint.style.color = 'var(--rose)';
            hint.textContent = 'Use YYYY-MM-DD or e.g. "44 BCE" / "March 15, 44 BCE"';
          }
        } else {
          inp.style.borderColor = '';
          if (hint) {
            hint.style.color = 'var(--text-muted)';
            hint.textContent = `→ ${formatDate(parsed.iso, 'exact', parsed.inferredGranularity)}`;
          }
        }
      };
      inp.addEventListener('input', update);
      update();
    });
  }

  function renderSourceTierBadge(tier, label) {
    if (!tier || tier === 'unspecified') return '';
    const tip = 'Indicates proximity to the event, not guaranteed truth.';
    const styles = {
      primary:      ['Primary',      '#047857', 'rgba(16,185,129,.14)', 'rgba(16,185,129,.35)'],
      contemporary: ['Contemporary', '#1d4ed8', 'rgba(37,99,235,.12)',  'rgba(37,99,235,.32)'],
      memoir:       ['Memoir',       '#b45309', 'rgba(217,119,6,.13)',  'rgba(217,119,6,.34)'],
      secondary:    ['Secondary',    '#475569', 'rgba(100,116,139,.13)','rgba(100,116,139,.32)'],
      folklore:     ['Folklore',     '#be123c', 'rgba(225,29,72,.12)',  'rgba(225,29,72,.32)'],
    };
    const [fallbackLabel, fg, bg, border] = styles[tier] || styles.secondary;
    const text = label || fallbackLabel;
    return `<span title="${escapeHtml(tip)}" style="cursor:help;display:inline-flex;align-items:center;padding:1px 6px;border-radius:999px;font-size:10px;font-weight:700;letter-spacing:.02em;color:${fg};background:${bg};border:1px solid ${border};vertical-align:middle;">${escapeHtml(text)}</span>`;
  }

  function _renderDisputeCardHtml(d, fieldName, hasEdit) {
    const srcObj = d.source && typeof d.source === 'object' ? d.source : null;
    const srcTitle = srcObj && srcObj.title ? escapeHtml(srcObj.title) : 'Attributed Account';
    const pinpoint = d.citation_detail ? ` <span style="color:var(--text-secondary);font-weight:600;">— ${escapeHtml(d.citation_detail)}</span>` : '';
    const tierBadge = srcObj ? renderSourceTierBadge(srcObj.source_tier, srcObj.source_tier_label) : '';
    const srcLink = srcObj && srcObj.url
      ? ` <a href="${escapeHtml(srcObj.url)}" target="_blank" rel="noopener" style="color:var(--accent-text);" title="Open source"><i class="fa-solid fa-arrow-up-right-from-square" style="font-size:10px;"></i></a>`
      : '';
    const actionsHtml = (hasEdit && d.id)
      ? `<div style="display:inline-flex;align-items:center;gap:2px;flex-shrink:0;">
           <button type="button" data-edit-disputed-fact="${d.id}" data-df-field="${escapeHtml(d.field_name || fieldName)}" data-df-source="${d.source_id || (srcObj && srcObj.id) || ''}" data-df-val="${escapeHtml(d.alternative_value || '')}" data-df-notes="${escapeHtml(d.notes || '')}" data-df-claim-label="${escapeHtml(d.claim_label || '')}" data-df-citation-detail="${escapeHtml(d.citation_detail || '')}" data-df-note-id="${d.disputed_note_id || ''}" title="Edit competing account" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:2px 4px;font-size:11px;"><i class="fa-solid fa-pen"></i></button>
           <button type="button" data-toggle-resolve-dispute="${d.id}" title="Mark dispute resolved" style="border:none;background:transparent;color:var(--emerald);cursor:pointer;padding:2px 4px;font-size:11.5px;"><i class="fa-solid fa-check"></i></button>
           <button type="button" data-delete-disputed-fact="${d.id}" title="Remove competing account" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;">&times;</button>
         </div>`
      : '';
    const notes = d.notes ? `<div style="margin-top:4px;font-size:11.5px;color:var(--text-secondary);font-style:italic;">${escapeHtml(d.notes)}</div>` : '';
    const noteLabel = d.disputed_note_label ? `<strong>${escapeHtml(d.disputed_note_label)}:</strong> ` : '';
    const noteLink = (d.disputed_note_id && d.disputed_note_text)
      ? `<div style="margin-top:4px;font-size:11px;color:var(--text-muted);border-left:2px solid var(--rose);padding-left:6px;"><button type="button" data-jump-note="${d.disputed_note_id}" style="border:none;background:transparent;padding:0;color:var(--rose);font-weight:700;cursor:pointer;font-size:inherit;">Contests note:</button> ${noteLabel}&ldquo;${escapeHtml(d.disputed_note_text.slice(0, 90))}${d.disputed_note_text.length > 90 ? '…' : ''}&rdquo;</div>`
      : '';
    return `
      <div id="m-dispute-${d.id || ''}" class="tw-dispute-box" style="margin-top:8px;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px;">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:11.5px;">
            <i class="fa-solid fa-scale-unbalanced" style="color:var(--rose);"></i>
            <strong>${srcTitle}</strong>${pinpoint}${srcLink}
            ${tierBadge}
          </div>
          ${actionsHtml}
        </div>
        <div style="font-size:12.5px;line-height:1.5;">${escapeHtml(d.alternative_value)}</div>
        ${noteLink}
        ${notes}
      </div>`;
  }

  const _HISTORIOGRAPHICAL_LABEL_MAP = {
    'staged disputed fact': 'Competing Account',
    'staged source account': 'Competing Account',
    'final pass ai review': 'Alternative Claim',
    'staged person': 'Biographical Mention',
    'staged location': 'Place Mention',
    'staged event': 'Event Quote',
    'staged relationship': 'Relationship Mention',
    'staged sourced note': 'Source Excerpt',
  };

  function formatHistoriographicalLabel(label, fallback = '') {
    const raw = String(label || '').trim();
    if (!raw) return fallback;
    const mapped = _HISTORIOGRAPHICAL_LABEL_MAP[raw.toLowerCase()];
    if (mapped) return mapped;
    if (/^staged\s+/i.test(raw)) return 'Source Mention';
    return raw;
  }

  function renderDisputedFacts(disputedMap, fieldName, canEdit = null) {
    if (!disputedMap || !disputedMap[fieldName] || !disputedMap[fieldName].length) return '';
    const hasEdit = canEdit !== null
      ? Boolean(canEdit)
      : Boolean(window.TIMEWRIT_CONFIG && (window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff));
    const items = disputedMap[fieldName];
    const grouped = new Map();
    const ungrouped = [];
    items.forEach(d => {
      const lbl = formatHistoriographicalLabel(d.claim_label, '');
      if (lbl) {
        if (!grouped.has(lbl)) grouped.set(lbl, []);
        grouped.get(lbl).push(d);
      } else {
        ungrouped.push(d);
      }
    });

    let html = ungrouped.map(d => _renderDisputeCardHtml(d, fieldName, hasEdit)).join('');
    grouped.forEach((groupItems, lbl) => {
      html += `
        <div class="tw-dispute-group" style="margin-top:10px;padding:8px 10px;border:1px solid rgba(225,29,72,.22);border-radius:8px;background:rgba(225,29,72,.03);">
          <div style="font-size:11px;font-weight:700;color:var(--rose);text-transform:uppercase;letter-spacing:.04em;margin-bottom:2px;">
            <i class="fa-solid fa-comments" style="margin-right:5px;"></i>${escapeHtml(lbl)}
          </div>
          ${groupItems.map(d => _renderDisputeCardHtml(d, fieldName, hasEdit)).join('')}
        </div>`;
    });
    return html;
  }

  function renderSourcesList(sourceRefs, citations = []) {
    const pinpointsBySource = new Map();
    (citations || []).forEach(c => {
      if (!c || !c.source_id || !c.citation_detail) return;
      const sid = Number(c.source_id);
      if (!pinpointsBySource.has(sid)) pinpointsBySource.set(sid, []);
      const arr = pinpointsBySource.get(sid);
      if (!arr.includes(c.citation_detail)) arr.push(c.citation_detail);
    });

    const seen = new Set();
    const items = [];
    (sourceRefs || []).forEach(ref => {
      const id = typeof ref === 'object' && ref ? ref.id : ref;
      if (!id || seen.has(id)) return;
      seen.add(id);
      const src = window.TW.state.sourcesById[id] || (typeof ref === 'object' ? ref : null);
      if (!src) return;
      const meta = [src.author, src.publication_date].filter(Boolean).join(', ');
      const pinpoints = pinpointsBySource.get(Number(id)) || [];
      const pinpointHtml = pinpoints.length ? ` — <span style="font-weight:600;color:var(--text-primary);">${escapeHtml(pinpoints.join('; '))}</span>` : '';
      const tierBadge = renderSourceTierBadge(src.source_tier, src.source_tier_label);
      const link = src.url
        ? ` <a href="${escapeHtml(src.url)}" target="_blank" rel="noopener" style="color:var(--accent-text);" title="External link"><i class="fa-solid fa-arrow-up-right-from-square" style="font-size:10px;"></i></a>`
        : '';
      const titleHtml = src.id
        ? `<a href="/sources/${src.id}/" style="color:var(--text-primary);font-weight:700;" title="Cross-examine this source">${escapeHtml(src.title)}</a>`
        : `<strong>${escapeHtml(src.title)}</strong>`;
      items.push(`<li style="margin-bottom:5px;">${titleHtml}${meta ? ` (${escapeHtml(meta)})` : ''}${pinpointHtml} ${tierBadge}${link}</li>`);
    });
    if (!items.length) return '';
    return `
      <div>
        <div class="tw-section-label">Citations &amp; Sources</div>
        <ol style="margin:0;padding-left:18px;font-size:12.5px;color:var(--text-secondary);">${items.join('')}</ol>
      </div>`;
  }

  const LICENSE_PRESETS = [
    'Public Domain',
    'CC0',
    'CC BY 2.0',
    'CC BY 4.0',
    'CC BY-SA 3.0',
    'CC BY-SA 4.0',
    'Fair Use / Local Archive',
  ];

  function getLicenseDeedUrl(licenseStr) {
    const raw = (licenseStr || '').trim();
    if (!raw) return null;
    const norm = raw.toLowerCase().replace(/\s+/g, ' ');
    if (norm === 'public domain' || norm === 'public domain mark' || norm === 'pdm') {
      return 'https://creativecommons.org/publicdomain/mark/1.0/';
    }
    if (norm === 'cc0' || norm === 'cc0 1.0' || norm === 'cc-0') {
      return 'https://creativecommons.org/publicdomain/zero/1.0/';
    }
    const ccMatch = norm.match(/^cc[\s-]+(by(?:-sa|-nc|-nd|-nc-sa|-nc-nd)?)\s+(\d+\.\d+)$/i);
    if (ccMatch) {
      return `https://creativecommons.org/licenses/${ccMatch[1].toLowerCase()}/${ccMatch[2]}/`;
    }
    return null;
  }

  function _safeHttpUrl(url) {
    const raw = (url || '').trim();
    if (!raw) return null;
    try {
      const parsed = new URL(raw, window.location.origin);
      if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
        return parsed.href;
      }
    } catch (_) {
      return null;
    }
    return null;
  }

  function renderImageCreditHtml({ attribution, sourceUrl, license } = {}, opts = {}) {
    const attr = (attribution || '').trim();
    const safeSrc = _safeHttpUrl(sourceUrl);
    const lic = (license || '').trim();
    if (!attr && !safeSrc && !lic) return '';

    const light = Boolean(opts.light);
    const textColor = light ? 'rgba(255,255,255,0.85)' : 'var(--text-muted)';
    const linkColor = light ? '#93c5fd' : 'var(--accent-text)';
    const borderColor = light ? 'rgba(255,255,255,0.25)' : 'var(--border-subtle)';

    const parts = [];
    if (attr && safeSrc) {
      parts.push(`<a href="${escapeHtml(safeSrc)}" target="_blank" rel="noopener" style="color:${linkColor};text-decoration:underline;text-underline-offset:2px;">${escapeHtml(attr)}</a>`);
    } else if (attr) {
      parts.push(`<span>${escapeHtml(attr)}</span>`);
    } else if (safeSrc) {
      parts.push(`<a href="${escapeHtml(safeSrc)}" target="_blank" rel="noopener" style="color:${linkColor};text-decoration:underline;text-underline-offset:2px;">Source</a>`);
    }

    if (lic) {
      const deedUrl = getLicenseDeedUrl(lic);
      if (deedUrl) {
        parts.push(`<a href="${escapeHtml(deedUrl)}" target="_blank" rel="noopener" style="color:${linkColor};border:1px solid ${borderColor};border-radius:4px;padding:0 4px;font-size:10px;text-decoration:none;white-space:nowrap;">${escapeHtml(lic)}</a>`);
      } else {
        parts.push(`<span style="border:1px solid ${borderColor};border-radius:4px;padding:0 4px;font-size:10px;white-space:nowrap;">${escapeHtml(lic)}</span>`);
      }
    }

    return `<div class="tw-img-credit" style="font-size:11px;line-height:1.35;color:${textColor};display:flex;flex-wrap:wrap;align-items:center;gap:5px;margin-top:4px;">${parts.join(' <span aria-hidden="true">·</span> ')}</div>`;
  }

  function extractWikimediaFileTitle(url) {
    const raw = (url || '').trim();
    if (!raw) return null;
    try {
      const parsed = new URL(raw);
      if (!/commons\.wikimedia\.org$/i.test(parsed.hostname)) return null;
      const match = parsed.pathname.match(/\/wiki\/(File:[^#?]+)/i);
      if (!match) return null;
      return decodeURIComponent(match[1]).replace(/_/g, ' ');
    } catch (_) {
      return null;
    }
  }

  function _stripHtmlText(html) {
    if (!html) return '';
    const tmp = document.createElement('div');
    tmp.innerHTML = String(html);
    return (tmp.textContent || tmp.innerText || '').replace(/\s+/g, ' ').trim();
  }

  async function fetchWikimediaCommonsAttribution(url) {
    const fileTitle = extractWikimediaFileTitle(url);
    if (!fileTitle) return null;
    const apiUrl = `https://commons.wikimedia.org/w/api.php?action=query&prop=imageinfo&iiprop=extmetadata&format=json&origin=*&titles=${encodeURIComponent(fileTitle)}`;
    try {
      const resp = await fetch(apiUrl);
      if (!resp.ok) return null;
      const data = await resp.json();
      const pages = data?.query?.pages;
      if (!pages) return null;
      const page = Object.values(pages)[0];
      const meta = page?.imageinfo?.[0]?.extmetadata;
      if (!meta) return null;
      const artist = _stripHtmlText(meta.Artist?.value);
      const credit = _stripHtmlText(meta.Credit?.value);
      const license = _stripHtmlText(meta.LicenseShortName?.value);
      let attribution = '';
      if (artist && credit && !credit.toLowerCase().includes(artist.toLowerCase())) {
        attribution = `${artist} (${credit})`;
      } else {
        attribution = artist || credit || '';
      }
      if (attribution && !/wikimedia/i.test(attribution)) {
        attribution = `${attribution}, via Wikimedia Commons`;
      }
      return {
        attribution: attribution.slice(0, 300),
        license: license.slice(0, 100),
      };
    } catch (_) {
      return null;
    }
  }

  function wireWikimediaAutofill(urlInput, attrInput, licInput, statusEl) {
    if (!urlInput) return;
    let lastChecked = '';
    const runLookup = async () => {
      const url = (urlInput.value || '').trim();
      if (!url || url === lastChecked) return;
      if (!extractWikimediaFileTitle(url)) return;
      lastChecked = url;
      if (statusEl) {
        statusEl.textContent = 'Looking up Wikimedia Commons metadata…';
        statusEl.style.display = 'block';
      }
      const res = await fetchWikimediaCommonsAttribution(url);
      if (!res) {
        if (statusEl) statusEl.textContent = 'Could not auto-fill Wikimedia metadata.';
        return;
      }
      let filled = false;
      if (attrInput && !attrInput.value.trim() && res.attribution) {
        attrInput.value = res.attribution;
        filled = true;
      }
      if (licInput && !licInput.value.trim() && res.license) {
        licInput.value = res.license;
        filled = true;
      }
      if (statusEl) {
        statusEl.textContent = filled
          ? 'Auto-filled credit/license from Wikimedia Commons.'
          : 'Wikimedia Commons metadata checked (existing fields kept).';
      }
    };
    urlInput.addEventListener('paste', () => setTimeout(runLookup, 0));
    urlInput.addEventListener('change', runLookup);
  }

  function getCsrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    if (match) return decodeURIComponent(match[1]);
    return (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.csrfToken) || '';
  }

  window.TW.utils = {
    CALENDAR_PRESETS,
    LICENSE_PRESETS,
    escapeHtml,
    renderMarkdown,
    getActiveCalendarConfig,
    parseHistoricalIso,
    partsToIso,
    parseUserDateInput,
    isoToJsDate,
    isoToTimeMs,
    jsDateToIso,
    addDaysToIso,
    astroToJdn,
    isoToJdn,
    jsDateToJdn,
    formatDate,
    formatAxisLabel,
    formatTimeRange,
    compareEventsChronologically,
    formatAliasTooltip,
    formatCanonicalAliasTooltip,
    formatAgeBadge,
    wireHistoricalDateInputs,
    computeAgeAtDate,
    renderSourceTierBadge,
    formatHistoriographicalLabel,
    renderDisputedFacts,
    renderSourcesList,
    getLicenseDeedUrl,
    renderImageCreditHtml,
    extractWikimediaFileTitle,
    fetchWikimediaCommonsAttribution,
    wireWikimediaAutofill,
    getCsrfToken,
  };
})();
