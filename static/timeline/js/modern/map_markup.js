(function () {
  'use strict';

  window.TW = window.TW || {};

  const REF_ZOOM = 18;
  const ICON_MAP = {
    pin: 'fa-map-pin',
    camera: 'fa-camera',
    person: 'fa-user',
    crosshair: 'fa-crosshairs',
    star: 'fa-star',
    flag: 'fa-flag',
    building: 'fa-building-columns',
  };

  let annotations = [];
  let markupVisible = true;
  const disabledAnnIds = new Set();

  const DRAWER_STORAGE_KEY = 'tw_markup_drawer_state_v1';
  const SCOPE_STORAGE_KEY = 'tw_markup_active_map_only_v1';
  let openDrawers = new Set();
  let activeDrawerPath = '';
  let activeMapOnly = false;
  let bulkSelectMode = false;
  const selectedBulkIds = new Set();
  let quickMoveAnnId = null;
  let quickMapsAnnId = null;
  let bulkMapsOpen = false;
  let markupFilterText = '';

  const registeredMaps = {};
  const annLayerGroups = {};
  const layerByAnnId = {
    'm-map-canvas': new Map(),
    'm-split-map-canvas': new Map(),
  };

  let panelWired = false;
  let drawBarWired = false;
  let modalWired = false;

  let drawState = null;
  let modalState = {
    annotationId: null,
    kind: 'pin',
    geometry: null,
    selectedPeople: [], // [{ id, name }]
    selectedOverlayIds: new Set(),
    pendingCancelCleanup: false,
    existingImageUrl: null,
    previewObjectUrl: null,
  };

  function _isPointKind(kind) {
    return kind === 'pin' || kind === 'photo';
  }

  function _bearingCompassLabel(deg) {
    if (deg === null || deg === undefined || Number.isNaN(Number(deg))) return '';
    const dirs = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
    const norm = ((Math.round(Number(deg)) % 360) + 360) % 360;
    return dirs[Math.round(norm / 45) % 8];
  }

  // -------------------------------------------------------------------------
  // Helpers, Drawers & Visibility
  // -------------------------------------------------------------------------
  function _normalizeFolderPath(raw) {
    if (!raw) return '';
    return String(raw)
      .replace(/\\/g, '/')
      .split('/')
      .map(s => s.trim())
      .filter(Boolean)
      .join('/');
  }

  function _loadUiState() {
    try {
      const raw = localStorage.getItem(DRAWER_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed.openDrawers)) {
          openDrawers = new Set(parsed.openDrawers.map(String));
        }
        if (typeof parsed.activeDrawerPath === 'string') {
          activeDrawerPath = parsed.activeDrawerPath;
        }
      }
      activeMapOnly = localStorage.getItem(SCOPE_STORAGE_KEY) === '1';
    } catch {
      openDrawers = new Set();
      activeDrawerPath = '';
      activeMapOnly = false;
    }
  }
  _loadUiState();

  function _saveDrawerState() {
    try {
      localStorage.setItem(DRAWER_STORAGE_KEY, JSON.stringify({
        openDrawers: Array.from(openDrawers),
        activeDrawerPath,
      }));
    } catch {
      // ignore storage quota errors
    }
  }

  function _saveScopeState() {
    try {
      localStorage.setItem(SCOPE_STORAGE_KEY, activeMapOnly ? '1' : '0');
    } catch {
      // ignore storage quota errors
    }
  }

  function _openAncestors(folderPath) {
    const norm = _normalizeFolderPath(folderPath);
    if (!norm) return;
    const parts = norm.split('/');
    let acc = '';
    parts.forEach(part => {
      acc = acc ? `${acc}/${part}` : part;
      openDrawers.add(acc);
    });
    activeDrawerPath = norm;
  }

  function _getAllFolderPaths() {
    const set = new Set();
    annotations.forEach(a => {
      const norm = _normalizeFolderPath(a.folder_path);
      if (norm) set.add(norm);
    });
    (window.TW.mapOverlays?.getOverlays?.() || []).forEach(ov => {
      const norm = _normalizeFolderPath(ov.folder_path);
      if (norm) set.add(norm);
    });
    return Array.from(set).sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }));
  }

  function _populateFolderDatalist() {
    const dl = document.getElementById('m-mk-folder-list');
    if (!dl) return;
    const { escapeHtml } = window.TW.utils;
    dl.innerHTML = _getAllFolderPaths()
      .map(p => `<option value="${escapeHtml(p)}"></option>`)
      .join('');
  }

  function _getAnnOverlays(ann) {
    if (!ann) return [];
    if (Array.isArray(ann.map_overlays) && ann.map_overlays.length) {
      return ann.map_overlays;
    }
    if (ann.overlay_id) {
      return [{ id: Number(ann.overlay_id), title: ann.overlay_title || `Overlay #${ann.overlay_id}`, folder_path: '' }];
    }
    return [];
  }

  function _getAnnOverlayIds(ann) {
    return _getAnnOverlays(ann).map(o => Number(o.id)).filter(n => Number.isFinite(n) && n > 0);
  }

  function _isOverlayActive(overlayId) {
    if (!overlayId) return true;
    const active = window.TW.mapOverlays?.getActiveOverlayIds?.();
    return Boolean(active && active.has(Number(overlayId)));
  }

  function _isAnnMatchingOverlays(ann) {
    const ovIds = _getAnnOverlayIds(ann);
    const active = window.TW.mapOverlays?.getActiveOverlayIds?.();
    if (activeMapOnly) {
      return ovIds.length > 0 && Boolean(active && ovIds.some(id => active.has(id)));
    }
    if (!ovIds.length) return true;
    return Boolean(active && ovIds.some(id => active.has(id)));
  }

  function _isAnnotationVisible(ann) {
    if (!markupVisible) return false;
    if (disabledAnnIds.has(Number(ann.id))) return false;
    if (!_isAnnMatchingOverlays(ann)) return false;
    if (window.TW.state.syncMapToTimeline && window.TW.state.timelineWindowJdn) {
      const win = window.TW.state.timelineWindowJdn;
      if (ann.event_start_date_jdn !== null && ann.event_start_date_jdn !== undefined) {
        const evStart = Number(ann.event_start_date_jdn);
        const evEnd = ann.event_end_date_jdn !== null && ann.event_end_date_jdn !== undefined
          ? Number(ann.event_end_date_jdn)
          : evStart;
        if (evStart > win.endJdn || evEnd < win.startJdn) return false;
      } else if (ann.overlay_map_date_jdn !== null && ann.overlay_map_date_jdn !== undefined) {
        const ovJdn = Number(ann.overlay_map_date_jdn);
        if (ovJdn < win.startJdn || ovJdn > win.endJdn) return false;
      }
    }
    return true;
  }

  function _annBounds(ann) {
    if (typeof L === 'undefined' || !ann || !ann.geometry) return null;
    if (_isPointKind(ann.kind) && Array.isArray(ann.geometry.point)) {
      return L.latLngBounds([ann.geometry.point, ann.geometry.point]);
    }
    if (Array.isArray(ann.geometry.points) && ann.geometry.points.length) {
      return L.latLngBounds(ann.geometry.points);
    }
    return null;
  }

  function _dedupeConsecutivePoints(map, points, candidateLL) {
    if (!points.length) return true;
    const lastLL = points[points.length - 1];
    const p1 = map.latLngToContainerPoint(lastLL);
    const p2 = map.latLngToContainerPoint(candidateLL);
    return p1.distanceTo(p2) >= 4;
  }

  // -------------------------------------------------------------------------
  // Popup & Leaflet Rendering
  // -------------------------------------------------------------------------
  function _buildPopupHtml(ann, interactive) {
    const { escapeHtml } = window.TW.utils;
    const kindLabels = { pin: 'Pin / Label', photo: 'Photo / View', path: 'Path / Arrow', zone: 'Zone' };
    const annOverlays = _getAnnOverlays(ann);
    const scopeLabel = annOverlays.length
      ? annOverlays.map(o => `<span class="tw-chip" style="font-size:10.5px;"><i class="fa-solid fa-layer-group" style="color:var(--accent);"></i> ${escapeHtml(o.title)}</span>`).join('')
      : `<span class="tw-chip" style="font-size:10.5px;"><i class="fa-solid fa-globe" style="color:var(--emerald);"></i> Shared on Timeline</span>`;

    const bearing = ann.style && ann.style.bearing !== null && ann.style.bearing !== undefined
      ? Number(ann.style.bearing)
      : null;
    const bearingBadge = bearing !== null && !Number.isNaN(bearing)
      ? `<span class="tw-chip" style="font-size:10.5px;"><i class="fa-regular fa-compass" style="color:${escapeHtml(ann.color)};"></i> Looking ${escapeHtml(_bearingCompassLabel(bearing))} (${bearing}°)</span>`
      : '';

    const photoCreditHtml = window.TW.utils.renderImageCreditHtml({
      attribution: ann.image_attribution,
      sourceUrl: ann.image_source_url,
      license: ann.image_license,
    });
    const photoHtml = ann.kind === 'photo' && ann.image
      ? `<div style="margin-bottom:4px;">
           <img src="${escapeHtml(ann.image)}" alt="${escapeHtml(ann.label)}" class="tw-ann-popup-photo" data-ann-lightbox="${escapeHtml(ann.image)}" data-ann-caption="${escapeHtml(ann.label || '')}" data-ann-attribution="${escapeHtml(ann.image_attribution || '')}" data-ann-source-url="${escapeHtml(ann.image_source_url || '')}" data-ann-license="${escapeHtml(ann.image_license || '')}" title="Click to enlarge">
           ${photoCreditHtml}
           <div style="font-size:10.5px;color:var(--text-muted);text-align:right;">Click photo to enlarge</div>
         </div>`
      : '';

    const notesHtml = ann.notes
      ? `<div style="margin:6px 0;font-size:12px;color:var(--text-secondary);white-space:pre-line;line-height:1.45;">${escapeHtml(ann.notes)}</div>`
      : '';

    const linkChips = [];
    (ann.people || []).forEach(p => {
      linkChips.push(`<button type="button" class="tw-chip tw-chip-btn" data-ann-person="${p.id}"><i class="fa-solid fa-user" style="color:var(--emerald);"></i> ${escapeHtml(p.name)}</button>`);
    });
    if (ann.event_id) {
      linkChips.push(`<button type="button" class="tw-chip tw-chip-btn" data-ann-event="${ann.event_id}"><i class="fa-solid fa-calendar-day" style="color:var(--accent);"></i> ${escapeHtml(ann.event_title)}</button>`);
    }
    if (ann.location_id) {
      linkChips.push(`<button type="button" class="tw-chip tw-chip-btn" data-ann-location="${ann.location_id}"><i class="fa-solid fa-location-dot" style="color:var(--amber);"></i> ${escapeHtml(ann.location_name)}</button>`);
    }
    if (ann.source_id) {
      const tierTag = ann.source_tier && ann.source_tier !== 'unspecified'
        ? ` <span style="opacity:.75;font-size:10px;">(${escapeHtml(ann.source_tier)})</span>`
        : '';
      linkChips.push(`<a href="/sources/${ann.source_id}/" target="_blank" rel="noopener" class="tw-chip tw-chip-btn"><i class="fa-solid fa-book-open" style="color:var(--purple);"></i> ${escapeHtml(ann.source_title)}${tierTag}</a>`);
    }

    const linksHtml = linkChips.length
      ? `<div class="tw-ann-popup-links">${linkChips.join('')}</div>`
      : '';

    const editBtns = interactive && ann.can_edit
      ? `<div style="display:flex;gap:6px;margin-top:8px;padding-top:8px;border-top:1px solid var(--border-subtle);">
           <button type="button" class="tw-btn tw-btn-soft" data-ann-edit="${ann.id}" style="padding:3px 9px;font-size:11px;"><i class="fa-solid fa-pen"></i> Edit</button>
           <button type="button" class="tw-btn" data-ann-reshape="${ann.id}" style="padding:3px 9px;font-size:11px;"><i class="fa-solid fa-up-down-left-right"></i> Move / Reshape</button>
         </div>`
      : '';

    return `
      <div class="tw-ann-popup">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:5px;">
          <span class="tw-ov-year" style="color:#fff;background:${escapeHtml(ann.color)};border-color:transparent;">${escapeHtml(kindLabels[ann.kind] || ann.kind)}</span>
          ${scopeLabel}
          ${bearingBadge}
        </div>
        <div style="font-weight:700;font-size:13.5px;color:#0f172a;margin-bottom:2px;">${escapeHtml(ann.label)}</div>
        ${photoHtml}
        ${notesHtml}
        ${linksHtml}
        ${editBtns}
      </div>`;
  }

  function _renderAnnotationIntoGroup(ann, group, map, elementId, interactive) {
    const { escapeHtml } = window.TW.utils;
    const color = ann.color || '#2563eb';
    const style = ann.style || {};
    const geom = ann.geometry || {};
    const popupHtml = _buildPopupHtml(ann, interactive);

    if (ann.kind === 'photo' && Array.isArray(geom.point) && geom.point.length === 2) {
      const bearing = style.bearing !== null && style.bearing !== undefined ? Number(style.bearing) : null;
      if (bearing !== null && !Number.isNaN(bearing)) {
        L.marker(geom.point, {
          pane: 'twMapAnnotations',
          interactive: false,
          icon: L.divIcon({
            className: 'tw-ann-photo-fov-wrap',
            iconSize: [72, 72],
            iconAnchor: [36, 36],
            html: `<svg width="72" height="72" viewBox="0 0 72 72" style="display:block;transform:rotate(${bearing}deg);transform-origin:center;">
              <path d="M36,36 L21.1,5.4 A34,34 0 0,1 50.9,5.4 Z" fill="${escapeHtml(color)}" fill-opacity="0.26" stroke="${escapeHtml(color)}" stroke-opacity="0.72" stroke-width="1.4" stroke-dasharray="3 2"/>
            </svg>`,
          }),
        }).addTo(group);
      }

      const labelHtml = style.show_label
        ? `<span class="tw-ann-label">${escapeHtml(ann.label)}</span>`
        : '';
      const markerIcon = ann.image
        ? L.divIcon({
            className: 'tw-ann-photo-wrap',
            iconSize: [40, 48],
            iconAnchor: [20, 46],
            popupAnchor: [0, -44],
            html: `<div class="tw-ann-photo-pin" style="border-color:${escapeHtml(color)};"><img src="${escapeHtml(ann.image)}" alt=""><span class="tw-ann-photo-badge" style="background:${escapeHtml(color)};"><i class="fa-solid fa-camera"></i></span></div><div class="tw-ann-photo-tail" style="border-top-color:${escapeHtml(color)};"></div>${labelHtml}`,
          })
        : L.divIcon({
            className: 'tw-ann-pin-wrap',
            iconSize: [24, 24],
            iconAnchor: [12, 12],
            html: `<div class="tw-ann-pin-dot" style="background:${escapeHtml(color)};"><i class="fa-solid fa-camera"></i></div>${labelHtml}`,
          });

      const marker = L.marker(geom.point, {
        pane: 'twMapAnnotations',
        icon: markerIcon,
      }).bindPopup(popupHtml);
      if (!style.show_label) {
        marker.bindTooltip(escapeHtml(ann.label), {
          direction: 'top',
          offset: ann.image ? [0, -44] : [0, -12],
          className: 'tw-ann-tooltip',
        });
      }
      marker.addTo(group);
      layerByAnnId[elementId]?.set(Number(ann.id), marker);
      return;
    }

    if (ann.kind === 'pin' && Array.isArray(geom.point) && geom.point.length === 2) {
      const faIcon = ICON_MAP[style.icon] || 'fa-map-pin';
      const labelHtml = style.show_label
        ? `<span class="tw-ann-label">${escapeHtml(ann.label)}</span>`
        : '';
      const marker = L.marker(geom.point, {
        pane: 'twMapAnnotations',
        icon: L.divIcon({
          className: 'tw-ann-pin-wrap',
          iconSize: [24, 24],
          iconAnchor: [12, 12],
          html: `<div class="tw-ann-pin-dot" style="background:${escapeHtml(color)};"><i class="fa-solid ${faIcon}"></i></div>${labelHtml}`,
        }),
      }).bindPopup(popupHtml);
      marker.addTo(group);
      layerByAnnId[elementId]?.set(Number(ann.id), marker);
      return;
    }

    if (ann.kind === 'path' && Array.isArray(geom.points) && geom.points.length >= 2) {
      const poly = L.polyline(geom.points, {
        pane: 'twMapAnnotations',
        color,
        weight: 3.5,
        opacity: 0.92,
        dashArray: style.dashed ? '8, 6' : null,
      }).bindPopup(popupHtml);
      if (style.show_label) {
        poly.bindTooltip(escapeHtml(ann.label), {
          permanent: true,
          direction: 'center',
          className: 'tw-ann-tooltip',
        });
      }
      poly.addTo(group);
      layerByAnnId[elementId]?.set(Number(ann.id), poly);

      if (style.arrow) {
        const prev = geom.points[geom.points.length - 2];
        const tip = geom.points[geom.points.length - 1];
        const pPrev = map.project(prev, REF_ZOOM);
        const pTip = map.project(tip, REF_ZOOM);
        const dx = pTip.x - pPrev.x;
        const dy = pTip.y - pPrev.y;
        if (Math.hypot(dx, dy) > 0.01) {
          const deg = Math.atan2(dy, dx) * (180 / Math.PI);
          L.marker(tip, {
            pane: 'twMapAnnotations',
            interactive: false,
            icon: L.divIcon({
              className: 'tw-ann-arrow-wrap',
              iconSize: [18, 18],
              iconAnchor: [9, 9],
              html: `<svg width="18" height="18" viewBox="0 0 18 18" style="display:block;transform:rotate(${deg.toFixed(1)}deg);"><path d="M2,2 L16,9 L2,16 L5.5,9 Z" fill="${escapeHtml(color)}" stroke="#ffffff" stroke-width="1.3" stroke-linejoin="round"/></svg>`,
            }),
          }).addTo(group);
        }
      }
      return;
    }

    if (ann.kind === 'zone' && Array.isArray(geom.points) && geom.points.length >= 3) {
      const zone = L.polygon(geom.points, {
        pane: 'twMapAnnotations',
        color,
        weight: 2.5,
        opacity: 0.9,
        fillColor: color,
        fillOpacity: 0.22,
        dashArray: style.dashed ? '6, 5' : null,
      }).bindPopup(popupHtml);
      if (style.show_label) {
        zone.bindTooltip(escapeHtml(ann.label), {
          permanent: true,
          direction: 'center',
          className: 'tw-ann-tooltip',
        });
      }
      zone.addTo(group);
      layerByAnnId[elementId]?.set(Number(ann.id), zone);
    }
  }

  function _syncMap(elementId) {
    const map = registeredMaps[elementId];
    const group = annLayerGroups[elementId];
    if (!map || !group) return;

    group.clearLayers();
    layerByAnnId[elementId]?.clear();

    const interactive = elementId === 'm-map-canvas';
    const editingId = (interactive && drawState && drawState.mode === 'reshape')
      ? Number(drawState.annotationId)
      : null;

    annotations.forEach(ann => {
      if (editingId && Number(ann.id) === editingId) return;
      if (!_isAnnotationVisible(ann)) return;
      _renderAnnotationIntoGroup(ann, group, map, elementId, interactive);
    });
  }

  function syncVisibility() {
    _renderPanel();
    _syncMap('m-map-canvas');
    _syncMap('m-split-map-canvas');
  }

  function _wireMapDelegatedClicks(elementId, map) {
    const el = document.getElementById(elementId);
    if (!el || el.dataset.annDelegated === '1') return;
    el.dataset.annDelegated = '1';

    el.addEventListener('click', (e) => {
      const pBtn = e.target.closest('[data-ann-person]');
      if (pBtn) {
        e.preventDefault();
        window.TW.inspector.openPerson(Number(pBtn.dataset.annPerson));
        return;
      }
      const evBtn = e.target.closest('[data-ann-event]');
      if (evBtn) {
        e.preventDefault();
        window.TW.inspector.openEvent(Number(evBtn.dataset.annEvent));
        return;
      }
      const locBtn = e.target.closest('[data-ann-location]');
      if (locBtn) {
        e.preventDefault();
        window.TW.inspector.openLocation(Number(locBtn.dataset.annLocation));
        return;
      }
      const photoBtn = e.target.closest('[data-ann-lightbox]');
      if (photoBtn) {
        e.preventDefault();
        window.TW.inspector?.openLightbox?.(photoBtn.dataset.annLightbox, {
          caption: photoBtn.dataset.annCaption || '',
          attribution: photoBtn.dataset.annAttribution || '',
          sourceUrl: photoBtn.dataset.annSourceUrl || '',
          license: photoBtn.dataset.annLicense || '',
        });
        return;
      }
      const editBtn = e.target.closest('[data-ann-edit]');
      if (editBtn) {
        e.preventDefault();
        map.closePopup();
        openEditModal(Number(editBtn.dataset.annEdit));
        return;
      }
      const resBtn = e.target.closest('[data-ann-reshape]');
      if (resBtn) {
        e.preventDefault();
        map.closePopup();
        startReshape(Number(resBtn.dataset.annReshape));
      }
    });
  }

  function onMapRendered(elementId, leafletMap) {
    if (elementId !== 'm-map-canvas' && elementId !== 'm-split-map-canvas') return;
    registeredMaps[elementId] = leafletMap;
    if (!leafletMap.getPane('twMapAnnotations')) {
      const pane = leafletMap.createPane('twMapAnnotations');
      pane.style.zIndex = '460';
    }
    if (!annLayerGroups[elementId]) {
      annLayerGroups[elementId] = L.layerGroup().addTo(leafletMap);
    }
    _wireMapDelegatedClicks(elementId, leafletMap);
    _wirePanelUI();
    _renderPanel();
    _syncMap(elementId);
  }

  // -------------------------------------------------------------------------
  // Data Fetching
  // -------------------------------------------------------------------------
  async function loadForActiveTimelines() {
    const url = window.TIMEWRIT_CONFIG?.urls?.mapAnnotations;
    if (!url) return;
    const tlIds = window.TW.api.getSelectedTimelines();
    const params = new URLSearchParams();
    tlIds.forEach(id => params.append('timeline', id));
    if (window.TW.state && window.TW.state.includeChildren === false) {
      params.set('include_children', 'false');
    }

    try {
      const resp = await fetch(`${url}?${params.toString()}`);
      if (!resp.ok) return;
      const data = await resp.json();
      annotations = data.annotations || [];

      if (drawState && drawState.mode === 'reshape') {
        const stillExists = annotations.some(a => Number(a.id) === Number(drawState.annotationId));
        if (!stillExists) _cleanupDraw();
      }

      _wirePanelUI();
      syncVisibility();
    } catch (err) {
      console.error('Failed to load map annotations:', err);
    }
  }

  // -------------------------------------------------------------------------
  // Floating Markup Layer Panel (Drawers, Map Badges, Bulk Organize)
  // -------------------------------------------------------------------------
  function _buildDrawerTree(items) {
    const root = {
      name: '',
      path: '',
      children: new Map(),
      items: [],
      totalCount: 0,
      enabledCount: 0,
      allIds: [],
      editableIds: [],
    };
    const unfiled = [];

    items.forEach(ann => {
      const norm = _normalizeFolderPath(ann.folder_path);
      if (!norm) {
        unfiled.push(ann);
        return;
      }
      const parts = norm.split('/');
      let node = root;
      let acc = '';
      parts.forEach(part => {
        acc = acc ? `${acc}/${part}` : part;
        if (!node.children.has(part)) {
          node.children.set(part, {
            name: part,
            path: acc,
            children: new Map(),
            items: [],
            totalCount: 0,
            enabledCount: 0,
            allIds: [],
            editableIds: [],
          });
        }
        node = node.children.get(part);
      });
      node.items.push(ann);
    });

    function finalize(node) {
      let total = node.items.length;
      let enabled = 0;
      const allIds = [];
      const editableIds = [];

      node.items.forEach(ann => {
        const aid = Number(ann.id);
        allIds.push(aid);
        if (ann.can_edit) editableIds.push(aid);
        if (!disabledAnnIds.has(aid)) enabled += 1;
      });

      const sortedChildren = Array.from(node.children.values()).sort((a, b) =>
        a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' })
      );
      sortedChildren.forEach(child => {
        finalize(child);
        total += child.totalCount;
        enabled += child.enabledCount;
        allIds.push(...child.allIds);
        editableIds.push(...child.editableIds);
      });

      node.sortedChildren = sortedChildren;
      node.totalCount = total;
      node.enabledCount = enabled;
      node.allIds = allIds;
      node.editableIds = editableIds;
    }

    finalize(root);
    return { root, unfiled };
  }

  function _findDrawerNode(treeRoot, targetPath) {
    if (!targetPath) return null;
    const parts = targetPath.split('/');
    let cur = treeRoot;
    for (const part of parts) {
      if (!cur.children.has(part)) return null;
      cur = cur.children.get(part);
    }
    return cur;
  }

  function _renderMapPickerHtml(selectedIds, attrName) {
    const { escapeHtml } = window.TW.utils;
    const allOvs = window.TW.mapOverlays?.getOverlays?.() || [];
    if (!allOvs.length) {
      return `<div style="font-size:11px;color:var(--text-muted);font-style:italic;padding:3px 2px;">No historical map overlays for this timeline yet. Markup will be shared across all maps.</div>`;
    }
    const selSet = selectedIds instanceof Set ? selectedIds : new Set((selectedIds || []).map(Number));
    const groups = new Map();
    allOvs.forEach(ov => {
      const key = _normalizeFolderPath(ov.folder_path) || '';
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(ov);
    });
    const keys = Array.from(groups.keys()).sort((a, b) => {
      if (!a && b) return 1;
      if (a && !b) return -1;
      return a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' });
    });

    return keys.map(fp => {
      const groupLabel = fp || 'Unfiled';
      const itemsHtml = groups.get(fp).map(ov => {
        const oid = Number(ov.id);
        const label = ov.map_date_label ? `${ov.map_date_label} · ${ov.title}` : ov.title;
        return `
          <label class="tw-mk-map-picker-item">
            <input type="checkbox" ${attrName}="${oid}" value="${oid}" ${selSet.has(oid) ? 'checked' : ''}>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${escapeHtml(label)}">${escapeHtml(label)}</span>
          </label>`;
      }).join('');
      return `
        <div class="tw-mk-map-picker-group">
          <div class="tw-mk-map-picker-group-label"><i class="fa-solid fa-folder" style="color:var(--accent);font-size:9.5px;"></i> ${escapeHtml(groupLabel)}</div>
          ${itemsHtml}
        </div>`;
    }).join('');
  }

  async function _organizeAnnotations(payload, toastMsg) {
    const url = window.TIMEWRIT_CONFIG?.urls?.organizeMapAnnotations || '/api/map-annotations/organize/';
    try {
      const resp = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': window.TW.utils.getCsrfToken(),
        },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Could not update map markup');

      const updatedById = new Map((data.annotations || []).map(a => [Number(a.id), a]));
      annotations = annotations.map(a => updatedById.get(Number(a.id)) || a);

      if ('folder_path' in payload) {
        const fp = _normalizeFolderPath(payload.folder_path);
        if (fp) _openAncestors(fp);
        else activeDrawerPath = '__unfiled__';
        _saveDrawerState();
      }

      quickMoveAnnId = null;
      quickMapsAnnId = null;
      bulkMapsOpen = false;
      selectedBulkIds.clear();
      bulkSelectMode = false;
      syncVisibility();
      if (toastMsg) window.TW.editor?.showToast(toastMsg);
      return true;
    } catch (err) {
      window.TW.editor?.showToast(err.message || 'Update failed', true);
      return false;
    }
  }

  function _renderAnnotationRowHtml(ann, folderChoices) {
    const { escapeHtml } = window.TW.utils;
    const aid = Number(ann.id);
    const kindIcon = { pin: 'fa-map-pin', photo: 'fa-camera', path: 'fa-route', zone: 'fa-draw-polygon' };
    const annOverlays = _getAnnOverlays(ann);
    const activeSet = window.TW.mapOverlays?.getActiveOverlayIds?.() || new Set();
    const anyOverlayActive = !annOverlays.length || annOverlays.some(o => activeSet.has(Number(o.id)));
    const enabled = !disabledAnnIds.has(aid);
    const dimmed = !enabled || (annOverlays.length > 0 && !anyOverlayActive);
    const selectedForBulk = selectedBulkIds.has(aid);

    const linkCount = (ann.people?.length || 0) + (ann.event_id ? 1 : 0) + (ann.location_id ? 1 : 0) + (ann.source_id ? 1 : 0);
    const linkHint = linkCount ? `${linkCount} link${linkCount === 1 ? '' : 's'}` : '';
    const bearing = ann.style && ann.style.bearing !== null && ann.style.bearing !== undefined
      ? Number(ann.style.bearing)
      : null;
    const bearingHint = (ann.kind === 'photo' && bearing !== null && !Number.isNaN(bearing))
      ? `Looking ${_bearingCompassLabel(bearing)}`
      : '';
    const metaHint = [bearingHint, linkHint].filter(Boolean).join(' · ');

    const mapPillsHtml = annOverlays.length
      ? annOverlays.map(o => {
          const isAct = activeSet.has(Number(o.id));
          return `<span class="tw-mk-map-pill ${isAct ? 'active' : ''}" title="${escapeHtml(o.title)}">${escapeHtml(o.title)}</span>`;
        }).join('')
      : `<span class="tw-mk-map-pill shared">Shared</span>`;

    const thumbOrIcon = (ann.kind === 'photo' && ann.image)
      ? `<img class="tw-ann-panel-thumb" src="${escapeHtml(ann.image)}" alt="">`
      : `<span style="width:10px;height:10px;border-radius:999px;background:${escapeHtml(ann.color)};flex-shrink:0;"></span>
         <i class="fa-solid ${kindIcon[ann.kind] || 'fa-map-pin'}" style="font-size:11px;color:var(--text-muted);flex-shrink:0;"></i>`;

    const showQuickMove = quickMoveAnnId === aid && ann.can_edit;
    const quickChips = showQuickMove
      ? folderChoices
          .filter(p => p !== _normalizeFolderPath(ann.folder_path))
          .slice(0, 6)
          .map(p => `<button type="button" class="tw-ov-qm-chip" data-mk-qm-chip="${aid}" data-mk-qm-path="${escapeHtml(p)}">${escapeHtml(p)}</button>`)
          .join('')
      : '';

    const showQuickMaps = quickMapsAnnId === aid && ann.can_edit;

    return `
      <div class="tw-ov-item" data-mk-id="${aid}" style="${dimmed ? 'opacity:.65;' : ''}">
        <div class="tw-ov-row">
          ${bulkSelectMode && ann.can_edit ? `
            <input type="checkbox" class="tw-ov-select-cb" data-mk-select="${aid}" ${selectedForBulk ? 'checked' : ''} title="Select for bulk organize">
          ` : ''}
          <input type="checkbox" class="tw-ov-select-cb" data-mk-toggle="${aid}" ${enabled ? 'checked' : ''} style="accent-color:var(--emerald);" title="Show/hide this markup">
          <div style="display:flex;align-items:center;gap:6px;min-width:0;flex:1;">
            ${thumbOrIcon}
            <div style="min-width:0;flex:1;">
              <div style="font-size:12px;font-weight:600;color:var(--text-primary);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(ann.label)}</div>
              ${metaHint ? `<div style="font-size:10px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(metaHint)}</div>` : ''}
            </div>
          </div>
          <div class="tw-ov-actions">
            <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon" data-mk-focus="${aid}" title="Focus on Map"><i class="fa-solid fa-crosshairs"></i></button>
            ${ann.can_edit ? `
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon" data-mk-maps="${aid}" title="Associate Historical Maps"><i class="fa-solid fa-layer-group"></i></button>
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon" data-mk-move="${aid}" title="Move to Drawer / Folder"><i class="fa-solid fa-folder-open"></i></button>
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon" data-mk-reshape="${aid}" title="Move / Reshape"><i class="fa-solid fa-up-down-left-right"></i></button>
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon" data-mk-edit="${aid}" title="Edit Details &amp; Links"><i class="fa-solid fa-pen"></i></button>
            ` : ''}
          </div>
        </div>
        <div class="tw-mk-map-pills">${mapPillsHtml}</div>
        ${showQuickMove ? `
          <div class="tw-ov-quickmove" data-mk-qm-wrap="${aid}">
            <div class="tw-ov-bulk-row">
              <input type="text" class="tw-input m-mk-quickmove-input" data-mk-qm-input="${aid}" list="m-mk-folder-list" value="${escapeHtml(ann.folder_path || '')}" placeholder="e.g. Bisbee/1902 (blank = Unfiled)" style="flex:1;padding:3px 7px;font-size:11px;" autocomplete="off">
              <button type="button" class="tw-btn tw-btn-primary" data-mk-qm-submit="${aid}" style="padding:3px 8px;font-size:11px;">Move</button>
              <button type="button" class="tw-btn tw-btn-ghost" data-mk-qm-cancel="${aid}" style="padding:3px 6px;font-size:11px;">Cancel</button>
            </div>
            ${quickChips ? `<div class="tw-ov-quickmove-chips">${quickChips}</div>` : ''}
          </div>
        ` : ''}
        ${showQuickMaps ? `
          <div class="tw-mk-quickmaps" data-mk-qmaps-wrap="${aid}">
            <div class="tw-mk-map-picker">${_renderMapPickerHtml(new Set(_getAnnOverlayIds(ann)), `data-mk-qmaps-cb="${aid}" data-ov-id`)}</div>
            <div style="display:flex;justify-content:flex-end;gap:5px;">
              <button type="button" class="tw-btn tw-btn-ghost" data-mk-qmaps-cancel="${aid}" style="padding:2px 7px;font-size:11px;">Cancel</button>
              <button type="button" class="tw-btn tw-btn-primary" data-mk-qmaps-save="${aid}" style="padding:2px 9px;font-size:11px;">Save Maps</button>
            </div>
          </div>
        ` : ''}
      </div>`;
  }

  function _renderDrawerNodeHtml(node, depth, forceOpen, folderChoices) {
    const { escapeHtml } = window.TW.utils;
    const isOpen = forceOpen || openDrawers.has(node.path);
    const isCurrent = activeDrawerPath === node.path;
    const allEditableSelected =
      bulkSelectMode &&
      node.editableIds.length > 0 &&
      node.editableIds.every(id => selectedBulkIds.has(id));
    const visLabel = node.enabledCount > 0 ? 'Hide all' : 'Show all';

    const childrenHtml = isOpen
      ? [
          ...node.sortedChildren.map(child => _renderDrawerNodeHtml(child, depth + 1, forceOpen, folderChoices)),
          ...node.items.map(ann => _renderAnnotationRowHtml(ann, folderChoices)),
        ].join('')
      : '';

    return `
      <div class="tw-ov-drawer ${isOpen ? 'open' : ''} ${isCurrent ? 'current' : ''}" data-mk-drawer-path="${escapeHtml(node.path)}">
        <div class="tw-ov-drawer-header">
          ${bulkSelectMode && node.editableIds.length ? `
            <input type="checkbox" class="tw-ov-select-cb" data-mk-drawer-select="${escapeHtml(node.path)}" ${allEditableSelected ? 'checked' : ''} title="Select all in drawer">
          ` : ''}
          <button type="button" class="tw-ov-drawer-toggle" data-mk-drawer-toggle="${escapeHtml(node.path)}">
            <i class="fa-solid fa-chevron-${isOpen ? 'down' : 'right'} tw-ov-drawer-chevron"></i>
            <i class="fa-solid fa-folder${isOpen ? '-open' : ''}" style="color:var(--emerald);font-size:11.5px;"></i>
            <span class="tw-ov-drawer-name" title="${escapeHtml(node.path)}">${escapeHtml(node.name)}</span>
            <span class="tw-ov-drawer-count">${node.totalCount}</span>
          </button>
          <button type="button" class="tw-btn tw-btn-ghost tw-mk-drawer-vis-btn" data-mk-drawer-vis="${escapeHtml(node.path)}" title="${visLabel} markup in this drawer">
            ${visLabel}
          </button>
        </div>
        ${isOpen ? `<div class="tw-ov-drawer-body">${childrenHtml}</div>` : ''}
      </div>`;
  }

  function _updateBulkBarUI() {
    const selectBtn = document.getElementById('m-markup-select-btn');
    const bulkBar = document.getElementById('m-markup-bulk-bar');
    const bulkCount = document.getElementById('m-markup-bulk-count');
    const bulkMapsWrap = document.getElementById('m-markup-bulk-maps-wrap');
    const hasEditable = annotations.some(a => Boolean(a.can_edit));

    if (selectBtn) {
      selectBtn.classList.toggle('hidden', !hasEditable);
      selectBtn.classList.toggle('active', bulkSelectMode);
    }
    if (bulkBar) {
      bulkBar.classList.toggle('hidden', !bulkSelectMode || !hasEditable);
    }
    if (bulkCount) {
      bulkCount.textContent = `${selectedBulkIds.size} selected`;
    }
    if (bulkMapsWrap) {
      bulkMapsWrap.classList.toggle('hidden', !bulkMapsOpen || !bulkSelectMode);
      if (bulkMapsOpen && bulkSelectMode) {
        bulkMapsWrap.innerHTML = `
          <div class="tw-mk-map-picker" style="margin-top:4px;">${_renderMapPickerHtml(new Set(), 'data-mk-bulk-ov-cb')}</div>
          <div style="display:flex;justify-content:flex-end;gap:4px;margin-top:4px;flex-wrap:wrap;">
            <button type="button" class="tw-btn tw-btn-ghost" id="m-markup-bulk-maps-cancel" style="padding:2px 6px;font-size:10.5px;">Cancel</button>
            <button type="button" class="tw-btn" id="m-markup-bulk-maps-remove" style="padding:2px 7px;font-size:10.5px;">Remove Checked</button>
            <button type="button" class="tw-btn" id="m-markup-bulk-maps-add" style="padding:2px 7px;font-size:10.5px;">Add Checked</button>
            <button type="button" class="tw-btn tw-btn-primary" id="m-markup-bulk-maps-set" style="padding:2px 8px;font-size:10.5px;">Set Exactly</button>
          </div>`;
      } else {
        bulkMapsWrap.innerHTML = '';
      }
    }
  }

  function _renderPanel() {
    const wrap = document.getElementById('m-markup-wrap');
    const countEl = document.getElementById('m-markup-count');
    const visCb = document.getElementById('m-markup-visible-cb');
    const scopeBtn = document.getElementById('m-markup-scope-toggle');
    const searchWrap = document.getElementById('m-markup-search-wrap');
    const searchInp = document.getElementById('m-markup-search');
    const listEl = document.getElementById('m-markup-list');
    if (!wrap || !listEl) return;

    const canEditTools = Boolean(window.TIMEWRIT_CONFIG?.canEditWorkspace || window.TIMEWRIT_CONFIG?.isStaff);
    if (!annotations.length && !canEditTools) {
      wrap.classList.add('hidden');
      return;
    }
    wrap.classList.remove('hidden');

    _populateFolderDatalist();
    _updateBulkBarUI();

    if (visCb) visCb.checked = markupVisible;
    if (scopeBtn) {
      scopeBtn.textContent = activeMapOnly ? 'Active Map Only' : 'All Markup';
      scopeBtn.classList.toggle('active', activeMapOnly);
    }

    const visibleCount = annotations.filter(_isAnnotationVisible).length;
    if (countEl) {
      countEl.textContent = annotations.length
        ? `${visibleCount}/${annotations.length}`
        : '0';
    }

    if (searchWrap) {
      const showSearch = annotations.length >= 6;
      searchWrap.classList.toggle('hidden', !showSearch);
      if (!showSearch && markupFilterText) {
        markupFilterText = '';
        if (searchInp) searchInp.value = '';
      }
    }

    if (!annotations.length) {
      listEl.innerHTML = `<div style="padding:14px;font-size:12px;color:var(--text-muted);line-height:1.45;">
        No map markup yet.${canEditTools ? ' Use <strong>+ Pin</strong>, <strong>+ Photo</strong>, <strong>+ Path</strong>, or <strong>+ Zone</strong> above to annotate positions, archival photos, routes, or lots.' : ''}
      </div>`;
      return;
    }

    const { escapeHtml } = window.TW.utils;
    const activeSet = window.TW.mapOverlays?.getActiveOverlayIds?.() || new Set();
    const scopedAnns = activeMapOnly
      ? annotations.filter(ann => {
          const ovIds = _getAnnOverlayIds(ann);
          return ovIds.length > 0 && ovIds.some(id => activeSet.has(id));
        })
      : annotations;

    if (!scopedAnns.length) {
      listEl.innerHTML = `<div style="padding:14px;font-size:12px;color:var(--text-muted);line-height:1.45;">
        No markup associated with the currently active historical map${activeSet.size ? 's' : ''}. Switch to <strong>All Markup</strong> to view shared or unlinked items.
      </div>`;
      return;
    }

    const q = markupFilterText.trim().toLowerCase();
    const filteredAnns = q
      ? scopedAnns.filter(ann => {
          const mapNames = _getAnnOverlays(ann).map(o => o.title).join(' ');
          const hay = `${ann.folder_path || ''} ${ann.label || ''} ${mapNames}`.toLowerCase();
          return hay.includes(q);
        })
      : scopedAnns;

    if (!filteredAnns.length) {
      listEl.innerHTML = `<div style="padding:14px;font-size:12px;color:var(--text-muted);font-style:italic;">No markup matching "${escapeHtml(markupFilterText.trim())}".</div>`;
      return;
    }

    const folderChoices = _getAllFolderPaths();
    const { root, unfiled } = _buildDrawerTree(filteredAnns);
    const hasFolders = root.sortedChildren.length > 0;
    const prevScrollTop = listEl.scrollTop;

    if (!hasFolders) {
      listEl.innerHTML = unfiled.map(ann => _renderAnnotationRowHtml(ann, folderChoices)).join('');
      listEl.scrollTop = prevScrollTop;
      return;
    }

    const forceOpen = Boolean(q);
    const parts = root.sortedChildren.map(child => _renderDrawerNodeHtml(child, 0, forceOpen, folderChoices));
    if (unfiled.length) {
      const unfiledNode = {
        name: 'Unfiled',
        path: '__unfiled__',
        children: new Map(),
        sortedChildren: [],
        items: unfiled,
        totalCount: unfiled.length,
        enabledCount: unfiled.filter(a => !disabledAnnIds.has(Number(a.id))).length,
        allIds: unfiled.map(a => Number(a.id)),
        editableIds: unfiled.filter(a => a.can_edit).map(a => Number(a.id)),
      };
      parts.push(_renderDrawerNodeHtml(unfiledNode, 0, forceOpen, folderChoices));
    }
    listEl.innerHTML = parts.join('');
    listEl.scrollTop = prevScrollTop;
  }

  function _focusAnnotation(annId) {
    const ann = annotations.find(a => Number(a.id) === Number(annId));
    if (!ann) return;

    disabledAnnIds.delete(Number(ann.id));
    if (!markupVisible) markupVisible = true;
    const ovIds = _getAnnOverlayIds(ann);
    if (ovIds.length > 0 && !ovIds.some(id => _isOverlayActive(id))) {
      window.TW.mapOverlays?.activateOverlay?.(ovIds[0]);
    }
    syncVisibility();

    const map = registeredMaps['m-map-canvas'];
    const bounds = _annBounds(ann);
    if (map && bounds) {
      if (_isPointKind(ann.kind)) {
        map.setView(bounds.getCenter(), Math.max(map.getZoom(), 17));
      } else {
        map.fitBounds(bounds, { padding: [48, 48], maxZoom: 19 });
      }
      setTimeout(() => {
        layerByAnnId['m-map-canvas']?.get(Number(ann.id))?.openPopup?.();
      }, 120);
    }
  }

  function _wirePanelUI() {
    if (panelWired) return;
    panelWired = true;

    const toggleBtn = document.getElementById('m-markup-toggle');
    const panel = document.getElementById('m-markup-panel');
    const visCb = document.getElementById('m-markup-visible-cb');
    const scopeBtn = document.getElementById('m-markup-scope-toggle');
    const selectBtn = document.getElementById('m-markup-select-btn');
    const bulkClearBtn = document.getElementById('m-markup-bulk-clear-btn');
    const bulkFolderInp = document.getElementById('m-markup-bulk-folder');
    const bulkMoveBtn = document.getElementById('m-markup-bulk-move-btn');
    const bulkMapsBtn = document.getElementById('m-markup-bulk-maps-btn');
    const bulkMapsWrap = document.getElementById('m-markup-bulk-maps-wrap');
    const searchInp = document.getElementById('m-markup-search');
    const listEl = document.getElementById('m-markup-list');

    if (panel) {
      if (window.L?.DomEvent?.disableScrollPropagation) {
        window.L.DomEvent.disableScrollPropagation(panel);
      }
      panel.addEventListener('wheel', (e) => {
        e.stopPropagation();
      }, { passive: true });
    }

    toggleBtn?.addEventListener('click', (e) => {
      e.stopPropagation();
      document.getElementById('m-overlays-panel')?.classList.add('hidden');
      panel?.classList.toggle('hidden');
    });

    visCb?.addEventListener('change', () => {
      markupVisible = Boolean(visCb.checked);
      syncVisibility();
    });

    scopeBtn?.addEventListener('click', () => {
      activeMapOnly = !activeMapOnly;
      _saveScopeState();
      syncVisibility();
    });

    selectBtn?.addEventListener('click', () => {
      bulkSelectMode = !bulkSelectMode;
      if (!bulkSelectMode) {
        selectedBulkIds.clear();
        bulkMapsOpen = false;
      }
      _renderPanel();
    });

    bulkClearBtn?.addEventListener('click', () => {
      bulkSelectMode = false;
      bulkMapsOpen = false;
      selectedBulkIds.clear();
      _renderPanel();
    });

    bulkMoveBtn?.addEventListener('click', () => {
      const ids = Array.from(selectedBulkIds);
      if (!ids.length) {
        window.TW.editor?.showToast('Select at least one markup item.', true);
        return;
      }
      const fp = _normalizeFolderPath(bulkFolderInp?.value || '');
      _organizeAnnotations(
        { annotation_ids: ids, folder_path: fp },
        `Moved ${ids.length} markup item${ids.length === 1 ? '' : 's'} to "${fp || 'Unfiled'}".`
      );
    });

    bulkFolderInp?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        bulkMoveBtn?.click();
      }
    });

    bulkMapsBtn?.addEventListener('click', () => {
      if (!selectedBulkIds.size) {
        window.TW.editor?.showToast('Select at least one markup item first.', true);
        return;
      }
      bulkMapsOpen = !bulkMapsOpen;
      _updateBulkBarUI();
    });

    bulkMapsWrap?.addEventListener('click', (e) => {
      if (e.target.closest('#m-markup-bulk-maps-cancel')) {
        bulkMapsOpen = false;
        _updateBulkBarUI();
        return;
      }
      const isSet = Boolean(e.target.closest('#m-markup-bulk-maps-set'));
      const isAdd = Boolean(e.target.closest('#m-markup-bulk-maps-add'));
      const isRem = Boolean(e.target.closest('#m-markup-bulk-maps-remove'));
      if (!isSet && !isAdd && !isRem) return;

      const ids = Array.from(selectedBulkIds);
      if (!ids.length) return;
      const checkedOvIds = Array.from(bulkMapsWrap.querySelectorAll('[data-mk-bulk-ov-cb]:checked'))
        .map(cb => Number(cb.value))
        .filter(n => Number.isFinite(n) && n > 0);
      const payload = { annotation_ids: ids };
      if (isSet) payload.set_map_overlay_ids = checkedOvIds;
      else if (isAdd) payload.add_map_overlay_ids = checkedOvIds;
      else if (isRem) payload.remove_map_overlay_ids = checkedOvIds;
      _organizeAnnotations(payload, `Updated map associations for ${ids.length} markup item${ids.length === 1 ? '' : 's'}.`);
    });

    searchInp?.addEventListener('input', () => {
      markupFilterText = searchInp.value || '';
      _renderPanel();
    });

    document.getElementById('m-draw-pin-btn')?.addEventListener('click', () => startDraw('pin'));
    document.getElementById('m-draw-photo-btn')?.addEventListener('click', () => startDraw('photo'));
    document.getElementById('m-draw-path-btn')?.addEventListener('click', () => startDraw('path'));
    document.getElementById('m-draw-zone-btn')?.addEventListener('click', () => startDraw('zone'));

    listEl?.addEventListener('change', (e) => {
      const toggleCb = e.target.closest('[data-mk-toggle]');
      if (toggleCb) {
        const aid = Number(toggleCb.dataset.mkToggle);
        if (toggleCb.checked) {
          disabledAnnIds.delete(aid);
          if (!markupVisible) markupVisible = true;
        } else {
          disabledAnnIds.add(aid);
        }
        syncVisibility();
        return;
      }

      const selCb = e.target.closest('[data-mk-select]');
      if (selCb) {
        const aid = Number(selCb.dataset.mkSelect);
        if (selCb.checked) selectedBulkIds.add(aid);
        else selectedBulkIds.delete(aid);
        _updateBulkBarUI();
        return;
      }

      const drawerSelCb = e.target.closest('[data-mk-drawer-select]');
      if (drawerSelCb) {
        const path = drawerSelCb.dataset.mkDrawerSelect;
        const { root, unfiled } = _buildDrawerTree(annotations);
        const node = path === '__unfiled__'
          ? { editableIds: unfiled.filter(a => a.can_edit).map(a => Number(a.id)) }
          : _findDrawerNode(root, path);
        if (node) {
          node.editableIds.forEach(id => {
            if (drawerSelCb.checked) selectedBulkIds.add(id);
            else selectedBulkIds.delete(id);
          });
          _renderPanel();
        }
      }
    });

    listEl?.addEventListener('click', (e) => {
      const drawerToggle = e.target.closest('[data-mk-drawer-toggle]');
      if (drawerToggle) {
        const path = drawerToggle.dataset.mkDrawerToggle;
        if (openDrawers.has(path)) openDrawers.delete(path);
        else openDrawers.add(path);
        activeDrawerPath = path;
        _saveDrawerState();
        _renderPanel();
        return;
      }

      const drawerVisBtn = e.target.closest('[data-mk-drawer-vis]');
      if (drawerVisBtn) {
        const path = drawerVisBtn.dataset.mkDrawerVis;
        const { root, unfiled } = _buildDrawerTree(annotations);
        const node = path === '__unfiled__'
          ? { allIds: unfiled.map(a => Number(a.id)), enabledCount: unfiled.filter(a => !disabledAnnIds.has(Number(a.id))).length }
          : _findDrawerNode(root, path);
        if (node) {
          if (node.enabledCount > 0) {
            node.allIds.forEach(id => disabledAnnIds.add(id));
          } else {
            node.allIds.forEach(id => disabledAnnIds.delete(id));
            if (!markupVisible) markupVisible = true;
          }
          syncVisibility();
        }
        return;
      }

      const fBtn = e.target.closest('[data-mk-focus]');
      if (fBtn) { _focusAnnotation(Number(fBtn.dataset.mkFocus)); return; }

      const mapsBtn = e.target.closest('[data-mk-maps]');
      if (mapsBtn) {
        const aid = Number(mapsBtn.dataset.mkMaps);
        quickMapsAnnId = quickMapsAnnId === aid ? null : aid;
        quickMoveAnnId = null;
        _renderPanel();
        return;
      }

      const qmapsCancel = e.target.closest('[data-mk-qmaps-cancel]');
      if (qmapsCancel) {
        quickMapsAnnId = null;
        _renderPanel();
        return;
      }

      const qmapsSave = e.target.closest('[data-mk-qmaps-save]');
      if (qmapsSave) {
        const aid = Number(qmapsSave.dataset.mkQmapsSave);
        const wrapEl = listEl.querySelector(`[data-mk-qmaps-wrap="${aid}"]`);
        const checkedOvIds = wrapEl
          ? Array.from(wrapEl.querySelectorAll(`[data-mk-qmaps-cb="${aid}"]:checked`)).map(cb => Number(cb.value))
          : [];
        _organizeAnnotations(
          { annotation_ids: [aid], set_map_overlay_ids: checkedOvIds },
          'Updated associated maps.'
        );
        return;
      }

      const moveBtn = e.target.closest('[data-mk-move]');
      if (moveBtn) {
        const aid = Number(moveBtn.dataset.mkMove);
        quickMoveAnnId = quickMoveAnnId === aid ? null : aid;
        quickMapsAnnId = null;
        _renderPanel();
        if (quickMoveAnnId) {
          listEl.querySelector(`[data-mk-qm-input="${aid}"]`)?.focus();
        }
        return;
      }

      const qmCancel = e.target.closest('[data-mk-qm-cancel]');
      if (qmCancel) {
        quickMoveAnnId = null;
        _renderPanel();
        return;
      }

      const qmChip = e.target.closest('[data-mk-qm-chip]');
      if (qmChip) {
        const aid = Number(qmChip.dataset.mkQmChip);
        const fp = _normalizeFolderPath(qmChip.dataset.mkQmPath || '');
        _organizeAnnotations(
          { annotation_ids: [aid], folder_path: fp },
          `Moved markup to "${fp || 'Unfiled'}".`
        );
        return;
      }

      const qmSubmit = e.target.closest('[data-mk-qm-submit]');
      if (qmSubmit) {
        const aid = Number(qmSubmit.dataset.mkQmSubmit);
        const inp = listEl.querySelector(`[data-mk-qm-input="${aid}"]`);
        const fp = _normalizeFolderPath(inp?.value || '');
        _organizeAnnotations(
          { annotation_ids: [aid], folder_path: fp },
          `Moved markup to "${fp || 'Unfiled'}".`
        );
        return;
      }

      const rBtn = e.target.closest('[data-mk-reshape]');
      if (rBtn) { panel?.classList.add('hidden'); startReshape(Number(rBtn.dataset.mkReshape)); return; }
      const eBtn = e.target.closest('[data-mk-edit]');
      if (eBtn) { panel?.classList.add('hidden'); openEditModal(Number(eBtn.dataset.mkEdit)); }
    });

    listEl?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && e.target.matches('[data-mk-qm-input]')) {
        e.preventDefault();
        const aid = Number(e.target.dataset.mkQmInput);
        const fp = _normalizeFolderPath(e.target.value || '');
        _organizeAnnotations(
          { annotation_ids: [aid], folder_path: fp },
          `Moved markup to "${fp || 'Unfiled'}".`
        );
      }
    });
  }

  // -------------------------------------------------------------------------
  // Interactive Drawing & Reshaping Engine
  // -------------------------------------------------------------------------
  function isDrawing() {
    return Boolean(drawState);
  }

  function _cleanupDraw() {
    if (!drawState) return;
    const map = registeredMaps['m-map-canvas'];
    if (map) {
      map.off('click', _onDrawMapClick);
      map.off('dblclick', _onDrawDblClick);
      map.getContainer().style.cursor = '';
      if (drawState.hadDblClick) {
        map.doubleClickZoom?.enable();
      }
      if (drawState.layerGroup) {
        map.removeLayer(drawState.layerGroup);
      }
    }
    drawState = null;
    document.getElementById('m-draw-bar')?.classList.add('hidden');
    _syncMap('m-map-canvas');
  }

  function cancelDrawMode() {
    if (!drawState) return;
    _cleanupDraw();
  }

  function _updateDrawDockUI() {
    if (!drawState) return;
    const promptEl = document.getElementById('m-draw-prompt');
    const undoBtn = document.getElementById('m-draw-undo');
    const finishBtn = document.getElementById('m-draw-finish');

    if (drawState.mode === 'reshape') {
      if (promptEl) promptEl.textContent = 'Drag handles to move or reshape markup (right-click a vertex to remove, click + midpoints to add).';
      undoBtn?.classList.add('hidden');
      if (finishBtn) {
        finishBtn.classList.remove('hidden');
        finishBtn.innerHTML = '<i class="fa-solid fa-check"></i> Save Geometry';
      }
      return;
    }

    if (_isPointKind(drawState.kind)) {
      if (promptEl) {
        promptEl.textContent = drawState.kind === 'photo'
          ? 'Click anywhere on the map to drop a Photo Pin.'
          : 'Click anywhere on the map to drop a Pin.';
      }
      undoBtn?.classList.add('hidden');
      finishBtn?.classList.add('hidden');
      return;
    }

    const n = drawState.points.length;
    const minPts = drawState.kind === 'zone' ? 3 : 2;
    const kindWord = drawState.kind === 'zone' ? 'Zone polygon' : 'Path / Arrow';
    if (promptEl) {
      promptEl.textContent = n < minPts
        ? `Drawing ${kindWord}: click at least ${minPts} points (${n} placed).`
        : `Drawing ${kindWord}: ${n} points placed — click to add more or Finish & Label (or double-click).`;
    }
    undoBtn?.classList.toggle('hidden', n === 0);
    if (finishBtn) {
      finishBtn.classList.toggle('hidden', n < minPts);
      finishBtn.innerHTML = '<i class="fa-solid fa-check"></i> Finish &amp; Label';
    }
  }

  function _renderDrawPreview() {
    if (!drawState || !drawState.layerGroup) return;
    drawState.layerGroup.clearLayers();
    const pts = drawState.points;
    if (!pts.length) return;

    if (_isPointKind(drawState.kind)) {
      const isPhoto = drawState.kind === 'photo';
      L.marker(pts[0], {
        pane: 'twMapAnnotations',
        interactive: false,
        icon: L.divIcon({
          className: 'tw-ann-pin-wrap',
          iconSize: [24, 24],
          iconAnchor: [12, 12],
          html: `<div class="tw-ann-pin-dot" style="background:${isPhoto ? '#d97706' : '#059669'};"><i class="fa-solid ${isPhoto ? 'fa-camera' : 'fa-map-pin'}"></i></div>`,
        }),
      }).addTo(drawState.layerGroup);
      return;
    }

    if (pts.length >= 2) {
      if (drawState.kind === 'zone' && pts.length >= 3) {
        L.polygon(pts, { color: '#059669', weight: 2.5, fillColor: '#059669', fillOpacity: 0.2, interactive: false }).addTo(drawState.layerGroup);
      } else {
        L.polyline(pts, { color: '#059669', weight: 3, dashArray: '6, 5', interactive: false }).addTo(drawState.layerGroup);
      }
    }
    pts.forEach((pt, idx) => {
      L.marker(pt, {
        interactive: false,
        icon: L.divIcon({
          className: 'tw-draw-vertex-wrap',
          iconSize: [18, 18],
          iconAnchor: [9, 9],
          html: `<div class="tw-draw-vertex">${idx + 1}</div>`,
        }),
      }).addTo(drawState.layerGroup);
    });
  }

  function _onDrawMapClick(ev) {
    if (!drawState || drawState.mode !== 'draw') return;
    const map = registeredMaps['m-map-canvas'];
    if (!map) return;
    const ll = [ev.latlng.lat, ev.latlng.lng];

    if (_isPointKind(drawState.kind)) {
      drawState.points = [ll];
      _renderDrawPreview();
      // Pause map clicks while modal is open so clicks don't re-place the pin behind it
      map.off('click', _onDrawMapClick);
      map.getContainer().style.cursor = '';
      _openModalForCreate(drawState.kind, { point: ll });
      return;
    }

    if (_dedupeConsecutivePoints(map, drawState.points, ll)) {
      drawState.points.push(ll);
      _renderDrawPreview();
      _updateDrawDockUI();
    }
  }

  function _onDrawDblClick(ev) {
    if (!drawState || drawState.mode !== 'draw' || _isPointKind(drawState.kind)) return;
    if (ev?.originalEvent) {
      L.DomEvent.stop(ev.originalEvent);
    }
    const minPts = drawState.kind === 'zone' ? 3 : 2;
    if (drawState.points.length >= minPts) {
      _finishDrawAndOpenModal();
    }
  }

  function _finishDrawAndOpenModal() {
    if (!drawState || drawState.mode !== 'draw') return;
    const minPts = drawState.kind === 'zone' ? 3 : 2;
    if (drawState.points.length < minPts) return;

    const map = registeredMaps['m-map-canvas'];
    if (map) {
      map.off('click', _onDrawMapClick);
      map.off('dblclick', _onDrawDblClick);
      map.getContainer().style.cursor = '';
    }
    _openModalForCreate(drawState.kind, { points: drawState.points.slice() });
  }

  function _redrawReshapeHandles() {
    if (!drawState || drawState.mode !== 'reshape') return;
    const map = registeredMaps['m-map-canvas'];
    if (!map || !drawState.layerGroup) return;
    drawState.layerGroup.clearLayers();

    const kind = drawState.kind;
    const geom = drawState.draftGeom;

    if (_isPointKind(kind) && Array.isArray(geom.point)) {
      const m = L.marker(geom.point, {
        draggable: true,
        pane: 'twMapAnnotations',
        icon: L.divIcon({
          className: 'tw-ann-pin-wrap',
          iconSize: [28, 28],
          iconAnchor: [14, 14],
          html: '<div class="tw-cal-handle" title="Drag to reposition pin"><i class="fa-solid fa-arrows-up-down-left-right"></i></div>',
        }),
      }).addTo(drawState.layerGroup);
      m.on('drag', (ev) => {
        const ll = ev.target.getLatLng();
        drawState.draftGeom = { point: [ll.lat, ll.lng] };
      });
      return;
    }

    const pts = geom.points || [];
    const minPts = kind === 'zone' ? 3 : 2;
    const previewLayer = kind === 'zone'
      ? L.polygon(pts, { pane: 'twMapAnnotations', color: '#059669', weight: 2.5, fillColor: '#059669', fillOpacity: 0.2, interactive: false }).addTo(drawState.layerGroup)
      : L.polyline(pts, { pane: 'twMapAnnotations', color: '#059669', weight: 3, dashArray: '6, 5', interactive: false }).addTo(drawState.layerGroup);

    pts.forEach((pt, idx) => {
      const vh = L.marker(pt, {
        draggable: true,
        pane: 'twMapAnnotations',
        icon: L.divIcon({
          className: 'tw-draw-vertex-wrap',
          iconSize: [20, 20],
          iconAnchor: [10, 10],
          html: `<div class="tw-draw-vertex" title="Drag vertex (right-click or Shift+click to delete)">${idx + 1}</div>`,
        }),
      }).addTo(drawState.layerGroup);

      vh.on('drag', (ev) => {
        const ll = ev.target.getLatLng();
        pts[idx] = [ll.lat, ll.lng];
        previewLayer.setLatLngs(pts);
      });
      vh.on('dragend', () => _redrawReshapeHandles());

      const removeVertex = (ev) => {
        if (ev.originalEvent) L.DomEvent.stop(ev.originalEvent);
        if (pts.length <= minPts) {
          window.TW.editor?.showToast(`A ${kind} needs at least ${minPts} points.`, true);
          return;
        }
        pts.splice(idx, 1);
        _redrawReshapeHandles();
      };
      vh.on('contextmenu', removeVertex);
      vh.on('click', (ev) => {
        if (ev.originalEvent?.shiftKey) removeVertex(ev);
      });
    });

    // Midpoint "+" handles for inserting new vertices cleanly
    const segCount = kind === 'zone' ? pts.length : pts.length - 1;
    for (let i = 0; i < segCount; i++) {
      const a = pts[i];
      const b = pts[(i + 1) % pts.length];
      const mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      const mh = L.marker(mid, {
        pane: 'twMapAnnotations',
        icon: L.divIcon({
          className: 'tw-draw-midpoint-wrap',
          iconSize: [16, 16],
          iconAnchor: [8, 8],
          html: '<div class="tw-draw-midpoint" title="Click to add vertex">+</div>',
        }),
      }).addTo(drawState.layerGroup);
      mh.on('click', (ev) => {
        if (ev.originalEvent) L.DomEvent.stop(ev.originalEvent);
        pts.splice(i + 1, 0, mid);
        _redrawReshapeHandles();
      });
    }
  }

  async function _saveReshape() {
    if (!drawState || drawState.mode !== 'reshape') return;
    const saveUrl = window.TIMEWRIT_CONFIG?.urls?.saveMapAnnotation;
    if (!saveUrl) return;
    const finishBtn = document.getElementById('m-draw-finish');
    if (finishBtn) finishBtn.disabled = true;

    try {
      const resp = await fetch(saveUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
        body: JSON.stringify({
          id: drawState.annotationId,
          geometry: drawState.draftGeom,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Could not update geometry');
      const saved = data.annotation;
      const idx = annotations.findIndex(a => Number(a.id) === Number(saved.id));
      if (idx >= 0) annotations[idx] = saved;
      _cleanupDraw();
      syncVisibility();
      window.TW.editor?.showToast('Markup position saved!');
    } catch (err) {
      window.TW.editor?.showToast(err.message, true);
    } finally {
      if (finishBtn) finishBtn.disabled = false;
    }
  }

  function _wireDrawBar() {
    if (drawBarWired) return;
    drawBarWired = true;

    document.getElementById('m-draw-undo')?.addEventListener('click', () => {
      if (!drawState || drawState.mode !== 'draw' || !drawState.points.length) return;
      drawState.points.pop();
      _renderDrawPreview();
      _updateDrawDockUI();
    });

    document.getElementById('m-draw-finish')?.addEventListener('click', () => {
      if (!drawState) return;
      if (drawState.mode === 'reshape') _saveReshape();
      else _finishDrawAndOpenModal();
    });

    document.getElementById('m-draw-cancel')?.addEventListener('click', () => {
      cancelDrawMode();
    });
  }

  function startDraw(kind) {
    if (!['pin', 'photo', 'path', 'zone'].includes(kind)) return;
    window.TW.mapOverlays?.cancelCalibration?.();
    if (drawState) cancelDrawMode();
    document.getElementById('m-markup-panel')?.classList.add('hidden');
    _wireDrawBar();

    if (window.TW.state.activeView !== 'map' && window.TW.app?.switchView) {
      window.TW.app.switchView('map');
    }
    const map = registeredMaps['m-map-canvas'];
    if (!map) return;

    let hadDblClick = false;
    if (!_isPointKind(kind) && map.doubleClickZoom?.enabled()) {
      map.doubleClickZoom.disable();
      hadDblClick = true;
    }

    drawState = {
      mode: 'draw',
      kind,
      points: [],
      hadDblClick,
      layerGroup: L.layerGroup().addTo(map),
    };

    map.getContainer().style.cursor = 'crosshair';
    map.on('click', _onDrawMapClick);
    if (!_isPointKind(kind)) map.on('dblclick', _onDrawDblClick);

    document.getElementById('m-draw-bar')?.classList.remove('hidden');
    _updateDrawDockUI();
  }

  function startReshape(annotationId) {
    const ann = annotations.find(a => Number(a.id) === Number(annotationId));
    if (!ann) return;
    window.TW.mapOverlays?.cancelCalibration?.();
    if (drawState) cancelDrawMode();
    _wireDrawBar();

    if (window.TW.state.activeView !== 'map' && window.TW.app?.switchView) {
      window.TW.app.switchView('map');
    }
    disabledAnnIds.delete(Number(ann.id));
    if (!markupVisible) markupVisible = true;
    const ovIds = _getAnnOverlayIds(ann);
    if (ovIds.length > 0 && !ovIds.some(id => _isOverlayActive(id))) {
      window.TW.mapOverlays?.activateOverlay?.(ovIds[0]);
    }

    const map = registeredMaps['m-map-canvas'];
    if (!map) return;

    const draftGeom = _isPointKind(ann.kind)
      ? { point: ann.geometry.point.slice() }
      : { points: (ann.geometry.points || []).map(p => p.slice()) };

    drawState = {
      mode: 'reshape',
      annotationId: Number(ann.id),
      kind: ann.kind,
      draftGeom,
      hadDblClick: false,
      layerGroup: L.layerGroup().addTo(map),
    };

    _syncMap('m-map-canvas');
    _redrawReshapeHandles();
    document.getElementById('m-draw-bar')?.classList.remove('hidden');
    _updateDrawDockUI();
  }

  // -------------------------------------------------------------------------
  // Annotation Editor Modal (#m-ann-modal) — Freeform + Multi-Entity Combos
  // -------------------------------------------------------------------------
  function _renderPeopleChips() {
    const box = document.getElementById('m-ann-people-chips');
    if (!box) return;
    const { escapeHtml } = window.TW.utils;
    if (!modalState.selectedPeople.length) {
      box.innerHTML = `<span style="font-size:11px;color:var(--text-muted);font-style:italic;">No people linked (optional)</span>`;
      return;
    }
    box.innerHTML = modalState.selectedPeople.map(p => `
      <span class="tw-chip">
        <i class="fa-solid fa-user" style="color:var(--emerald);font-size:10px;"></i>
        <span>${escapeHtml(p.name)}</span>
        <button type="button" class="tw-ann-chip-rem" data-rem-ann-person="${p.id}" title="Remove">&times;</button>
      </span>`).join('');
  }

  function _maybePrefillLabel(candidateName) {
    const labelInp = document.getElementById('m-ann-label');
    if (labelInp && !labelInp.value.trim() && candidateName) {
      labelInp.value = candidateName.trim();
    }
  }

  function _addPersonChip(item) {
    if (!item || !item.id) return;
    const pid = Number(item.id);
    if (!modalState.selectedPeople.some(p => Number(p.id) === pid)) {
      modalState.selectedPeople.push({ id: pid, name: item.name });
      _renderPeopleChips();
      _maybePrefillLabel(item.name);
    }
  }

  function _syncColorSwatches(hexColor) {
    const norm = String(hexColor || '#2563eb').toLowerCase();
    const colorInp = document.getElementById('m-ann-color');
    if (colorInp) colorInp.value = norm;
    document.querySelectorAll('#m-ann-swatches .tw-color-swatch').forEach(btn => {
      btn.classList.toggle('active', String(btn.dataset.annSwatch || '').toLowerCase() === norm);
    });
  }

  function _revokePreviewUrl() {
    if (modalState.previewObjectUrl) {
      URL.revokeObjectURL(modalState.previewObjectUrl);
      modalState.previewObjectUrl = null;
    }
  }

  function _renderPhotoPreview() {
    const box = document.getElementById('m-ann-photo-preview');
    const fileInp = document.getElementById('m-ann-photo-file');
    if (!box) return;
    const { escapeHtml } = window.TW.utils;
    _revokePreviewUrl();
    const chosenFile = fileInp && fileInp.files && fileInp.files[0];
    if (chosenFile) {
      const objUrl = URL.createObjectURL(chosenFile);
      modalState.previewObjectUrl = objUrl;
      box.innerHTML = `<img class="tw-ann-photo-preview-img" src="${escapeHtml(objUrl)}" alt="Selected photo preview">`;
      return;
    }
    if (modalState.existingImageUrl) {
      box.innerHTML = `<img class="tw-ann-photo-preview-img" src="${escapeHtml(modalState.existingImageUrl)}" alt="Current photo">`;
      return;
    }
    box.innerHTML = '';
  }

  function _syncBearingPresetFromInput() {
    const presetSel = document.getElementById('m-ann-bearing-preset');
    const bearingInp = document.getElementById('m-ann-bearing');
    if (!presetSel || !bearingInp) return;
    const raw = (bearingInp.value || '').trim();
    if (!raw) {
      presetSel.value = '';
      return;
    }
    const matchingOpt = Array.from(presetSel.options).find(opt => opt.value === raw && opt.value !== 'custom');
    presetSel.value = matchingOpt ? raw : 'custom';
  }

  function closeModal(keepDraw = false) {
    const modal = document.getElementById('m-ann-modal');
    if (modal) modal.classList.add('hidden');
    _revokePreviewUrl();
    if (!keepDraw && modalState.pendingCancelCleanup) {
      modalState.pendingCancelCleanup = false;
      _cleanupDraw();
    }
  }

  async function _openModal({ annotationObj = null, kind = 'pin', geometry = null, isNewFromDraw = false }) {
    const modal = document.getElementById('m-ann-modal');
    if (!modal) return;
    _wireModal();

    let opts = { timelines: [], people: [], events: [], locations: [], sources: [] };
    try {
      opts = await window.TW.editor.loadEditorOptions();
    } catch (err) {
      window.TW.editor?.showToast(err.message, true);
      if (isNewFromDraw) _cleanupDraw();
      return;
    }

    _revokePreviewUrl();
    const isNew = !annotationObj;
    const effKind = annotationObj ? annotationObj.kind : kind;
    const activeOvsSet = window.TW.mapOverlays?.getActiveOverlayIds?.() || new Set();
    const initialOverlayIds = isNew
      ? new Set(Array.from(activeOvsSet).map(Number))
      : new Set(_getAnnOverlayIds(annotationObj));

    modalState = {
      annotationId: annotationObj ? Number(annotationObj.id) : null,
      kind: effKind,
      geometry: annotationObj ? annotationObj.geometry : geometry,
      selectedPeople: annotationObj ? (annotationObj.people || []).map(p => ({ id: Number(p.id), name: p.name })) : [],
      selectedOverlayIds: initialOverlayIds,
      pendingCancelCleanup: isNewFromDraw,
      existingImageUrl: annotationObj?.image || null,
      previewObjectUrl: null,
    };

    const titleHead = document.getElementById('m-ann-modal-title');
    const kindWord = { pin: 'Pin / Label', photo: 'Photo / View', path: 'Path / Arrow', zone: 'Zone' }[effKind] || 'Markup';
    const headIcon = effKind === 'photo' ? 'fa-camera' : 'fa-map-pin';
    if (titleHead) {
      titleHead.innerHTML = isNew
        ? `<i class="fa-solid ${headIcon}" style="color:var(--emerald);margin-right:8px;"></i>New ${kindWord}`
        : `<i class="fa-solid fa-pen" style="color:var(--emerald);margin-right:8px;"></i>Edit ${kindWord}`;
    }

    document.getElementById('m-ann-error')?.classList.add('hidden');
    document.getElementById('m-ann-delete')?.classList.toggle('hidden', isNew);

    const activeTls = window.TW.api.getSelectedTimelines();
    const defaultTl = annotationObj ? annotationObj.timeline_id : (activeTls.length ? Number(activeTls[0]) : null);

    const tlSel = document.getElementById('m-ann-timeline');
    const folderInp = document.getElementById('m-ann-folder');
    const ovPicker = document.getElementById('m-ann-overlays-picker');
    const personSel = document.getElementById('m-ann-person-add');
    const evSel = document.getElementById('m-ann-event');
    const locSel = document.getElementById('m-ann-location');
    const srcSel = document.getElementById('m-ann-source');

    const { buildEntityOptionsHtml, wireQuickCreateSelect } = window.TW.editor;

    if (tlSel) {
      tlSel.innerHTML = buildEntityOptionsHtml(opts.timelines, defaultTl, '— No Timeline —', '+ Add New Timeline…');
      tlSel.dataset.prevValue = tlSel.value || '';
      wireQuickCreateSelect(tlSel, 'timeline');
    }

    if (folderInp) {
      if (annotationObj) {
        folderInp.value = annotationObj.folder_path || '';
      } else {
        const allOvs = window.TW.mapOverlays?.getOverlays?.() || [];
        const activeOvWithFolder = allOvs.find(o => activeOvsSet.has(Number(o.id)) && _normalizeFolderPath(o.folder_path));
        folderInp.value = activeOvWithFolder ? _normalizeFolderPath(activeOvWithFolder.folder_path) : '';
      }
    }

    if (ovPicker) {
      ovPicker.innerHTML = _renderMapPickerHtml(modalState.selectedOverlayIds, 'data-ann-ov-cb');
    }

    if (personSel) {
      personSel.innerHTML = buildEntityOptionsHtml(opts.people, null, '— Add Person… —', '+ Add New Person…');
      personSel.dataset.qcKind = 'person';
    }
    if (evSel) {
      evSel.innerHTML = buildEntityOptionsHtml(opts.events, annotationObj?.event_id || null, '— None (Freeform) —', '+ Add New Event…');
      evSel.dataset.prevValue = evSel.value || '';
      wireQuickCreateSelect(evSel, 'event');
    }
    if (locSel) {
      locSel.innerHTML = buildEntityOptionsHtml(opts.locations, annotationObj?.location_id || null, '— None (Freeform) —', '+ Add New Location…');
      locSel.dataset.prevValue = locSel.value || '';
      wireQuickCreateSelect(locSel, 'location');
    }
    if (srcSel) {
      srcSel.innerHTML = buildEntityOptionsHtml(opts.sources, annotationObj?.source_id || null, '— None —', '+ Add New Source…');
      srcSel.dataset.prevValue = srcSel.value || '';
      wireQuickCreateSelect(srcSel, 'source');
    }

    const labelInp = document.getElementById('m-ann-label');
    if (labelInp) {
      labelInp.value = annotationObj ? (annotationObj.label || '') : '';
      labelInp.placeholder = effKind === 'photo'
        ? 'e.g. Looking east down Allen Street (c. 1882)'
        : 'e.g. Doc Holliday (shotgun), 15-ft vacant lot, Earps advance...';
    }
    document.getElementById('m-ann-notes').value = annotationObj ? (annotationObj.notes || '') : '';
    document.getElementById('m-ann-private').checked = Boolean(annotationObj?.is_private);

    const style = annotationObj?.style || {};
    document.getElementById('m-ann-photo-wrap')?.classList.toggle('hidden', effKind !== 'photo');
    document.getElementById('m-ann-pin-icon-wrap')?.classList.toggle('hidden', effKind !== 'pin');
    document.getElementById('m-ann-dashed-wrap')?.classList.toggle('hidden', _isPointKind(effKind));
    document.getElementById('m-ann-arrow-wrap')?.classList.toggle('hidden', effKind !== 'path');

    const photoLabel = document.getElementById('m-ann-photo-label');
    const photoFileInp = document.getElementById('m-ann-photo-file');
    if (photoLabel) {
      photoLabel.textContent = isNew ? 'Photo Image *' : 'Replace Photo (optional)';
    }
    if (photoFileInp) photoFileInp.value = '';
    const bearingInp = document.getElementById('m-ann-bearing');
    if (bearingInp) {
      bearingInp.value = (style.bearing !== null && style.bearing !== undefined) ? String(style.bearing) : '';
    }
    _syncBearingPresetFromInput();
    _renderPhotoPreview();
    const annSrcUrl = document.getElementById('m-ann-image-source-url');
    const annAttr = document.getElementById('m-ann-image-attribution');
    const annLic = document.getElementById('m-ann-image-license');
    const annWmStatus = document.getElementById('m-ann-wm-status');
    if (annSrcUrl) annSrcUrl.value = annotationObj ? (annotationObj.image_source_url || '') : '';
    if (annAttr) annAttr.value = annotationObj ? (annotationObj.image_attribution || '') : '';
    if (annLic) annLic.value = annotationObj ? (annotationObj.image_license || '') : '';
    if (annWmStatus) annWmStatus.style.display = 'none';

    document.getElementById('m-ann-icon').value = style.icon || (effKind === 'photo' ? 'camera' : 'pin');
    document.getElementById('m-ann-show-label').checked = 'show_label' in style ? Boolean(style.show_label) : (effKind === 'pin');
    document.getElementById('m-ann-dashed').checked = Boolean(style.dashed);
    document.getElementById('m-ann-arrow').checked = 'arrow' in style ? Boolean(style.arrow) : (effKind === 'path');

    _syncColorSwatches(annotationObj?.color || (effKind === 'photo' ? '#d97706' : '#2563eb'));
    _renderPeopleChips();

    modal.classList.remove('hidden');
    labelInp?.focus();
  }

  function _openModalForCreate(kind, geometry) {
    _openModal({ annotationObj: null, kind, geometry, isNewFromDraw: true });
  }

  function openEditModal(annotationId) {
    const ann = annotations.find(a => Number(a.id) === Number(annotationId));
    if (ann) _openModal({ annotationObj: ann, isNewFromDraw: false });
  }

  function _wireModal() {
    if (modalWired) return;
    modalWired = true;

    const modal = document.getElementById('m-ann-modal');
    const form = document.getElementById('m-ann-form');
    const errEl = document.getElementById('m-ann-error');
    const subBtn = document.getElementById('m-ann-submit');
    const delBtn = document.getElementById('m-ann-delete');
    const colorInp = document.getElementById('m-ann-color');
    const personSel = document.getElementById('m-ann-person-add');
    const chipsEl = document.getElementById('m-ann-people-chips');
    const evSel = document.getElementById('m-ann-event');
    const locSel = document.getElementById('m-ann-location');

    document.getElementById('m-ann-close')?.addEventListener('click', () => closeModal(false));
    document.getElementById('m-ann-cancel')?.addEventListener('click', () => closeModal(false));
    modal?.addEventListener('click', (e) => {
      if (e.target === modal) closeModal(false);
    });

    document.getElementById('m-ann-swatches')?.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-ann-swatch]');
      if (btn) _syncColorSwatches(btn.dataset.annSwatch);
    });
    colorInp?.addEventListener('input', () => _syncColorSwatches(colorInp.value));

    document.getElementById('m-ann-photo-file')?.addEventListener('change', _renderPhotoPreview);
    window.TW.utils.wireWikimediaAutofill(
      document.getElementById('m-ann-image-source-url'),
      document.getElementById('m-ann-image-attribution'),
      document.getElementById('m-ann-image-license'),
      document.getElementById('m-ann-wm-status'),
    );
    document.getElementById('m-ann-bearing-preset')?.addEventListener('change', (e) => {
      const val = e.target.value;
      const bearingInp = document.getElementById('m-ann-bearing');
      if (!bearingInp) return;
      if (val === 'custom') {
        bearingInp.focus();
      } else {
        bearingInp.value = val;
      }
    });
    document.getElementById('m-ann-bearing')?.addEventListener('input', _syncBearingPresetFromInput);

    document.getElementById('m-ann-overlays-picker')?.addEventListener('change', (e) => {
      const cb = e.target.closest('[data-ann-ov-cb]');
      if (!cb) return;
      const oid = Number(cb.value);
      if (cb.checked) modalState.selectedOverlayIds.add(oid);
      else modalState.selectedOverlayIds.delete(oid);
    });
    document.getElementById('m-ann-ov-use-active')?.addEventListener('click', () => {
      const activeOvsSet = window.TW.mapOverlays?.getActiveOverlayIds?.() || new Set();
      modalState.selectedOverlayIds = new Set(Array.from(activeOvsSet).map(Number));
      const ovPicker = document.getElementById('m-ann-overlays-picker');
      if (ovPicker) ovPicker.innerHTML = _renderMapPickerHtml(modalState.selectedOverlayIds, 'data-ann-ov-cb');
    });
    document.getElementById('m-ann-ov-clear')?.addEventListener('click', () => {
      modalState.selectedOverlayIds.clear();
      const ovPicker = document.getElementById('m-ann-overlays-picker');
      if (ovPicker) ovPicker.innerHTML = _renderMapPickerHtml(modalState.selectedOverlayIds, 'data-ann-ov-cb');
    });

    personSel?.addEventListener('change', () => {
      const val = personSel.value;
      if (val === '__new__') {
        window.TW.editor.openQuickCreateModal('person', {
          onCreated: (item) => {
            _addPersonChip(item);
            personSel.value = '';
          },
          onCancel: () => {
            personSel.value = '';
          },
        });
        return;
      }
      if (val) {
        const chosenOpt = personSel.options[personSel.selectedIndex];
        _addPersonChip({ id: Number(val), name: chosenOpt ? chosenOpt.textContent : `Person #${val}` });
        personSel.value = '';
      }
    });

    chipsEl?.addEventListener('click', (e) => {
      const rem = e.target.closest('[data-rem-ann-person]');
      if (!rem) return;
      const pid = Number(rem.dataset.remAnnPerson);
      modalState.selectedPeople = modalState.selectedPeople.filter(p => Number(p.id) !== pid);
      _renderPeopleChips();
    });

    evSel?.addEventListener('change', () => {
      if (evSel.value && evSel.value !== '__new__') {
        const txt = evSel.options[evSel.selectedIndex]?.textContent || '';
        _maybePrefillLabel(txt.replace(/\s*\(\d{4}\)$/, ''));
      }
    });
    locSel?.addEventListener('change', () => {
      if (locSel.value && locSel.value !== '__new__') {
        const txt = locSel.options[locSel.selectedIndex]?.textContent || '';
        _maybePrefillLabel(txt);
      }
    });

    delBtn?.addEventListener('click', async () => {
      if (!modalState.annotationId) return;
      if (!window.confirm('Delete this map markup permanently?')) return;
      delBtn.disabled = true;
      try {
        const resp = await fetch(`/api/map-annotations/${modalState.annotationId}/delete/`, {
          method: 'POST',
          headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Could not delete markup');
        const deletedId = modalState.annotationId;
        annotations = annotations.filter(a => Number(a.id) !== deletedId);
        modalState.pendingCancelCleanup = false;
        closeModal(true);
        syncVisibility();
        window.TW.editor?.showToast('Map markup deleted.');
      } catch (err) {
        if (errEl) {
          errEl.textContent = err.message;
          errEl.classList.remove('hidden');
        }
      } finally {
        delBtn.disabled = false;
      }
    });

    form?.addEventListener('submit', async (e) => {
      e.preventDefault();
      errEl?.classList.add('hidden');
      const saveUrl = window.TIMEWRIT_CONFIG?.urls?.saveMapAnnotation;
      if (!saveUrl) return;

      const label = document.getElementById('m-ann-label').value.trim();
      if (!label) {
        if (errEl) {
          errEl.textContent = 'Label is required.';
          errEl.classList.remove('hidden');
        }
        return;
      }

      const photoFileInp = document.getElementById('m-ann-photo-file');
      const photoFile = photoFileInp && photoFileInp.files && photoFileInp.files[0];
      if (modalState.kind === 'photo' && !photoFile && !modalState.existingImageUrl) {
        if (errEl) {
          errEl.textContent = 'Please select a photo image for this Photo pin.';
          errEl.classList.remove('hidden');
        }
        return;
      }

      let bearingVal = null;
      if (modalState.kind === 'photo') {
        const rawBearing = (document.getElementById('m-ann-bearing')?.value || '').trim();
        if (rawBearing !== '') {
          const n = Number(rawBearing);
          if (Number.isNaN(n) || !Number.isFinite(n)) {
            if (errEl) {
              errEl.textContent = 'Compass bearing must be a valid angle (0–359).';
              errEl.classList.remove('hidden');
            }
            return;
          }
          bearingVal = ((Math.round(n) % 360) + 360) % 360;
        }
      }

      const selectedOvIds = Array.from(modalState.selectedOverlayIds || []).filter(n => Number.isFinite(n) && n > 0);
      const payload = {
        kind: modalState.kind,
        label,
        folder_path: _normalizeFolderPath(document.getElementById('m-ann-folder')?.value || ''),
        geometry: modalState.geometry,
        color: colorInp?.value || '#2563eb',
        style: {
          show_label: Boolean(document.getElementById('m-ann-show-label').checked),
          dashed: Boolean(document.getElementById('m-ann-dashed').checked),
          arrow: Boolean(document.getElementById('m-ann-arrow').checked),
          icon: modalState.kind === 'photo' ? 'camera' : (document.getElementById('m-ann-icon').value || 'pin'),
          bearing: bearingVal,
        },
        timeline_id: document.getElementById('m-ann-timeline').value
          ? Number(document.getElementById('m-ann-timeline').value)
          : null,
        map_overlay_ids: selectedOvIds,
        overlay_id: selectedOvIds[0] || null,
        person_ids: modalState.selectedPeople.map(p => Number(p.id)),
        event_id: (evSel?.value && evSel.value !== '__new__') ? Number(evSel.value) : null,
        location_id: (locSel?.value && locSel.value !== '__new__') ? Number(locSel.value) : null,
        source_id: (document.getElementById('m-ann-source').value && document.getElementById('m-ann-source').value !== '__new__')
          ? Number(document.getElementById('m-ann-source').value)
          : null,
        notes: document.getElementById('m-ann-notes').value,
        image_source_url: document.getElementById('m-ann-image-source-url')?.value.trim() || '',
        image_attribution: document.getElementById('m-ann-image-attribution')?.value.trim() || '',
        image_license: document.getElementById('m-ann-image-license')?.value.trim() || '',
        is_private: Boolean(document.getElementById('m-ann-private').checked),
      };
      if (modalState.annotationId) payload.id = modalState.annotationId;

      if (subBtn) subBtn.disabled = true;
      try {
        let fetchOpts;
        if (photoFile) {
          const fd = new FormData();
          fd.append('payload', JSON.stringify(payload));
          fd.append('image', photoFile);
          fetchOpts = {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: fd,
          };
        } else {
          fetchOpts = {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify(payload),
          };
        }
        const resp = await fetch(saveUrl, fetchOpts);
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Could not save markup');
        const saved = data.annotation;
        const idx = annotations.findIndex(a => Number(a.id) === Number(saved.id));
        if (idx >= 0) annotations[idx] = saved;
        else annotations.push(saved);

        disabledAnnIds.delete(Number(saved.id));
        if (!markupVisible) markupVisible = true;
        if (saved.folder_path) {
          _openAncestors(saved.folder_path);
          _saveDrawerState();
        }
        const savedOvIds = _getAnnOverlayIds(saved);
        if (savedOvIds.length > 0 && !savedOvIds.some(id => _isOverlayActive(id))) {
          window.TW.mapOverlays?.activateOverlay?.(savedOvIds[0]);
        }

        modalState.pendingCancelCleanup = false;
        closeModal(true);
        _cleanupDraw();
        syncVisibility();
        window.TW.editor?.showToast(modalState.annotationId ? 'Map markup updated!' : 'Map markup created!');
      } catch (err) {
        if (errEl) {
          errEl.textContent = err.message;
          errEl.classList.remove('hidden');
        }
      } finally {
        if (subBtn) subBtn.disabled = false;
      }
    });
  }

  function handleEscape() {
    if (drawState) {
      cancelDrawMode();
      window.TW.editor?.showToast('Map drawing / reshape canceled.');
      return true;
    }
    return false;
  }

  function renderIntoMap(leafletMap, layerGroup, activeOverlayIds, annotationsList) {
    if (!leafletMap || !layerGroup || typeof L === 'undefined') return;
    if (!leafletMap.getPane('twMapAnnotations')) {
      const pane = leafletMap.createPane('twMapAnnotations');
      pane.style.zIndex = '460';
    }
    const cid = leafletMap.getContainer ? leafletMap.getContainer().id : '';
    if (cid) _wireMapDelegatedClicks(cid, leafletMap);

    layerGroup.clearLayers();
    const activeSet = activeOverlayIds instanceof Set
      ? activeOverlayIds
      : new Set((activeOverlayIds || []).map(Number));
    const list = Array.isArray(annotationsList) ? annotationsList : annotations;
    list.forEach(ann => {
      const ovIds = _getAnnOverlayIds(ann);
      if (ovIds.length > 0 && !ovIds.some(id => activeSet.has(id))) return;
      _renderAnnotationIntoGroup(ann, layerGroup, leafletMap, cid || 'm-tour-map', false);
    });
  }

  window.TW.mapMarkup = {
    loadForActiveTimelines,
    onMapRendered,
    syncVisibility,
    renderIntoMap,
    getAnnotations: () => annotations.slice(),
    startDraw,
    startReshape,
    openEditModal,
    closeModal,
    cancelDrawMode,
    isDrawing,
    handleEscape,
  };
})();
