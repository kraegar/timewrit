(function () {
  'use strict';

  window.TW = window.TW || {};

  let timelineInstance = null;
  let itemsDataSet = null;
  let groupsDataSet = null;
  let playbackTimer = null;
  let playbackMinMs = 0;
  let playbackMaxMs = 0;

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
    const titleSpan = document.createElement('span');
    titleSpan.textContent = item.labelText !== undefined ? item.labelText : (item.content || '');
    wrap.appendChild(titleSpan);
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

  function _layoutOptions(style) {
    const { formatAxisLabel } = window.TW.utils;
    const base = {
      height: '100%',
      stack: true,
      showCurrentTime: false,
      zoomMin: 1000 * 60 * 60 * 24 * 7,
      zoomMax: 1000 * 60 * 60 * 24 * 365 * 20000,
      margin: { item: { horizontal: 8, vertical: 6 } },
      orientation: 'top',
      align: 'center',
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

  function _itemType(ev, style) {
    if (ev.end) return 'range';
    return style === 'axis-bottom' ? 'box' : 'point';
  }

  function _isDateUncertain(ev) {
    const sp = ev.start_date_precision || 'exact';
    const ep = ev.end ? (ev.end_date_precision || 'exact') : 'exact';
    return sp !== 'exact' || ep !== 'exact';
  }

  function _dateUncertaintyPrefix(ev) {
    const sp = ev.start_date_precision || 'exact';
    const ep = ev.end ? (ev.end_date_precision || 'exact') : 'exact';
    const map = { circa: 'c.', before: 'bef.', after: 'aft.', decade: '~' };
    if (map[sp]) return map[sp];
    if (map[ep]) return '~';
    return '';
  }

  function _eventClassName(ev, isSubEvent = false) {
    const classes = [`status-${ev.status || 'unverified'}`];
    if (isSubEvent) classes.push('tw-sub-event');
    if (_isDateUncertain(ev)) classes.push('tw-date-uncertain');
    return classes.join(' ');
  }

  function _resolveBirthDeathCitations(person, fieldName, fallbackSource) {
    const entityCits = (person.citations || []).filter(c => c && c.field_name === fieldName && c.source_title);
    if (entityCits.length) {
      return entityCits.map(c => c.citation_detail ? `${c.source_title} (${c.citation_detail})` : c.source_title);
    }
    if (fallbackSource && fallbackSource.title) {
      return [fallbackSource.title];
    }
    return [];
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
        srcField: 'birth_date_source',
      },
      {
        kind: 'death',
        prefix: 'Death of ',
        jdnField: 'death_date_jdn',
        dateField: 'death_date',
        precField: 'death_date_precision',
        granField: 'death_date_granularity',
        locField: 'death_location_name',
        srcField: 'death_date_source',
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
        const cites = _resolveBirthDeathCitations(p, spec.dateField, p[spec.srcField]);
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

  function _buildCompareData(events, style) {
    const t1 = document.getElementById('m-compare-type-1')?.value;
    const v1 = document.getElementById('m-compare-target-1')?.value;
    const t2 = document.getElementById('m-compare-type-2')?.value;
    const v2 = document.getElementById('m-compare-target-2')?.value;

    const groups = [
      { id: 'lane1', content: `Lane 1: ${document.getElementById('m-compare-target-1')?.selectedOptions[0]?.text || 'Select...'}` },
      { id: 'lane2', content: `Lane 2: ${document.getElementById('m-compare-target-2')?.selectedOptions[0]?.text || 'Select...'}` },
    ];

    function matches(ev, type, val) {
      if (!val) return false;
      if (type === 'person') return (ev.people || []).includes(val);
      if (type === 'location') return ev.location_name === val || ev.end_location_name === val;
      if (type === 'timeline') return (ev.timelines || []).includes(val);
      if (type === 'story') return (ev.stories || []).some(s => String(s.id) === String(val));
      return false;
    }

    const items = [];
    const { formatDate, isoToJsDate } = window.TW.utils;
    events.forEach(ev => {
      const m1 = matches(ev, t1, v1);
      const m2 = matches(ev, t2, v2);
      const startDt = isoToJsDate(ev.start);
      if (!startDt) return;
      const endDt = ev.end ? isoToJsDate(ev.end) : null;
      const thumbUrl = (ev.images && ev.images.length) ? ev.images[0].url : null;
      const thumbCount = (ev.images && ev.images.length) || 0;
      const dateLabel = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
      const baseFields = {
        eventId: ev.id,
        type: _itemType(ev, style),
        content: ev.event_title || ev.content,
        labelText: ev.event_title || ev.content,
        uncertaintyPrefix: _dateUncertaintyPrefix(ev),
        thumbUrl,
        thumbCount,
        dateLabel,
        locationName: ev.location_name || '',
        start: startDt,
        end: endDt || undefined,
        title: thumbUrl ? undefined : ev.title,
        className: _eventClassName(ev),
      };
      if (m1) {
        items.push({ id: `l1_${ev.id}`, group: 'lane1', ...baseFields });
      }
      if (m2) {
        items.push({ id: `l2_${ev.id}`, group: 'lane2', ...baseFields });
      }
    });

    return { items, groups };
  }

  function _buildGroupedData(events, groupBy, style) {
    const groupMap = new Map();
    const items = [];
    const { presentIds, childrenByParent, visibleEvents } = _computeNesting(events);

    visibleEvents.forEach(ev => {
      const isSub = Boolean(ev.parent_id && presentIds.has(ev.parent_id));
      let keys = [];
      if (groupBy === 'timeline') {
        keys = (ev.timelines && ev.timelines.length) ? ev.timelines : ['Unassigned'];
      } else if (groupBy === 'location') {
        keys = ev.location_name ? [ev.location_name] : ['Unknown Location'];
      } else if (groupBy === 'person') {
        keys = (ev.people && ev.people.length) ? ev.people : ['No People Linked'];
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
        const { formatDate, isoToJsDate } = window.TW.utils;
        const startDt = isoToJsDate(ev.start);
        if (!startDt) return;
        const endDt = ev.end ? isoToJsDate(ev.end) : null;
        const dateLabel = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
        items.push({
          id: groupBy === 'none' ? ev.id : `${ev.id}_${idx}`,
          eventId: ev.id,
          group: key !== null ? key : undefined,
          type: _itemType(ev, style),
          content: ev.event_title || ev.content,
          labelText: ev.event_title || ev.content,
          uncertaintyPrefix: _dateUncertaintyPrefix(ev),
          thumbUrl,
          thumbCount,
          dateLabel,
          locationName: ev.location_name || '',
          isSubEvent: isSub,
          childCount: children.length,
          isExpanded: window.TW.state.expandedParents.has(ev.id),
          start: startDt,
          end: endDt || undefined,
          title: thumbUrl ? undefined : ev.title,
          className: _eventClassName(ev, isSub),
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

  function render(opts = {}) {
    const container = document.getElementById('m-timeline-canvas');
    if (!container || typeof vis === 'undefined') return;

    if (!nestClickWired) {
      nestClickWired = true;
      // Block Vis.js/Hammer.js pointerdown/mousedown selection before it fires `select`
      ['pointerdown', 'mousedown', 'touchstart'].forEach(evtName => {
        container.addEventListener(evtName, (e) => {
          if (e.target.closest('[data-toggle-parent]')) {
            suppressNextSelect = true;
            e.stopPropagation();
          }
        }, true);
      });
      container.addEventListener('click', (e) => {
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
    }

    const events = window.TW.state.events || [];
    const style = document.getElementById('m-layout-select')?.value || 'default';
    const groupBy = document.getElementById('m-group-select')?.value || 'none';

    const { items, groups, bdCount = 0 } = window.TW.state.compareMode
      ? _buildCompareData(events, style)
      : _buildGroupedData(events, groupBy, style);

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
      container.addEventListener('mouseleave', _hideHoverPreview);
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
      setTimeout(() => fitOrDefault({ animation: false }), 30);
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
    populateCompareTargets,
    initPlaybackBounds,
    applyPlaybackAt,
    togglePlaybackRunning,
    stopPlayback,
    clearPlaybackEffects,
  };
})();
