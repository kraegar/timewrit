(function () {
  'use strict';

  window.TW = window.TW || {};

  let timelineInstance = null;
  let itemsDataSet = null;
  let groupsDataSet = null;
  let playbackTimer = null;
  let playbackMinMs = 0;
  let playbackMaxMs = 0;

  const TIMELINE_PALETTE = [
    '#2563eb', // Blue
    '#7c3aed', // Purple
    '#059669', // Emerald
    '#d97706', // Amber
    '#db2777', // Pink
    '#0891b2', // Cyan
    '#dc2626', // Red
    '#4f46e5', // Indigo
  ];

  function _hexToRgba(hex, alpha) {
    const clean = String(hex || '').replace('#', '').trim();
    if (!/^[0-9a-fA-F]{6}$/.test(clean)) return `rgba(100, 116, 139, ${alpha})`;
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }

  function _buildTimelinePaletteMap() {
    const map = new Map();
    const metaList = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    metaList.forEach((tl, idx) => {
      const color = TIMELINE_PALETTE[idx % TIMELINE_PALETTE.length];
      map.set(tl.name, color);
    });
    let extraIdx = metaList.length;
    (window.TW.state.events || []).forEach(ev => {
      (ev.timelines || []).forEach(name => {
        if (!map.has(name)) {
          map.set(name, TIMELINE_PALETTE[extraIdx % TIMELINE_PALETTE.length]);
          extraIdx += 1;
        }
      });
    });
    return map;
  }

  function _getEvidenceState(ev) {
    const hasDisputedFacts = ev.disputed_facts && Object.keys(ev.disputed_facts).length > 0;
    const hasDisputedNotes = (ev.sourced_notes || []).some(n => (n.dispute_group || '').trim().length > 0);
    if (hasDisputedFacts || hasDisputedNotes) return 'disputed';

    const hasOpenQuestions = (ev.research_questions || []).some(q => q && q.status === 'open');
    if (ev.needs_research === true || hasOpenQuestions) return 'needs_research';

    const sourcesById = window.TW.state.sourcesById || {};
    const hasPrimaryCit = (ev.citations || []).some(c => {
      const src = c && sourcesById[c.source_id];
      return src && src.source_tier === 'primary';
    });
    const hasPrimaryNote = (ev.sourced_notes || []).some(n => {
      const src = n && ((n.source && n.source.source_tier ? n.source : null) || sourcesById[n.source_id]);
      return src && src.source_tier === 'primary';
    });
    if (hasPrimaryCit || hasPrimaryNote) return 'primary';

    return 'secondary';
  }

  function _resolveEventColorMeta(ev, effectiveMode, timelinePaletteMap, isShared = false, laneColorOverride = null) {
    const classes = [];
    let styleStr = '';
    const isDark = document.documentElement.classList.contains('dark');
    const tintAlpha = isDark ? 0.18 : 0.08;

    if (effectiveMode === 'none') {
      classes.push('tw-color-none');
    } else if (effectiveMode === 'evidence') {
      const evState = _getEvidenceState(ev);
      if (evState === 'disputed') classes.push('tw-ev-disputed');
      else if (evState === 'needs_research') classes.push('tw-ev-needs-research');
      else if (evState === 'primary') classes.push('tw-ev-primary');
      else classes.push('tw-ev-secondary');
    } else if (effectiveMode === 'timeline') {
      const primaryTl = (ev.timelines && ev.timelines.length) ? ev.timelines[0] : null;
      const accent = laneColorOverride || (primaryTl ? timelinePaletteMap.get(primaryTl) : null) || '#64748b';
      classes.push('tw-color-custom');
      styleStr = `--tw-card-accent:${accent};--tw-card-tint:${_hexToRgba(accent, tintAlpha)};`;
    } else {
      // 'tag' (default)
      const firstTag = (ev.tags && ev.tags.length) ? ev.tags[0] : null;
      const rawColor = firstTag && /^#[0-9a-fA-F]{6}$/.test(String(firstTag.color || '').trim())
        ? firstTag.color.trim()
        : '#64748b';
      classes.push('tw-color-custom');
      styleStr = `--tw-card-accent:${rawColor};--tw-card-tint:${_hexToRgba(rawColor, tintAlpha)};`;
    }

    if (isShared) classes.push('tw-event-shared');
    return { classes, styleStr };
  }

  function _getEffectiveColorMode() {
    const chosen = window.TW.state.colorBy || 'tag';
    if (window.TW.state.compareMode && chosen === 'tag') {
      return 'timeline';
    }
    return chosen;
  }

  function _renderStatusLegend(effectiveMode, timelinePaletteMap, compareCtx, hasShared = false) {
    const el = document.getElementById('m-timeline-legend');
    if (!el) return;
    const { escapeHtml } = window.TW.utils;
    const parts = [];

    if (effectiveMode === 'evidence') {
      parts.push(`
        <span class="tw-legend-pill">
          <span class="tw-legend-item"><span class="tw-dot" style="background:#e11d48;"></span> Disputed</span>
          <span class="tw-legend-item"><span class="tw-dot" style="background:#d97706;"></span> Needs Research</span>
          <span class="tw-legend-item"><span class="tw-dot" style="background:#059669;"></span> Primary-Sourced</span>
          <span class="tw-legend-item"><span class="tw-dot" style="background:#3b82f6;"></span> Secondary / Uncited</span>
        </span>`);
    } else if (effectiveMode === 'timeline') {
      const entries = [];
      if (compareCtx && compareCtx.active) {
        if (compareCtx.lane1.label) entries.push([compareCtx.lane1.label, TIMELINE_PALETTE[0]]);
        if (compareCtx.lane2.label) entries.push([compareCtx.lane2.label, TIMELINE_PALETTE[1]]);
      } else {
        const activeTlNames = new Set();
        (window.TW.state.events || []).forEach(ev => (ev.timelines || []).forEach(n => activeTlNames.add(n)));
        Array.from(activeTlNames).slice(0, 6).forEach(name => {
          entries.push([name, timelinePaletteMap.get(name) || '#64748b']);
        });
      }
      if (entries.length) {
        parts.push(`
          <span class="tw-legend-pill">
            ${entries.map(([lbl, col]) => `<span class="tw-legend-item"><span class="tw-dot" style="background:${escapeHtml(col)};"></span> ${escapeHtml(lbl)}</span>`).join('')}
            ${compareCtx && compareCtx.active && compareCtx.bothSelected && hasShared ? '<span class="tw-legend-item"><span class="tw-shared-badge" style="margin:0;">Shared</span> Both</span>' : ''}
          </span>`);
      }
    }

    parts.push(`<span class="tw-legend-item" title="Event has an approximate or uncertain date (circa, before, after, or decade)"><span class="tw-legend-uncertain">c.</span> Approx. Date</span>`);
    parts.push(`<span class="tw-legend-item" style="opacity:.8;"><span style="background:rgba(124,58,237,.14);border-left:2px solid rgba(124,58,237,.5);width:12px;height:10px;display:inline-block;"></span> Era Band</span>`);
    parts.push(`<span class="tw-legend-item" style="opacity:.75;"><span style="border:1px dashed var(--text-muted);width:12px;height:8px;border-radius:3px;display:inline-block;"></span> Auto Birth/Death</span>`);
    el.innerHTML = parts.join('');
  }

  let hoverPreviewEl = null;

  function _getHoverPreview() {
    if (!hoverPreviewEl) {
      hoverPreviewEl = document.createElement('div');
      hoverPreviewEl.id = 'm-timeline-hover-preview';
      hoverPreviewEl.className = 'tw-hover-preview hidden';
      document.body.appendChild(hoverPreviewEl);
    }
    return hoverPreviewEl;
  }

  function _hideHoverPreview() {
    if (hoverPreviewEl) hoverPreviewEl.classList.add('hidden');
  }

  function _showHoverPreview(item, clientX, clientY) {
    if (!item || !item.thumbUrl) {
      _hideHoverPreview();
      return;
    }
    const { escapeHtml } = window.TW.utils;
    const el = _getHoverPreview();
    const countBadge = item.thumbCount > 1
      ? `<span class="tw-hover-preview-count"><i class="fa-solid fa-images" style="margin-right:3px;"></i>${item.thumbCount}</span>`
      : '';
    const subParts = [item.dateLabel, item.locationName].filter(Boolean).join(' · ');
    el.innerHTML = `
      <div class="tw-hover-preview-img-wrap">
        <img src="${escapeHtml(item.thumbUrl)}" alt="">
        ${countBadge}
      </div>
      <div class="tw-hover-preview-meta">
        <div class="tw-hover-preview-title">${escapeHtml(item.labelText || item.content || '')}</div>
        ${subParts ? `<div class="tw-hover-preview-sub">${escapeHtml(subParts)}</div>` : ''}
      </div>`;
    el.classList.remove('hidden');

    const pad = 14;
    const w = 240;
    const h = el.offsetHeight || 200;
    let left = clientX + pad;
    let top = clientY - h - pad;
    if (left + w > window.innerWidth - 8) left = Math.max(8, clientX - w - pad);
    if (top < 8) top = Math.min(window.innerHeight - h - 8, clientY + pad);
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
  }

  function _renderItemTemplate(item) {
    if (item.isEraBand) {
      const bandWrap = document.createElement('span');
      bandWrap.className = 'tw-era-band-label';
      bandWrap.dataset.openEraEvent = String(item.eventId || '');
      bandWrap.title = item.tooltipText || item.content || '';
      bandWrap.textContent = item.labelText || item.content || '';
      return bandWrap;
    }
    const wrap = document.createElement('span');
    wrap.className = 'tw-vis-label';
    if (item.isSubEvent) {
      const pre = document.createElement('span');
      pre.className = 'tw-sub-prefix';
      pre.title = 'Nested sub-event';
      pre.textContent = '↳';
      wrap.appendChild(pre);
    }
    if (item.thumbUrl) {
      const cam = document.createElement('i');
      cam.className = 'fa-solid fa-camera tw-photo-dot';
      cam.setAttribute('aria-hidden', 'true');
      wrap.appendChild(cam);
    }
    if (item.uncertaintyPrefix) {
      const prec = document.createElement('span');
      prec.className = 'tw-prec-badge';
      prec.title = `Approximate / uncertain date (${item.dateLabel || item.uncertaintyPrefix})`;
      prec.textContent = item.uncertaintyPrefix;
      wrap.appendChild(prec);
    }
    if (item.timeLabel) {
      const tBadge = document.createElement('span');
      tBadge.className = 'tw-time-badge';
      tBadge.textContent = item.timeLabel;
      wrap.appendChild(tBadge);
    }
    const titleSpan = document.createElement('span');
    titleSpan.textContent = item.labelText !== undefined ? item.labelText : (item.content || '');
    wrap.appendChild(titleSpan);
    if (item.isShared) {
      const sh = document.createElement('span');
      sh.className = 'tw-shared-badge';
      sh.title = 'Shared across both compared entities';
      sh.textContent = 'Shared';
      wrap.appendChild(sh);
    }
    if (Array.isArray(item.rollupSources) && item.rollupSources.length) {
      const rb = document.createElement('span');
      rb.className = 'tw-rollup-badge';
      rb.title = `From sub-timeline: ${item.rollupSources.join(', ')}`;
      rb.textContent = item.rollupSources[0];
      wrap.appendChild(rb);
    }
    if (item.childCount > 0) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `tw-nest-toggle${item.isExpanded ? ' expanded' : ''}`;
      btn.dataset.toggleParent = String(item.eventId || item.id);
      btn.title = `${item.isExpanded ? 'Collapse' : 'Expand'} ${item.childCount} nested event(s)`;
      btn.textContent = `${item.isExpanded ? '−' : '+'} ${item.childCount}`;
      wrap.appendChild(btn);
    }
    return wrap;
  }

  function _compareVisItems(a, b) {
    const aJdn = a.sortJdn ?? 0;
    const bJdn = b.sortJdn ?? 0;
    if (aJdn !== bJdn) return aJdn - bJdn;
    const aTime = a.sortTime || '';
    const bTime = b.sortTime || '';
    if (aTime !== bTime) {
      if (!aTime) return 1;
      if (!bTime) return -1;
      return aTime.localeCompare(bTime);
    }
    const aOrd = a.sortDayOrder ?? null;
    const bOrd = b.sortDayOrder ?? null;
    if (aOrd !== bOrd) {
      if (aOrd === null) return 1;
      if (bOrd === null) return -1;
      return aOrd - bOrd;
    }
    return String(a.labelText || a.content || '').localeCompare(String(b.labelText || b.content || ''));
  }

  function _layoutOptions(style) {
    const { formatAxisLabel } = window.TW.utils;
    const base = {
      height: '100%',
      stack: true,
      showCurrentTime: false,
      zoomMin: 1000 * 60 * 60,
      zoomMax: 1000 * 60 * 60 * 24 * 365 * 20000,
      margin: { item: { horizontal: 8, vertical: 6 } },
      orientation: 'top',
      align: 'center',
      order: _compareVisItems,
      tooltip: { followMouse: true, overflowMethod: 'cap' },
      template: _renderItemTemplate,
      format: {
        minorLabels: (date, scale) => formatAxisLabel(date, scale, false),
        majorLabels: (date, scale) => formatAxisLabel(date, scale, true),
      },
    };
    if (style === 'axis-bottom') {
      base.orientation = 'bottom';
    } else if (style === 'left-aligned') {
      base.align = 'left';
    } else if (style === 'compact') {
      base.margin = { item: { horizontal: 4, vertical: 2 } };
    }
    return base;
  }

  function _hasDistinctEndDate(ev) {
    if (!ev) return false;
    const rawEnd = ev.end_date !== undefined ? ev.end_date : ev.end;
    if (!rawEnd) return false;
    const startJdn = ev.start_date_jdn ?? ev.start_jdn ?? null;
    const endJdn = ev.end_date_jdn ?? ev.end_jdn ?? null;
    if (endJdn !== null && startJdn !== null) {
      return Number(endJdn) > Number(startJdn);
    }
    if (ev.end_date_jdn === null && ev.start_date_jdn !== undefined && ev.start_date_jdn !== null) {
      return false;
    }
    const rawStart = ev.start_date !== undefined ? ev.start_date : ev.start;
    if (rawStart && String(rawEnd).trim() === String(rawStart).trim()) {
      return false;
    }
    return true;
  }

  function _itemType(ev, style) {
    if (_hasDistinctEndDate(ev)) return 'range';
    return style === 'axis-bottom' ? 'box' : 'point';
  }

  function _isDateUncertain(ev) {
    const sp = ev.start_date_precision || 'exact';
    const ep = _hasDistinctEndDate(ev) ? (ev.end_date_precision || 'exact') : 'exact';
    return sp !== 'exact' || ep !== 'exact';
  }

  function _dateUncertaintyPrefix(ev) {
    const sp = ev.start_date_precision || 'exact';
    const ep = _hasDistinctEndDate(ev) ? (ev.end_date_precision || 'exact') : 'exact';
    const map = { circa: 'c.', before: 'bef.', after: 'aft.', decade: '~' };
    if (map[sp]) return map[sp];
    if (map[ep]) return '~';
    return '';
  }

  function _applySubDayTime(dt, timeStr, dayOrder, isEnd = false) {
    if (!dt) return null;
    const copy = new Date(dt.getTime());
    if (timeStr && /^\d{1,2}:\d{2}/.test(String(timeStr))) {
      const [hh, mm] = String(timeStr).split(':').map(n => parseInt(n, 10) || 0);
      copy.setUTCHours(hh, mm, 0, 0);
      return copy;
    }
    if (dayOrder !== null && dayOrder !== undefined && !Number.isNaN(Number(dayOrder))) {
      const mins = Math.max(0, Math.min(23 * 60, Number(dayOrder) * 15));
      copy.setUTCHours(Math.floor(mins / 60), mins % 60, 0, 0);
      return copy;
    }
    if (isEnd) copy.setUTCHours(23, 59, 0, 0);
    return copy;
  }

  function _buildEventTooltip(ev, dateLabel) {
    const { formatCanonicalAliasTooltip, formatAgeBadge, formatTimeRange } = window.TW.utils;
    const lines = [ev.event_title || ev.content];
    const timeRange = formatTimeRange(ev.start_time, ev.end_time);
    lines.push(timeRange ? `${dateLabel} · ${timeRange}` : dateLabel);

    if (ev.location) {
      const locName = ev.location.name || ev.location.display_name;
      const locTip = formatCanonicalAliasTooltip(locName, ev.location.display_name, ev.location.alias_valid_from, ev.location.alias_valid_to);
      let locStr = `Location: ${locName}`;
      if (locTip) locStr += ` (${locTip})`;
      if (ev.end_location) {
        const endName = ev.end_location.name || ev.end_location.display_name;
        locStr += ` → ${endName}`;
      }
      lines.push(locStr);
    }

    const parts = ev.participants || [];
    if (parts.length) {
      const pLabels = parts.slice(0, 6).map(pt => {
        const canonical = pt.name || pt.person_name || pt.display_name;
        const ageLbl = formatAgeBadge(pt.age_at_event, pt.birth_date_precision, pt.age_at_event_label);
        const aliasTip = formatCanonicalAliasTooltip(canonical, pt.display_name, pt.alias_valid_from, pt.alias_valid_to);
        let txt = ageLbl ? `${canonical} (${ageLbl})` : canonical;
        if (aliasTip) txt += ` [${aliasTip}]`;
        return txt;
      });
      if (parts.length > 6) pLabels.push(`+${parts.length - 6} more`);
      lines.push(`People: ${pLabels.join(', ')}`);
    }

    if (ev.description) {
      lines.push(ev.description.slice(0, 140) + (ev.description.length > 140 ? '…' : ''));
    }
    return lines.filter(Boolean).join('\n');
  }

  function _eventClassName(ev, isSubEvent = false, extraClasses = []) {
    const classes = ['tw-event-item'];
    if (isSubEvent) classes.push('tw-sub-event');
    if (_isDateUncertain(ev)) classes.push('tw-date-uncertain');
    extraClasses.forEach(c => { if (c) classes.push(c); });
    return classes.join(' ');
  }

  function _resolveBirthDeathCitations(person, fieldName) {
    const entityCits = (person.citations || []).filter(c => c && c.field_name === fieldName && c.source_title);
    return entityCits.map(c => c.citation_detail ? `${c.source_title} (${c.citation_detail})` : c.source_title);
  }

  function _bdMarkerUncertaintyPrefix(precision) {
    const map = { circa: 'c.', before: 'bef.', after: 'aft.', decade: '~' };
    return map[precision || 'exact'] || '';
  }

  function _buildBirthDeathMarkerItems(groupBy, groupMap) {
    if (!document.getElementById('m-show-births-deaths')?.checked) return [];
    const people = window.TW.state.people || [];
    const selectedPeople = window.TW.state.selectedFilters?.people;
    const { formatDate, isoToJsDate, escapeHtml } = window.TW.utils;
    const markerItems = [];

    const specs = [
      {
        kind: 'birth',
        prefix: 'Birth of ',
        jdnField: 'birth_date_jdn',
        dateField: 'birth_date',
        precField: 'birth_date_precision',
        granField: 'birth_date_granularity',
        locField: 'birth_location_name',
      },
      {
        kind: 'death',
        prefix: 'Death of ',
        jdnField: 'death_date_jdn',
        dateField: 'death_date',
        precField: 'death_date_precision',
        granField: 'death_date_granularity',
        locField: 'death_location_name',
      },
    ];

    people.forEach(p => {
      if (!p || !p.id) return;
      if (selectedPeople && selectedPeople.size > 0 && !selectedPeople.has(String(p.id))) return;

      specs.forEach(spec => {
        if (p[spec.jdnField] === null || p[spec.jdnField] === undefined) return;
        const iso = p[spec.dateField];
        const dt = iso ? isoToJsDate(iso) : null;
        if (!dt) return;

        const prec = p[spec.precField] || 'exact';
        const gran = p[spec.granField] || 'day';
        const dateLabel = formatDate(iso, prec, gran);
        const locName = p[spec.locField] || '';
        const cites = _resolveBirthDeathCitations(p, spec.dateField);
        const titleParts = [`${spec.prefix}${p.name} (${dateLabel})`];
        if (locName) titleParts.push(`Location: ${locName}`);
        if (cites.length) titleParts.push(`Source${cites.length > 1 ? 's' : ''}: ${cites.join('; ')}`);

        let groupKey = undefined;
        if (groupBy === 'person') {
          groupKey = p.name;
        } else if (groupBy === 'location') {
          groupKey = locName || 'Unknown Location';
        } else if (groupBy === 'timeline' || groupBy === 'story') {
          groupKey = 'Births & Deaths';
        }
        if (groupKey !== undefined && groupMap && !groupMap.has(groupKey)) {
          groupMap.set(groupKey, { id: groupKey, content: escapeHtml(groupKey) });
        }

        const label = `${spec.prefix}${p.name}`;
        markerItems.push({
          id: `bd_${spec.kind}_${p.id}`,
          personId: p.id,
          markerKind: spec.kind,
          group: groupKey,
          type: 'point',
          content: label,
          labelText: label,
          uncertaintyPrefix: _bdMarkerUncertaintyPrefix(prec),
          dateLabel,
          locationName: locName,
          start: dt,
          title: titleParts.join(' · '),
          className: `tw-auto-event tw-bd-marker${prec !== 'exact' ? ' tw-date-uncertain' : ''}`,
        });
      });
    });

    return markerItems;
  }

  function _computeNesting(events) {
    const presentIds = new Set(events.map(e => e.id));
    const childrenByParent = new Map();
    events.forEach(ev => {
      if (ev.parent_id && presentIds.has(ev.parent_id)) {
        if (!childrenByParent.has(ev.parent_id)) childrenByParent.set(ev.parent_id, []);
        childrenByParent.get(ev.parent_id).push(ev);
      }
    });

    const expanded = window.TW.state.expandedParents;
    const byId = new Map(events.map(e => [e.id, e]));

    function isVisible(ev) {
      let curr = ev;
      const seen = new Set();
      while (curr && curr.parent_id && presentIds.has(curr.parent_id) && !seen.has(curr.id)) {
        seen.add(curr.id);
        if (!expanded.has(curr.parent_id)) return false;
        curr = byId.get(curr.parent_id);
      }
      return true;
    }

    return { presentIds, childrenByParent, visibleEvents: events.filter(isVisible) };
  }

  function _eventLabelHtml(ev, childrenByParent, isSubEvent) {
    const { escapeHtml } = window.TW.utils;
    const children = childrenByParent.get(ev.id) || [];
    const prefix = isSubEvent ? '<span class="tw-sub-prefix" title="Nested sub-event">↳</span>' : '';
    let toggle = '';
    if (children.length) {
      const isExp = window.TW.state.expandedParents.has(ev.id);
      toggle = ` <button type="button" class="tw-nest-toggle ${isExp ? 'expanded' : ''}" data-toggle-parent="${ev.id}" title="${isExp ? 'Collapse' : 'Expand'} ${children.length} nested event(s)">${isExp ? '−' : '+'} ${children.length}</button>`;
    }
    return `${prefix}<span>${escapeHtml(ev.event_title || ev.content)}</span>${toggle}`;
  }

  function _matchesCompareTarget(ev, type, val) {
    if (!val) return false;
    if (type === 'person') return (ev.people || []).includes(val);
    if (type === 'location') return ev.location_name === val || ev.end_location_name === val;
    if (type === 'timeline') return (ev.timelines || []).includes(val);
    if (type === 'story') return (ev.stories || []).some(s => String(s.id) === String(val));
    return false;
  }

  function getCompareContext() {
    const active = Boolean(window.TW.state.compareMode);
    const t1 = document.getElementById('m-compare-type-1')?.value || 'person';
    const v1 = document.getElementById('m-compare-target-1')?.value || '';
    const l1 = document.getElementById('m-compare-target-1')?.selectedOptions[0]?.text || v1 || '';
    const t2 = document.getElementById('m-compare-type-2')?.value || 'person';
    const v2 = document.getElementById('m-compare-target-2')?.value || '';
    const l2 = document.getElementById('m-compare-target-2')?.selectedOptions[0]?.text || v2 || '';
    return {
      active,
      bothSelected: Boolean(v1 && v2),
      lane1: { type: t1, value: v1, label: l1 },
      lane2: { type: t2, value: v2, label: l2 },
      matchesLane: (ev, laneNum) => laneNum === 1
        ? _matchesCompareTarget(ev, t1, v1)
        : _matchesCompareTarget(ev, t2, v2),
    };
  }

  function _getTimelineMetaByName(name) {
    const metaList = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    return metaList.find(t => t.name === name) || null;
  }

  function _calendarsDiffer(calA, calB) {
    const aOn = Boolean(calA && calA.enabled);
    const bOn = Boolean(calB && calB.enabled);
    if (!aOn && !bOn) return false;
    if (aOn !== bOn) return true;
    return JSON.stringify(calA) !== JSON.stringify(calB);
  }

  function _getDualCalendarPair() {
    const ctx = getCompareContext();
    if (!ctx.active) return null;
    if (ctx.lane1.type === 'timeline' && ctx.lane2.type === 'timeline' && ctx.lane1.value && ctx.lane2.value) {
      const tlA = _getTimelineMetaByName(ctx.lane1.value);
      const tlB = _getTimelineMetaByName(ctx.lane2.value);
      const calA = (tlA && tlA.calendar_config) || {};
      const calB = (tlB && tlB.calendar_config) || {};
      if (_calendarsDiffer(calA, calB)) {
        return {
          labelA: tlA ? tlA.name : ctx.lane1.label,
          calA,
          labelB: tlB ? tlB.name : ctx.lane2.label,
          calB,
        };
      }
    }
    return null;
  }

  function _updateDualCalReadout(clientX, clientY) {
    const el = document.getElementById('m-dual-cal-readout');
    if (!el) return;
    const pair = _getDualCalendarPair();
    if (!pair || !timelineInstance) {
      el.classList.add('hidden');
      return;
    }
    const props = timelineInstance.getEventProperties({ clientX, clientY });
    if (!props || !props.time) {
      el.classList.add('hidden');
      return;
    }
    const { jsDateToIso, formatDate, escapeHtml } = window.TW.utils;
    const iso = jsDateToIso(props.time);
    if (!iso) {
      el.classList.add('hidden');
      return;
    }
    const strA = formatDate(iso, 'exact', 'day', pair.calA);
    const strB = formatDate(iso, 'exact', 'day', pair.calB);
    el.innerHTML = `<span>${escapeHtml(pair.labelA)}: <strong>${escapeHtml(strA)}</strong></span><span style="opacity:.5;">|</span><span>${escapeHtml(pair.labelB)}: <strong>${escapeHtml(strB)}</strong></span>`;
    el.classList.remove('hidden');
  }

  function _buildCompareData(events, style, effectiveMode, timelinePaletteMap) {
    const ctx = getCompareContext();
    const { formatDate, isoToJsDate, isoToJdn, formatTimeRange, escapeHtml } = window.TW.utils;
    const groups = [
      { id: 'lane1', content: `Lane 1: ${escapeHtml(ctx.lane1.label || 'Select...')}` },
      { id: 'lane2', content: `Lane 2: ${escapeHtml(ctx.lane2.label || 'Select...')}` },
    ];

    const items = [];
    let hasShared = false;
    events.forEach(ev => {
      const m1 = ctx.matchesLane(ev, 1);
      const m2 = ctx.matchesLane(ev, 2);
      if (!m1 && !m2) return;
      const isShared = Boolean(ctx.bothSelected && m1 && m2);
      if (isShared) hasShared = true;
      const startBase = isoToJsDate(ev.start);
      if (!startBase) return;
      const startDt = _applySubDayTime(startBase, ev.start_time, ev.day_order, false);
      const hasSpan = _hasDistinctEndDate(ev);
      const endBase = hasSpan && ev.end ? isoToJsDate(ev.end) : null;
      const endDt = endBase ? _applySubDayTime(endBase, ev.end_time, ev.day_order, true) : null;

      const thumbUrl = (ev.images && ev.images.length) ? ev.images[0].url : null;
      const thumbCount = (ev.images && ev.images.length) || 0;
      const dateLabel = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
      const timeLabel = formatTimeRange(ev.start_time, ev.end_time);
      const locDisplay = ev.location ? (ev.location.name || ev.location.display_name) : '';
      const tooltipText = _buildEventTooltip(ev, dateLabel);

      if (ev.is_era_band && endDt) {
        const eraFields = {
          eventId: ev.id,
          type: 'background',
          isEraBand: true,
          content: ev.event_title || ev.content,
          labelText: ev.event_title || ev.content,
          tooltipText,
          start: startDt,
          end: endDt,
          className: 'tw-era-band',
        };
        if (m1) items.push({ id: `l1_era_${ev.id}`, group: 'lane1', ...eraFields });
        if (m2) items.push({ id: `l2_era_${ev.id}`, group: 'lane2', ...eraFields });
        return;
      }

      const sortJdn = ev.start_date_jdn ?? isoToJdn(ev.start_date || ev.start) ?? 0;
      const rollupSources = window.TW.api?.getEventRollupSources?.(ev) || [];
      const baseFields = {
        eventId: ev.id,
        type: _itemType(ev, style),
        content: ev.event_title || ev.content,
        labelText: ev.event_title || ev.content,
        uncertaintyPrefix: _dateUncertaintyPrefix(ev),
        timeLabel,
        thumbUrl,
        thumbCount,
        dateLabel,
        locationName: locDisplay,
        isShared,
        rollupSources,
        sortJdn,
        sortTime: ev.start_time || '',
        sortDayOrder: ev.day_order ?? null,
        start: startDt,
        end: endDt || undefined,
        title: thumbUrl ? undefined : tooltipText,
      };
      if (m1) {
        const c1 = _resolveEventColorMeta(ev, effectiveMode, timelinePaletteMap, isShared, effectiveMode === 'timeline' ? TIMELINE_PALETTE[0] : null);
        items.push({ id: `l1_${ev.id}`, group: 'lane1', ...baseFields, className: _eventClassName(ev, false, c1.classes), style: c1.styleStr || undefined });
      }
      if (m2) {
        const c2 = _resolveEventColorMeta(ev, effectiveMode, timelinePaletteMap, isShared, effectiveMode === 'timeline' ? TIMELINE_PALETTE[1] : null);
        items.push({ id: `l2_${ev.id}`, group: 'lane2', ...baseFields, className: _eventClassName(ev, false, c2.classes), style: c2.styleStr || undefined });
      }
    });

    return { items, groups, hasShared };
  }

  function _buildGroupedData(events, groupBy, style, effectiveMode, timelinePaletteMap) {
    const groupMap = new Map();
    const items = [];
    const { presentIds, childrenByParent, visibleEvents } = _computeNesting(events);
    const { formatDate, isoToJsDate, isoToJdn, formatTimeRange } = window.TW.utils;

    visibleEvents.forEach(ev => {
      const isSub = Boolean(ev.parent_id && presentIds.has(ev.parent_id));
      let keys = [];
      if (groupBy === 'timeline') {
        keys = (ev.timelines && ev.timelines.length) ? ev.timelines : ['Unassigned'];
      } else if (groupBy === 'location') {
        const locName = ev.location ? (ev.location.name || ev.location.display_name) : null;
        keys = locName ? [locName] : ['Unknown Location'];
      } else if (groupBy === 'person') {
        const pNames = (ev.participants && ev.participants.length)
          ? ev.participants.map(p => p.name || p.person_name || p.display_name)
          : (ev.people || []);
        keys = pNames.length ? pNames : ['No People Linked'];
      } else if (groupBy === 'story') {
        keys = (ev.stories && ev.stories.length) ? ev.stories.map(s => s.title) : ['Standalone Events'];
      } else {
        keys = [null];
      }

      keys.forEach((key, idx) => {
        if (key !== null && !groupMap.has(key)) {
          groupMap.set(key, { id: key, content: window.TW.utils.escapeHtml(key) });
        }
        const children = childrenByParent.get(ev.id) || [];
        const thumbUrl = (ev.images && ev.images.length) ? ev.images[0].url : null;
        const thumbCount = (ev.images && ev.images.length) || 0;
        const startBase = isoToJsDate(ev.start);
        if (!startBase) return;
        const startDt = _applySubDayTime(startBase, ev.start_time, ev.day_order, false);
        const hasSpan = _hasDistinctEndDate(ev);
        const endBase = hasSpan && ev.end ? isoToJsDate(ev.end) : null;
        const endDt = endBase ? _applySubDayTime(endBase, ev.end_time, ev.day_order, true) : null;
        const dateLabel = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
        const timeLabel = formatTimeRange(ev.start_time, ev.end_time);
        const locDisplay = ev.location ? (ev.location.name || ev.location.display_name) : '';
        const tooltipText = _buildEventTooltip(ev, dateLabel);

        if (ev.is_era_band && endDt) {
          const firstTagColor = (ev.tags && ev.tags.length && /^#[0-9a-fA-F]{6}$/.test(String(ev.tags[0].color || ''))) ? ev.tags[0].color : '#7c3aed';
          const eraStyle = `--tw-era-tint:${_hexToRgba(firstTagColor, 0.1)};--tw-era-border:${_hexToRgba(firstTagColor, 0.45)};`;
          items.push({
            id: groupBy === 'none' ? `era_${ev.id}` : `era_${ev.id}_${idx}`,
            eventId: ev.id,
            group: key !== null ? key : undefined,
            type: 'background',
            isEraBand: true,
            content: ev.event_title || ev.content,
            labelText: ev.event_title || ev.content,
            tooltipText,
            start: startDt,
            end: endDt,
            className: 'tw-era-band',
            style: eraStyle,
          });
          return;
        }

        const colorMeta = _resolveEventColorMeta(ev, effectiveMode, timelinePaletteMap, false);
        const sortJdn = ev.start_date_jdn ?? isoToJdn(ev.start_date || ev.start) ?? 0;
        const rollupSources = window.TW.api?.getEventRollupSources?.(ev) || [];

        items.push({
          id: groupBy === 'none' ? ev.id : `${ev.id}_${idx}`,
          eventId: ev.id,
          group: key !== null ? key : undefined,
          type: _itemType(ev, style),
          content: ev.event_title || ev.content,
          labelText: ev.event_title || ev.content,
          uncertaintyPrefix: _dateUncertaintyPrefix(ev),
          timeLabel,
          thumbUrl,
          thumbCount,
          dateLabel,
          locationName: locDisplay,
          rollupSources,
          isSubEvent: isSub,
          childCount: children.length,
          isExpanded: window.TW.state.expandedParents.has(ev.id),
          sortJdn,
          sortTime: ev.start_time || '',
          sortDayOrder: ev.day_order ?? null,
          start: startDt,
          end: endDt || undefined,
          title: thumbUrl ? undefined : tooltipText,
          className: _eventClassName(ev, isSub, colorMeta.classes),
          style: colorMeta.styleStr || undefined,
        });
      });
    });

    // Optional lifespan background bar when filtering by a single person
    const selectedPeople = Array.from(window.TW.state.selectedFilters.people);
    if (selectedPeople.length === 1 && groupBy === 'none') {
      const person = window.TW.state.peopleById[Number(selectedPeople[0])];
      if (person && person.birth_date) {
        const { isoToJsDate } = window.TW.utils;
        const bStart = isoToJsDate(person.birth_date);
        const end = person.death_date ? isoToJsDate(person.death_date) : new Date();
        if (bStart && end) {
          items.push({
            id: `lifespan_${person.id}`,
            content: `${window.TW.utils.escapeHtml(person.name)} Lifespan`,
            start: bStart,
            end: end,
            type: 'background',
            className: 'lifespan-bar',
          });
        }
      }
    }

    const bdMarkers = _buildBirthDeathMarkerItems(groupBy, groupMap);
    bdMarkers.forEach(m => items.push(m));

    const groups = groupBy === 'none' ? null : Array.from(groupMap.values()).sort((a, b) => a.id.localeCompare(b.id));
    return { items, groups, bdCount: bdMarkers.length };
  }

  let nestClickWired = false;
  let suppressNextSelect = false;
  let windowSyncDebounce = null;

  function _syncTimelineWindowState() {
    if (!timelineInstance) return;
    const win = timelineInstance.getWindow();
    if (!win || !win.start || !win.end) return;
    const { jsDateToJdn, jsDateToIso } = window.TW.utils;
    const startJdn = jsDateToJdn(win.start);
    const endJdn = jsDateToJdn(win.end);
    if (startJdn !== null && endJdn !== null) {
      window.TW.state.timelineWindowJdn = {
        startJdn: Math.min(startJdn, endJdn),
        endJdn: Math.max(startJdn, endJdn),
        startIso: jsDateToIso(win.start),
        endIso: jsDateToIso(win.end),
      };
      if (window.TW.state.syncMapToTimeline) {
        window.TW.views?.syncMapToWindow?.();
      }
    }
  }

  function render(opts = {}) {
    const container = document.getElementById('m-timeline-canvas');
    if (!container || typeof vis === 'undefined') return;

    if (!nestClickWired) {
      nestClickWired = true;
      // Block Vis.js/Hammer.js pointerdown/mousedown selection before it fires `select`
      ['pointerdown', 'mousedown', 'touchstart'].forEach(evtName => {
        container.addEventListener(evtName, (e) => {
          if (e.target.closest('[data-toggle-parent]') || e.target.closest('[data-open-era-event]')) {
            suppressNextSelect = true;
            e.stopPropagation();
          }
        }, true);
      });
      container.addEventListener('click', (e) => {
        const eraBtn = e.target.closest('[data-open-era-event]');
        if (eraBtn) {
          e.preventDefault();
          e.stopPropagation();
          const eid = Number(eraBtn.dataset.openEraEvent);
          if (eid) window.TW.inspector.openEvent(eid);
          return;
        }
        const btn = e.target.closest('[data-toggle-parent]');
        if (!btn) return;
        e.preventDefault();
        e.stopPropagation();
        suppressNextSelect = true;
        setTimeout(() => { suppressNextSelect = false; }, 250);
        const pid = Number(btn.dataset.toggleParent);
        if (window.TW.state.expandedParents.has(pid)) {
          window.TW.state.expandedParents.delete(pid);
        } else {
          window.TW.state.expandedParents.add(pid);
        }
        render({ preserveWindow: true });
      }, true);
      container.addEventListener('mousemove', (e) => {
        _updateDualCalReadout(e.clientX, e.clientY);
      });
      container.addEventListener('mouseleave', () => {
        _hideHoverPreview();
        document.getElementById('m-dual-cal-readout')?.classList.add('hidden');
      });
    }

    const events = window.TW.state.events || [];
    const style = document.getElementById('m-layout-select')?.value || 'default';
    const groupBy = document.getElementById('m-group-select')?.value || 'none';
    const effectiveMode = _getEffectiveColorMode();
    const timelinePaletteMap = _buildTimelinePaletteMap();
    const compareCtx = getCompareContext();

    const { items, groups, bdCount = 0, hasShared = false } = window.TW.state.compareMode
      ? _buildCompareData(events, style, effectiveMode, timelinePaletteMap)
      : _buildGroupedData(events, groupBy, style, effectiveMode, timelinePaletteMap);

    _renderStatusLegend(effectiveMode, timelinePaletteMap, compareCtx, hasShared);
    if (!compareCtx.active) {
      document.getElementById('m-dual-cal-readout')?.classList.add('hidden');
    }

    itemsDataSet = new vis.DataSet(items);
    groupsDataSet = groups ? new vis.DataSet(groups) : null;

    if (!timelineInstance) {
      timelineInstance = new vis.Timeline(container, itemsDataSet, groupsDataSet, _layoutOptions(style));
      timelineInstance.on('itemover', (props) => {
        if (!props || !props.item || !itemsDataSet) return;
        const raw = itemsDataSet.get(props.item);
        const evObj = props.event || {};
        if (raw && raw.thumbUrl) {
          _showHoverPreview(raw, evObj.clientX || 0, evObj.clientY || 0);
        }
      });
      timelineInstance.on('itemout', _hideHoverPreview);
      timelineInstance.on('rangechange', _hideHoverPreview);
      timelineInstance.on('rangechanged', () => {
        clearTimeout(windowSyncDebounce);
        windowSyncDebounce = setTimeout(_syncTimelineWindowState, 90);
      });
      timelineInstance.on('select', (props) => {
        _hideHoverPreview();
        const srcTarget = props.event && props.event.target;
        if (suppressNextSelect || (srcTarget && srcTarget.closest && srcTarget.closest('[data-toggle-parent]'))) {
          return;
        }
        if (!props.items || !props.items.length) return;
        const raw = itemsDataSet.get(props.items[0]);
        if (raw && raw.personId) {
          window.TW.inspector.openPerson(raw.personId);
          return;
        }
        const evId = raw ? (raw.eventId || raw.id) : null;
        if (evId && !String(evId).startsWith('lifespan_')) {
          window.TW.inspector.openEvent(evId);
        }
      });
    } else {
      timelineInstance.setOptions(_layoutOptions(style));
      timelineInstance.setGroups(groupsDataSet);
      timelineInstance.setItems(itemsDataSet);
    }

    if (!opts.preserveWindow) {
      setTimeout(() => {
        fitOrDefault({ animation: false });
        _syncTimelineWindowState();
      }, 30);
    } else {
      _syncTimelineWindowState();
    }

    const countEl = document.getElementById('m-status-count');
    if (countEl) {
      const mainCount = events.length;
      countEl.textContent = `${mainCount} event${mainCount === 1 ? '' : 's'}${bdCount ? ` · ${bdCount} birth/death` : ''}`;
    }

    if (window.TW.state.playbackMode) {
      initPlaybackBounds();
    }
  }

  function _getDefaultWindowForSelection() {
    const selectedTls = (window.TW.api?.getSelectedTimelines?.() || []).map(Number);
    if (selectedTls.length !== 1) return null;
    if ((window.TW.api?.getSelectedStories?.() || []).length > 0) return null;
    if (window.TW.state.compareMode) return null;

    const urlOpen = new URLSearchParams(window.location.search).get('open') || '';
    if (urlOpen.startsWith('event:')) return null;

    const sel = window.TW.state.selectedFilters || {};
    if ((sel.locations && sel.locations.size > 0)
      || (sel.people && sel.people.size > 0)
      || (sel.tags && sel.tags.size > 0)) {
      return null;
    }
    if ((document.getElementById('m-search-input')?.value || '').trim()) return null;
    if ((document.getElementById('m-start-date')?.value || '').trim()) return null;
    if ((document.getElementById('m-end-date')?.value || '').trim()) return null;
    const certVal = document.getElementById('m-certainty-select')?.value || 'all';
    if (certVal !== 'all') return null;
    const evVal = document.getElementById('m-evidence-select')?.value || 'all';
    if (evVal !== 'all') return null;

    const metaList = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    const tl = metaList.find(t => Number(t.id) === selectedTls[0]);
    if (!tl || !tl.default_window_start || !tl.default_window_end) return null;

    const startDt = window.TW.utils.isoToJsDate(tl.default_window_start);
    const endDt = window.TW.utils.isoToJsDate(tl.default_window_end);
    if (!startDt || !endDt) return null;
    startDt.setUTCHours(0, 0, 0, 0);
    endDt.setUTCHours(23, 59, 59, 999);
    if (endDt.getTime() <= startDt.getTime()) return null;
    return { start: startDt, end: endDt };
  }

  function fitOrDefault(opts = {}) {
    if (!timelineInstance) return;
    const anim = Boolean(opts.animation);
    const defWin = _getDefaultWindowForSelection();
    if (defWin) {
      timelineInstance.setWindow(defWin.start, defWin.end, { animation: anim });
    } else if (itemsDataSet && itemsDataSet.length) {
      timelineInstance.fit({ animation: anim });
    }
  }

  function getWindowIso() {
    if (!timelineInstance) return null;
    const win = timelineInstance.getWindow();
    if (!win || !win.start || !win.end) return null;
    const start = window.TW.utils.jsDateToIso(win.start);
    const end = window.TW.utils.jsDateToIso(win.end);
    if (!start || !end) return null;
    return { start, end };
  }

  function zoomIn() { if (timelineInstance) timelineInstance.zoomIn(0.4); }
  function zoomOut() { if (timelineInstance) timelineInstance.zoomOut(0.4); }
  function fit() { if (timelineInstance) timelineInstance.fit({ animation: true }); }

  function populateCompareTargets(laneNum) {
    const typeEl = document.getElementById(`m-compare-type-${laneNum}`);
    const targetEl = document.getElementById(`m-compare-target-${laneNum}`);
    if (!typeEl || !targetEl) return;

    const type = typeEl.value;
    let opts = [];
    if (type === 'person') {
      opts = (window.TW.state.entities.people || []).map(p => ({ val: p.name, label: p.name }));
    } else if (type === 'location') {
      opts = (window.TW.state.entities.locations || []).map(l => ({ val: l.name, label: l.name }));
    } else if (type === 'timeline') {
      opts = Array.from(document.querySelectorAll('.m-timeline-cb')).map(cb => ({ val: cb.dataset.name, label: cb.dataset.name }));
    } else if (type === 'story') {
      opts = (window.TW.state.entities.stories || []).map(s => ({ val: String(s.id), label: s.title }));
    }

    const prev = targetEl.value;
    targetEl.innerHTML = '<option value="">Select target...</option>' +
      opts.map(o => `<option value="${window.TW.utils.escapeHtml(o.val)}">${window.TW.utils.escapeHtml(o.label)}</option>`).join('');
    if (prev && opts.some(o => o.val === prev)) targetEl.value = prev;
  }

  // --- Playback Mode ---
  function initPlaybackBounds() {
    const { isoToTimeMs } = window.TW.utils;
    const dates = (window.TW.state.events || [])
      .map(e => isoToTimeMs(e.start))
      .filter(t => !Number.isNaN(t));
    if (!dates.length) return;
    playbackMinMs = Math.min(...dates);
    playbackMaxMs = Math.max(...dates);
    if (playbackMinMs === playbackMaxMs) playbackMaxMs += 86400000 * 365;
    applyPlaybackAt(0);
  }

  function applyPlaybackAt(scrubberVal) {
    const { jsDateToIso, formatDate } = window.TW.utils;
    const ratio = Number(scrubberVal) / 1000;
    const currentMs = playbackMinMs + ratio * (playbackMaxMs - playbackMinMs);
    const currentDate = new Date(currentMs);
    const label = document.getElementById('m-pb-date');
    const isoDay = !Number.isNaN(currentMs) ? jsDateToIso(currentDate) : null;
    if (label && isoDay) {
      label.textContent = formatDate(isoDay) || isoDay;
    }

    if (!itemsDataSet) return;
    const updates = [];
    itemsDataSet.forEach(item => {
      if (item.type === 'background') return;
      const itemMs = item.start instanceof Date ? item.start.getTime() : window.TW.utils.isoToTimeMs(item.start);
      const baseCls = (item.className || '').replace(/\bfuture-event\b/g, '').trim();
      const nextCls = itemMs > currentMs ? `${baseCls} future-event` : baseCls;
      if (nextCls !== item.className) {
        updates.push({ id: item.id, className: nextCls });
      }
    });
    if (updates.length) itemsDataSet.update(updates);
    if (window.TW.views && window.TW.views.updatePlaybackMap) {
      window.TW.views.updatePlaybackMap(currentMs);
    }
    if (isoDay) {
      window.TW.mapOverlays?.onPlaybackDate?.(isoDay);
    }
  }

  function stopPlayback() {
    if (playbackTimer) {
      clearInterval(playbackTimer);
      playbackTimer = null;
    }
    const btn = document.getElementById('m-pb-play');
    if (btn) btn.innerHTML = '<i class="fa-solid fa-play"></i><span>Play</span>';
  }

  function togglePlaybackRunning() {
    const scrubber = document.getElementById('m-pb-scrubber');
    const btn = document.getElementById('m-pb-play');
    if (playbackTimer) {
      stopPlayback();
      return;
    }
    if (Number(scrubber.value) >= 1000) scrubber.value = 0;
    if (btn) btn.innerHTML = '<i class="fa-solid fa-pause"></i><span>Pause</span>';
    playbackTimer = setInterval(() => {
      const speed = Number(document.getElementById('m-pb-speed')?.value || 1);
      const next = Math.min(1000, Number(scrubber.value) + speed * 4);
      scrubber.value = next;
      applyPlaybackAt(next);
      if (next >= 1000) stopPlayback();
    }, 80);
  }

  function clearPlaybackEffects() {
    stopPlayback();
    if (!itemsDataSet) return;
    const updates = [];
    itemsDataSet.forEach(item => {
      if (item.className && item.className.includes('future-event')) {
        updates.push({ id: item.id, className: item.className.replace(/\bfuture-event\b/g, '').trim() });
      }
    });
    if (updates.length) itemsDataSet.update(updates);
    if (window.TW.views && window.TW.views.updatePlaybackMap) {
      window.TW.views.updatePlaybackMap(null);
    }
    window.TW.mapOverlays?.onPlaybackDate?.(null);
  }

  window.TW.timeline = {
    render,
    zoomIn,
    zoomOut,
    fit,
    fitOrDefault,
    getWindowIso,
    getCompareContext,
    populateCompareTargets,
    initPlaybackBounds,
    applyPlaybackAt,
    togglePlaybackRunning,
    stopPlayback,
    clearPlaybackEffects,
  };
})();
