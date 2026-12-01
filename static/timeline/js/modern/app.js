(function () {
  'use strict';

  window.TW = window.TW || {};

  let searchDebounce = null;
  let currentOpenParam = null;

  function syncUrlState() {
    const params = window.TW.api.buildFilterParams();
    if (window.TW.state.activeView && window.TW.state.activeView !== 'timeline') {
      params.set('view', window.TW.state.activeView);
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

    const pill = document.getElementById('m-context-pill');
    if (pill) {
      if (!tlCbs.length) {
        pill.textContent = 'No timeline selected';
      } else if (tlCbs.length === 1) {
        pill.textContent = `${tlCbs[0].dataset.name} · ${window.TW.state.events.length} items`;
      } else {
        pill.textContent = `${tlCbs.length} timelines · ${window.TW.state.events.length} items`;
      }
    }

    // Active advanced filters badge
    const f = window.TW.state.selectedFilters;
    let activeCount = f.locations.size + f.people.size + f.tags.size;
    if (document.getElementById('m-start-date')?.value) activeCount++;
    if (document.getElementById('m-end-date')?.value) activeCount++;
    if (document.getElementById('m-certainty-select')?.value) activeCount++;
    if (document.getElementById('m-show-births-deaths')?.checked === false) activeCount++;

    const fBadge = document.getElementById('m-filters-badge');
    if (fBadge) {
      fBadge.textContent = activeCount;
      fBadge.classList.toggle('hidden', activeCount === 0);
    }
  }

  function renderFilterLists() {
    const avail = window.TW.state.availableEntities;
    const sel = window.TW.state.selectedFilters;
    const { escapeHtml } = window.TW.utils;

    function fill(containerId, items, setObj, filterKey) {
      const el = document.getElementById(containerId);
      if (!el) return;
      if (!items || !items.length) {
        el.innerHTML = `<span style="font-size:11.5px;color:var(--text-muted);font-style:italic;">None in scope</span>`;
        return;
      }
      el.innerHTML = items.map(it => {
        const checked = setObj.has(String(it.id)) ? 'checked' : '';
        return `<label class="tw-check-row" style="padding:3px 4px;font-size:12px;">
          <input type="checkbox" data-adv-filter="${filterKey}" value="${it.id}" ${checked}>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(it.name)}</span>
        </label>`;
      }).join('');
    }

    fill('m-filter-locations', avail.locations, sel.locations, 'locations');
    fill('m-filter-people', avail.people, sel.people, 'people');
    fill('m-filter-tags', avail.tags, sel.tags, 'tags');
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
  }

  async function refresh(opts = {}) {
    try {
      syncUrlState();
      await window.TW.api.loadEvents();
      renderFilterLists();
      updateContextBadges();
      if (window.TW.state.compareMode) {
        window.TW.timeline.populateCompareTargets(1);
        window.TW.timeline.populateCompareTargets(2);
      }
      renderActiveView(opts);
    } catch (err) {
      console.error('TimeWrit refresh error:', err);
    }
  }

  function switchView(viewName) {
    window.TW.state.activeView = viewName;
    document.querySelectorAll('.tw-view-tab').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.view === viewName);
    });
    ['timeline', 'map', 'read', 'graph', 'people', 'places'].forEach(v => {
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

  function renderGlobalSearchPopover(results) {
    const box = document.getElementById('m-global-search-results');
    if (!box) return;
    const { escapeHtml } = window.TW.utils;
    const categories = [
      ['events', 'Events', 'event'],
      ['people', 'People', 'person'],
      ['locations', 'Locations', 'location'],
      ['sources', 'Sources', 'source'],
      ['stories', 'Stories', 'story'],
    ];

    let html = '';
    categories.forEach(([key, label, kind]) => {
      const list = results[key] || [];
      if (!list.length) return;
      html += `<div class="tw-search-cat">${label}</div>`;
      list.forEach(item => {
        const title = item.title || item.name;
        const meta = item.date || item.disambiguation || item.author || '';
        html += `<div class="tw-search-item" data-gs-kind="${kind}" data-gs-id="${item.id}">
          <div class="tw-search-item-title">${escapeHtml(title)}</div>
          ${meta ? `<div class="tw-search-item-meta">${escapeHtml(meta)}</div>` : ''}
        </div>`;
      });
    });

    if (!html) {
      html = `<div style="padding:14px;font-size:12px;color:var(--text-muted);text-align:center;">No matches found.</div>`;
    }
    box.innerHTML = html;
    box.classList.remove('hidden');
  }

  function init() {
    // 1. Hydrate initial state from URL query params (or select default timelines)
    const urlParams = new URLSearchParams(window.location.search);
    const urlTimelines = urlParams.getAll('timeline');
    const urlStories = urlParams.getAll('story');
    const tlCbs = Array.from(document.querySelectorAll('.m-timeline-cb'));

    if (urlTimelines.length) {
      const tlSet = new Set(urlTimelines);
      tlCbs.forEach(cb => { cb.checked = tlSet.has(cb.value); });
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
    if (urlParams.get('show_births_deaths') === 'false' && document.getElementById('m-show-births-deaths')) {
      document.getElementById('m-show-births-deaths').checked = false;
    }

    // 2. Primary View Tabs
    document.querySelectorAll('.tw-view-tab').forEach(btn => {
      btn.addEventListener('click', () => switchView(btn.dataset.view));
    });

    // 3. Timelines & Stories Checkboxes + All/None
    document.getElementById('m-timelines-list')?.addEventListener('change', (e) => {
      if (e.target.classList.contains('m-timeline-cb')) refresh();
    });
    document.getElementById('m-tl-all')?.addEventListener('click', () => {
      document.querySelectorAll('.m-timeline-cb').forEach(cb => { cb.checked = true; });
      refresh();
    });
    document.getElementById('m-tl-none')?.addEventListener('click', () => {
      document.querySelectorAll('.m-timeline-cb').forEach(cb => { cb.checked = false; });
      refresh();
    });

    document.getElementById('m-stories-list')?.addEventListener('change', (e) => {
      if (e.target.classList.contains('m-story-cb')) refresh();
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
          renderGlobalSearchPopover(data.results || {});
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
      if (kind === 'person') window.TW.inspector.openPerson(id);
      else if (kind === 'location') window.TW.inspector.openLocation(id);
      else if (kind === 'event') window.TW.inspector.openEvent(id);
      else if (kind === 'source') window.location.href = '/sources/';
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
      const key = e.target.dataset.advFilter;
      if (key) {
        if (e.target.checked) window.TW.state.selectedFilters[key].add(e.target.value);
        else window.TW.state.selectedFilters[key].delete(e.target.value);
      }
      refresh();
    });
    document.getElementById('m-filters-clear')?.addEventListener('click', () => {
      window.TW.state.selectedFilters.locations.clear();
      window.TW.state.selectedFilters.people.clear();
      window.TW.state.selectedFilters.tags.clear();
      if (document.getElementById('m-start-date')) document.getElementById('m-start-date').value = '';
      if (document.getElementById('m-end-date')) document.getElementById('m-end-date').value = '';
      if (document.getElementById('m-certainty-select')) document.getElementById('m-certainty-select').value = '';
      if (document.getElementById('m-show-births-deaths')) document.getElementById('m-show-births-deaths').checked = true;
      refresh();
    });

    // 6. Timeline Layout, Group, Zoom
    document.getElementById('m-layout-select')?.addEventListener('change', () => window.TW.timeline.render());
    document.getElementById('m-group-select')?.addEventListener('change', () => window.TW.timeline.render());
    document.getElementById('m-zoom-in')?.addEventListener('click', () => window.TW.timeline.zoomIn());
    document.getElementById('m-zoom-out')?.addEventListener('click', () => window.TW.timeline.zoomOut());
    document.getElementById('m-zoom-fit')?.addEventListener('click', () => window.TW.timeline.fit());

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
      setTimeout(() => window.TW.timeline.fit(), 60);
      syncUrlState();
    }
    splitMapBtn?.addEventListener('click', () => setSplitMap(!window.TW.state.splitMap));

    // 8. Compare Mode
    const compareBtn = document.getElementById('m-compare-btn');
    const compareBar = document.getElementById('m-compare-bar');
    function setCompare(on) {
      window.TW.state.compareMode = on;
      compareBtn?.classList.toggle('active', on);
      compareBar?.classList.toggle('hidden', !on);
      if (on) {
        window.TW.timeline.populateCompareTargets(1);
        window.TW.timeline.populateCompareTargets(2);
      }
      window.TW.timeline.render();
    }
    compareBtn?.addEventListener('click', () => setCompare(!window.TW.state.compareMode));
    document.getElementById('m-compare-close')?.addEventListener('click', () => setCompare(false));
    document.getElementById('m-compare-type-1')?.addEventListener('change', () => { window.TW.timeline.populateCompareTargets(1); window.TW.timeline.render(); });
    document.getElementById('m-compare-type-2')?.addEventListener('change', () => { window.TW.timeline.populateCompareTargets(2); window.TW.timeline.render(); });
    document.getElementById('m-compare-target-1')?.addEventListener('change', () => window.TW.timeline.render());
    document.getElementById('m-compare-target-2')?.addEventListener('change', () => window.TW.timeline.render());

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

    // 9. Directory Search Inputs
    document.getElementById('m-people-search')?.addEventListener('input', (e) => window.TW.views.renderPeople(e.target.value));
    document.getElementById('m-places-search')?.addEventListener('input', (e) => window.TW.views.renderPlaces(e.target.value));

    // 10. Share Link + Unified Exports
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
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportMd}?${window.TW.api.buildFilterParams().toString()}`;
    });
    document.getElementById('m-export-json')?.addEventListener('click', () => {
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportJson}?${window.TW.api.buildFilterParams().toString()}`;
    });
    document.getElementById('m-export-gedcom')?.addEventListener('click', () => {
      window.location.href = `${window.TIMEWRIT_CONFIG.urls.exportGedcom}?${window.TW.api.buildFilterParams().toString()}`;
    });
    document.getElementById('m-export-pdf')?.addEventListener('click', () => {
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
        window.TW.inspector.closeDrawer();
        ['m-tree-modal', 'm-history-modal', 'm-pdf-modal', 'm-clone-diff-modal', 'm-lightbox'].forEach(id => {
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
        else if (kind === 'person') window.TW.editor.openPersonEditor(null);
        else if (kind === 'location') window.TW.editor.openLocationEditor(null);
      });
    });

    // 12. Initial Load + Restore View/SplitMap/Deep-Link from URL
    const initialView = urlParams.get('view');
    const validViews = new Set(['timeline', 'map', 'read', 'graph', 'people', 'places']);
    if (initialView && validViews.has(initialView)) {
      window.TW.state.activeView = initialView;
      document.querySelectorAll('.tw-view-tab').forEach(btn => btn.classList.toggle('active', btn.dataset.view === initialView));
      ['timeline', 'map', 'read', 'graph', 'people', 'places'].forEach(v => {
        document.getElementById(`m-view-${v}`)?.classList.toggle('hidden', v !== initialView);
      });
      document.getElementById('m-timeline-only-controls')?.classList.toggle('hidden', initialView !== 'timeline');
    }

    const wantSplitMap = urlParams.get('split_map') === '1';
    const openParam = urlParams.get('open');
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
    });
  }

  window.TW.app = { refresh, switchView, syncUrlState, setOpenUrlParam };
  document.addEventListener('DOMContentLoaded', init);
})();
