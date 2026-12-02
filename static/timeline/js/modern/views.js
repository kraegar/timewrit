(function () {
  'use strict';

  window.TW = window.TW || {};

  const maps = {}; // elementId -> { map, layerGroup, hasFitted }
  let networkInstance = null;

  // -------------------------------------------------------------------------
  // 1. Geographic Map View (Leaflet: Markers + Travel Journeys + Playback Sync)
  // -------------------------------------------------------------------------
  function _parseCoords(coordStr) {
    if (!coordStr) return null;
    const parts = String(coordStr).split(',').map(s => parseFloat(s.trim()));
    if (parts.length !== 2 || Number.isNaN(parts[0]) || Number.isNaN(parts[1])) return null;
    return [parts[0], parts[1]];
  }

  function _createBaseLayers() {
    const isDark = document.documentElement.classList.contains('dark');
    const osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 18,
    });
    const terrain = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Shaded_Relief/MapServer/tile/{z}/{y}/{x}', {
      attribution: 'Tiles &copy; Esri — Shaded Relief',
      maxZoom: 13,
    });
    const satellite = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
      attribution: 'Tiles &copy; Esri — World Imagery',
      maxZoom: 18,
    });
    const minimalUrl = isDark
      ? 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png'
      : 'https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png';
    const minimal = L.tileLayer(minimalUrl, {
      attribution: '&copy; OpenStreetMap &copy; CARTO',
      maxZoom: 19,
    });
    return {
      defaultLayer: osm,
      layers: {
        'Classic Street': osm,
        'Historical Terrain': terrain,
        'Satellite': satellite,
        'Minimal Atlas': minimal,
      },
    };
  }

  function _renderMapInto(elementId, cutoffMs = null, skipFit = false) {
    const el = document.getElementById(elementId);
    if (!el || typeof L === 'undefined') return;

    let entry = maps[elementId];
    if (!entry) {
      const m = L.map(el).setView([36, -98], 4);
      const { defaultLayer, layers } = _createBaseLayers();
      defaultLayer.addTo(m);
      L.control.layers(layers, null, { position: 'topright' }).addTo(m);
      const lg = L.layerGroup().addTo(m);
      entry = { map: m, layerGroup: lg, hasFitted: false };
      maps[elementId] = entry;
    } else {
      entry.layerGroup.clearLayers();
    }

    const { escapeHtml, formatDate } = window.TW.utils;
    const allBounds = [];
    const locEvents = new Map();

    (window.TW.state.events || []).forEach(ev => {
      const startCoords = ev.location && _parseCoords(ev.location.coordinates);
      const endCoords = ev.end_location && _parseCoords(ev.end_location.coordinates);

      if (startCoords) allBounds.push(startCoords);
      if (endCoords) allBounds.push(endCoords);

      // Filter by playback timestamp when playback is active
      if (cutoffMs !== null) {
        const evMs = new Date(ev.start).getTime();
        if (!Number.isNaN(evMs) && evMs > cutoffMs) return;
      }

      if (startCoords) {
        const key = `${ev.location.id}`;
        if (!locEvents.has(key)) locEvents.set(key, { loc: ev.location, coords: startCoords, events: [] });
        locEvents.get(key).events.push(ev);
      }

      if (startCoords && endCoords) {
        const line = L.polyline([startCoords, endCoords], {
          color: '#2563eb',
          weight: 2.5,
          dashArray: '6, 6',
          opacity: 0.75,
        });
        line.bindPopup(`<strong>${escapeHtml(ev.event_title || ev.content)}</strong><br>${escapeHtml(ev.location.name)} &rarr; ${escapeHtml(ev.end_location.name)}`);
        line.addTo(entry.layerGroup);
      }
    });

    locEvents.forEach(({ loc, coords, events }) => {
      const listHtml = events.slice(0, 8).map(ev => {
        const d = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
        return `<li style="margin:4px 0;"><a href="#" data-map-event="${ev.id}" style="color:#2563eb;font-weight:600;">${escapeHtml(ev.event_title || ev.content)}</a> <span style="color:#64748b;font-size:11px;">(${escapeHtml(d)})</span></li>`;
      }).join('');
      const more = events.length > 8 ? `<div style="font-size:11px;color:#64748b;">+${events.length - 8} more events</div>` : '';
      const popupHtml = `
        <div style="min-width:200px;max-width:280px;">
          <div style="font-weight:700;font-size:14px;margin-bottom:6px;">
            <a href="#" data-map-loc="${loc.id}" style="color:#0f172a;text-decoration:underline;">${escapeHtml(loc.name)}</a>
          </div>
          <ul style="margin:0;padding-left:16px;font-size:12px;">${listHtml}</ul>
          ${more}
        </div>`;
      L.marker(coords).bindPopup(popupHtml).addTo(entry.layerGroup);
    });

    if (!skipFit) {
      setTimeout(() => {
        entry.map.invalidateSize();
        if (allBounds.length) {
          entry.map.fitBounds(allBounds, { padding: [36, 36], maxZoom: 12 });
          entry.hasFitted = true;
        }
      }, 50);
    }

    el.onclick = (e) => {
      const evLink = e.target.closest('[data-map-event]');
      if (evLink) {
        e.preventDefault();
        window.TW.inspector.openEvent(Number(evLink.dataset.mapEvent));
        return;
      }
      const locLink = e.target.closest('[data-map-loc]');
      if (locLink) {
        e.preventDefault();
        window.TW.inspector.openLocation(Number(locLink.dataset.mapLoc));
      }
    };
  }

  function renderMap() {
    _renderMapInto('m-map-canvas', null, false);
  }

  function renderSplitMap() {
    if (!window.TW.state.splitMap) return;
    _renderMapInto('m-split-map-canvas', null, false);
  }

  function updatePlaybackMap(cutoffMs) {
    if (window.TW.state.activeView === 'map') {
      _renderMapInto('m-map-canvas', cutoffMs, true);
    }
    if (window.TW.state.activeView === 'timeline' && window.TW.state.splitMap) {
      _renderMapInto('m-split-map-canvas', cutoffMs, true);
    }
  }

  // -------------------------------------------------------------------------
  // 2. Narrative Reading View
  // -------------------------------------------------------------------------
  function renderReading() {
    const feed = document.getElementById('m-reading-feed');
    if (!feed) return;
    const { escapeHtml, formatDate, renderMarkdown, renderStatusBadge } = window.TW.utils;
    const events = window.TW.state.events || [];

    if (!events.length) {
      feed.innerHTML = `<div class="tw-card" style="padding:40px;text-align:center;color:var(--text-muted);">No events match the current filters.</div>`;
      return;
    }

    const presentIds = new Set(events.map(e => e.id));
    const childrenByParent = new Map();
    const topLevel = [];
    events.forEach(ev => {
      if (ev.parent_id && presentIds.has(ev.parent_id)) {
        if (!childrenByParent.has(ev.parent_id)) childrenByParent.set(ev.parent_id, []);
        childrenByParent.get(ev.parent_id).push(ev);
      } else {
        topLevel.push(ev);
      }
    });

    function renderCard(ev, isSub = false) {
      const startLabel = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
      const endLabel = ev.end_date ? ` — ${formatDate(ev.end_date, ev.end_date_precision, ev.end_date_granularity)}` : '';
      const locText = ev.location_name ? `<span><i class="fa-solid fa-location-dot" style="color:var(--amber);"></i> ${escapeHtml(ev.location_name)}${ev.end_location_name ? ` &rarr; ${escapeHtml(ev.end_location_name)}` : ''}</span>` : '';
      const peopleText = (ev.people && ev.people.length) ? `<span><i class="fa-solid fa-users" style="color:var(--emerald);"></i> ${escapeHtml(ev.people.join(', '))}</span>` : '';
      const thumb = (ev.images && ev.images.length) ? `<img src="${escapeHtml(ev.images[0].url)}" alt="" style="width:110px;height:82px;object-fit:cover;border-radius:8px;flex-shrink:0;border:1px solid var(--border-subtle);">` : '';
      const children = childrenByParent.get(ev.id) || [];
      const subHtml = children.length
        ? `<div class="tw-reading-children">${children.map(ch => renderCard(ch, true)).join('')}</div>`
        : '';

      return `
        <article class="tw-reading-card ${isSub ? 'tw-reading-subcard' : ''}" data-read-event="${ev.id}">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:16px;">
            <div style="min-width:0;flex:1;">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
                ${isSub ? '<span style="color:var(--accent-text);font-weight:700;font-size:12px;">↳</span>' : ''}
                <span class="tw-reading-date" style="margin:0;">${escapeHtml(startLabel + endLabel)}</span>
                ${renderStatusBadge(ev.status)}
              </div>
              <h3 class="tw-reading-title" style="${isSub ? 'font-size:16.5px;' : ''}">${escapeHtml(ev.event_title || ev.content)}</h3>
              <div style="display:flex;flex-wrap:wrap;gap:14px;font-size:12px;color:var(--text-secondary);margin-bottom:10px;">
                ${locText}${peopleText}
              </div>
              <div class="tw-prose" style="font-size:13.5px;">${renderMarkdown(ev.description || '')}</div>
            </div>
            ${thumb}
          </div>
          ${subHtml}
        </article>`;
    }

    feed.innerHTML = topLevel.map(ev => renderCard(ev, false)).join('');

    feed.onclick = (e) => {
      if (e.target.closest('a')) return;
      const card = e.target.closest('[data-read-event]');
      if (card) window.TW.inspector.openEvent(Number(card.dataset.readEvent));
    };
  }

  // -------------------------------------------------------------------------
  // 3. Knowledge Graph View (Vis-Network)
  // -------------------------------------------------------------------------
  async function renderGraph() {
    const container = document.getElementById('m-graph-canvas');
    if (!container || typeof vis === 'undefined') return;
    container.innerHTML = `<div style="display:flex;height:100%;align-items:center;justify-content:center;color:var(--text-muted);font-size:13px;"><i class="fa-solid fa-spinner fa-spin" style="margin-right:8px;"></i>Building knowledge graph...</div>`;

    try {
      const data = await window.TW.api.fetchNetworkGraph();
      const isDark = document.documentElement.classList.contains('dark');
      const nodes = new vis.DataSet(data.nodes || []);
      const edges = new vis.DataSet(data.edges || []);

      container.innerHTML = '';
      networkInstance = new vis.Network(container, { nodes, edges }, {
        nodes: {
          font: { color: isDark ? '#e2e8f0' : '#1e293b', size: 12, face: 'Inter, sans-serif' },
        },
        edges: {
          arrows: 'to',
          color: { color: isDark ? '#475569' : '#cbd5e1', highlight: '#2563eb' },
          font: { size: 9, color: isDark ? '#94a3b8' : '#64748b', align: 'middle' },
          smooth: { type: 'dynamic' },
        },
        physics: {
          stabilization: { iterations: 120 },
          barnesHut: { gravitationalConstant: -3500, springLength: 110 },
        },
        interaction: { hover: true, tooltipDelay: 150 },
      });

      networkInstance.on('click', (params) => {
        if (!params.nodes || !params.nodes.length) return;
        const nodeId = String(params.nodes[0]);
        if (nodeId.startsWith('event_')) {
          window.TW.inspector.openEvent(Number(nodeId.replace('event_', '')));
        } else if (nodeId.startsWith('person_')) {
          window.TW.inspector.openPerson(Number(nodeId.replace('person_', '')));
        } else if (nodeId.startsWith('location_')) {
          window.TW.inspector.openLocation(Number(nodeId.replace('location_', '')));
        }
      });
    } catch (err) {
      container.innerHTML = `<div style="display:flex;height:100%;align-items:center;justify-content:center;color:var(--rose);">${window.TW.utils.escapeHtml(err.message)}</div>`;
    }
  }

  // -------------------------------------------------------------------------
  // 4. People Directory View
  // -------------------------------------------------------------------------
  function renderPeople(filterText = '') {
    const grid = document.getElementById('m-people-grid');
    if (!grid) return;
    const { escapeHtml, formatDate, renderStatusBadge } = window.TW.utils;
    const q = filterText.trim().toLowerCase();
    const people = (window.TW.state.entities.people || []).filter(p =>
      !q || p.name.toLowerCase().includes(q) || (p.disambiguation || '').toLowerCase().includes(q)
    );

    if (!people.length) {
      grid.innerHTML = `<div style="grid-column:1/-1;text-align:center;padding:40px;color:var(--text-muted);">No people found.</div>`;
      return;
    }

    grid.innerHTML = people.map(p => {
      const b = p.birth_date ? formatDate(p.birth_date, p.birth_date_precision, p.birth_date_granularity) : '?';
      const d = p.death_date ? formatDate(p.death_date, p.death_date_precision, p.death_date_granularity) : '';
      const dates = (p.birth_date || p.death_date) ? `${b}${d ? ` – ${d}` : ''}` : 'Dates unknown';
      const avatar = p.image
        ? `<img src="${escapeHtml(p.image)}" alt="" class="tw-avatar">`
        : `<div class="tw-avatar"><i class="fa-solid fa-user"></i></div>`;
      return `
        <div class="tw-entity-card" data-person-card="${p.id}">
          ${avatar}
          <div style="min-width:0;flex:1;">
            <div style="font-weight:700;font-size:14px;color:var(--text-primary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(p.name)}</div>
            ${p.disambiguation ? `<div style="font-size:11.5px;color:var(--text-muted);">${escapeHtml(p.disambiguation)}</div>` : ''}
            <div style="font-size:12px;color:var(--text-secondary);margin:4px 0 6px;">${escapeHtml(dates)}</div>
            ${renderStatusBadge(p.status)}
          </div>
        </div>`;
    }).join('');

    grid.onclick = (e) => {
      const card = e.target.closest('[data-person-card]');
      if (card) window.TW.inspector.openPerson(Number(card.dataset.personCard));
    };
  }

  // -------------------------------------------------------------------------
  // 5. Places Directory View
  // -------------------------------------------------------------------------
  function renderPlaces(filterText = '') {
    const grid = document.getElementById('m-places-grid');
    if (!grid) return;
    const { escapeHtml, renderStatusBadge } = window.TW.utils;
    const q = filterText.trim().toLowerCase();
    const places = (window.TW.state.entities.locations || []).filter(l =>
      !q || l.name.toLowerCase().includes(q) || (l.display_name || '').toLowerCase().includes(q)
    );

    if (!places.length) {
      grid.innerHTML = `<div style="grid-column:1/-1;text-align:center;padding:40px;color:var(--text-muted);">No locations found.</div>`;
      return;
    }

    grid.innerHTML = places.map(l => {
      const avatar = l.image
        ? `<img src="${escapeHtml(l.image)}" alt="" class="tw-avatar">`
        : `<div class="tw-avatar"><i class="fa-solid fa-location-dot"></i></div>`;
      return `
        <div class="tw-entity-card" data-loc-card="${l.id}">
          ${avatar}
          <div style="min-width:0;flex:1;">
            <div style="font-weight:700;font-size:14px;color:var(--text-primary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(l.name)}</div>
            ${l.parent_name ? `<div style="font-size:11.5px;color:var(--text-muted);"><i class="fa-solid fa-turn-up fa-rotate-90" style="margin-right:4px;"></i>${escapeHtml(l.parent_name)}</div>` : ''}
            <div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              ${renderStatusBadge(l.status)}
              ${l.coordinates ? `<span class="tw-chip" style="font-size:10px;"><i class="fa-solid fa-map-pin" style="color:var(--emerald);"></i> Mapped</span>` : ''}
            </div>
          </div>
        </div>`;
    }).join('');

    grid.onclick = (e) => {
      const card = e.target.closest('[data-loc-card]');
      if (card) window.TW.inspector.openLocation(Number(card.dataset.locCard));
    };
  }

  // -------------------------------------------------------------------------
  // 6. Guided Story Tour Mode (Editorial Slides + Map FlyTo)
  // -------------------------------------------------------------------------
  let tourStops = [];
  let tourIndex = 0;
  let tourMap = null;
  let tourLayer = null;
  let tourWired = false;

  function _renderTourStep() {
    const slideEl = document.getElementById('m-tour-slide');
    const progEl = document.getElementById('m-tour-progress');
    const prevBtn = document.getElementById('m-tour-prev');
    const nextBtn = document.getElementById('m-tour-next');
    const noCoordsEl = document.getElementById('m-tour-no-coords');
    if (!slideEl || !tourStops.length) return;

    const ev = tourStops[tourIndex];
    const { escapeHtml, formatDate, renderMarkdown, renderStatusBadge } = window.TW.utils;
    const startStr = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
    const endStr = ev.end_date ? ` — ${formatDate(ev.end_date, ev.end_date_precision, ev.end_date_granularity)}` : '';

    progEl.textContent = `Step ${tourIndex + 1} of ${tourStops.length}`;
    if (prevBtn) prevBtn.disabled = tourIndex === 0;
    if (nextBtn) nextBtn.disabled = tourIndex >= tourStops.length - 1;

    const photo = (ev.images && ev.images.length)
      ? `<img src="${escapeHtml(ev.images[0].url)}" alt="" style="width:100%;max-height:240px;object-fit:cover;border-radius:10px;border:1px solid var(--border-subtle);">`
      : '';
    const locBadge = ev.location_name
      ? `<span class="tw-chip"><i class="fa-solid fa-location-dot" style="color:var(--amber);"></i> ${escapeHtml(ev.location_name)}${ev.end_location_name ? ` &rarr; ${escapeHtml(ev.end_location_name)}` : ''}</span>`
      : '';
    const peopleHtml = (ev.people && ev.people.length)
      ? `<div style="display:flex;flex-wrap:wrap;gap:6px;">${ev.people.map(n => `<span class="tw-chip"><i class="fa-solid fa-user" style="color:var(--emerald);font-size:10px;"></i> ${escapeHtml(n)}</span>`).join('')}</div>`
      : '';
    const linksHtml = (ev.wikipedia_url || ev.link) ? `
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:4px;">
        ${ev.wikipedia_url ? `<a href="${escapeHtml(ev.wikipedia_url)}" target="_blank" rel="noopener" class="tw-btn"><i class="fa-brands fa-wikipedia-w"></i> Wikipedia</a>` : ''}
        ${ev.link ? `<a href="${escapeHtml(ev.link)}" target="_blank" rel="noopener" class="tw-btn tw-btn-soft"><i class="fa-solid fa-arrow-up-right-from-square"></i> Reference</a>` : ''}
      </div>` : '';

    slideEl.innerHTML = `
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <span class="tw-reading-date" style="margin:0;">${escapeHtml(startStr + endStr)}</span>
        ${renderStatusBadge(ev.status)}
      </div>
      <h2 style="margin:0;font-family:var(--font-serif);font-size:26px;line-height:1.2;">${escapeHtml(ev.event_title || ev.content)}</h2>
      ${locBadge ? `<div>${locBadge}</div>` : ''}
      ${photo}
      <div class="tw-prose">${renderMarkdown(ev.description || '<em>No narrative description recorded.</em>')}</div>
      ${peopleHtml}
      ${linksHtml}`;

    // Sync Tour Map
    if (!tourMap && typeof L !== 'undefined') {
      tourMap = L.map('m-tour-map').setView([36, -98], 5);
      const { defaultLayer, layers } = _createBaseLayers();
      defaultLayer.addTo(tourMap);
      L.control.layers(layers, null, { position: 'topright' }).addTo(tourMap);
      tourLayer = L.layerGroup().addTo(tourMap);
    }
    if (tourMap && tourLayer) {
      tourLayer.clearLayers();
      const routePts = [];
      tourStops.forEach((st, idx) => {
        const c = st.location && _parseCoords(st.location.coordinates);
        if (!c) return;
        routePts.push(c);
        const isCurrent = idx === tourIndex;
        const marker = L.circleMarker(c, {
          radius: isCurrent ? 10 : 5,
          color: isCurrent ? '#1d4ed8' : '#64748b',
          fillColor: isCurrent ? '#3b82f6' : '#cbd5e1',
          fillOpacity: isCurrent ? 0.95 : 0.7,
          weight: isCurrent ? 3 : 1.5,
        }).bindTooltip(`${idx + 1}. ${st.event_title || st.content}`);
        marker.on('click', () => { tourIndex = idx; _renderTourStep(); });
        marker.addTo(tourLayer);
      });
      if (routePts.length > 1) {
        L.polyline(routePts, { color: '#3b82f6', weight: 2, dashArray: '5, 6', opacity: 0.55 }).addTo(tourLayer);
      }

      const startCoords = ev.location && _parseCoords(ev.location.coordinates);
      const endCoords = ev.end_location && _parseCoords(ev.end_location.coordinates);
      if (startCoords && endCoords) {
        L.polyline([startCoords, endCoords], { color: '#059669', weight: 3.5, opacity: 0.9 }).addTo(tourLayer);
      }

      setTimeout(() => {
        tourMap.invalidateSize();
        if (startCoords) {
          noCoordsEl?.classList.add('hidden');
          tourMap.flyTo(startCoords, 11, { duration: 1.1 });
        } else {
          noCoordsEl?.classList.remove('hidden');
        }
      }, 60);
    }
  }

  function openStoryTour(storyId = null) {
    const overlay = document.getElementById('m-tour-overlay');
    const titleEl = document.getElementById('m-tour-title');
    if (!overlay) return;

    const allEvents = window.TW.state.events || [];
    if (storyId) {
      const sid = Number(storyId);
      const matched = allEvents
        .filter(ev => (ev.stories || []).some(s => Number(s.id) === sid))
        .sort((a, b) => {
          const sa = (a.stories.find(s => Number(s.id) === sid)?.sequence) ?? 0;
          const sb = (b.stories.find(s => Number(s.id) === sid)?.sequence) ?? 0;
          return sa !== sb ? sa - sb : String(a.start).localeCompare(String(b.start));
        });
      const storyObj = window.TW.state.storiesById[sid];
      titleEl.textContent = storyObj ? storyObj.title : 'Story Tour';
      tourStops = matched;
    } else {
      titleEl.textContent = 'Guided Timeline Tour';
      tourStops = allEvents.filter(e => !e.is_auto_generated);
      if (!tourStops.length) tourStops = allEvents.slice();
    }

    if (!tourStops.length) {
      if (window.TW.editor) window.TW.editor.showToast('No events found for this tour in the active timelines.', true);
      return;
    }

    tourIndex = 0;
    overlay.classList.remove('hidden');

    if (!tourWired) {
      tourWired = true;
      document.getElementById('m-tour-prev')?.addEventListener('click', () => {
        if (tourIndex > 0) { tourIndex--; _renderTourStep(); }
      });
      document.getElementById('m-tour-next')?.addEventListener('click', () => {
        if (tourIndex < tourStops.length - 1) { tourIndex++; _renderTourStep(); }
      });
      document.getElementById('m-tour-close')?.addEventListener('click', closeStoryTour);
      document.addEventListener('keydown', (e) => {
        if (overlay.classList.contains('hidden')) return;
        if (e.key === 'ArrowRight' && tourIndex < tourStops.length - 1) { tourIndex++; _renderTourStep(); }
        else if (e.key === 'ArrowLeft' && tourIndex > 0) { tourIndex--; _renderTourStep(); }
      });
    }

    _renderTourStep();
  }

  function closeStoryTour() {
    document.getElementById('m-tour-overlay')?.classList.add('hidden');
  }

  window.TW.views = {
    renderMap,
    renderSplitMap,
    updatePlaybackMap,
    renderReading,
    renderGraph,
    renderPeople,
    renderPlaces,
    openStoryTour,
    closeStoryTour,
  };
})();
