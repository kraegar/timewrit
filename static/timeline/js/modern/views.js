(function () {
  'use strict';

  window.TW = window.TW || {};

  const maps = {}; // elementId -> { map, layerGroup, hasFitted }
  let networkInstance = null;

  const LOCATE_ACK_STORAGE_KEY = 'tw_locate_privacy_ack';
  const userLoc = {
    watchId: null,
    active: false,
    locating: false,
    following: false,
    marker: null,
    accuracyCircle: null,
    lastLatLng: null,
    lastAccuracy: null,
    firstFix: true,
    sessionAck: false,
    wired: false,
  };

  // -------------------------------------------------------------------------
  // 1. Geographic Map View (Leaflet: Markers + Travel Journeys + Playback Sync)
  // -------------------------------------------------------------------------
  function _parseCoords(coordStr) {
    if (!coordStr) return null;
    const parts = String(coordStr).split(',').map(s => parseFloat(s.trim()));
    if (parts.length !== 2 || Number.isNaN(parts[0]) || Number.isNaN(parts[1])) return null;
    return [parts[0], parts[1]];
  }

  const CANVAS_CLASSES = [
    'tw-canvas-parchment',
    'tw-canvas-ocean',
    'tw-canvas-dark',
    'tw-canvas-blank',
  ];
  const CANVAS_BASEMAP_KEYS = new Set(['parchment', 'ocean', 'dark_canvas', 'blank']);

  function _createCanvasLayer(cssClass) {
    if (typeof L === 'undefined') return null;
    const CanvasLayer = L.Layer.extend({
      onAdd(map) {
        this._map = map;
        const container = map.getContainer();
        if (container) {
          CANVAS_CLASSES.forEach(cls => container.classList.remove(cls));
          if (cssClass) container.classList.add(cssClass);
        }
      },
      onRemove(map) {
        const container = map.getContainer();
        if (container && cssClass) {
          container.classList.remove(cssClass);
        }
      },
    });
    return new CanvasLayer();
  }

  function _createBaseLayers() {
    const isDark = document.documentElement.classList.contains('dark');
    const osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxNativeZoom: 18,
      maxZoom: 21,
    });
    const terrain = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Shaded_Relief/MapServer/tile/{z}/{y}/{x}', {
      attribution: 'Tiles &copy; Esri — Shaded Relief',
      maxNativeZoom: 13,
      maxZoom: 21,
    });
    const satellite = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
      attribution: 'Tiles &copy; Esri — World Imagery',
      maxNativeZoom: 18,
      maxZoom: 21,
    });
    const minimalUrl = isDark
      ? 'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png'
      : 'https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png';
    const minimal = L.tileLayer(minimalUrl, {
      attribution: '&copy; OpenStreetMap &copy; CARTO',
      maxNativeZoom: 19,
      maxZoom: 21,
    });
    const parchment = _createCanvasLayer('tw-canvas-parchment');
    const ocean = _createCanvasLayer('tw-canvas-ocean');
    const darkCanvas = _createCanvasLayer('tw-canvas-dark');
    const blank = _createCanvasLayer('tw-canvas-blank');

    const layersByKey = {
      default: osm,
      terrain,
      satellite,
      minimal,
      parchment,
      ocean,
      dark_canvas: darkCanvas,
      blank,
    };

    return {
      defaultLayer: osm,
      layersByKey,
      layers: {
        'Classic Street': osm,
        'Historical Terrain': terrain,
        'Satellite': satellite,
        'Minimal Atlas': minimal,
        'Parchment Canvas': parchment,
        'Ocean Canvas': ocean,
        'Dark Slate Canvas': darkCanvas,
        'Blank Canvas': blank,
      },
    };
  }

  function _getPreferredBasemapKey() {
    const tlIds = (window.TW.api?.getSelectedTimelines?.() || []).map(Number);
    const metaList = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    const selectedMeta = tlIds
      .map(id => metaList.find(t => Number(t.id) === id))
      .filter(Boolean);
    const custom = selectedMeta.find(t => t.map_basemap && t.map_basemap !== 'default');
    if (custom) return custom.map_basemap;
    if (selectedMeta.length && selectedMeta[0].map_basemap) return selectedMeta[0].map_basemap;
    return 'default';
  }

  function _applyBasemapToEntry(entry, preferredKey, force = false) {
    if (!entry || !entry.map || !entry.layersByKey) return;
    const targetKey = entry.layersByKey[preferredKey] ? preferredKey : 'default';
    if (!force && entry.userPickedBase && entry.lastAutoKey === targetKey) return;
    if (entry.activeBaseKey === targetKey && entry.lastAutoKey === targetKey) return;

    const nextLayer = entry.layersByKey[targetKey] || entry.layersByKey.default;
    Object.values(entry.layersByKey).forEach(layer => {
      if (layer && layer !== nextLayer && entry.map.hasLayer(layer)) {
        entry.map.removeLayer(layer);
      }
    });
    if (nextLayer && !entry.map.hasLayer(nextLayer)) {
      entry._programmaticBaseSwap = true;
      nextLayer.addTo(entry.map);
      entry._programmaticBaseSwap = false;
    }
    entry.activeBaseKey = targetKey;
    entry.lastAutoKey = targetKey;
    if (force) entry.userPickedBase = false;
  }

  function _wireBaseLayerTracking(entry, elementId) {
    if (!entry || !entry.map || !entry.layersByKey) return;
    entry.map.on('baselayerchange', (e) => {
      const matched = Object.entries(entry.layersByKey).find(([, layer]) => layer === e.layer);
      if (matched) entry.activeBaseKey = matched[0];
      if (!entry._programmaticBaseSwap) {
        entry.userPickedBase = true;
      }
      if (elementId === 'm-map-canvas' && userLoc.active && CANVAS_BASEMAP_KEYS.has(entry.activeBaseKey)) {
        _stopUserLocation();
        window.TW.editor?.showToast?.('Location turned off on non-geographic canvas basemaps.', true);
      }
    });
  }

  function _ensureUserLocPane(map) {
    if (!map) return;
    let pane = map.getPane('twUserLocation');
    if (!pane) {
      pane = map.createPane('twUserLocation');
      pane.style.zIndex = '640';
    }
  }

  function _updateLocateButtonUI() {
    const btn = document.getElementById('m-map-locate-btn');
    const label = document.getElementById('m-map-locate-label');
    const stopBtn = document.getElementById('m-map-locate-stop-btn');
    if (!btn) return;
    btn.classList.toggle('is-active', userLoc.active);
    btn.classList.toggle('is-locating', userLoc.active && userLoc.locating);
    if (label) {
      if (!userLoc.active) label.textContent = 'My Location';
      else if (userLoc.locating) label.textContent = 'Locating…';
      else if (userLoc.following) label.textContent = 'Following';
      else label.textContent = 'Re-center';
    }
    if (stopBtn) {
      stopBtn.classList.toggle('hidden', !userLoc.active);
    }
  }

  function _stopUserLocation() {
    if (userLoc.watchId !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      navigator.geolocation.clearWatch(userLoc.watchId);
    }
    const mainMap = maps['m-map-canvas']?.map;
    if (mainMap) {
      if (userLoc.marker && mainMap.hasLayer(userLoc.marker)) mainMap.removeLayer(userLoc.marker);
      if (userLoc.accuracyCircle && mainMap.hasLayer(userLoc.accuracyCircle)) mainMap.removeLayer(userLoc.accuracyCircle);
    }
    userLoc.watchId = null;
    userLoc.active = false;
    userLoc.locating = false;
    userLoc.following = false;
    userLoc.marker = null;
    userLoc.accuracyCircle = null;
    userLoc.lastLatLng = null;
    userLoc.lastAccuracy = null;
    userLoc.firstFix = true;
    _updateLocateButtonUI();
  }

  function _canUseGeolocationOnMainMap() {
    const entry = maps['m-map-canvas'];
    if (!entry || !entry.map) return false;
    if (CANVAS_BASEMAP_KEYS.has(entry.activeBaseKey)) {
      window.TW.editor?.showToast?.('Switch to a geographic basemap (Street, Terrain, Satellite, or Minimal) to show your real-world location.', true);
      return false;
    }
    if (typeof navigator === 'undefined' || !('geolocation' in navigator)) {
      window.TW.editor?.showToast?.('Your browser does not support geolocation.', true);
      return false;
    }
    return true;
  }

  function _startUserLocation() {
    if (!_canUseGeolocationOnMainMap()) return;
    const entry = maps['m-map-canvas'];
    const m = entry.map;

    if (userLoc.watchId !== null) {
      navigator.geolocation.clearWatch(userLoc.watchId);
      userLoc.watchId = null;
    }

    userLoc.active = true;
    userLoc.locating = true;
    userLoc.following = true;
    userLoc.firstFix = true;
    _updateLocateButtonUI();

    userLoc.watchId = navigator.geolocation.watchPosition(
      (pos) => {
        const lat = pos.coords.latitude;
        const lng = pos.coords.longitude;
        const accuracy = Number(pos.coords.accuracy) || 0;
        const latLng = [lat, lng];

        _ensureUserLocPane(m);

        if (!userLoc.accuracyCircle) {
          userLoc.accuracyCircle = L.circle(latLng, {
            radius: accuracy,
            pane: 'twUserLocation',
            color: '#2563eb',
            weight: 1.5,
            opacity: 0.45,
            fillColor: '#3b82f6',
            fillOpacity: 0.14,
            interactive: false,
          }).addTo(m);
        } else {
          userLoc.accuracyCircle.setLatLng(latLng);
          userLoc.accuracyCircle.setRadius(accuracy);
        }

        const popupHtml = `
          <div style="font-size:12px;line-height:1.45;">
            <strong style="color:#2563eb;">Your Current Location</strong><br>
            <span>Accuracy: ±${Math.round(accuracy)} m</span><br>
            <span style="color:var(--text-muted);font-family:monospace;">${lat.toFixed(5)}, ${lng.toFixed(5)}</span>
          </div>`;

        if (!userLoc.marker) {
          const locIcon = L.divIcon({
            className: 'tw-user-loc-icon',
            html: '<div class="tw-user-loc-pulse"></div><div class="tw-user-loc-dot"></div>',
            iconSize: [22, 22],
            iconAnchor: [11, 11],
          });
          userLoc.marker = L.marker(latLng, {
            pane: 'twUserLocation',
            icon: locIcon,
            zIndexOffset: 1000,
          }).bindPopup(popupHtml).addTo(m);
        } else {
          userLoc.marker.setLatLng(latLng);
          userLoc.marker.setPopupContent(popupHtml);
        }

        userLoc.locating = false;
        userLoc.lastLatLng = latLng;
        userLoc.lastAccuracy = accuracy;

        if (userLoc.following) {
          if (userLoc.firstFix) {
            m.flyTo(latLng, Math.max(m.getZoom(), 15), { duration: 0.9 });
            userLoc.firstFix = false;
          } else {
            m.panTo(latLng, { animate: true });
          }
        }
        _updateLocateButtonUI();
      },
      (err) => {
        let msg = 'Unable to determine your location.';
        if (err && err.code === 1) {
          msg = 'Location permission denied. Enable location access in your browser to use this feature.';
        } else if (err && err.code === 2) {
          msg = 'Current location is unavailable.';
        } else if (err && err.code === 3) {
          msg = 'Location request timed out. Please try again.';
        }
        if (typeof window !== 'undefined' && window.isSecureContext === false) {
          msg += ' (Geolocation requires HTTPS.)';
        }
        window.TW.editor?.showToast?.(msg, true);
        if ((err && err.code === 1) || userLoc.firstFix) {
          _stopUserLocation();
        }
      },
      { enableHighAccuracy: true, maximumAge: 10000, timeout: 15000 }
    );
  }

  function _wireUserLocationUI() {
    if (userLoc.wired) return;
    const locateBtn = document.getElementById('m-map-locate-btn');
    const stopBtn = document.getElementById('m-map-locate-stop-btn');
    const modal = document.getElementById('m-locate-privacy-modal');
    const closeBtn = document.getElementById('m-locate-privacy-close');
    const cancelBtn = document.getElementById('m-locate-privacy-cancel');
    const confirmBtn = document.getElementById('m-locate-privacy-confirm');
    const rememberCb = document.getElementById('m-locate-privacy-remember');
    if (!locateBtn) return;
    userLoc.wired = true;

    const closeModal = () => {
      if (modal) modal.classList.add('hidden');
    };

    locateBtn.addEventListener('click', () => {
      if (userLoc.active) {
        const m = maps['m-map-canvas']?.map;
        if (m && userLoc.lastLatLng) {
          if (!userLoc.following) {
            userLoc.following = true;
            m.flyTo(userLoc.lastLatLng, Math.max(m.getZoom(), 15), { duration: 0.6 });
            _updateLocateButtonUI();
          } else {
            m.panTo(userLoc.lastLatLng, { animate: true });
          }
        }
        return;
      }

      if (!_canUseGeolocationOnMainMap()) return;

      let storedAck = false;
      try {
        storedAck = localStorage.getItem(LOCATE_ACK_STORAGE_KEY) === '1';
      } catch (_) {}

      if (userLoc.sessionAck || storedAck || !modal) {
        _startUserLocation();
      } else {
        modal.classList.remove('hidden');
      }
    });

    if (stopBtn) {
      stopBtn.addEventListener('click', () => _stopUserLocation());
    }

    if (confirmBtn) {
      confirmBtn.addEventListener('click', () => {
        userLoc.sessionAck = true;
        if (rememberCb && rememberCb.checked) {
          try {
            localStorage.setItem(LOCATE_ACK_STORAGE_KEY, '1');
          } catch (_) {}
        }
        closeModal();
        _startUserLocation();
      });
    }

    if (closeBtn) closeBtn.addEventListener('click', closeModal);
    if (cancelBtn) cancelBtn.addEventListener('click', closeModal);
    if (modal) {
      modal.addEventListener('click', (e) => {
        if (e.target === modal) closeModal();
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !modal.classList.contains('hidden')) {
          closeModal();
        }
      });
    }

    _updateLocateButtonUI();
  }

  function _getActiveOverlayBounds(mapEntry) {
    const bounds = [];
    (window.TW.mapOverlays?.getAllOverlays?.() || []).forEach(ov => {
      const c = ov.corners;
      if (!c || !c.tl || !c.tr || !c.bl) return;
      if (typeof window.TW.mapOverlays?.isActive === 'function' && !window.TW.mapOverlays.isActive(ov.id)) return;
      bounds.push(c.tl, c.tr, c.bl, [
        Number(c.tr[0]) + Number(c.bl[0]) - Number(c.tl[0]),
        Number(c.tr[1]) + Number(c.bl[1]) - Number(c.tl[1]),
      ]);
    });
    return bounds.length ? L.latLngBounds(bounds) : null;
  }

  function _renderMapInto(elementId, cutoffMs = null, skipFit = false) {
    const el = document.getElementById(elementId);
    if (!el || typeof L === 'undefined') return;

    const preferredKey = _getPreferredBasemapKey();
    const isCanvasBase = CANVAS_BASEMAP_KEYS.has(preferredKey);
    let entry = maps[elementId];
    if (!entry) {
      const initialCenter = isCanvasBase ? [0, 0] : [36, -98];
      const initialZoom = isCanvasBase ? 4 : 4;
      const m = L.map(el, { maxZoom: 21 }).setView(initialCenter, initialZoom);
      const { layers, layersByKey } = _createBaseLayers();
      entry = {
        map: m,
        layerGroup: L.layerGroup().addTo(m),
        hasFitted: false,
        layersByKey,
        activeBaseKey: null,
        lastAutoKey: null,
        userPickedBase: false,
        _programmaticBaseSwap: false,
      };
      _wireBaseLayerTracking(entry, elementId);
      _applyBasemapToEntry(entry, preferredKey, true);
      L.control.layers(layers, null, { position: 'topright' }).addTo(m);
      if (elementId === 'm-map-canvas') {
        m.on('dragstart', () => {
          if (userLoc.active && userLoc.following) {
            userLoc.following = false;
            _updateLocateButtonUI();
          }
        });
        _wireUserLocationUI();
      }
      maps[elementId] = entry;
    } else {
      entry.layerGroup.clearLayers();
      _applyBasemapToEntry(entry, preferredKey, false);
    }

    const { escapeHtml, formatDate, isoToTimeMs, isoToJdn, formatCanonicalAliasTooltip, formatAgeBadge, formatTimeRange } = window.TW.utils;
    const allBounds = [];
    const locEvents = new Map();

    const syncWindowOn = Boolean(window.TW.state.syncMapToTimeline && window.TW.state.timelineWindowJdn);
    const winJdn = window.TW.state.timelineWindowJdn;

    const syncLabelEl = document.getElementById('m-map-sync-window-label');
    if (syncLabelEl) {
      if (syncWindowOn && winJdn && winJdn.startIso && winJdn.endIso) {
        syncLabelEl.textContent = `${formatDate(winJdn.startIso)} – ${formatDate(winJdn.endIso)}`;
        syncLabelEl.classList.remove('hidden');
      } else {
        syncLabelEl.classList.add('hidden');
      }
    }

    function _curvedArcPoints(p1, p2, steps = 20) {
      const lat1 = p1[0], lng1 = p1[1];
      const lat2 = p2[0], lng2 = p2[1];
      const dLat = lat2 - lat1;
      const dLng = lng2 - lng1;
      const dist = Math.hypot(dLat, dLng);
      if (dist < 1e-6) return [p1, p2];
      // Perpendicular offset for smooth geodesic-like curve
      const offset = Math.min(dist * 0.18, 6);
      const midLat = (lat1 + lat2) / 2 - (dLng / dist) * offset;
      const midLng = (lng1 + lng2) / 2 + (dLat / dist) * offset;
      const pts = [];
      for (let i = 0; i <= steps; i++) {
        const t = i / steps;
        const u = 1 - t;
        pts.push([
          u * u * lat1 + 2 * u * t * midLat + t * t * lat2,
          u * u * lng1 + 2 * u * t * midLng + t * t * lng2,
        ]);
      }
      return pts;
    }

    function _createArrowheadMarker(prevPt, endPt, color = '#2563eb') {
      const dLat = endPt[0] - prevPt[0];
      const dLng = endPt[1] - prevPt[1];
      // Screen angle: +lng is right (x), +lat is up (-y)
      const angleDeg = (Math.atan2(-dLat, dLng) * 180) / Math.PI;
      const icon = L.divIcon({
        className: 'tw-journey-arrow-icon',
        html: `<div style="transform:rotate(${angleDeg.toFixed(1)}deg);width:16px;height:16px;display:flex;align-items:center;justify-content:center;">
          <svg viewBox="0 0 16 16" width="14" height="14"><path d="M2 2 L14 8 L2 14 L5 8 Z" fill="${color}" stroke="#ffffff" stroke-width="1"/></svg>
        </div>`,
        iconSize: [16, 16],
        iconAnchor: [8, 8],
      });
      return L.marker(endPt, { icon, interactive: true });
    }

    (window.TW.state.events || []).forEach(ev => {
      const startCoords = ev.location && _parseCoords(ev.location.coordinates || ev.location.effective_coordinates);
      const endCoords = ev.end_location && _parseCoords(ev.end_location.coordinates || ev.end_location.effective_coordinates);

      if (startCoords) allBounds.push(startCoords);
      if (endCoords) allBounds.push(endCoords);

      // Filter by active timeline viewport window when Sync Map to Timeline Window is enabled
      if (syncWindowOn && winJdn) {
        const evStart = ev.start_date_jdn !== undefined && ev.start_date_jdn !== null
          ? Number(ev.start_date_jdn)
          : isoToJdn(ev.start_date || ev.start);
        const evEnd = ev.end_date_jdn !== undefined && ev.end_date_jdn !== null
          ? Number(ev.end_date_jdn)
          : (ev.end_date ? isoToJdn(ev.end_date) : evStart);
        if (evStart !== null && evEnd !== null) {
          if (evStart > winJdn.endJdn || evEnd < winJdn.startJdn) return;
        }
      }

      // Filter by playback timestamp when playback is active
      if (cutoffMs !== null) {
        const evMs = isoToTimeMs(ev.start);
        if (!Number.isNaN(evMs) && evMs > cutoffMs) return;
      }

      if (startCoords) {
        const key = `${ev.location.id}`;
        if (!locEvents.has(key)) locEvents.set(key, { loc: ev.location, coords: startCoords, events: [] });
        locEvents.get(key).events.push(ev);
      }

      if (startCoords && endCoords) {
        const isApprox = ev.is_approximate_route !== false;
        const arcPts = _curvedArcPoints(startCoords, endCoords, 22);
        const arcColor = isApprox ? '#2563eb' : '#059669';
        const line = L.polyline(arcPts, {
          color: arcColor,
          weight: isApprox ? 2.5 : 3,
          dashArray: isApprox ? '7, 7' : null,
          opacity: 0.82,
        });
        const origLabel = ev.location.name || ev.location.display_name;
        const destLabel = ev.end_location.name || ev.end_location.display_name;
        const dStr = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
        const partList = (ev.participants || []).slice(0, 4).map(pt => {
          const dn = pt.name || pt.person_name || pt.display_name;
          const ageLbl = formatAgeBadge(pt.age_at_event, pt.birth_date_precision, pt.age_at_event_label);
          return ageLbl ? `${dn} (${ageLbl})` : dn;
        });
        const tipLines = [
          `<strong>${escapeHtml(ev.event_title || ev.content)}</strong>`,
          `<span style="font-size:11px;color:#64748b;">${escapeHtml(dStr)} · ${isApprox ? 'Approximate route' : 'Known route'}</span>`,
          `<div>${escapeHtml(origLabel)} &rarr; ${escapeHtml(destLabel)}</div>`,
        ];
        if (partList.length) {
          tipLines.push(`<div style="font-size:11px;color:#059669;margin-top:2px;">${escapeHtml(partList.join(', '))}</div>`);
        }
        line.bindTooltip(tipLines.join('<br>'), { sticky: true });
        line.on('click', () => window.TW.inspector.openEvent(Number(ev.id)));
        line.addTo(entry.layerGroup);

        if (!isApprox && arcPts.length >= 2) {
          const arrow = _createArrowheadMarker(arcPts[arcPts.length - 2], arcPts[arcPts.length - 1], arcColor);
          arrow.bindTooltip(tipLines.join('<br>'));
          arrow.on('click', () => window.TW.inspector.openEvent(Number(ev.id)));
          arrow.addTo(entry.layerGroup);
        }
      }
    });

    locEvents.forEach(({ loc, coords, events }) => {
      const displayLocName = loc.name || loc.display_name;
      const locTip = formatCanonicalAliasTooltip(displayLocName, loc.display_name, loc.alias_valid_from, loc.alias_valid_to);
      const listHtml = events.slice(0, 8).map(ev => {
        const d = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
        const tRange = formatTimeRange(ev.start_time, ev.end_time);
        const partChips = (ev.participants || []).slice(0, 3).map(pt => {
          const dn = pt.name || pt.person_name || pt.display_name;
          const ageLbl = formatAgeBadge(pt.age_at_event, pt.birth_date_precision, pt.age_at_event_label);
          return ageLbl ? `${dn} (${ageLbl})` : dn;
        }).join(', ');
        return `<li style="margin:4px 0;"><a href="#" data-map-event="${ev.id}" style="color:#2563eb;font-weight:600;">${escapeHtml(ev.event_title || ev.content)}</a> <span style="color:#64748b;font-size:11px;">(${escapeHtml(tRange ? `${d} · ${tRange}` : d)})</span>${partChips ? `<div style="font-size:10.5px;color:#475569;">${escapeHtml(partChips)}</div>` : ''}</li>`;
      }).join('');
      const more = events.length > 8 ? `<div style="font-size:11px;color:#64748b;">+${events.length - 8} more events</div>` : '';
      const isApproxLoc = Boolean(loc.coordinates_approximate || (!loc.coordinates && loc.effective_coordinates));
      const approxBadge = isApproxLoc
        ? `<div style="font-size:10.5px;color:#b45309;background:rgba(245,158,11,.14);border:1px solid rgba(245,158,11,.35);border-radius:5px;padding:2px 6px;margin-bottom:6px;display:inline-block;">
            <i class="fa-solid fa-circle-dot" style="margin-right:3px;"></i>Approximate${loc.coordinates_source_name ? ` (via ${escapeHtml(loc.coordinates_source_name)})` : ' (city-level)'}
          </div>`
        : '';
      const popupHtml = `
        <div style="min-width:200px;max-width:280px;">
          <div style="font-weight:700;font-size:14px;margin-bottom:4px;">
            <a href="#" data-map-loc="${loc.id}" title="${escapeHtml(locTip)}" style="color:#0f172a;text-decoration:underline;">${escapeHtml(displayLocName)}</a>
          </div>
          ${approxBadge}
          <ul style="margin:0;padding-left:16px;font-size:12px;">${listHtml}</ul>
          ${more}
        </div>`;
      if (isApproxLoc) {
        const approxIcon = L.divIcon({
          className: 'tw-approx-pin-icon',
          html: `<div style="width:18px;height:18px;border-radius:50%;background:rgba(245,158,11,.25);border:2px dashed #d97706;display:flex;align-items:center;justify-content:center;" title="Approximate city-level pin"><div style="width:6px;height:6px;border-radius:50%;background:#d97706;"></div></div>`,
          iconSize: [18, 18],
          iconAnchor: [9, 9],
        });
        L.marker(coords, { icon: approxIcon }).bindPopup(popupHtml).addTo(entry.layerGroup);
      } else {
        L.marker(coords).bindPopup(popupHtml).addTo(entry.layerGroup);
      }
    });

    if (!skipFit && !(elementId === 'm-map-canvas' && ((window.TW.mapOverlays && (window.TW.mapOverlays.isCalibrating() || window.TW.mapOverlays.isPickingCoords())) || (window.TW.mapMarkup && window.TW.mapMarkup.isDrawing()) || (userLoc.active && userLoc.following)))) {
      setTimeout(() => {
        entry.map.invalidateSize();
        if (allBounds.length) {
          entry.map.fitBounds(allBounds, { padding: [36, 36], maxZoom: 12 });
          entry.hasFitted = true;
        } else if (isCanvasBase) {
          const ovBounds = _getActiveOverlayBounds(entry);
          if (ovBounds) {
            entry.map.fitBounds(ovBounds, { padding: [36, 36], maxZoom: 16 });
            entry.hasFitted = true;
          } else if (!entry.hasFitted) {
            entry.map.setView([0, 0], 4);
          }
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

    if (window.TW.mapOverlays) {
      window.TW.mapOverlays.onMapRendered(elementId, entry.map);
    }
    if (window.TW.mapMarkup) {
      window.TW.mapMarkup.onMapRendered(elementId, entry.map);
    }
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

  function syncMapToWindow() {
    if (window.TW.state.activeView === 'map') {
      _renderMapInto('m-map-canvas', null, true);
    }
    if (window.TW.state.activeView === 'timeline' && window.TW.state.splitMap) {
      _renderMapInto('m-split-map-canvas', null, true);
    }
    window.TW.mapOverlays?.syncToTimelineWindow?.();
    window.TW.mapMarkup?.syncVisibility?.();
  }

  function _collectCompareLaneStats(events, ctx, laneNum) {
    const laneEvents = events.filter(ev => ctx.matchesLane(ev, laneNum));
    const figureCounts = new Map();
    const sourceIds = new Set();
    laneEvents.forEach(ev => {
      if (Array.isArray(ev.participants) && ev.participants.length) {
        ev.participants.forEach(pt => {
          const dn = pt.name || pt.person_name || pt.display_name;
          if (dn) figureCounts.set(dn, (figureCounts.get(dn) || 0) + 1);
        });
      } else {
        (ev.people || []).forEach(name => {
          if (name) figureCounts.set(name, (figureCounts.get(name) || 0) + 1);
        });
      }
      if (Array.isArray(ev.source_ids)) {
        ev.source_ids.forEach(sid => sourceIds.add(sid));
      } else {
        (ev.citations || []).forEach(c => { if (c && c.source_id) sourceIds.add(c.source_id); });
        (ev.sourced_notes || []).forEach(n => { if (n && n.source_id) sourceIds.add(n.source_id); });
      }
    });
    const topFigures = Array.from(figureCounts.entries())
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .slice(0, 3)
      .map(([name]) => name);
    return { count: laneEvents.length, topFigures, sourceCount: sourceIds.size };
  }

  function _renderCompareContrastStrip(events, ctx) {
    if (!ctx || !ctx.active || (!ctx.lane1.value && !ctx.lane2.value)) return '';
    const { escapeHtml } = window.TW.utils;
    const s1 = _collectCompareLaneStats(events, ctx, 1);
    const s2 = _collectCompareLaneStats(events, ctx, 2);
    const sharedCount = events.filter(ev => ctx.matchesLane(ev, 1) && ctx.matchesLane(ev, 2)).length;
    const renderCol = (label, color, stats) => `
      <div style="display:flex;flex-direction:column;gap:4px;border-left:3px solid ${color};padding-left:10px;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
          <strong style="font-size:12.5px;color:var(--text-primary);">${escapeHtml(label || 'Unselected')}</strong>
          <span class="tw-chip" style="font-size:10.5px;">${stats.count} event${stats.count === 1 ? '' : 's'} · ${stats.sourceCount} source${stats.sourceCount === 1 ? '' : 's'}</span>
        </div>
        <div style="font-size:11.5px;color:var(--text-secondary);">
          ${stats.topFigures.length ? `Key figures: <strong>${escapeHtml(stats.topFigures.join(', '))}</strong>` : '<span style="color:var(--text-muted);font-style:italic;">No key figures in window</span>'}
        </div>
      </div>`;
    return `
      <div class="tw-compare-contrast-strip">
        ${renderCol(ctx.lane1.label, '#2563eb', s1)}
        ${renderCol(ctx.lane2.label, '#7c3aed', s2)}
        ${sharedCount ? `<div style="grid-column:1/-1;font-size:11.5px;color:var(--purple);font-weight:700;"><span class="tw-shared-badge" style="margin:0 6px 0 0;">Shared</span> ${sharedCount} event${sharedCount === 1 ? '' : 's'} shared across both</div>` : ''}
      </div>`;
  }

  // -------------------------------------------------------------------------
  // 2. Narrative Reading View
  // -------------------------------------------------------------------------
  function renderReading() {
    const feed = document.getElementById('m-reading-feed');
    if (!feed) return;
    const { escapeHtml, formatDate, renderMarkdown, compareEventsChronologically, formatTimeRange, formatCanonicalAliasTooltip, formatAgeBadge } = window.TW.utils;
    const rawEvents = (window.TW.state.events || []).slice().sort(compareEventsChronologically);

    if (!rawEvents.length) {
      feed.innerHTML = `<div class="tw-card" style="padding:40px;text-align:center;color:var(--text-muted);">No events match the current filters.</div>`;
      return;
    }

    const compareCtx = window.TW.timeline?.getCompareContext?.();
    const events = (compareCtx && compareCtx.active && (compareCtx.lane1.value || compareCtx.lane2.value))
      ? rawEvents.filter(ev => compareCtx.matchesLane(ev, 1) || compareCtx.matchesLane(ev, 2))
      : rawEvents;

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
      const timeRange = formatTimeRange(ev.start_time, ev.end_time);
      const timeBadge = timeRange ? `<span class="tw-time-badge" style="margin:0;">${escapeHtml(timeRange)}</span>` : '';

      let locText = '';
      if (ev.location) {
        const lName = ev.location.name || ev.location.display_name;
        const lTip = formatCanonicalAliasTooltip(lName, ev.location.display_name, ev.location.alias_valid_from, ev.location.alias_valid_to);
        const endName = ev.end_location ? (ev.end_location.name || ev.end_location.display_name) : '';
        locText = `<span title="${escapeHtml(lTip)}"><i class="fa-solid fa-location-dot" style="color:var(--amber);"></i> ${escapeHtml(lName)}${endName ? ` &rarr; ${escapeHtml(endName)}` : ''}</span>`;
      } else if (ev.location_name) {
        locText = `<span><i class="fa-solid fa-location-dot" style="color:var(--amber);"></i> ${escapeHtml(ev.location_name)}${ev.end_location_name ? ` &rarr; ${escapeHtml(ev.end_location_name)}` : ''}</span>`;
      }

      const partItems = (ev.participants && ev.participants.length)
        ? ev.participants.map(pt => {
            const dn = pt.name || pt.person_name || pt.display_name;
            const ageLbl = formatAgeBadge(pt.age_at_event, pt.birth_date_precision, pt.age_at_event_label);
            const tip = formatCanonicalAliasTooltip(dn, pt.display_name, pt.alias_valid_from, pt.alias_valid_to);
            return `<span title="${escapeHtml(tip)}">${escapeHtml(dn)}${ageLbl ? ` <span style="opacity:.75;">(${escapeHtml(ageLbl)})</span>` : ''}</span>`;
          })
        : (ev.people || []).map(n => `<span>${escapeHtml(n)}</span>`);
      const peopleText = partItems.length
        ? `<span><i class="fa-solid fa-users" style="color:var(--emerald);"></i> ${partItems.join(', ')}</span>`
        : '';

      let compareBadges = '';
      if (compareCtx && compareCtx.active) {
        const in1 = compareCtx.matchesLane(ev, 1);
        const in2 = compareCtx.matchesLane(ev, 2);
        if (in1 && in2) {
          compareBadges = `<span class="tw-shared-badge" style="margin:0;">Shared</span>`;
        } else if (in1) {
          compareBadges = `<span class="tw-chip" style="font-size:10px;border-left:3px solid #2563eb;">${escapeHtml(compareCtx.lane1.label)}</span>`;
        } else if (in2) {
          compareBadges = `<span class="tw-chip" style="font-size:10px;border-left:3px solid #7c3aed;">${escapeHtml(compareCtx.lane2.label)}</span>`;
        }
      }

      const rollupSources = window.TW.api?.getEventRollupSources?.(ev) || [];
      const rollupBadges = rollupSources.map(name =>
        `<span class="tw-rollup-badge" title="Rolled up from child timeline: ${escapeHtml(name)}"><i class="fa-solid fa-turn-up" style="font-size:9px;"></i> ${escapeHtml(name)}</span>`
      ).join('');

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
                ${timeBadge}
                ${compareBadges}
                ${rollupBadges}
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

    const contrastHtml = _renderCompareContrastStrip(events, compareCtx);
    feed.innerHTML = contrastHtml + topLevel.map(ev => renderCard(ev, false)).join('');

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
    const { escapeHtml, formatDate, formatAliasTooltip, formatTimeRange, formatAgeBadge } = window.TW.utils;
    const compareCtx = window.TW.timeline?.getCompareContext?.();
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
            ${(p.linked_event_count === 0 || p.is_private || p.needs_research) ? `
              <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
                ${p.linked_event_count === 0 ? `<span class="tw-chip" style="font-size:10px;color:var(--text-muted);" title="Visible in this timeline, but not yet linked to any events"><i class="fa-regular fa-calendar-xmark"></i> No events yet</span>` : ''}
                ${p.is_private ? `<span class="tw-chip" style="font-size:10px;"><i class="fa-solid fa-lock" style="color:var(--amber);"></i> Private</span>` : ''}
                ${p.needs_research ? `<span class="tw-chip" style="font-size:10px;"><i class="fa-solid fa-magnifying-glass" style="color:var(--rose);"></i> Needs Research</span>` : ''}
              </div>` : ''}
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
    const { escapeHtml } = window.TW.utils;
    const q = filterText.trim().toLowerCase();
    const places = (window.TW.state.entities.locations || []).filter(l => {
      if (!q) return true;
      if ((l.name || '').toLowerCase().includes(q)) return true;
      if ((l.display_name || '').toLowerCase().includes(q)) return true;
      if ((l.parent_name || '').toLowerCase().includes(q)) return true;
      return (l.aliases || []).some(a => String((a && a.name) || a || '').toLowerCase().includes(q));
    });

    if (!places.length) {
      grid.innerHTML = `<div style="grid-column:1/-1;text-align:center;padding:40px;color:var(--text-muted);">No locations found.</div>`;
      return;
    }

    grid.innerHTML = places.map(l => {
      const avatar = l.image
        ? `<img src="${escapeHtml(l.image)}" alt="" class="tw-avatar">`
        : `<div class="tw-avatar"><i class="fa-solid fa-location-dot"></i></div>`;
      return `
        <div class="tw-entity-card" data-loc-card="${Number(l.id)}">
          ${avatar}
          <div style="min-width:0;flex:1;">
            <div style="font-weight:700;font-size:14px;color:var(--text-primary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(l.name)}</div>
            ${l.parent_name ? `<div style="font-size:11.5px;color:var(--text-muted);"><i class="fa-solid fa-turn-up fa-rotate-90" style="margin-right:4px;"></i>${escapeHtml(l.parent_name)}</div>` : ''}
            <div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              ${l.coordinates ? `<span class="tw-chip" style="font-size:10px;"><i class="fa-solid fa-map-pin" style="color:var(--emerald);"></i> Mapped</span>` : ''}
              ${l.linked_event_count === 0 ? `<span class="tw-chip" style="font-size:10px;color:var(--text-muted);" title="Visible in this timeline, but not yet linked to any events"><i class="fa-regular fa-calendar-xmark"></i> No events yet</span>` : ''}
              ${l.is_private ? `<span class="tw-chip" style="font-size:10px;"><i class="fa-solid fa-lock" style="color:var(--amber);"></i> Private</span>` : ''}
              ${l.needs_research ? `<span class="tw-chip" style="font-size:10px;"><i class="fa-solid fa-magnifying-glass" style="color:var(--rose);"></i> Needs Research</span>` : ''}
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
  // 6. Guided Story Tour Mode (Cover, Narrative Interludes, Overlays & Citations)
  // -------------------------------------------------------------------------
  let tourDeck = [];
  let tourIndex = 0;
  let tourStoryId = null;
  let tourStoryMeta = null;
  let tourSources = [];
  let tourSourcesById = {};
  let tourOverlays = [];
  let tourAnnotations = [];
  let tourMap = null;
  let tourMapEntry = null;
  let tourLayer = null;
  let tourOverlayLayerGroup = null;
  let tourMarkupLayerGroup = null;
  let tourManualOverlayHidden = false;
  let tourOverlayOpacity = null;
  let tourWired = false;

  function _resolveTourSource(ref) {
    if (!ref) return null;
    if (typeof ref === 'object') {
      return tourSourcesById[ref.id] || window.TW.state.sourcesById[ref.id] || ref;
    }
    return tourSourcesById[ref] || window.TW.state.sourcesById[ref] || null;
  }

  function _collectEventSources(ev) {
    if (!ev) return [];
    const seen = new Set();
    const out = [];
    const raw = (ev.citations || []).map(c => c && c.source_id).filter(Boolean);
    raw.forEach(item => {
      const s = _resolveTourSource(item);
      if (s && s.id && !seen.has(s.id)) {
        seen.add(s.id);
        out.push(s);
      }
    });
    return out;
  }

  function _renderTourDisputesHtml(disputedMap) {
    if (!disputedMap) return '';
    const { renderDisputedFacts } = window.TW.utils;
    return ['start_date', 'end_date', 'location', 'description']
      .map(f => renderDisputedFacts(disputedMap, f))
      .filter(Boolean)
      .join('');
  }

  function _resolveOverlaysForSlide(slide) {
    if (!tourOverlays.length) return [];
    if (slide?.slideKind === 'step' && slide.step?.map_overlay) {
      return [slide.step.map_overlay];
    }
    const wsActive = window.TW.mapOverlays?.getActiveOverlayIds?.() || new Set();
    const activeMatches = tourOverlays.filter(ov => wsActive.has(Number(ov.id)));
    if (activeMatches.length) return activeMatches;

    const ev = slide?.step?.event;
    if (ev && ev.location) {
      const coords = _parseCoords(ev.location.coordinates);
      if (coords && window.TW.mapOverlays?.getOverlayBounds) {
        const nearby = tourOverlays.filter(ov => {
          const b = window.TW.mapOverlays.getOverlayBounds(ov);
          return b && b.pad(0.35).contains(coords);
        });
        if (nearby.length) {
          const evDate = String(ev.start_date || ev.start || '').split('T')[0];
          const { isoToTimeMs } = window.TW.utils;
          const dated = nearby.filter(o => o.map_date && !Number.isNaN(isoToTimeMs(o.map_date)));
          if (evDate && dated.length) {
            const evMs = isoToTimeMs(evDate);
            if (!Number.isNaN(evMs)) {
              const sorted = dated.slice().sort((a, b) =>
                Math.abs(isoToTimeMs(a.map_date) - evMs) - Math.abs(isoToTimeMs(b.map_date) - evMs)
              );
              return [sorted[0]];
            }
          }
          return [nearby[0]];
        }
      }
    }
    return [];
  }

  function _renderTourOverlayBar(candidateOverlays) {
    const bar = document.getElementById('m-tour-overlay-bar');
    if (!bar) return;
    if (!candidateOverlays || !candidateOverlays.length) {
      bar.classList.add('hidden');
      bar.innerHTML = '';
      return;
    }
    const { escapeHtml, formatDate, formatAliasTooltip, formatTimeRange, formatAgeBadge } = window.TW.utils;
    const compareCtx = window.TW.timeline?.getCompareContext?.();
    const primary = candidateOverlays[0];
    const opVal = Math.round((tourOverlayOpacity !== null ? tourOverlayOpacity : (primary.default_opacity ?? 0.75)) * 100);
    const pDate = primary.map_date ? formatDate(primary.map_date, 'exact', primary.map_date_granularity || 'year') : (primary.map_date_label || '');
    const label = candidateOverlays.length > 1
      ? `${primary.title} (+${candidateOverlays.length - 1})`
      : (pDate ? `${primary.title} (${pDate})` : primary.title);

    bar.innerHTML = `
      <i class="fa-solid fa-map" style="color:var(--accent);"></i>
      <span style="font-weight:700;max-width:210px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(label)}</span>
      <button type="button" id="m-tour-ov-toggle" class="tw-btn ${tourManualOverlayHidden ? '' : 'tw-btn-soft'}" style="padding:2px 8px;font-size:11px;">
        ${tourManualOverlayHidden ? 'Show Map' : 'Hide Map'}
      </button>
      ${!tourManualOverlayHidden ? `
        <input type="range" id="m-tour-ov-opacity" min="10" max="100" value="${opVal}" style="width:74px;accent-color:var(--accent);" title="Overlay opacity">
        <span style="font-family:var(--font-mono);font-size:10.5px;">${opVal}%</span>
      ` : ''}`;
    bar.classList.remove('hidden');

    document.getElementById('m-tour-ov-toggle')?.addEventListener('click', () => {
      tourManualOverlayHidden = !tourManualOverlayHidden;
      _syncTourMap(tourDeck[tourIndex]);
    });
    document.getElementById('m-tour-ov-opacity')?.addEventListener('input', (e) => {
      tourOverlayOpacity = Number(e.target.value) / 100;
      _syncTourMap(tourDeck[tourIndex], { skipFly: true });
    });
  }

  function _syncTourMap(slide, opts = {}) {
    const noCoordsEl = document.getElementById('m-tour-no-coords');
    if (typeof L === 'undefined' || !document.getElementById('m-tour-map')) return;

    const preferredKey = _getPreferredBasemapKey();
    if (!tourMap) {
      const isCanvasBase = CANVAS_BASEMAP_KEYS.has(preferredKey);
      tourMap = L.map('m-tour-map', { maxZoom: 21 }).setView(isCanvasBase ? [0, 0] : [36, -98], isCanvasBase ? 4 : 5);
      const { layers, layersByKey } = _createBaseLayers();
      tourMapEntry = {
        map: tourMap,
        layersByKey,
        activeBaseKey: null,
        lastAutoKey: null,
        userPickedBase: false,
        _programmaticBaseSwap: false,
      };
      _wireBaseLayerTracking(tourMapEntry);
      _applyBasemapToEntry(tourMapEntry, preferredKey, true);
      L.control.layers(layers, null, { position: 'topright' }).addTo(tourMap);
      tourOverlayLayerGroup = L.layerGroup().addTo(tourMap);
      tourMarkupLayerGroup = L.layerGroup().addTo(tourMap);
      tourLayer = L.layerGroup().addTo(tourMap);
    } else if (tourMapEntry) {
      _applyBasemapToEntry(tourMapEntry, preferredKey, false);
    }

    tourLayer.clearLayers();
    tourOverlayLayerGroup.clearLayers();

    const routePts = [];
    const allStopBounds = [];
    let currentEvIdx = 0;

    tourDeck.forEach((d, deckIdx) => {
      const ev = d.slideKind === 'step' ? d.step?.event : null;
      if (!ev) return;
      const c = ev.location && _parseCoords(ev.location.coordinates || ev.location.effective_coordinates);
      const endC = ev.end_location && _parseCoords(ev.end_location.coordinates || ev.end_location.effective_coordinates);
      if (c) allStopBounds.push(c);
      if (endC) allStopBounds.push(endC);
      if (!c) return;
      routePts.push(c);
      const isCurrent = deckIdx === tourIndex;
      currentEvIdx += 1;
      const marker = L.circleMarker(c, {
        radius: isCurrent ? 10 : 5,
        color: isCurrent ? '#1d4ed8' : '#64748b',
        fillColor: isCurrent ? '#3b82f6' : '#cbd5e1',
        fillOpacity: isCurrent ? 0.95 : 0.7,
        weight: isCurrent ? 3 : 1.5,
      }).bindTooltip(`${currentEvIdx}. ${ev.event_title || ev.content}`);
      marker.on('click', () => { tourIndex = deckIdx; _renderTourStep(); });
      marker.addTo(tourLayer);
    });

    if (routePts.length > 1) {
      L.polyline(routePts, { color: '#3b82f6', weight: 2, dashArray: '5, 6', opacity: 0.55 }).addTo(tourLayer);
    }

    const ev = slide?.slideKind === 'step' ? slide.step?.event : null;
    const startCoords = ev && ev.location && _parseCoords(ev.location.coordinates || ev.location.effective_coordinates);
    const endCoords = ev && ev.end_location && _parseCoords(ev.end_location.coordinates || ev.end_location.effective_coordinates);
    if (startCoords && endCoords) {
      L.polyline([startCoords, endCoords], { color: '#059669', weight: 3.5, opacity: 0.9 }).addTo(tourLayer);
    }

    // Historical Map Overlays & Tactical Annotations
    const candidateOverlays = _resolveOverlaysForSlide(slide);
    _renderTourOverlayBar(candidateOverlays);

    const activeOverlayIds = new Set();
    let pinnedOverlayBounds = null;
    if (!tourManualOverlayHidden && window.TW.mapOverlays?.createOverlayLayer) {
      candidateOverlays.forEach(ov => {
        const layer = window.TW.mapOverlays.createOverlayLayer(ov, tourOverlayOpacity);
        if (layer) {
          layer.addTo(tourOverlayLayerGroup);
          activeOverlayIds.add(Number(ov.id));
          const b = window.TW.mapOverlays.getOverlayBounds(ov);
          if (b) {
            pinnedOverlayBounds = pinnedOverlayBounds ? pinnedOverlayBounds.extend(b) : L.latLngBounds(b.getSouthWest(), b.getNorthEast());
          }
        }
      });
    }

    if (window.TW.mapMarkup?.renderIntoMap) {
      window.TW.mapMarkup.renderIntoMap(tourMap, tourMarkupLayerGroup, activeOverlayIds, tourAnnotations);
    }

    if (opts.skipFly) return;

    setTimeout(() => {
      if (!tourMap) return;
      tourMap.invalidateSize();

      if (slide?.slideKind === 'cover' || slide?.slideKind === 'bibliography') {
        const overviewBounds = allStopBounds.length ? L.latLngBounds(allStopBounds) : null;
        if (overviewBounds && pinnedOverlayBounds) overviewBounds.extend(pinnedOverlayBounds);
        const fitTarget = overviewBounds || pinnedOverlayBounds;
        if (fitTarget) {
          noCoordsEl?.classList.add('hidden');
          tourMap.fitBounds(fitTarget, { padding: [36, 36], maxZoom: 16 });
        } else {
          noCoordsEl?.classList.add('hidden');
        }
        return;
      }

      const explicitZoom = slide?.step?.map_zoom ? Number(slide.step.map_zoom) : null;
      if (explicitZoom && (startCoords || pinnedOverlayBounds)) {
        noCoordsEl?.classList.add('hidden');
        const target = startCoords || pinnedOverlayBounds.getCenter();
        tourMap.flyTo(target, explicitZoom, { duration: 1.0 });
        return;
      }

      if (startCoords && endCoords) {
        noCoordsEl?.classList.add('hidden');
        tourMap.fitBounds(L.latLngBounds([startCoords, endCoords]), { padding: [55, 55], maxZoom: 15, duration: 0.9 });
        return;
      }

      if (startCoords) {
        noCoordsEl?.classList.add('hidden');
        if (pinnedOverlayBounds && pinnedOverlayBounds.pad(0.5).contains(startCoords)) {
          tourMap.flyTo(startCoords, 17, { duration: 1.0 });
          return;
        }
        let smartZoom = 12;
        if (allStopBounds.length > 1) {
          const b = L.latLngBounds(allStopBounds);
          const span = Math.max(Math.abs(b.getNorth() - b.getSouth()), Math.abs(b.getEast() - b.getWest()));
          if (span < 0.05) smartZoom = 16;
          else if (span < 1.5) smartZoom = 12;
          else smartZoom = 10;
        } else if (allStopBounds.length === 1) {
          smartZoom = 14;
        }
        tourMap.flyTo(startCoords, smartZoom, { duration: 1.0 });
        return;
      }

      if (pinnedOverlayBounds) {
        noCoordsEl?.classList.add('hidden');
        tourMap.fitBounds(pinnedOverlayBounds, { padding: [24, 24], maxZoom: 18 });
        return;
      }

      if (slide?.step?.is_narrative_only) {
        if (allStopBounds.length) {
          tourMap.fitBounds(L.latLngBounds(allStopBounds), { padding: [40, 40], maxZoom: 15 });
        }
        if (noCoordsEl) {
          noCoordsEl.innerHTML = '<i class="fa-solid fa-book-open"></i> Narrative interlude';
          noCoordsEl.classList.remove('hidden');
        }
      } else if (noCoordsEl) {
        noCoordsEl.innerHTML = '<i class="fa-solid fa-location-crosshairs"></i> No map coordinates recorded for this stop';
        noCoordsEl.classList.remove('hidden');
      }
    }, 60);
  }

  function _populateTourJump() {
    const sel = document.getElementById('m-tour-jump');
    if (!sel) return;
    sel.innerHTML = tourDeck.map((d, idx) => {
      let label = `Slide ${idx + 1}`;
      if (d.slideKind === 'cover') label = `Intro: ${tourStoryMeta?.title || 'Story'}`;
      else if (d.slideKind === 'bibliography') label = 'Conclusion & Sources';
      else if (d.step) {
        const title = d.step.event ? (d.step.event.event_title || d.step.event.content) : (d.step.heading || 'Narrative Interlude');
        label = `${d.stopLabel ? `${d.stopLabel}. ` : ''}${title}`;
      }
      return `<option value="${idx}" ${idx === tourIndex ? 'selected' : ''}>${window.TW.utils.escapeHtml(label)}</option>`;
    }).join('');
  }

  function _renderTourStep() {
    const slideEl = document.getElementById('m-tour-slide');
    const progEl = document.getElementById('m-tour-progress');
    const prevBtn = document.getElementById('m-tour-prev');
    const nextBtn = document.getElementById('m-tour-next');
    const jumpEl = document.getElementById('m-tour-jump');
    if (!slideEl || !tourDeck.length) return;

    const slide = tourDeck[tourIndex];
    const { escapeHtml, formatDate, renderMarkdown, renderSourceTierBadge } = window.TW.utils;

    progEl.textContent = `Slide ${tourIndex + 1} of ${tourDeck.length}`;
    if (prevBtn) prevBtn.disabled = tourIndex === 0;
    if (nextBtn) nextBtn.disabled = tourIndex >= tourDeck.length - 1;
    if (jumpEl) jumpEl.value = String(tourIndex);
    slideEl.scrollTop = 0;

    if (slide.slideKind === 'cover') {
      const stopEvents = tourDeck.filter(d => d.slideKind === 'step' && d.step?.event).map(d => d.step.event);
      const stopCount = tourDeck.filter(d => d.slideKind === 'step').length;
      let spanLabel = '';
      if (stopEvents.length) {
        const firstD = formatDate(stopEvents[0].start_date || stopEvents[0].start, stopEvents[0].start_date_precision, stopEvents[0].start_date_granularity);
        const lastEv = stopEvents[stopEvents.length - 1];
        const lastD = formatDate(lastEv.start_date || lastEv.start, lastEv.start_date_precision, lastEv.start_date_granularity);
        spanLabel = firstD && lastD && firstD !== lastD ? `${firstD} – ${lastD}` : firstD;
      }
      const coverImg = tourStoryMeta?.cover_image
        ? `<img src="${escapeHtml(tourStoryMeta.cover_image)}" alt="${escapeHtml(tourStoryMeta.title || '')}" data-lightbox-src="${escapeHtml(tourStoryMeta.cover_image)}" style="width:100%;max-height:260px;object-fit:cover;border-radius:12px;border:1px solid var(--border-subtle);cursor:zoom-in;">`
        : '';
      slideEl.innerHTML = `
        <div class="tw-tour-chapter">Story Overview</div>
        <h2 style="margin:0;font-family:var(--font-serif);font-size:28px;line-height:1.18;">${escapeHtml(tourStoryMeta?.title || 'Story Tour')}</h2>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <span class="tw-chip"><i class="fa-solid fa-route" style="color:var(--emerald);"></i> ${stopCount} Stop${stopCount === 1 ? '' : 's'}</span>
          ${spanLabel ? `<span class="tw-chip"><i class="fa-regular fa-calendar" style="color:var(--accent);"></i> ${escapeHtml(spanLabel)}</span>` : ''}
          ${tourSources.length ? `<span class="tw-chip"><i class="fa-solid fa-book" style="color:var(--purple);"></i> ${tourSources.length} Source${tourSources.length === 1 ? '' : 's'}</span>` : ''}
        </div>
        ${coverImg}
        <div class="tw-prose">${renderMarkdown(tourStoryMeta?.description || '<em>Explore each stop along the interactive map.</em>')}</div>
        ${tourDeck.length > 1 ? `
          <div style="padding-top:6px;">
            <button type="button" class="tw-btn tw-btn-primary" data-tour-goto="1">Begin Tour <i class="fa-solid fa-arrow-right"></i></button>
          </div>` : ''}`;
      _syncTourMap(slide);
      return;
    }

    if (slide.slideKind === 'bibliography') {
      const bibHtml = tourSources.length ? `
        <div>
          <div class="tw-section-label">Sources Cited in This Tour (${tourSources.length})</div>
          <ol style="margin:0;padding-left:18px;font-size:13px;line-height:1.55;color:var(--text-secondary);">
            ${tourSources.map(s => {
              const meta = [s.author, s.publication_date].filter(Boolean).join(', ');
              const tierBadge = renderSourceTierBadge(s.source_tier, s.source_tier_label);
              const ext = s.url ? ` <a href="${escapeHtml(s.url)}" target="_blank" rel="noopener" style="color:var(--accent-text);" title="Open external source"><i class="fa-solid fa-arrow-up-right-from-square" style="font-size:10px;"></i></a>` : '';
              return `<li style="margin-bottom:8px;"><a href="/sources/${s.id}/" style="font-weight:700;color:var(--text-primary);">${escapeHtml(s.title)}</a>${meta ? ` (${escapeHtml(meta)})` : ''} ${tierBadge}${ext}</li>`;
            }).join('')}
          </ol>
        </div>` : '';
      slideEl.innerHTML = `
        <div class="tw-tour-chapter">Closing Notes &amp; Bibliography</div>
        <h2 style="margin:0;font-family:var(--font-serif);font-size:26px;line-height:1.2;">${escapeHtml(tourStoryMeta?.conclusion ? 'Conclusion & Sources' : 'Sources Cited')}</h2>
        ${tourStoryMeta?.conclusion ? `<div class="tw-prose">${renderMarkdown(tourStoryMeta.conclusion)}</div>` : ''}
        ${bibHtml}
        <div style="display:flex;gap:8px;flex-wrap:wrap;padding-top:6px;">
          <button type="button" class="tw-btn" data-tour-goto="0"><i class="fa-solid fa-rotate-left"></i> Restart Tour</button>
          <button type="button" class="tw-btn tw-btn-primary" data-tour-exit="1">Back to Workspace</button>
        </div>`;
      _syncTourMap(slide);
      return;
    }

    // Step slide (Event or Narrative Interlude)
    const step = slide.step || {};
    const ev = step.event || null;
    const chapterHtml = step.heading
      ? `<div class="tw-tour-chapter">${escapeHtml(step.heading)}</div>`
      : (!ev ? '<div class="tw-tour-chapter">Narrative Interlude</div>' : '');

    let dateRowHtml = '';
    if (ev) {
      const startStr = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
      const endStr = ev.end_date ? ` — ${formatDate(ev.end_date, ev.end_date_precision, ev.end_date_granularity)}` : '';
      dateRowHtml = `
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <span class="tw-reading-date" style="margin:0;">${escapeHtml(startStr + endStr)}</span>
        </div>`;
    }

    const titleText = ev ? (ev.event_title || ev.content) : (step.heading || 'Narrative Interlude');
    const locBadge = (ev && ev.location_name) ? (
      ev.location?.id
        ? `<button type="button" class="tw-chip tw-chip-btn" data-tour-open-location="${ev.location.id}" title="Inspect Location"><i class="fa-solid fa-location-dot" style="color:var(--amber);"></i> ${escapeHtml(ev.location_name)}${ev.end_location_name ? ` &rarr; ${escapeHtml(ev.end_location_name)}` : ''}</button>`
        : `<span class="tw-chip"><i class="fa-solid fa-location-dot" style="color:var(--amber);"></i> ${escapeHtml(ev.location_name)}${ev.end_location_name ? ` &rarr; ${escapeHtml(ev.end_location_name)}` : ''}</span>`
    ) : '';

    const photos = [];
    if (step.image) photos.push({ url: step.image, caption: step.image_caption || step.heading || '' });
    if (ev && Array.isArray(ev.images)) {
      ev.images.forEach(img => {
        if (img && img.url && img.url !== step.image) photos.push(img);
      });
    }
    const photoHtml = photos.length ? `
      <figure style="margin:0;">
        <img id="m-tour-hero-img" src="${escapeHtml(photos[0].url)}" alt="${escapeHtml(photos[0].caption || titleText)}" data-lightbox-src="${escapeHtml(photos[0].url)}" style="width:100%;max-height:260px;object-fit:cover;border-radius:10px;border:1px solid var(--border-subtle);cursor:zoom-in;">
        <figcaption id="m-tour-hero-cap" style="font-size:11px;color:var(--text-muted);margin-top:4px;${photos[0].caption ? '' : 'display:none;'}">${escapeHtml(photos[0].caption || '')}</figcaption>
        ${photos.length > 1 ? `
          <div class="tw-tour-thumbs">
            ${photos.map((ph, idx) => `
              <button type="button" class="tw-tour-thumb ${idx === 0 ? 'active' : ''}" data-tour-thumb="${idx}" data-url="${escapeHtml(ph.url)}" data-cap="${escapeHtml(ph.caption || '')}" title="${escapeHtml(ph.caption || `Image ${idx + 1}`)}">
                <img src="${escapeHtml(ph.url)}" alt="">
              </button>`).join('')}
          </div>` : ''}
      </figure>` : '';

    const customNarrativeHtml = step.narrative ? `<div class="tw-prose">${renderMarkdown(step.narrative)}</div>` : '';
    let eventBodyHtml = '';
    if (ev) {
      if (step.replace_event_description && step.narrative) {
        if (ev.description) {
          eventBodyHtml = `
            <details class="tw-tour-hist-box">
              <summary><span><i class="fa-regular fa-file-lines" style="margin-right:6px;"></i>Full Research Event Summary</span><i class="fa-solid fa-chevron-down" style="font-size:10px;"></i></summary>
              <div class="tw-prose" style="margin-top:8px;">${renderMarkdown(ev.description)}</div>
            </details>`;
        }
      } else {
        eventBodyHtml = `<div class="tw-prose">${renderMarkdown(ev.description || (step.narrative ? '' : '<em>No narrative description recorded.</em>'))}</div>`;
      }
    }

    let peopleHtml = '';
    if (ev) {
      const pDetails = (ev.people_details && ev.people_details.length)
        ? ev.people_details
        : (ev.people || []).map(name => {
            const match = (window.TW.state.entities.people || []).find(p => p.name === name);
            return match ? { id: match.id, name } : { id: null, name };
          });
      if (pDetails.length) {
        peopleHtml = `<div style="display:flex;flex-wrap:wrap;gap:6px;">${pDetails.map(p => (
          p.id
            ? `<button type="button" class="tw-chip tw-chip-btn" data-tour-open-person="${p.id}" title="Inspect ${escapeHtml(p.name)}"><i class="fa-solid fa-user" style="color:var(--emerald);font-size:10px;"></i> ${escapeHtml(p.name)}</button>`
            : `<span class="tw-chip"><i class="fa-solid fa-user" style="color:var(--emerald);font-size:10px;"></i> ${escapeHtml(p.name)}</span>`
        )).join('')}</div>`;
      }
    }

    const linksHtml = ev ? `
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:2px;">
        <button type="button" class="tw-btn tw-btn-soft" data-tour-open-event="${ev.id}"><i class="fa-solid fa-up-right-from-square"></i> Full Event Record</button>
        ${ev.wikipedia_url ? `<a href="${escapeHtml(ev.wikipedia_url)}" target="_blank" rel="noopener" class="tw-btn"><i class="fa-brands fa-wikipedia-w"></i> Wikipedia</a>` : ''}
        ${ev.link ? `<a href="${escapeHtml(ev.link)}" target="_blank" rel="noopener" class="tw-btn"><i class="fa-solid fa-link"></i> Reference</a>` : ''}
      </div>` : '';

    let histBoxHtml = '';
    if (ev) {
      const evSources = _collectEventSources(ev);
      const disputesHtml = _renderTourDisputesHtml(ev.disputed_facts);
      const disputeCount = ['start_date', 'end_date', 'location', 'description']
        .reduce((acc, f) => acc + (ev.disputed_facts && ev.disputed_facts[f] ? ev.disputed_facts[f].length : 0), 0);
      if (evSources.length || disputesHtml) {
        const srcList = evSources.length ? `
          <ul style="margin:8px 0 0;padding-left:18px;display:flex;flex-direction:column;gap:4px;">
            ${evSources.map(s => `
              <li>
                <a href="/sources/${s.id}/" style="font-weight:700;color:var(--text-primary);">${escapeHtml(s.title)}</a>
                ${renderSourceTierBadge(s.source_tier, s.source_tier_label)}
              </li>`).join('')}
          </ul>` : '';
        histBoxHtml = `
          <details class="tw-tour-hist-box">
            <summary>
              <span><i class="fa-solid fa-scale-balanced" style="color:var(--accent);margin-right:6px;"></i>Sources (${evSources.length})${disputeCount ? ` &middot; Competing Accounts (${disputeCount})` : ''}</span>
              <i class="fa-solid fa-chevron-down" style="font-size:10px;"></i>
            </summary>
            ${srcList}
            ${disputesHtml}
          </details>`;
      }
    }

    slideEl.innerHTML = `
      ${chapterHtml}
      ${dateRowHtml}
      <h2 style="margin:0;font-family:var(--font-serif);font-size:25px;line-height:1.2;">${escapeHtml(titleText)}</h2>
      ${locBadge ? `<div>${locBadge}</div>` : ''}
      ${photoHtml}
      ${customNarrativeHtml}
      ${eventBodyHtml}
      ${peopleHtml}
      ${linksHtml}
      ${histBoxHtml}`;

    _syncTourMap(slide);
  }

  function _wireTourHandlers() {
    if (tourWired) return;
    tourWired = true;
    const overlay = document.getElementById('m-tour-overlay');

    document.getElementById('m-tour-prev')?.addEventListener('click', () => {
      if (tourIndex > 0) { tourIndex--; _renderTourStep(); }
    });
    document.getElementById('m-tour-next')?.addEventListener('click', () => {
      if (tourIndex < tourDeck.length - 1) { tourIndex++; _renderTourStep(); }
    });
    document.getElementById('m-tour-close')?.addEventListener('click', closeStoryTour);
    document.getElementById('m-tour-edit')?.addEventListener('click', () => {
      if (!tourStoryId || !window.TW.storyBuilder) return;
      window.TW.storyBuilder.openEdit(tourStoryId, {
        onSaved: (story) => openStoryTour(story.id),
      });
    });
    document.getElementById('m-tour-jump')?.addEventListener('change', (e) => {
      const idx = Number(e.target.value);
      if (!Number.isNaN(idx) && idx >= 0 && idx < tourDeck.length) {
        tourIndex = idx;
        _renderTourStep();
      }
    });
    document.getElementById('m-tour-share')?.addEventListener('click', async () => {
      const u = new URL(window.location.href);
      u.searchParams.set('tour', tourStoryId ? `story:${tourStoryId}` : 'visible');
      const link = u.toString();
      try {
        await navigator.clipboard.writeText(link);
        window.TW.editor?.showToast('Story Tour link copied to clipboard!');
      } catch {
        window.prompt('Copy Story Tour link:', link);
      }
    });

    document.getElementById('m-tour-slide')?.addEventListener('click', (e) => {
      const thumb = e.target.closest('[data-tour-thumb]');
      if (thumb) {
        const hero = document.getElementById('m-tour-hero-img');
        const capEl = document.getElementById('m-tour-hero-cap');
        if (hero) {
          hero.src = thumb.dataset.url;
          hero.dataset.lightboxSrc = thumb.dataset.url;
        }
        if (capEl) {
          capEl.textContent = thumb.dataset.cap || '';
          capEl.style.display = thumb.dataset.cap ? '' : 'none';
        }
        document.querySelectorAll('.tw-tour-thumb').forEach(b => b.classList.toggle('active', b === thumb));
        return;
      }
      const lbEl = e.target.closest('[data-lightbox-src]');
      if (lbEl) {
        const lb = document.getElementById('m-lightbox');
        const img = document.getElementById('m-lightbox-img');
        if (lb && img) {
          img.src = lbEl.dataset.lightboxSrc;
          lb.classList.remove('hidden');
        }
        return;
      }
      const pBtn = e.target.closest('[data-tour-open-person]');
      if (pBtn) {
        window.TW.inspector.openPerson(Number(pBtn.dataset.tourOpenPerson));
        return;
      }
      const locBtn = e.target.closest('[data-tour-open-location]');
      if (locBtn) {
        window.TW.inspector.openLocation(Number(locBtn.dataset.tourOpenLocation));
        return;
      }
      const evBtn = e.target.closest('[data-tour-open-event]');
      if (evBtn) {
        window.TW.inspector.openEvent(Number(evBtn.dataset.tourOpenEvent));
        return;
      }
      const gotoBtn = e.target.closest('[data-tour-goto]');
      if (gotoBtn) {
        const targetIdx = Number(gotoBtn.dataset.tourGoto);
        if (!Number.isNaN(targetIdx) && targetIdx >= 0 && targetIdx < tourDeck.length) {
          tourIndex = targetIdx;
          _renderTourStep();
        }
        return;
      }
      if (e.target.closest('[data-tour-exit]')) {
        closeStoryTour();
      }
    });

    document.addEventListener('keydown', (e) => {
      if (!overlay || overlay.classList.contains('hidden')) return;
      const sbModal = document.getElementById('m-story-builder-modal');
      if (sbModal && !sbModal.classList.contains('hidden')) return;
      const inInput = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName);
      if (inInput) return;
      if (e.key === 'ArrowRight' && tourIndex < tourDeck.length - 1) { tourIndex++; _renderTourStep(); }
      else if (e.key === 'ArrowLeft' && tourIndex > 0) { tourIndex--; _renderTourStep(); }
    });
  }

  async function openStoryTour(storyId = null) {
    const overlay = document.getElementById('m-tour-overlay');
    const titleEl = document.getElementById('m-tour-title');
    if (!overlay) return;

    tourManualOverlayHidden = false;
    tourOverlayOpacity = null;
    tourStoryId = storyId ? Number(storyId) : null;
    tourDeck = [];
    tourSources = [];
    tourSourcesById = {};
    tourOverlays = [];
    tourAnnotations = [];

    if (tourStoryId) {
      try {
        const resp = await fetch(`/api/stories/${tourStoryId}/tour/`);
        if (!resp.ok) throw new Error('Unable to load Story Tour');
        const data = await resp.json();
        tourStoryMeta = data.story || { id: tourStoryId, title: 'Story Tour' };
        tourSources = data.sources || [];
        tourSources.forEach(s => { tourSourcesById[s.id] = s; });
        tourOverlays = data.overlays || [];
        tourAnnotations = data.annotations || [];
        titleEl.textContent = tourStoryMeta.title || 'Story Tour';

        const steps = data.steps || [];
        if (!steps.length && !tourStoryMeta.description) {
          window.TW.editor?.showToast('No story stops recorded yet.', true);
          return;
        }
        tourDeck.push({ slideKind: 'cover' });
        steps.forEach((step, i) => {
          tourDeck.push({ slideKind: 'step', step, stopLabel: i + 1 });
        });
        if (tourStoryMeta.conclusion || tourSources.length) {
          tourDeck.push({ slideKind: 'bibliography' });
        }
      } catch (err) {
        window.TW.editor?.showToast(err.message || 'Could not load Story Tour.', true);
        return;
      }
    } else {
      const allEvents = window.TW.state.events || [];
      let visibleStops = allEvents.slice();
      if (!visibleStops.length) {
        window.TW.editor?.showToast('No events found for this tour in the active timelines.', true);
        return;
      }
      tourStoryMeta = { title: 'Guided Timeline Tour', description: '', conclusion: '' };
      titleEl.textContent = 'Guided Timeline Tour';

      const srcSeen = new Map();
      visibleStops.forEach((ev, i) => {
        tourDeck.push({ slideKind: 'step', step: { event: ev, is_narrative_only: false }, stopLabel: i + 1 });
        _collectEventSources(ev).forEach(s => srcSeen.set(s.id, s));
      });
      tourSources = Array.from(srcSeen.values()).sort((a, b) => String(a.title).localeCompare(String(b.title)));
      tourSources.forEach(s => { tourSourcesById[s.id] = s; });
      tourOverlays = window.TW.mapOverlays?.getOverlays?.() || [];
      tourAnnotations = window.TW.mapMarkup?.getAnnotations?.() || [];
      if (tourSources.length) {
        tourDeck.push({ slideKind: 'bibliography' });
      }
    }

    tourIndex = 0;
    const editTourBtn = document.getElementById('m-tour-edit');
    if (editTourBtn) {
      editTourBtn.classList.toggle('hidden', !(tourStoryId && tourStoryMeta && tourStoryMeta.can_edit));
    }
    overlay.classList.remove('hidden');
    _wireTourHandlers();
    _populateTourJump();
    _renderTourStep();
  }

  function closeStoryTour() {
    document.getElementById('m-tour-overlay')?.classList.add('hidden');
  }

  // -------------------------------------------------------------------------
  // 7. Time-Slice Snapshot View (Scoped to Selected Timelines)
  // -------------------------------------------------------------------------
  let lastSnapshotData = null;
  let snapshotPeopleSort = 'name'; // 'name' | 'age'

  function _renderSnapshotCards(data) {
    const container = document.getElementById('m-snapshot-content');
    const boundsEl = document.getElementById('m-snapshot-bounds');
    if (!container) return;
    const { escapeHtml, formatDate, formatAliasTooltip, formatTimeRange, formatAgeBadge } = window.TW.utils;
    const compareCtx = window.TW.timeline?.getCompareContext?.();

    if (boundsEl) {
      if (data.min_date && data.max_date) {
        boundsEl.innerHTML = `World state on <strong>${escapeHtml(formatDate(data.date))}</strong> · Active timeline span: ${escapeHtml(formatDate(data.min_date))} – ${escapeHtml(formatDate(data.max_date))}`;
      } else {
        boundsEl.textContent = 'Select at least one timeline with dated events to explore a Time-Slice Snapshot.';
      }
    }

    const people = [...(data.people || [])];
    if (snapshotPeopleSort === 'age') {
      people.sort((a, b) => {
        if (a.age === null && b.age === null) return a.name.localeCompare(b.name);
        if (a.age === null) return 1;
        if (b.age === null) return -1;
        return b.age - a.age;
      });
    } else {
      people.sort((a, b) => a.name.localeCompare(b.name));
    }

    const locations = data.locations || [];
    const events = data.events || [];

    const peopleListHtml = people.length ? people.map(p => {
      const displayName = p.display_name || p.name;
      const pTip = formatAliasTooltip(displayName, p.name, p.alias_valid_from, p.alias_valid_to);
      const avatar = p.image
        ? `<img src="${escapeHtml(p.image)}" alt="" style="width:36px;height:36px;border-radius:8px;object-fit:cover;flex-shrink:0;border:1px solid var(--border-subtle);">`
        : `<div style="width:36px;height:36px;border-radius:8px;background:var(--emerald-soft);color:var(--emerald);display:flex;align-items:center;justify-content:center;font-weight:700;font-size:13px;flex-shrink:0;">${escapeHtml(displayName.charAt(0).toUpperCase())}</div>`;
      const ageText = p.age_label || (p.age !== null ? `age ${p.age}` : null);
      const agePill = ageText
        ? `<span class="tw-chip" style="font-size:11px;font-weight:700;color:var(--emerald);background:var(--emerald-soft);border-color:rgba(16,185,129,.3);">${escapeHtml(ageText)}</span>`
        : `<span class="tw-chip" style="font-size:10.5px;color:var(--text-muted);" title="Birth date unknown — included from recorded events">Age ?</span>`;
      const locLine = p.last_known
        ? `<div style="font-size:11.5px;color:var(--text-secondary);margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${escapeHtml(p.last_known.event_title || '')}">
             <i class="fa-solid fa-location-dot" style="color:var(--amber);font-size:10px;margin-right:3px;"></i>
             ${!ageText ? '<span style="color:var(--text-muted);">Last recorded: </span>' : ''}<strong>${escapeHtml(p.last_known.location_name)}</strong>
             ${p.last_known.event_date ? `<span style="color:var(--text-muted);"> · ${escapeHtml(formatDate(p.last_known.event_date))}</span>` : ''}
           </div>`
        : `<div style="font-size:11px;color:var(--text-muted);font-style:italic;margin-top:3px;">${!ageText ? 'Birth date &amp; last location unknown' : 'Last location unknown'}</div>`;
      return `
        <button type="button" class="tw-card" data-snap-person="${p.id}" title="${escapeHtml(pTip)}" style="padding:10px 12px;display:flex;align-items:center;gap:10px;text-align:left;cursor:pointer;width:100%;border:1px solid var(--border-subtle);background:var(--bg-surface);">
          ${avatar}
          <div style="min-width:0;flex:1;">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
              <span style="font-weight:700;font-size:13px;color:var(--text-primary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(displayName)}</span>
              ${agePill}
            </div>
            ${locLine}
          </div>
        </button>`;
    }).join('') : `<p style="margin:0;font-size:12.5px;color:var(--text-muted);font-style:italic;">No people recorded as alive on this date in the active timelines.</p>`;

    const locsListHtml = locations.length ? locations.map(l => {
      const displayLoc = l.display_name || l.period_name || l.name;
      const locTip = formatAliasTooltip(displayLoc, l.name, l.alias_valid_from, l.alias_valid_to);
      const aliasTag = l.is_alias
        ? `<span class="tw-chip" style="font-size:10px;color:var(--purple);background:var(--purple-soft);border-color:rgba(124,58,237,.3);">Period Name</span>`
        : '';
      const modernNote = l.is_alias
        ? `<div style="font-size:11px;color:var(--text-muted);margin-top:2px;">Canonical: ${escapeHtml(l.name)}</div>`
        : (l.parent_name ? `<div style="font-size:11px;color:var(--text-muted);margin-top:2px;">${escapeHtml(l.parent_name)}</div>` : '');
      return `
        <button type="button" class="tw-card" data-snap-location="${l.id}" title="${escapeHtml(locTip)}" style="padding:10px 12px;display:flex;align-items:center;gap:10px;text-align:left;cursor:pointer;width:100%;border:1px solid var(--border-subtle);background:var(--bg-surface);">
          <div style="width:32px;height:32px;border-radius:8px;background:var(--amber-soft);color:var(--amber);display:flex;align-items:center;justify-content:center;flex-shrink:0;">
            <i class="fa-solid fa-location-dot"></i>
          </div>
          <div style="min-width:0;flex:1;">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <span style="font-weight:700;font-size:13px;color:var(--text-primary);">${escapeHtml(displayLoc)}</span>
              ${aliasTag}
            </div>
            ${modernNote}
          </div>
        </button>`;
    }).join('') : `<p style="margin:0;font-size:12.5px;color:var(--text-muted);font-style:italic;">No active locations recorded on this date in the active timelines.</p>`;

    const eventsListHtml = events.length ? events.map(ev => {
      let badgeText = '';
      let badgeStyle = 'color:var(--accent-text);background:var(--accent-soft);';
      if (ev.is_ongoing && ev.diff_days < 0) {
        badgeText = 'Ongoing';
        badgeStyle = 'color:var(--purple);background:var(--purple-soft);';
      } else if (ev.diff_days === 0) {
        badgeText = 'Same day';
        badgeStyle = 'color:var(--emerald);background:var(--emerald-soft);';
      } else {
        badgeText = ev.diff_days > 0 ? `+${ev.diff_days}d` : `${ev.diff_days}d`;
      }
      const timeRange = formatTimeRange(ev.start_time, ev.end_time);
      const sharedBadge = (compareCtx && compareCtx.active && compareCtx.matchesLane(ev, 1) && compareCtx.matchesLane(ev, 2))
        ? `<span class="tw-shared-badge" style="margin:0;">Shared</span>`
        : '';
      const partSummary = (ev.participants || []).slice(0, 3).map(pt => {
        const dn = pt.name || pt.person_name || pt.display_name;
        const ageLbl = formatAgeBadge(pt.age_at_event, pt.birth_date_precision, pt.age_at_event_label);
        return ageLbl ? `${dn} (${ageLbl})` : dn;
      }).join(', ');
      return `
        <button type="button" class="tw-card" data-snap-event="${ev.id}" style="padding:10px 12px;display:flex;flex-direction:column;gap:4px;text-align:left;cursor:pointer;width:100%;border:1px solid var(--border-subtle);background:var(--bg-surface);">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%;">
            <span style="font-size:11px;font-weight:700;color:var(--text-muted);">${escapeHtml(formatDate(ev.start_date, ev.start_date_precision, ev.start_date_granularity))}${timeRange ? ` <span class="tw-time-badge" style="margin-left:4px;">${escapeHtml(timeRange)}</span>` : ''}</span>
            <span style="display:inline-flex;align-items:center;gap:4px;">${sharedBadge}<span class="tw-chip" style="font-size:10.5px;font-weight:700;${badgeStyle}">${badgeText}</span></span>
          </div>
          <div style="font-weight:700;font-size:13px;color:var(--text-primary);">${escapeHtml(ev.title)}</div>
          ${ev.location_name ? `<div style="font-size:11.5px;color:var(--text-secondary);"><i class="fa-solid fa-location-dot" style="color:var(--amber);font-size:10px;margin-right:4px;"></i>${escapeHtml(ev.location_name)}</div>` : ''}
          ${partSummary ? `<div style="font-size:11px;color:var(--emerald);"><i class="fa-solid fa-users" style="font-size:9.5px;margin-right:4px;"></i>${escapeHtml(partSummary)}</div>` : ''}
        </button>`;
    }).join('') : `<p style="margin:0;font-size:12.5px;color:var(--text-muted);font-style:italic;">No events within ±${data.window_days} days of this date.</p>`;

    const bestMap = window.TW.mapOverlays?.getBestOverlayForDate?.(data.date);
    const bestMapDateStr = bestMap && bestMap.map_date ? formatDate(bestMap.map_date, 'exact', bestMap.map_date_granularity || 'year') : (bestMap?.map_date_label || '');
    const eraMapBannerHtml = bestMap ? `
      <div class="tw-card" style="padding:10px 14px;margin-bottom:14px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;background:var(--accent-soft);border-color:var(--accent-border);">
        <div style="display:flex;align-items:center;gap:8px;min-width:0;font-size:12.5px;">
          <i class="fa-solid fa-map" style="color:var(--accent);"></i>
          <span>Historical map available for this era: <strong>${escapeHtml(bestMapDateStr ? `${bestMapDateStr} · ${bestMap.title}` : bestMap.title)}</strong></span>
        </div>
        <button type="button" class="tw-btn tw-btn-primary" data-snap-open-map="${bestMap.id}" style="padding:4px 12px;font-size:11.5px;">
          <i class="fa-solid fa-map-location-dot"></i> View on Map
        </button>
      </div>` : '';

    const contrastHtml = _renderCompareContrastStrip(events, compareCtx);
    container.innerHTML = `
      ${contrastHtml}
      ${eraMapBannerHtml}
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:18px;align-items:start;">
        <div class="tw-card" style="padding:16px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:12px;">
            <div style="display:flex;align-items:center;gap:8px;">
              <i class="fa-solid fa-users" style="color:var(--emerald);"></i>
              <strong style="font-size:14px;">Alive on This Date</strong>
              <span class="tw-chip" style="font-size:11px;">${people.length}</span>
            </div>
            <button type="button" id="m-snap-sort-people" class="tw-btn tw-btn-ghost" style="padding:3px 7px;font-size:11px;">
              Sort: ${snapshotPeopleSort === 'name' ? 'A–Z' : 'Age'}
            </button>
          </div>
          <div style="display:flex;flex-direction:column;gap:8px;max-height:62vh;overflow-y:auto;padding-right:2px;">
            ${peopleListHtml}
          </div>
        </div>

        <div class="tw-card" style="padding:16px;">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;">
            <i class="fa-solid fa-map-pin" style="color:var(--amber);"></i>
            <strong style="font-size:14px;">Active Locations</strong>
            <span class="tw-chip" style="font-size:11px;">${locations.length}</span>
          </div>
          <div style="display:flex;flex-direction:column;gap:8px;max-height:62vh;overflow-y:auto;padding-right:2px;">
            ${locsListHtml}
          </div>
        </div>

        <div class="tw-card" style="padding:16px;">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;">
            <i class="fa-solid fa-calendar-days" style="color:var(--accent);"></i>
            <strong style="font-size:14px;">Events (±${data.window_days} days)</strong>
            <span class="tw-chip" style="font-size:11px;">${events.length}</span>
          </div>
          <div style="display:flex;flex-direction:column;gap:8px;max-height:62vh;overflow-y:auto;padding-right:2px;">
            ${eventsListHtml}
          </div>
        </div>
      </div>`;

    document.getElementById('m-snap-sort-people')?.addEventListener('click', () => {
      snapshotPeopleSort = snapshotPeopleSort === 'name' ? 'age' : 'name';
      if (lastSnapshotData) _renderSnapshotCards(lastSnapshotData);
    });

    container.onclick = (e) => {
      const mapBtn = e.target.closest('[data-snap-open-map]');
      if (mapBtn) {
        const oid = Number(mapBtn.dataset.snapOpenMap);
        window.TW.app.switchView('map');
        setTimeout(() => window.TW.mapOverlays?.soloOverlay(oid, { fitMap: true, targetMapId: 'm-map-canvas' }), 90);
        return;
      }
      const pBtn = e.target.closest('[data-snap-person]');
      if (pBtn) { window.TW.inspector.openPerson(Number(pBtn.dataset.snapPerson)); return; }
      const lBtn = e.target.closest('[data-snap-location]');
      if (lBtn) { window.TW.inspector.openLocation(Number(lBtn.dataset.snapLocation)); return; }
      const evBtn = e.target.closest('[data-snap-event]');
      if (evBtn) { window.TW.inspector.openEvent(Number(evBtn.dataset.snapEvent)); return; }
    };
  }

  async function renderSnapshot(explicitDate = null) {
    const container = document.getElementById('m-snapshot-content');
    const dateInput = document.getElementById('m-snapshot-date');
    const winSelect = document.getElementById('m-snapshot-window');
    if (!container) return;

    const tlIds = window.TW.api.getSelectedTimelines();
    if (!tlIds.length) {
      container.innerHTML = `<div class="tw-card" style="padding:36px;text-align:center;color:var(--text-muted);">Select one or more timelines to generate a Time-Slice Snapshot.</div>`;
      return;
    }

    const params = new URLSearchParams();
    tlIds.forEach(id => params.append('timeline', id));
    if (window.TW.state && window.TW.state.includeChildren === false) {
      params.set('include_children', 'false');
    }
    const chosenDate = explicitDate || (dateInput ? dateInput.value : '');
    if (chosenDate) params.set('date', chosenDate);
    if (winSelect && winSelect.value) params.set('window_days', winSelect.value);

    container.innerHTML = `<div style="text-align:center;padding:40px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Computing historical snapshot...</div>`;
    try {
      const resp = await fetch(`${window.TIMEWRIT_CONFIG.urls.timeslice}?${params.toString()}`);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Could not load snapshot');
      lastSnapshotData = data;
      if (dateInput && data.date && dateInput.value !== data.date) {
        dateInput.value = data.date;
        dateInput.dispatchEvent(new Event('input'));
      }
      if (window.TW.app && window.TW.app.syncUrlState) {
        window.TW.app.syncUrlState();
      }
      _renderSnapshotCards(data);
    } catch (err) {
      container.innerHTML = `<div class="tw-card" style="padding:24px;color:var(--rose);">${window.TW.utils.escapeHtml(err.message)}</div>`;
    }
  }

  function syncBasemapFromTimelines(force = false) {
    const preferredKey = _getPreferredBasemapKey();
    Object.values(maps).forEach(entry => _applyBasemapToEntry(entry, preferredKey, force));
    if (tourMapEntry) _applyBasemapToEntry(tourMapEntry, preferredKey, force);
  }

  window.TW.views = {
    renderMap,
    renderSplitMap,
    updatePlaybackMap,
    syncMapToWindow,
    syncBasemapFromTimelines,
    getMapEntry: (elementId) => maps[elementId] || null,
    renderReading,
    renderGraph,
    renderPeople,
    renderPlaces,
    renderSnapshot,
    refreshSnapshotMapBanner: () => {
      if (lastSnapshotData && window.TW.state.activeView === 'snapshot') {
        _renderSnapshotCards(lastSnapshotData);
      }
    },
    openStoryTour,
    closeStoryTour,
    getActiveTourStoryId: () => tourStoryId,
  };
})();
