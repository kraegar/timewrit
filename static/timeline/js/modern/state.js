(function () {
  'use strict';

  window.TW = window.TW || {};

  const _savedColorBy = localStorage.getItem('tw_color_cards_by') || 'tag';
  const _validColorBy = new Set(['tag', 'evidence', 'timeline', 'none']);

  const state = {
    activeView: 'timeline',
    searchScope: 'events', // 'events' | 'all'
    events: [],
    people: [],
    entities: { locations: [], people: [], stories: [], sources: [] },
    availableEntities: { locations: [], people: [], tags: [] },
    locationsById: {},
    peopleById: {},
    peopleByName: {},
    locationsByName: {},
    sourcesById: {},
    storiesById: {},
    compareMode: false,
    playbackMode: false,
    splitMap: false,
    includeChildren: true,
    colorBy: _validColorBy.has(_savedColorBy) ? _savedColorBy : 'tag',
    syncMapToTimeline: localStorage.getItem('tw_sync_map_window') === '1',
    timelineWindowJdn: null,
    expandedParents: new Set(),
    selectedFilters: {
      locations: new Set(),
      people: new Set(),
      tags: new Set(),
    },
  };

  function getSelectedTimelines() {
    return Array.from(document.querySelectorAll('.m-timeline-cb:checked')).map(cb => cb.value);
  }

  function getSelectedStories() {
    return Array.from(document.querySelectorAll('.m-story-cb:checked')).map(cb => cb.value);
  }

  function buildFilterParams() {
    const params = new URLSearchParams();
    getSelectedTimelines().forEach(id => params.append('timeline', id));
    if (!state.includeChildren) params.set('include_children', 'false');
    getSelectedStories().forEach(id => params.append('story', id));

    state.selectedFilters.locations.forEach(id => params.append('location', id));
    state.selectedFilters.people.forEach(id => params.append('person', id));
    state.selectedFilters.tags.forEach(id => params.append('tag', id));

    const searchInput = document.getElementById('m-search-input');
    if (state.searchScope === 'events' && searchInput && searchInput.value.trim()) {
      params.set('search', searchInput.value.trim());
    }

    const startDate = document.getElementById('m-start-date')?.value;
    const endDate = document.getElementById('m-end-date')?.value;
    const certainty = document.getElementById('m-certainty-select')?.value;
    const evidence = document.getElementById('m-evidence-select')?.value;

    const normDate = (v) => (window.TW.utils?.parseUserDateInput?.(v)?.iso || v);
    if (startDate) params.set('start_date', normDate(startDate));
    if (endDate) params.set('end_date', normDate(endDate));
    if (certainty) params.set('certainty', certainty);
    if (evidence) params.set('evidence', evidence);

    return params;
  }

  function indexEntities(data) {
    state.events = data.events || [];
    state.entities = data.entities || { locations: [], people: [], stories: [], sources: [] };
    state.people = state.entities.people || [];
    state.availableEntities = data.available_entities || { locations: [], people: [], tags: [] };

    state.locationsById = {};
    state.locationsByName = {};
    (state.entities.locations || []).forEach(l => {
      state.locationsById[l.id] = l;
      state.locationsByName[l.name] = l;
    });

    state.peopleById = {};
    state.peopleByName = {};
    (state.entities.people || []).forEach(p => {
      state.peopleById[p.id] = p;
      state.peopleByName[p.name] = p;
    });

    state.sourcesById = {};
    (state.entities.sources || []).forEach(s => {
      state.sourcesById[s.id] = s;
    });

    state.storiesById = {};
    (state.entities.stories || []).forEach(st => {
      state.storiesById[st.id] = st;
    });
  }

  async function loadEvents() {
    const params = buildFilterParams();
    const url = `${window.TIMEWRIT_CONFIG.urls.eventsJson}?${params.toString()}`;
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(`Failed to fetch events (${resp.status})`);
    const data = await resp.json();
    indexEntities(data);
    return data;
  }

  async function fetchPersonDetail(personId) {
    const resp = await fetch(`/api/people/${personId}/`);
    if (!resp.ok) throw new Error('Unable to load person');
    const data = await resp.json();
    (data.sources || []).forEach(s => { state.sourcesById[s.id] = s; });
    if (data.person) {
      state.peopleById[data.person.id] = data.person;
      state.peopleByName[data.person.name] = data.person;
    }
    return data.person;
  }

  async function fetchLocationDetail(locationId) {
    const resp = await fetch(`/api/locations/${locationId}/`);
    if (!resp.ok) throw new Error('Unable to load location');
    const data = await resp.json();
    (data.sources || []).forEach(s => { state.sourcesById[s.id] = s; });
    if (data.location) {
      state.locationsById[data.location.id] = data.location;
      state.locationsByName[data.location.name] = data.location;
    }
    return data.location;
  }

  async function fetchGlobalSearch(query) {
    const resp = await fetch(`${window.TIMEWRIT_CONFIG.urls.globalSearch}?q=${encodeURIComponent(query)}`);
    if (!resp.ok) return { results: {} };
    return resp.json();
  }

  async function fetchHistory(modelName, objId) {
    const resp = await fetch(`/api/history/${modelName}/${objId}/`);
    if (!resp.ok) throw new Error(`History unavailable (${resp.status})`);
    return resp.json();
  }

  async function fetchNetworkGraph() {
    const params = buildFilterParams();
    const resp = await fetch(`${window.TIMEWRIT_CONFIG.urls.networkGraph}?${params.toString()}`);
    if (!resp.ok) throw new Error('Unable to load network graph');
    return resp.json();
  }

  function getRollupContext() {
    const selectedIds = new Set(getSelectedTimelines().map(Number));
    const metas = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    const metaById = new Map();
    const childrenByParent = new Map();
    metas.forEach(tl => {
      const id = Number(tl.id);
      metaById.set(id, tl);
      if (tl.parent_id) {
        const pid = Number(tl.parent_id);
        if (!childrenByParent.has(pid)) childrenByParent.set(pid, []);
        childrenByParent.get(pid).push(id);
      }
    });
    const descendantIds = new Set();
    const queue = Array.from(selectedIds);
    while (queue.length) {
      const curr = queue.shift();
      (childrenByParent.get(curr) || []).forEach(cid => {
        if (!descendantIds.has(cid)) {
          descendantIds.add(cid);
          queue.push(cid);
        }
      });
    }
    return {
      selectedIds,
      descendantIds,
      hasSubTimelines: descendantIds.size > 0,
      metaById,
    };
  }

  function getEventRollupSources(ev) {
    if (!state.includeChildren || !ev) return [];
    const ctx = getRollupContext();
    if (!ctx.hasSubTimelines) return [];
    const evTlIds = (ev.timeline_ids || []).map(Number);
    if (!evTlIds.length) return [];
    // If directly attached to a selected timeline, it is not solely a rolled-up event
    if (evTlIds.some(id => ctx.selectedIds.has(id))) return [];
    const names = [];
    evTlIds.forEach(id => {
      if (ctx.descendantIds.has(id)) {
        const meta = ctx.metaById.get(id);
        names.push(meta ? meta.name : `Timeline #${id}`);
      }
    });
    return names;
  }

  window.TW.state = state;
  window.TW.api = {
    getSelectedTimelines,
    getSelectedStories,
    getRollupContext,
    getEventRollupSources,
    buildFilterParams,
    loadEvents,
    fetchPersonDetail,
    fetchLocationDetail,
    fetchGlobalSearch,
    fetchHistory,
    fetchNetworkGraph,
  };
})();
