(function () {
  'use strict';

  window.TW = window.TW || {};

  let searchDebounce = null;
  let currentOpenParam = null;

  function clampPopoverToViewport(menu, margin = 8) {
    if (!menu || menu.classList.contains('hidden')) return;
    menu.style.transform = '';
    menu.style.maxWidth = 'calc(100vw - 16px)';
    const rect = menu.getBoundingClientRect();
    const vw = window.innerWidth;
    let shift = 0;
    if (rect.right > vw - margin) {
      shift = (vw - margin) - rect.right;
      if (rect.left + shift < margin) shift = margin - rect.left;
    } else if (rect.left < margin) {
      shift = margin - rect.left;
      if (rect.right + shift > vw - margin) shift = (vw - margin) - rect.right;
    }
    menu.style.transform = shift ? `translateX(${Math.round(shift)}px)` : '';
  }

  function syncUrlState() {
    const params = window.TW.api.buildFilterParams();
    if (window.TW.state.activeView && window.TW.state.activeView !== 'timeline') {
      params.set('view', window.TW.state.activeView);
    }
    if (window.TW.state.activeView === 'snapshot') {
      const snapDate = document.getElementById('m-snapshot-date')?.value;
      if (snapDate) params.set('snapshot_date', snapDate);
    }
    if (window.TW.state.splitMap) {
      params.set('split_map', '1');
    }
    if (currentOpenParam) {
      params.set('open', currentOpenParam);
    }
    const qs = params.toString();
    const nextUrl = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
    try {
      window.history.replaceState(null, '', nextUrl);
    } catch { /* ignore history restrictions */ }
  }

  function setOpenUrlParam(val) {
    currentOpenParam = val;
    syncUrlState();
  }

  function updateContextBadges() {
    const tlCbs = Array.from(document.querySelectorAll('.m-timeline-cb:checked'));
    const stCbs = Array.from(document.querySelectorAll('.m-story-cb:checked'));

    const tlBadge = document.getElementById('m-timelines-count');
    if (tlBadge) {
      tlBadge.textContent = tlCbs.length;
      tlBadge.classList.toggle('hidden', tlCbs.length === 0);
    }

    const stBadge = document.getElementById('m-stories-count');
    if (stBadge) {
      stBadge.textContent = stCbs.length;
      stBadge.classList.toggle('hidden', stCbs.length === 0);
    }

    const pillText = document.getElementById('m-context-pill-text');
    if (pillText) {
      if (!tlCbs.length) {
        pillText.textContent = 'No timeline selected';
      } else if (tlCbs.length === 1) {
        pillText.textContent = `${tlCbs[0].dataset.name} · ${window.TW.state.events.length} items`;
      } else {
        pillText.textContent = `${tlCbs.length} timelines · ${window.TW.state.events.length} items`;
      }
    }

    // Active advanced filters badge
    const f = window.TW.state.selectedFilters;
    let activeCount = f.locations.size + f.people.size + f.tags.size;
    if (document.getElementById('m-start-date')?.value) activeCount++;
    if (document.getElementById('m-end-date')?.value) activeCount++;
    if (document.getElementById('m-certainty-select')?.value) activeCount++;
    if (document.getElementById('m-evidence-select')?.value) activeCount++;

    const fBadge = document.getElementById('m-filters-badge');
    if (fBadge) {
      fBadge.textContent = activeCount;
      fBadge.classList.toggle('hidden', activeCount === 0);
    }

    // Roll-up toggle visibility & label
    const rollupBtn = document.getElementById('m-rollup-toggle');
    const rollupLbl = document.getElementById('m-rollup-toggle-label');
    const rollupCtx = window.TW.api?.getRollupContext?.();
    if (rollupBtn) {
      const showRollup = Boolean(rollupCtx && rollupCtx.hasSubTimelines);
      rollupBtn.classList.toggle('hidden', !showRollup);
      if (showRollup) {
        const inc = window.TW.state.includeChildren !== false;
        rollupBtn.classList.toggle('is-active', inc);
        if (rollupLbl) {
          rollupLbl.textContent = inc ? 'Including sub-timelines' : 'Direct events only';
        }
      }
    }

    // Timeline Settings button (first editable selected timeline)
    const settingsBtn = document.getElementById('m-timeline-settings-btn');
    if (settingsBtn) {
      const selectedIds = new Set(window.TW.api.getSelectedTimelines().map(Number));
      const editableTl = (window.TIMEWRIT_CONFIG?.timelinesMeta || []).find(
        t => selectedIds.has(Number(t.id)) && t.can_edit
      );
      if (editableTl) {
        settingsBtn.classList.remove('hidden');
        settingsBtn.dataset.editTimelineId = String(editableTl.id);
        settingsBtn.title = `Timeline Settings (${editableTl.name})`;
      } else {
        settingsBtn.classList.add('hidden');
        delete settingsBtn.dataset.editTimelineId;
      }
    }
  }

  function renderTimelineSwitcher(preserveSelection = true) {
    const listEl = document.getElementById('m-timelines-list');
    if (!listEl) return;
    const { escapeHtml } = window.TW.utils;
    const metas = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    const prevSelected = preserveSelection
      ? new Set(Array.from(document.querySelectorAll('.m-timeline-cb:checked')).map(cb => String(cb.value)))
      : new Set();

    if (!metas.length) {
      listEl.innerHTML = '<div style="padding:12px;font-size:12px;color:var(--text-muted);font-style:italic;">No timelines found.</div>';
      return;
    }

    const byId = new Map();
    const childrenMap = new Map();
    metas.forEach(tl => {
      byId.set(Number(tl.id), tl);
    });
    const roots = [];
    metas.forEach(tl => {
      const pid = tl.parent_id ? Number(tl.parent_id) : null;
      if (pid && byId.has(pid) && pid !== Number(tl.id)) {
        if (!childrenMap.has(pid)) childrenMap.set(pid, []);
        childrenMap.get(pid).push(tl);
      } else {
        roots.push(tl);
      }
    });

    const sortByName = (a, b) => String(a.name || '').localeCompare(String(b.name || ''));
    roots.sort(sortByName);
    childrenMap.forEach(arr => arr.sort(sortByName));

    const ordered = [];
    const visited = new Set();
    function walk(node, depth) {
      const nid = Number(node.id);
      if (visited.has(nid)) return;
      visited.add(nid);
      ordered.push({ tl: node, depth });
      (childrenMap.get(nid) || []).forEach(child => walk(child, depth + 1));
    }
    roots.forEach(r => walk(r, 0));
    metas.forEach(tl => {
      if (!visited.has(Number(tl.id))) walk(tl, 0);
    });

    listEl.innerHTML = ordered.map(({ tl, depth }) => {
      const idStr = String(tl.id);
      const checked = prevSelected.has(idStr) ? 'checked' : '';
      const indentPx = 8 + depth * 16;
      const connector = depth > 0 ? '<span class="tw-tl-tree-connector">└─</span>' : '';
      return `<label class="tw-check-row" data-tl-row="${tl.id}" style="padding-left:${indentPx}px;">
        <input type="checkbox" class="m-timeline-cb" value="${tl.id}" data-name="${escapeHtml(tl.name)}" data-parent-id="${tl.parent_id || ''}" data-is-default="${tl.is_default ? 'True' : 'False'}" ${checked}>
        ${connector}<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
          <strong style="color:var(--accent-text);font-size:11px;">[${escapeHtml(tl.owner || 'Public')}]</strong>
          <span class="m-tl-label-name">${escapeHtml(tl.name)}</span>
        </span>
      </label>`;
    }).join('');
  }

  const FACET_FILTER_CONFIG = {
    locations: {
      containerId: 'm-filter-locations',
      searchId: 'm-filter-locations-search',
      emptyMatchLabel: 'No matching locations',
    },
    people: {
      containerId: 'm-filter-people',
      searchId: 'm-filter-people-search',
      emptyMatchLabel: 'No matching people',
    },
    tags: {
      containerId: 'm-filter-tags',
      searchId: 'm-filter-tags-search',
      emptyMatchLabel: 'No matching tags',
    },
  };

  function buildFacetSearchText(filterKey, item) {
    const state = window.TW.state;
    const parts = [item?.name];
    if (filterKey === 'locations') {
      const loc = state.locationsById?.[item.id];
      if (loc?.parent_name) parts.push(loc.parent_name);
      (loc?.aliases || []).forEach(a => {
        if (a?.name) parts.push(a.name);
      });
    } else if (filterKey === 'people') {
      const person = state.peopleById?.[item.id];
      (person?.aliases || []).forEach(a => {
        if (a?.name) parts.push(a.name);
      });
    }
    return parts.filter(Boolean).join(' ').toLowerCase();
  }

  function applyFacetSearch(filterKey) {
    const cfg = FACET_FILTER_CONFIG[filterKey];
    if (!cfg) return;
    const container = document.getElementById(cfg.containerId);
    const searchInput = document.getElementById(cfg.searchId);
    const clearBtn = document.querySelector(`[data-facet-search-clear="${filterKey}"]`);
    const raw = searchInput ? searchInput.value : '';
    const q = raw.trim().toLowerCase();

    if (clearBtn) clearBtn.classList.toggle('hidden', !raw);
    if (!container) return;

    const rows = container.querySelectorAll('.tw-filter-facet-row');
    let visibleCount = 0;
    rows.forEach(row => {
      const matches = !q || (row.dataset.searchText || '').includes(q);
      row.classList.toggle('hidden', !matches);
      if (matches) visibleCount += 1;
    });

    const emptyMatchEl = container.querySelector('[data-empty-kind="search"]');
    if (emptyMatchEl) {
      emptyMatchEl.classList.toggle('hidden', !(rows.length > 0 && visibleCount === 0));
    }
  }

  function renderFilterLists() {
    const avail = window.TW.state.availableEntities;
    const sel = window.TW.state.selectedFilters;

    Object.entries(FACET_FILTER_CONFIG).forEach(([filterKey, cfg]) => {
      const el = document.getElementById(cfg.containerId);
      if (!el) return;
      const items = avail[filterKey] || [];
      const setObj = sel[filterKey];

      if (!items.length) {
        const emptyScope = document.createElement('span');
        emptyScope.className = 'tw-filter-empty';
        emptyScope.dataset.emptyKind = 'scope';
        emptyScope.textContent = 'None in scope';
        el.replaceChildren(emptyScope);
        applyFacetSearch(filterKey);
        return;
      }

      const nodes = items.map(it => {
        const label = document.createElement('label');
        label.className = 'tw-filter-facet-row';
        label.title = String(it.name || '');
        label.dataset.searchText = buildFacetSearchText(filterKey, it);

        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.dataset.advFilter = filterKey;
        cb.value = String(it.id);
        cb.checked = Boolean(setObj && setObj.has(String(it.id)));

        const textSpan = document.createElement('span');
        textSpan.className = 'tw-filter-facet-label';
        textSpan.textContent = String(it.name || '');

        label.append(cb, textSpan);
        return label;
      });

      const emptyMatch = document.createElement('span');
      emptyMatch.className = 'tw-filter-empty hidden';
      emptyMatch.dataset.emptyKind = 'search';
      emptyMatch.textContent = cfg.emptyMatchLabel;
      nodes.push(emptyMatch);

      el.replaceChildren(...nodes);
      applyFacetSearch(filterKey);
    });
  }

  function renderActiveView(opts = {}) {
    const view = window.TW.state.activeView;
    if (view === 'timeline') {
      window.TW.timeline.render(opts);
      if (window.TW.state.splitMap) window.TW.views.renderSplitMap();
    }
    else if (view === 'map') window.TW.views.renderMap();
    else if (view === 'read') window.TW.views.renderReading();
    else if (view === 'graph') window.TW.views.renderGraph();
    else if (view === 'people') window.TW.views.renderPeople(document.getElementById('m-people-search')?.value || '');
    else if (view === 'places') window.TW.views.renderPlaces(document.getElementById('m-places-search')?.value || '');
    else if (view === 'snapshot') window.TW.views.renderSnapshot();
    else if (view === 'research') window.TW.researchDashboard?.load?.();
  }

  async function refresh(opts = {}) {
    try {
      syncUrlState();
      await window.TW.api.loadEvents();
      renderFilterLists();
      updateContextBadges();
      window.TW.views?.syncBasemapFromTimelines?.();
      if (window.TW.state.compareMode) {
        window.TW.timeline.populateCompareTargets(1);
        window.TW.timeline.populateCompareTargets(2);
      }
      renderActiveView(opts);
      window.TW.mapOverlays?.loadForActiveTimelines();
      window.TW.mapMarkup?.loadForActiveTimelines();
      if (!opts.skipInspector && window.TW.inspector?.refreshCurrent) {
        await window.TW.inspector.refreshCurrent();
      }
    } catch (err) {
      console.error('TimeWrit refresh error:', err);
    }
  }

  function switchView(viewName) {
    window.TW.state.activeView = viewName;
    document.querySelectorAll('.tw-view-tab').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.view === viewName);
    });
    ['timeline', 'map', 'read', 'graph', 'people', 'places', 'snapshot', 'research'].forEach(v => {
      document.getElementById(`m-view-${v}`)?.classList.toggle('hidden', v !== viewName);
    });
    document.getElementById('m-timeline-only-controls')?.classList.toggle('hidden', viewName !== 'timeline');
    if (viewName !== 'timeline') {
      document.getElementById('m-compare-bar')?.classList.add('hidden');
      document.getElementById('m-playback-bar')?.classList.add('hidden');
      window.TW.timeline.stopPlayback();
    } else {
      if (window.TW.state.compareMode) document.getElementById('m-compare-bar')?.classList.remove('hidden');
      if (window.TW.state.playbackMode) document.getElementById('m-playback-bar')?.classList.remove('hidden');
    }
    syncUrlState();
    renderActiveView();
  }

  function openSnapshotAtDate(isoDate) {
    const inp = document.getElementById('m-snapshot-date');
    if (inp && isoDate) inp.value = String(isoDate).split('T')[0];
    switchView('snapshot');
  }

  function _highlightSearchMatch(text, query) {
    const { escapeHtml } = window.TW.utils;
    const raw = String(text || '');
    if (!query) return escapeHtml(raw);
    const escapedQuery = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (!escapedQuery) return escapeHtml(raw);
    const re = new RegExp(`(${escapedQuery})`, 'ig');
    const parts = raw.split(re);
    return parts.map((part, idx) => (
      idx % 2 === 1
        ? `<mark class="tw-search-hl">${escapeHtml(part)}</mark>`
        : escapeHtml(part)
    )).join('');
  }

  function renderGlobalSearchPopover(results, query = '') {
    const box = document.getElementById('m-global-search-results');
    if (!box) return;
    const { escapeHtml } = window.TW.utils;
    const categories = [
      ['events', 'Events', 'event'],
      ['people', 'People', 'person'],
      ['locations', 'Locations', 'location'],
      ['sources', 'Sources', 'source'],
      ['stories', 'Stories', 'story'],
      ['notes', 'Quotes & Notes', 'note'],
      ['citations', 'Citations', 'citation'],
      ['disputes', 'Disputed Facts', 'dispute'],
      ['questions', 'Research Questions', 'question'],
    ];

    let html = '';
    categories.forEach(([key, label, kind]) => {
      const list = results[key] || [];
      if (!list.length) return;
      html += `<div class="tw-search-cat">${label}</div>`;
      list.forEach(item => {
        if (kind === 'note' || kind === 'citation' || kind === 'dispute' || kind === 'question') {
          const parentTitle = item.parent_label || `${item.parent_type || 'Entity'} #${item.parent_id}`;
          let badge = '';
          if (kind === 'note') {
            const typeLbl = item.note_type === 'quote' ? 'Quote' : (item.note_type === 'note' ? 'Analysis' : 'Fact');
            badge = item.label ? `${typeLbl} · ${item.label}` : typeLbl;
            if (item.source_title) badge += ` · ${item.source_title}`;
          } else if (kind === 'citation') {
            badge = `${item.field_name || 'citation'} · ${item.source_title || 'Source'}`;
          } else if (kind === 'dispute') {
            badge = item.claim_label || item.field_name || 'Dispute';
          } else {
            badge = `Question (${item.status || 'open'})`;
          }
          const hlNoteAttr = kind === 'note' ? `data-gs-highlight-note="${item.id}"` : '';
          const hlDisputeAttr = kind === 'dispute' ? `data-gs-highlight-dispute="${item.id}"` : '';
          html += `<div class="tw-search-item" data-gs-kind="${kind}" data-gs-id="${item.id}" data-gs-parent-type="${escapeHtml(item.parent_type || '')}" data-gs-parent-id="${item.parent_id || ''}" ${hlNoteAttr} ${hlDisputeAttr}>
            <div class="tw-search-item-title">${escapeHtml(parentTitle)} <span class="tw-search-parent-tag">${escapeHtml(badge)}</span></div>
            ${item.snippet ? `<div class="tw-search-snippet">${_highlightSearchMatch(item.snippet, query)}</div>` : ''}
          </div>`;
          return;
        }

        const title = item.title || item.name;
        const metaParts = [];
        if (item.date) metaParts.push(item.date);
        if (item.disambiguation) metaParts.push(item.disambiguation);
        if (item.author) metaParts.push(item.author);
        if (item.subtitle) metaParts.push(item.subtitle);
        const metaHtml = metaParts.length
          ? `<div class="tw-search-item-meta">${_highlightSearchMatch(metaParts.join(' · '), query)}</div>`
          : '';
        const aliasHtml = item.matched_alias
          ? `<div class="tw-search-item-meta">Alias: ${_highlightSearchMatch(item.matched_alias, query)}</div>`
          : '';
        const hintHtml = item.match_hint
          ? `<div class="tw-search-item-meta">Ref: ${_highlightSearchMatch(item.match_hint, query)}</div>`
          : '';
        const snippetHtml = item.snippet
          ? `<div class="tw-search-snippet">${_highlightSearchMatch(item.snippet, query)}</div>`
          : '';

        html += `<div class="tw-search-item" data-gs-kind="${kind}" data-gs-id="${item.id}">
          <div class="tw-search-item-title">${_highlightSearchMatch(title, query)}</div>
          ${metaHtml}${aliasHtml}${hintHtml}${snippetHtml}
        </div>`;
      });
    });

    if (!html) {
      html = `<div style="padding:14px;font-size:12px;color:var(--text-muted);text-align:center;">No matches found.</div>`;
    }
    box.innerHTML = html;
    box.classList.remove('hidden');
    clampPopoverToViewport(box);
  }

  function _getCookie(name) {
    const m = document.cookie.match(new RegExp(`(?:^|;\\s*)${name}=([^;]+)`));
    return m ? decodeURIComponent(m[1]) : null;
  }

  function _saveAnonTimelineCookie() {
    if (window.TIMEWRIT_CONFIG.isAuthenticated) return;
    const ids = window.TW.api.getSelectedTimelines();
    document.cookie = `timewrit_timelines=${encodeURIComponent(ids.join(','))}; max-age=${60 * 60 * 24 * 30}; path=/; SameSite=Lax`;
  }

  function _maybeShowWelcomeModal(hasOpenDeepLink) {
    if (hasOpenDeepLink || localStorage.getItem('timewrit_welcomed') === '1') return;
    const modal = document.getElementById('m-welcome-modal');
    const box = document.getElementById('m-welcome-active-tl');
    if (!modal || !box) return;

    const selectedIds = new Set(window.TW.api.getSelectedTimelines().map(Number));
    const activeMeta = (window.TIMEWRIT_CONFIG.timelinesMeta || []).filter(t => selectedIds.has(Number(t.id)));
    const { escapeHtml, renderMarkdown } = window.TW.utils;

    if (activeMeta.length) {
      box.innerHTML = activeMeta.map(tl => `
        <div style="margin-bottom:6px;">
          <div style="font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;color:var(--accent-text);">Currently Viewing</div>
          <div style="font-family:var(--font-serif);font-size:16px;font-weight:700;margin:2px 0 4px;">${escapeHtml(tl.name)}</div>
          ${tl.description ? `<div class="tw-prose" style="font-size:12.5px;color:var(--text-secondary);">${renderMarkdown(tl.description)}</div>` : ''}
        </div>`).join('');
    } else {
      box.classList.add('hidden');
    }

    function dismiss() {
      localStorage.setItem('timewrit_welcomed', '1');
      modal.classList.add('hidden');
    }

    const tourBtn = document.getElementById('m-welcome-tour');
    if (tourBtn) {
      const hasEvents = (window.TW.state.events || []).length > 0;
      tourBtn.classList.toggle('hidden', !hasEvents);
      tourBtn.addEventListener('click', () => {
        dismiss();
        window.TW.views.openStoryTour(null);
      });
    }
    document.getElementById('m-welcome-map')?.addEventListener('click', () => {
      dismiss();
      switchView('map');
    });
    document.getElementById('m-welcome-start')?.addEventListener('click', () => {
      dismiss();
      if (window.TW.state.activeView !== 'timeline') switchView('timeline');
    });
    document.getElementById('m-welcome-close')?.addEventListener('click', dismiss);
    modal.addEventListener('click', (e) => {
      if (e.target === modal) dismiss();
    });
    modal.classList.remove('hidden');
  }

  function init() {
    renderTimelineSwitcher(false);
    // 1. Hydrate initial timelines using 5-tier priority:
    //    (1) URL ?timeline= -> (2) UserPreference defaults -> (3) Anonymous cookie -> (4) Global is_default -> (5) First timeline
    const urlParams = new URLSearchParams(window.location.search);
    const urlTimelines = urlParams.getAll('timeline');
    const urlStories = urlParams.getAll('story');
    const tlCbs = Array.from(document.querySelectorAll('.m-timeline-cb'));
    const validTlIds = new Set(tlCbs.map(cb => cb.value));

    const userDefaults = (window.TIMEWRIT_CONFIG.userDefaultTimelineIds || []).map(String).filter(id => validTlIds.has(id));
    const cookieRaw = !window.TIMEWRIT_CONFIG.isAuthenticated ? (_getCookie('timewrit_timelines') || '') : '';
    const cookieIds = cookieRaw.split(',').map(s => s.trim()).filter(id => id && validTlIds.has(id));

    if (urlTimelines.length) {
      const tlSet = new Set(urlTimelines);
      tlCbs.forEach(cb => { cb.checked = tlSet.has(cb.value); });
    } else if (userDefaults.length) {
      const defSet = new Set(userDefaults);
      tlCbs.forEach(cb => { cb.checked = defSet.has(cb.value); });
    } else if (cookieIds.length) {
      const cSet = new Set(cookieIds);
      tlCbs.forEach(cb => { cb.checked = cSet.has(cb.value); });
    } else {
      const defaults = tlCbs.filter(cb => cb.dataset.isDefault === 'True');
      if (defaults.length) defaults.forEach(cb => { cb.checked = true; });
      else if (tlCbs.length) tlCbs[0].checked = true;
    }

    if (urlStories.length) {
      const stSet = new Set(urlStories);
      document.querySelectorAll('.m-story-cb').forEach(cb => { cb.checked = stSet.has(cb.value); });
    }

    urlParams.getAll('location').forEach(id => window.TW.state.selectedFilters.locations.add(id));
    urlParams.getAll('person').forEach(id => window.TW.state.selectedFilters.people.add(id));
    urlParams.getAll('tag').forEach(id => window.TW.state.selectedFilters.tags.add(id));

    if (urlParams.get('search') && document.getElementById('m-search-input')) {
      document.getElementById('m-search-input').value = urlParams.get('search');
    }
    if (urlParams.get('start_date') && document.getElementById('m-start-date')) {
      document.getElementById('m-start-date').value = urlParams.get('start_date');
    }
    if (urlParams.get('end_date') && document.getElementById('m-end-date')) {
      document.getElementById('m-end-date').value = urlParams.get('end_date');
    }
    if (urlParams.get('certainty') && document.getElementById('m-certainty-select')) {
      document.getElementById('m-certainty-select').value = urlParams.get('certainty');
    }
    if (urlParams.get('evidence') && document.getElementById('m-evidence-select')) {
      document.getElementById('m-evidence-select').value = urlParams.get('evidence');
    }
    if ((urlParams.get('show_births_deaths') === 'true' || urlParams.get('show_births_deaths') === '1') && document.getElementById('m-show-births-deaths')) {
      document.getElementById('m-show-births-deaths').checked = true;
    }

    // 2. Primary View Tabs
    document.querySelectorAll('.tw-view-tab').forEach(btn => {
      btn.addEventListener('click', () => switchView(btn.dataset.view));
    });

    // 3. Timelines & Stories Checkboxes + All/None + Per-User Default + Context Pill
    document.getElementById('m-timelines-list')?.addEventListener('change', (e) => {
      if (e.target.classList.contains('m-timeline-cb')) {
        _saveAnonTimelineCookie();
        refresh();
      }
    });
    document.getElementById('m-tl-all')?.addEventListener('click', () => {
      document.querySelectorAll('.m-timeline-cb').forEach(cb => { cb.checked = true; });
      _saveAnonTimelineCookie();
      refresh();
    });
    document.getElementById('m-tl-none')?.addEventListener('click', () => {
      document.querySelectorAll('.m-timeline-cb').forEach(cb => { cb.checked = false; });
      _saveAnonTimelineCookie();
      refresh();
    });
    document.getElementById('m-save-default-timelines')?.addEventListener('click', async () => {
      const ids = window.TW.api.getSelectedTimelines().map(Number);
      try {
        const resp = await fetch(window.TIMEWRIT_CONFIG.urls.saveDefaultTimelines, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          body: JSON.stringify({ timeline_ids: ids }),
        });
        if (!resp.ok) throw new Error('Unable to save default timelines');
        window.TIMEWRIT_CONFIG.userDefaultTimelineIds = ids;
        if (window.TW.editor) window.TW.editor.showToast('Saved as your default timeline(s)!');
      } catch (err) {
        if (window.TW.editor) window.TW.editor.showToast(err.message, true);
      }
    });
    document.getElementById('m-context-pill')?.addEventListener('click', () => {
      window.TW.inspector.openTimelineOverview();
    });
    document.getElementById('m-rollup-toggle')?.addEventListener('click', () => {
      window.TW.state.includeChildren = !(window.TW.state.includeChildren !== false);
      updateContextBadges();
      refresh();
    });
    document.getElementById('m-new-timeline-btn')?.addEventListener('click', () => {
      document.querySelectorAll('.tw-popover').forEach(p => p.classList.add('hidden'));
      window.TW.editor?.openTimelineModal?.(null);
    });
    document.getElementById('m-subbar-new-tl-btn')?.addEventListener('click', () => {
      window.TW.editor?.openTimelineModal?.(null);
    });
    document.getElementById('m-timeline-settings-btn')?.addEventListener('click', (e) => {
      const tlId = Number(e.currentTarget.dataset.editTimelineId);
      if (tlId) window.TW.editor?.openTimelineModal?.(tlId);
    });

    document.getElementById('m-stories-list')?.addEventListener('change', (e) => {
      if (e.target.classList.contains('m-story-cb')) refresh();
    });
    document.getElementById('m-stories-list')?.addEventListener('click', (e) => {
      const editBtn = e.target.closest('[data-edit-story]');
      if (editBtn) {
        e.preventDefault();
        e.stopPropagation();
        document.querySelectorAll('[data-dropdown-menu]').forEach(m => m.classList.add('hidden'));
        window.TW.storyBuilder?.openEdit(Number(editBtn.dataset.editStory));
        return;
      }
      const tourBtn = e.target.closest('[data-tour-story]');
      if (!tourBtn) return;
      e.preventDefault();
      e.stopPropagation();
      document.querySelectorAll('[data-dropdown-menu]').forEach(m => m.classList.add('hidden'));
      window.TW.views.openStoryTour(Number(tourBtn.dataset.tourStory));
    });
    document.getElementById('m-story-new-btn')?.addEventListener('click', () => {
      document.querySelectorAll('[data-dropdown-menu]').forEach(m => m.classList.add('hidden'));
      window.TW.storyBuilder?.openCreate();
    });
    document.getElementById('m-tour-current-btn')?.addEventListener('click', () => {
      document.querySelectorAll('[data-dropdown-menu]').forEach(m => m.classList.add('hidden'));
      window.TW.views.openStoryTour(null);
    });
    document.getElementById('m-st-all')?.addEventListener('click', () => {
      document.querySelectorAll('.m-story-cb').forEach(cb => { cb.checked = true; });
      refresh();
    });
    document.getElementById('m-st-none')?.addEventListener('click', () => {
      document.querySelectorAll('.m-story-cb').forEach(cb => { cb.checked = false; });
      refresh();
    });

    // 4. Search (Local Event filter vs Global Search)
    const searchInput = document.getElementById('m-search-input');
    const gsBox = document.getElementById('m-global-search-results');

    document.querySelectorAll('.tw-scope-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        window.TW.state.searchScope = btn.dataset.searchScope;
        document.querySelectorAll('.tw-scope-btn').forEach(b => b.classList.toggle('active', b === btn));
        gsBox?.classList.add('hidden');
        if (searchInput) {
          searchInput.placeholder = window.TW.state.searchScope === 'all' ? 'Global search entire archive...' : 'Search events, people...';
          if (searchInput.value.trim()) searchInput.dispatchEvent(new Event('input'));
        }
      });
    });

    searchInput?.addEventListener('input', () => {
      clearTimeout(searchDebounce);
      const q = searchInput.value.trim();
      searchDebounce = setTimeout(async () => {
        if (window.TW.state.searchScope === 'all') {
          if (q.length < 2) { gsBox?.classList.add('hidden'); return; }
          const data = await window.TW.api.fetchGlobalSearch(q);
          renderGlobalSearchPopover(data.results || {}, q);
        } else {
          gsBox?.classList.add('hidden');
          refresh();
        }
      }, 220);
    });

    gsBox?.addEventListener('click', (e) => {
      const item = e.target.closest('.tw-search-item');
      if (!item) return;
      gsBox.classList.add('hidden');
      const id = Number(item.dataset.gsId);
      const kind = item.dataset.gsKind;
      const openEntity = (eType, eId, opts = {}) => {
        if (eType === 'person') window.TW.inspector.openPerson(eId, opts);
        else if (eType === 'location') window.TW.inspector.openLocation(eId, opts);
        else if (eType === 'event') window.TW.inspector.openEvent(eId, opts);
        else if (eType === 'source') window.location.href = `/sources/${eId}/`;
        else if (eType === 'story') window.TW.views?.openStoryTour?.(eId);
      };
      if (kind === 'note' || kind === 'citation' || kind === 'dispute' || kind === 'question') {
        const pType = item.dataset.gsParentType;
        const pId = Number(item.dataset.gsParentId);
        const opts = {};
        if (item.dataset.gsHighlightNote) opts.highlightNoteId = Number(item.dataset.gsHighlightNote);
        if (item.dataset.gsHighlightDispute) opts.highlightDisputeId = Number(item.dataset.gsHighlightDispute);
        if (pType && pId) openEntity(pType, pId, opts);
        return;
      }
      openEntity(kind, id);
    });

    document.addEventListener('click', (e) => {
      if (!e.target.closest('.tw-search-wrap')) gsBox?.classList.add('hidden');
    });

    // 5. Advanced Filters Drawer
    const filtersDrawer = document.getElementById('m-filters-drawer');
    document.getElementById('m-filters-toggle')?.addEventListener('click', () => {
      filtersDrawer?.classList.toggle('hidden');
    });
    document.getElementById('m-filters-close')?.addEventListener('click', () => {
      filtersDrawer?.classList.add('hidden');
    });
    filtersDrawer?.addEventListener('change', (e) => {
      if (e.target.closest('[data-facet-search]')) return;
      const key = e.target.dataset.advFilter;
      if (key) {
        if (e.target.checked) window.TW.state.selectedFilters[key].add(e.target.value);
        else window.TW.state.selectedFilters[key].delete(e.target.value);
      }
      refresh();
    });
    filtersDrawer?.addEventListener('input', (e) => {
      const facetKey = e.target.dataset?.facetSearch;
      if (facetKey) applyFacetSearch(facetKey);
    });
    filtersDrawer?.addEventListener('keydown', (e) => {
      const facetKey = e.target.dataset?.facetSearch;
      if (!facetKey) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        e.target.value = '';
        applyFacetSearch(facetKey);
      } else if (e.key === 'Enter') {
        e.preventDefault();
      }
    });
    filtersDrawer?.addEventListener('click', (e) => {
      const clearBtn = e.target.closest('[data-facet-search-clear]');
      if (!clearBtn) return;
      const facetKey = clearBtn.dataset.facetSearchClear;
      const cfg = FACET_FILTER_CONFIG[facetKey];
      const inp = cfg ? document.getElementById(cfg.searchId) : null;
      if (inp) {
        inp.value = '';
        applyFacetSearch(facetKey);
        inp.focus();
      }
    });
    document.getElementById('m-merge-tags-btn')?.addEventListener('click', () => {
      window.TW.editor?.openMergeModal?.('tag', null);
    });
    document.getElementById('m-filters-clear')?.addEventListener('click', () => {
      window.TW.state.selectedFilters.locations.clear();
      window.TW.state.selectedFilters.people.clear();
      window.TW.state.selectedFilters.tags.clear();
      Object.entries(FACET_FILTER_CONFIG).forEach(([facetKey, cfg]) => {
        const inp = document.getElementById(cfg.searchId);
        if (inp) inp.value = '';
        applyFacetSearch(facetKey);
      });
      if (document.getElementById('m-start-date')) document.getElementById('m-start-date').value = '';
      if (document.getElementById('m-end-date')) document.getElementById('m-end-date').value = '';
      if (document.getElementById('m-certainty-select')) document.getElementById('m-certainty-select').value = '';
      if (document.getElementById('m-evidence-select')) document.getElementById('m-evidence-select').value = '';
      refresh();
    });

    // 6. Timeline Display Popover (Layout, Group, Color By, Reset) & Zoom
    const layoutSelect = document.getElementById('m-layout-select');
    const groupSelect = document.getElementById('m-group-select');
    const colorBySelect = document.getElementById('m-color-by-select');
    const displayTrigger = document.getElementById('m-display-trigger');
    const displayBadge = document.getElementById('m-display-badge');
    const displayReset = document.getElementById('m-display-reset');
    const compareBtn = document.getElementById('m-compare-btn');
    const compareBar = document.getElementById('m-compare-bar');
    const compareBtnLabel = document.getElementById('m-compare-btn-label');
    const compareBtnState = document.getElementById('m-compare-btn-state');
    const showBdToggle = document.getElementById('m-show-births-deaths');

    if (colorBySelect && window.TW.state.colorBy) {
      colorBySelect.value = window.TW.state.colorBy;
    }

    function syncDisplayIndicator() {
      const layoutVal = layoutSelect ? layoutSelect.value : 'default';
      const groupVal = groupSelect ? groupSelect.value : 'none';
      const colorVal = colorBySelect ? colorBySelect.value : (window.TW.state.colorBy || 'tag');
      const compareOn = Boolean(window.TW.state.compareMode);
      const bdOn = Boolean(showBdToggle?.checked);

      let count = 0;
      if (layoutVal !== 'default') count += 1;
      if (groupVal !== 'none') count += 1;
      if (colorVal !== 'tag') count += 1;
      if (compareOn) count += 1;
      if (bdOn) count += 1;

      if (displayBadge) {
        displayBadge.textContent = String(count);
        displayBadge.classList.toggle('hidden', count === 0);
      }
      displayTrigger?.classList.toggle('active', count > 0);
      displayReset?.classList.toggle('hidden', count === 0);

      compareBtn?.classList.toggle('active', compareOn);
      if (compareBtnLabel) {
        compareBtnLabel.textContent = compareOn ? 'Exit Compare Mode' : 'Compare Two Entities';
      }
      if (compareBtnState) {
        compareBtnState.textContent = compareOn ? 'On' : 'Off';
      }
    }

    layoutSelect?.addEventListener('change', () => {
      syncDisplayIndicator();
      window.TW.timeline.render();
    });
    groupSelect?.addEventListener('change', () => {
      syncDisplayIndicator();
      window.TW.timeline.render();
    });
    colorBySelect?.addEventListener('change', () => {
      const val = colorBySelect.value || 'tag';
      window.TW.state.colorBy = val;
      localStorage.setItem('tw_color_cards_by', val);
      syncDisplayIndicator();
      window.TW.timeline.render({ preserveWindow: true });
    });
    showBdToggle?.addEventListener('change', () => {
      syncDisplayIndicator();
      window.TW.timeline.render({ preserveWindow: true });
    });
    document.getElementById('m-zoom-in')?.addEventListener('click', () => window.TW.timeline.zoomIn());
    document.getElementById('m-zoom-out')?.addEventListener('click', () => window.TW.timeline.zoomOut());
    document.getElementById('m-zoom-fit')?.addEventListener('click', () => window.TW.timeline.fit());

    // Sync Map to Timeline Window toggles (Map view + Split Map)
    const mapSyncCb = document.getElementById('m-map-sync-window-cb');
    const splitMapSyncCb = document.getElementById('m-split-map-sync-cb');
    function setMapWindowSync(on) {
      window.TW.state.syncMapToTimeline = Boolean(on);
      localStorage.setItem('tw_sync_map_window', on ? '1' : '0');
      if (mapSyncCb) mapSyncCb.checked = Boolean(on);
      if (splitMapSyncCb) splitMapSyncCb.checked = Boolean(on);
      window.TW.views?.syncMapToWindow?.();
    }
    if (mapSyncCb) mapSyncCb.checked = Boolean(window.TW.state.syncMapToTimeline);
    if (splitMapSyncCb) splitMapSyncCb.checked = Boolean(window.TW.state.syncMapToTimeline);
    mapSyncCb?.addEventListener('change', () => setMapWindowSync(mapSyncCb.checked));
    splitMapSyncCb?.addEventListener('change', () => setMapWindowSync(splitMapSyncCb.checked));

    // 7. Split Map Toggle (Timeline + Map side-by-side)
    const splitMapBtn = document.getElementById('m-split-map-btn');
    const splitMapPane = document.getElementById('m-split-map-pane');
    function setSplitMap(on) {
      window.TW.state.splitMap = on;
      splitMapBtn?.classList.toggle('active', on);
      splitMapPane?.classList.toggle('hidden', !on);
      if (on) {
        window.TW.views.renderSplitMap();
        if (window.TW.state.playbackMode) {
          const sc = document.getElementById('m-pb-scrubber');
          if (sc) window.TW.timeline.applyPlaybackAt(sc.value);
        }
      }
      setTimeout(() => window.TW.timeline.fitOrDefault({ animation: false }), 60);
      syncUrlState();
    }
    splitMapBtn?.addEventListener('click', () => setSplitMap(!window.TW.state.splitMap));
    window.TW.app.setSplitMap = setSplitMap;

    // 8. Compare Mode
    function setCompare(on, { renderTimeline = true } = {}) {
      window.TW.state.compareMode = on;
      compareBar?.classList.toggle('hidden', !on);
      if (on) {
        window.TW.timeline.populateCompareTargets(1);
        window.TW.timeline.populateCompareTargets(2);
      }
      syncDisplayIndicator();
      if (renderTimeline) window.TW.timeline.render();
    }
    compareBtn?.addEventListener('click', () => {
      const next = !window.TW.state.compareMode;
      setCompare(next);
      if (next) {
        document.querySelectorAll('[data-dropdown-menu]').forEach(m => m.classList.add('hidden'));
      }
    });
    displayReset?.addEventListener('click', () => {
      if (layoutSelect) layoutSelect.value = 'default';
      if (groupSelect) groupSelect.value = 'none';
      if (colorBySelect) colorBySelect.value = 'tag';
      window.TW.state.colorBy = 'tag';
      localStorage.setItem('tw_color_cards_by', 'tag');
      if (showBdToggle) showBdToggle.checked = false;
      setCompare(false, { renderTimeline: false });
      syncDisplayIndicator();
      window.TW.timeline.render();
    });
    document.getElementById('m-compare-close')?.addEventListener('click', () => setCompare(false));
    document.getElementById('m-compare-type-1')?.addEventListener('change', () => { window.TW.timeline.populateCompareTargets(1); renderActiveView(); });
    document.getElementById('m-compare-type-2')?.addEventListener('change', () => { window.TW.timeline.populateCompareTargets(2); renderActiveView(); });
    document.getElementById('m-compare-target-1')?.addEventListener('change', () => renderActiveView());
    document.getElementById('m-compare-target-2')?.addEventListener('change', () => renderActiveView());
    syncDisplayIndicator();

    // 8. Playback Mode
    const pbBtn = document.getElementById('m-playback-btn');
    const pbBar = document.getElementById('m-playback-bar');
    function setPlayback(on) {
      window.TW.state.playbackMode = on;
      pbBtn?.classList.toggle('active', on);
      pbBar?.classList.toggle('hidden', !on);
      if (on) window.TW.timeline.initPlaybackBounds();
      else window.TW.timeline.clearPlaybackEffects();
    }
    pbBtn?.addEventListener('click', () => setPlayback(!window.TW.state.playbackMode));
    document.getElementById('m-pb-close')?.addEventListener('click', () => setPlayback(false));
    document.getElementById('m-pb-play')?.addEventListener('click', () => window.TW.timeline.togglePlaybackRunning());
    document.getElementById('m-pb-reset')?.addEventListener('click', () => {
      window.TW.timeline.stopPlayback();
      const sc = document.getElementById('m-pb-scrubber');
      if (sc) { sc.value = 0; window.TW.timeline.applyPlaybackAt(0); }
    });
    document.getElementById('m-pb-scrubber')?.addEventListener('input', (e) => {
      window.TW.timeline.applyPlaybackAt(e.target.value);
    });

    // 9. Directory Search Inputs + Time-Slice Snapshot Controls
    document.getElementById('m-people-search')?.addEventListener('input', (e) => window.TW.views.renderPeople(e.target.value));
    document.getElementById('m-places-search')?.addEventListener('input', (e) => window.TW.views.renderPlaces(e.target.value));

    const snapDateInput = document.getElementById('m-snapshot-date');
    const snapWinSelect = document.getElementById('m-snapshot-window');
    window.TW.utils.wireHistoricalDateInputs(document);
    snapDateInput?.addEventListener('change', () => {
      const parsed = window.TW.utils.parseUserDateInput(snapDateInput.value);
      if (parsed) snapDateInput.value = parsed.iso;
      window.TW.views.renderSnapshot();
    });
    snapWinSelect?.addEventListener('change', () => window.TW.views.renderSnapshot());
    document.querySelectorAll('[data-snap-step]').forEach(btn => {
      btn.addEventListener('click', () => {
        if (!snapDateInput || !snapDateInput.value) return;
        const parsed = window.TW.utils.parseUserDateInput(snapDateInput.value);
        const baseIso = parsed ? parsed.iso : snapDateInput.value;
        const nextIso = window.TW.utils.addDaysToIso(baseIso, Number(btn.dataset.snapStep));
        if (!nextIso) return;
        snapDateInput.value = nextIso;
        snapDateInput.dispatchEvent(new Event('input'));
        window.TW.views.renderSnapshot();
      });
    });

    // 10. Share Link + Unified Tools Dropdown (Duplicates, Staging, Exports, JSON Import)
    const _closeDropdownMenus = () => {
      document.querySelectorAll('[data-dropdown-menu]').forEach(m => {
        m.classList.add('hidden');
        m.style.transform = '';
      });
    };

    document.addEventListener('click', (e) => {
      const trigger = e.target.closest('[data-dropdown-trigger]');
      if (trigger) {
        const menu = trigger.closest('[data-dropdown]')?.querySelector('[data-dropdown-menu]');
        document.querySelectorAll('[data-dropdown-menu]').forEach(m => {
          if (m !== menu) m.style.transform = '';
        });
        if (menu && !menu.classList.contains('hidden')) {
          clampPopoverToViewport(menu);
        } else if (menu) {
          menu.style.transform = '';
        }
      } else if (!e.target.closest('[data-dropdown-menu]')) {
        document.querySelectorAll('[data-dropdown-menu]').forEach(m => { m.style.transform = ''; });
      }
    });
    window.addEventListener('resize', () => {
      document.querySelectorAll('[data-dropdown-menu]:not(.hidden)').forEach(m => clampPopoverToViewport(m));
      const gsEl = document.getElementById('m-global-search-results');
      if (gsEl && !gsEl.classList.contains('hidden')) clampPopoverToViewport(gsEl);
    });
    document.getElementById('m-research-dashboard-btn')?.addEventListener('click', () => {
      _closeDropdownMenus();
      switchView('research');
    });
    document.getElementById('m-find-duplicates-btn')?.addEventListener('click', () => {
      _closeDropdownMenus();
      window.TW.duplicates?.open();
    });
    document.getElementById('m-staging-btn')?.addEventListener('click', () => {
      _closeDropdownMenus();
      window.TW.staging?.open();
    });

    document.getElementById('m-share-btn')?.addEventListener('click', async () => {
      syncUrlState();
      try {
        await navigator.clipboard.writeText(window.location.href);
        if (window.TW.editor) window.TW.editor.showToast('Shareable link copied to clipboard!');
      } catch {
        window.prompt('Copy shareable link:', window.location.href);
      }
    });

    document.getElementById('m-export-md')?.addEventListener('click', () => {
      _closeDropdownMenus();
      window.TW.editor?.showToast('Downloading Markdown export…');
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportMd}?${window.TW.api.buildFilterParams().toString()}`;
    });
    document.getElementById('m-export-csv')?.addEventListener('click', () => {
      _closeDropdownMenus();
      window.TW.editor?.showToast('Downloading CSV export…');
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportCsv}?${window.TW.api.buildFilterParams().toString()}`;
    });
    document.getElementById('m-export-full-json')?.addEventListener('click', () => {
      _closeDropdownMenus();
      window.TW.editor?.showToast('Downloading Full JSON (v2.0)…');
      const selectedTls = Array.from(document.querySelectorAll('.m-timeline-cb:checked')).map(cb => cb.value).filter(Boolean);
      const qs = selectedTls.length ? `?timeline_ids=${encodeURIComponent(selectedTls.join(','))}` : '';
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportFullJson}${qs}`;
    });
    document.getElementById('m-import-json-btn')?.addEventListener('click', () => {
      _closeDropdownMenus();
      window.TW.jsonImport?.open();
    });
    document.getElementById('m-export-json')?.addEventListener('click', () => {
      _closeDropdownMenus();
      window.TW.editor?.showToast('Downloading Filtered View JSON…');
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportJson}?${window.TW.api.buildFilterParams().toString()}`;
    });
    document.getElementById('m-export-gedcom')?.addEventListener('click', () => {
      _closeDropdownMenus();
      window.TW.editor?.showToast('Downloading GEDCOM export…');
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportGedcom}?${window.TW.api.buildFilterParams().toString()}`;
    });
    document.getElementById('m-export-pdf')?.addEventListener('click', () => {
      _closeDropdownMenus();
      document.getElementById('m-pdf-modal')?.classList.remove('hidden');
    });
    document.getElementById('m-pdf-download')?.addEventListener('click', () => {
      const params = window.TW.api.buildFilterParams();
      const orient = document.querySelector('input[name="m-pdf-orient"]:checked')?.value || 'P';
      const font = document.querySelector('input[name="m-pdf-font"]:checked')?.value || 'Serif';
      params.set('orientation', orient);
      params.set('font_family', font);
      document.querySelectorAll('.m-pdf-sec:checked').forEach(cb => params.append('sections', cb.value));
      document.getElementById('m-pdf-modal')?.classList.add('hidden');
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportPdf}?${params.toString()}`;
    });

    // 11. Keyboard Shortcuts ('/' or Ctrl+K to focus search; Esc to close drawer/modals)
    document.addEventListener('keydown', (e) => {
      const inInput = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName);
      if ((e.key === '/' && !inInput) || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k')) {
        e.preventDefault();
        searchInput?.focus();
        searchInput?.select();
      } else if (e.key === 'Escape') {
        const lightboxEl = document.getElementById('m-lightbox');
        if (lightboxEl && !lightboxEl.classList.contains('hidden')) {
          lightboxEl.classList.add('hidden');
          return;
        }
        const guideModal = document.getElementById('m-guide-modal');
        if (guideModal && !guideModal.classList.contains('hidden')) {
          window.TW.guide ? window.TW.guide.close() : guideModal.classList.add('hidden');
          return;
        }
        const qcModal = document.getElementById('m-quick-create-modal');
        if (qcModal && !qcModal.classList.contains('hidden')) {
          window.TW.editor?.closeQuickCreateModal(true);
          return;
        }
        if (window.TW.storyBuilder?.handleEscape()) {
          return;
        }
        const annModal = document.getElementById('m-ann-modal');
        if (annModal && !annModal.classList.contains('hidden')) {
          window.TW.mapMarkup?.closeModal();
          return;
        }
        const ovModal = document.getElementById('m-overlay-modal');
        if (ovModal && !ovModal.classList.contains('hidden')) {
          window.TW.mapOverlays?.closeModal();
          return;
        }
        if (window.TW.mapMarkup?.handleEscape()) {
          return;
        }
        if (window.TW.mapOverlays?.handleEscape()) {
          return;
        }
        const inspectorEl = document.getElementById('m-inspector');
        if (inspectorEl && inspectorEl.classList.contains('open')) {
          window.TW.inspector.closeDrawer();
          return;
        }
        window.TW.views.closeStoryTour();
        const welcomeModal = document.getElementById('m-welcome-modal');
        if (welcomeModal && !welcomeModal.classList.contains('hidden')) {
          localStorage.setItem('timewrit_welcomed', '1');
          welcomeModal.classList.add('hidden');
        }
        document.querySelectorAll('[data-dropdown-menu]').forEach(m => m.classList.add('hidden'));
        ['m-tree-modal', 'm-history-modal', 'm-pdf-modal', 'm-bulk-modal', 'm-duplicates-modal', 'm-staging-modal', 'm-json-import-modal', 'm-guide-modal', 'm-rd-log-modal', 'm-rd-summary-modal', 'm-lightbox'].forEach(id => {
          document.getElementById(id)?.classList.add('hidden');
        });
        gsBox?.classList.add('hidden');
      }
    });

    // 11.5 Quick Add menu opens inline Create Drawer when on the Workspace
    document.querySelectorAll('[data-quick-add]').forEach(link => {
      link.addEventListener('click', (e) => {
        if (!window.TW.editor) return;
        e.preventDefault();
        document.querySelectorAll('[data-dropdown-menu]').forEach(m => m.classList.add('hidden'));
        const kind = link.dataset.quickAdd;
        if (kind === 'event') window.TW.editor.openEventEditor(null);
        else if (kind === 'bulk') window.TW.editor.openBulkEntryModal();
        else if (kind === 'staging') window.TW.staging?.open();
        else if (kind === 'person') window.TW.editor.openPersonEditor(null);
        else if (kind === 'location') window.TW.editor.openLocationEditor(null);
        else if (kind === 'source') window.TW.editor.openQuickCreateModal('source');
        else if (kind === 'story') window.TW.storyBuilder?.openCreate();
        else if (kind === 'map_overlay') {
          switchView('map');
          window.TW.mapOverlays?.openCreateModal();
        }
      });
    });

    // 12. Initial Load + Restore View/SplitMap/Deep-Link from URL
    const initialView = urlParams.get('view');
    const validViews = new Set(['timeline', 'map', 'read', 'graph', 'people', 'places', 'snapshot']);
    if (document.getElementById('m-view-research')) validViews.add('research');
    const initialSnapDate = urlParams.get('snapshot_date');
    if (initialSnapDate && snapDateInput) {
      snapDateInput.value = initialSnapDate;
    }
    if (initialView && validViews.has(initialView)) {
      window.TW.state.activeView = initialView;
      document.querySelectorAll('.tw-view-tab').forEach(btn => btn.classList.toggle('active', btn.dataset.view === initialView));
      ['timeline', 'map', 'read', 'graph', 'people', 'places', 'snapshot', 'research'].forEach(v => {
        document.getElementById(`m-view-${v}`)?.classList.toggle('hidden', v !== initialView);
      });
      document.getElementById('m-timeline-only-controls')?.classList.toggle('hidden', initialView !== 'timeline');
    }

    const wantSplitMap = urlParams.get('split_map') === '1';
    const openParam = urlParams.get('open');
    const tourParam = urlParams.get('tour');
    if (openParam) currentOpenParam = openParam;

    refresh().then(() => {
      if (wantSplitMap && window.TW.state.activeView === 'timeline') {
        setSplitMap(true);
      }
      if (openParam && openParam.includes(':')) {
        const [kind, rawId] = openParam.split(':');
        const id = Number(rawId);
        if (kind === 'event') window.TW.inspector.openEvent(id);
        else if (kind === 'person') window.TW.inspector.openPerson(id);
        else if (kind === 'location') window.TW.inspector.openLocation(id);
      }
      if (tourParam) {
        if (tourParam.startsWith('story:')) {
          const sid = Number(tourParam.split(':')[1]);
          if (sid) window.TW.views.openStoryTour(sid);
        } else if (tourParam === 'visible') {
          window.TW.views.openStoryTour(null);
        }
      }
      if (urlParams.get('open_bulk') === '1') {
        window.TW.editor?.openBulkEntryModal?.();
      }
      if (urlParams.get('open_staging') === '1') {
        window.TW.staging?.open();
      }
      if (urlParams.get('open_guide') === '1') {
        window.TW.guide?.open(urlParams.get('guide_tab') || undefined);
      }
      _maybeShowWelcomeModal(Boolean(openParam || tourParam || urlParams.get('open_bulk') === '1' || urlParams.get('open_staging') === '1' || urlParams.get('open_guide') === '1'));
    });
  }

  window.TW.app = { refresh, switchView, syncUrlState, setOpenUrlParam, openSnapshotAtDate, clampPopoverToViewport, renderTimelineSwitcher, saveAnonTimelineCookie: _saveAnonTimelineCookie };
  document.addEventListener('DOMContentLoaded', init);
})();
