(function () {
  'use strict';

  window.TW = window.TW || {};

  const REF_ZOOM = 18;
  let TWRotatedImageOverlay = null;

  function _getOverlayClass() {
    if (TWRotatedImageOverlay || typeof L === 'undefined') return TWRotatedImageOverlay;

    TWRotatedImageOverlay = L.Layer.extend({
      initialize: function (url, tl, tr, bl, options) {
        this._url = url;
        this._tl = L.latLng(tl);
        this._tr = L.latLng(tr);
        this._bl = L.latLng(bl);
        this._opacity = options && typeof options.opacity === 'number' ? options.opacity : 0.75;
        this._zIndex = options && typeof options.zIndex === 'number' ? options.zIndex : 0;
        this._natW = 0;
        this._natH = 0;
        this._img = null;
      },

      onAdd: function (map) {
        this._map = map;
        let pane = map.getPane('twMapOverlays');
        if (!pane) {
          pane = map.createPane('twMapOverlays');
          pane.style.zIndex = '350';
          pane.style.pointerEvents = 'none';
        }

        if (!this._img) {
          const img = document.createElement('img');
          img.alt = '';
          img.decoding = 'async';
          if (map.options && map.options.zoomAnimation) {
            img.classList.add('leaflet-zoom-animated');
          }
          img.style.cssText =
            'position:absolute;left:0;top:0;transform-origin:0 0;' +
            'pointer-events:none;user-select:none;max-width:none;max-height:none;' +
            `opacity:${this._opacity};z-index:${this._zIndex};`;
          img.onload = () => {
            this._natW = img.naturalWidth || 1000;
            this._natH = img.naturalHeight || 1000;
            img.style.width = `${this._natW}px`;
            img.style.height = `${this._natH}px`;
            this._reset();
            this.fire('load');
          };
          img.src = this._url;
          this._img = img;
        }

        pane.appendChild(this._img);
        if (this._natW && this._natH) {
          this._reset();
        }
      },

      onRemove: function () {
        if (this._img && this._img.parentNode) {
          this._img.parentNode.removeChild(this._img);
        }
      },

      getEvents: function () {
        return {
          viewreset: this._reset,
          zoom: this._reset,
          zoomend: this._reset,
          zoomanim: this._animateZoom,
        };
      },

      _applyMatrix: function (pTL, pTR, pBL) {
        if (!this._img || !this._natW || !this._natH) return;
        const W = this._natW;
        const H = this._natH;
        const a = (pTR.x - pTL.x) / W;
        const b = (pTR.y - pTL.y) / W;
        const c = (pBL.x - pTL.x) / H;
        const d = (pBL.y - pTL.y) / H;
        const e = pTL.x;
        const f = pTL.y;
        this._img.style.transform =
          `matrix(${a.toFixed(6)},${b.toFixed(6)},${c.toFixed(6)},${d.toFixed(6)},${e.toFixed(3)},${f.toFixed(3)})`;
      },

      _reset: function () {
        if (!this._map || !this._img || !this._natW) return;
        const pTL = this._map.latLngToLayerPoint(this._tl);
        const pTR = this._map.latLngToLayerPoint(this._tr);
        const pBL = this._map.latLngToLayerPoint(this._bl);
        this._applyMatrix(pTL, pTR, pBL);
      },

      _animateZoom: function (ev) {
        if (!this._map || !this._img || !this._natW || typeof this._map._latLngToNewLayerPoint !== 'function') return;
        const pTL = this._map._latLngToNewLayerPoint(this._tl, ev.zoom, ev.center);
        const pTR = this._map._latLngToNewLayerPoint(this._tr, ev.zoom, ev.center);
        const pBL = this._map._latLngToNewLayerPoint(this._bl, ev.zoom, ev.center);
        this._applyMatrix(pTL, pTR, pBL);
      },

      setCorners: function (tl, tr, bl) {
        this._tl = L.latLng(tl);
        this._tr = L.latLng(tr);
        this._bl = L.latLng(bl);
        this._reset();
        return this;
      },

      getCorners: function () {
        return {
          tl: [this._tl.lat, this._tl.lng],
          tr: [this._tr.lat, this._tr.lng],
          bl: [this._bl.lat, this._bl.lng],
        };
      },

      setOpacity: function (val) {
        this._opacity = val;
        if (this._img) this._img.style.opacity = String(val);
        return this;
      },

      setZIndex: function (z) {
        this._zIndex = z;
        if (this._img) this._img.style.zIndex = String(z);
        return this;
      },

      setUrl: function (newUrl) {
        if (!newUrl || newUrl === this._url) return this;
        this._url = newUrl;
        this._natW = 0;
        this._natH = 0;
        if (this._img) {
          this._img.style.width = '';
          this._img.style.height = '';
          this._img.src = newUrl;
        }
        return this;
      },

      getNaturalSize: function () {
        return { w: this._natW || 1000, h: this._natH || 1000 };
      },

      getBounds: function () {
        const br = [
          this._tr.lat + this._bl.lat - this._tl.lat,
          this._tr.lng + this._bl.lng - this._tl.lng,
        ];
        return L.latLngBounds([this._tl, this._tr, this._bl, br]);
      },
    });

    return TWRotatedImageOverlay;
  }

  // -------------------------------------------------------------------------
  // State & Storage
  // -------------------------------------------------------------------------
  const OPEN_DRAWERS_KEY = 'tw_map_overlay_open_drawers_v1';
  const ACTIVE_DRAWER_KEY = 'tw_map_overlay_active_drawer_v1';

  let overlays = [];
  let overlayFilterText = '';
  const activeIds = new Set();
  const opacities = {}; // overlayId -> 0.05..1.0
  const zOrders = {};   // overlayId -> int
  let maxZ = 10;

  let openDrawers = new Set();
  let activeDrawerPath = '';
  try {
    const rawOpen = localStorage.getItem(OPEN_DRAWERS_KEY);
    if (rawOpen) {
      const parsed = JSON.parse(rawOpen);
      if (Array.isArray(parsed)) openDrawers = new Set(parsed.map(String));
    }
    activeDrawerPath = localStorage.getItem(ACTIVE_DRAWER_KEY) || '';
  } catch { /* ignore storage errors */ }

  let bulkSelectMode = false;
  const selectedMoveIds = new Set();
  let quickMoveOverlayId = null;

  const registeredMaps = {}; // elementId -> L.Map
  const mapLayers = {
    'm-map-canvas': new Map(),
    'm-split-map-canvas': new Map(),
  };

  let panelWired = false;
  let modalWired = false;
  let calWired = false;

  let editingOverlayId = null;
  let cropperInstance = null;
  let cropObjectUrl = null;
  let cropBaseRot90 = 0;
  let cropStraightenDeg = 0;
  let currentFileMime = '';

  let calState = null;

  function _normalizeFolderPath(raw) {
    if (!raw) return '';
    return String(raw)
      .replace(/\\/g, '/')
      .split('/')
      .map(s => s.trim())
      .filter(Boolean)
      .join('/');
  }

  function _saveDrawerState() {
    try {
      localStorage.setItem(OPEN_DRAWERS_KEY, JSON.stringify(Array.from(openDrawers)));
      localStorage.setItem(ACTIVE_DRAWER_KEY, activeDrawerPath || '');
    } catch { /* ignore storage errors */ }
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
    _saveDrawerState();
  }

  function _getAllFolderPaths() {
    const set = new Set();
    overlays.forEach(ov => {
      const norm = _normalizeFolderPath(ov.folder_path);
      if (!norm) return;
      let acc = '';
      norm.split('/').forEach(part => {
        acc = acc ? `${acc}/${part}` : part;
        set.add(acc);
      });
    });
    return Array.from(set).sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }));
  }

  function _populateFolderDatalist() {
    const dl = document.getElementById('m-ov-folder-list');
    if (!dl) return;
    const { escapeHtml } = window.TW.utils;
    dl.innerHTML = _getAllFolderPaths()
      .map(p => `<option value="${escapeHtml(p)}"></option>`)
      .join('');
  }

  // -------------------------------------------------------------------------
  // Projected Geometry Helpers (Web Mercator pixel space at REF_ZOOM)
  // -------------------------------------------------------------------------
  function _cornersValid(c) {
    return Boolean(
      c &&
      Array.isArray(c.tl) && c.tl.length === 2 &&
      Array.isArray(c.tr) && c.tr.length === 2 &&
      Array.isArray(c.bl) && c.bl.length === 2
    );
  }

  function _cloneCorners(c) {
    return {
      tl: [Number(c.tl[0]), Number(c.tl[1])],
      tr: [Number(c.tr[0]), Number(c.tr[1])],
      bl: [Number(c.bl[0]), Number(c.bl[1])],
    };
  }

  function computeDefaultViewportCorners(map, imgW, imgH) {
    if (!map) {
      return {
        tl: [31.7145, -110.070],
        tr: [31.7145, -110.065],
        bl: [31.7105, -110.070],
      };
    }
    const size = map.getSize();
    const zoom = map.getZoom();
    const scaleFactor = Math.pow(2, REF_ZOOM - zoom);
    const vpW = (size.x || 900) * scaleFactor;
    const vpH = (size.y || 550) * scaleFactor;
    const ratio = (imgW > 0 && imgH > 0) ? (imgW / imgH) : 1.3333;

    const maxH = vpH * 0.60;
    const maxW = vpW * 0.60;
    let boxW = maxW;
    let boxH = boxW / ratio;
    if (boxH > maxH) {
      boxH = maxH;
      boxW = boxH * ratio;
    }

    const cPt = map.project(map.getCenter(), REF_ZOOM);
    const toLL = (p) => {
      const g = map.unproject(p, REF_ZOOM);
      return [g.lat, g.lng];
    };
    return {
      tl: toLL(L.point(cPt.x - boxW / 2, cPt.y - boxH / 2)),
      tr: toLL(L.point(cPt.x + boxW / 2, cPt.y - boxH / 2)),
      bl: toLL(L.point(cPt.x - boxW / 2, cPt.y + boxH / 2)),
    };
  }

  function _projectCorners(map, corners) {
    return {
      tl: map.project(corners.tl, REF_ZOOM),
      tr: map.project(corners.tr, REF_ZOOM),
      bl: map.project(corners.bl, REF_ZOOM),
    };
  }

  function _unprojectCorners(map, proj) {
    const ll = (p) => {
      const g = map.unproject(p, REF_ZOOM);
      return [g.lat, g.lng];
    };
    return {
      tl: ll(proj.tl),
      tr: ll(proj.tr),
      bl: ll(proj.bl),
    };
  }

  function _centerProjected(proj) {
    return L.point(
      (proj.tr.x + proj.bl.x) / 2,
      (proj.tr.y + proj.bl.y) / 2
    );
  }

  function _brProjected(proj) {
    return L.point(
      proj.tr.x + proj.bl.x - proj.tl.x,
      proj.tr.y + proj.bl.y - proj.tl.y
    );
  }

  function _rotatePt(pt, center, rad) {
    const dx = pt.x - center.x;
    const dy = pt.y - center.y;
    const c = Math.cos(rad);
    const s = Math.sin(rad);
    return L.point(center.x + dx * c - dy * s, center.y + dx * s + dy * c);
  }

  function _scalePt(pt, center, factor) {
    return L.point(
      center.x + (pt.x - center.x) * factor,
      center.y + (pt.y - center.y) * factor
    );
  }

  function _getAngleDeg(map, corners) {
    if (!map || !_cornersValid(corners)) return 0;
    const pTL = map.project(corners.tl, REF_ZOOM);
    const pTR = map.project(corners.tr, REF_ZOOM);
    let deg = Math.atan2(pTR.y - pTL.y, pTR.x - pTL.x) * (180 / Math.PI);
    while (deg > 180) deg -= 360;
    while (deg < -180) deg += 360;
    return deg;
  }

  function _invertAffineUV(pTL, pTR, pBL, pt) {
    const vx = pTR.x - pTL.x;
    const vy = pTR.y - pTL.y;
    const wx = pBL.x - pTL.x;
    const wy = pBL.y - pTL.y;
    const rx = pt.x - pTL.x;
    const ry = pt.y - pTL.y;
    const det = vx * wy - vy * wx;
    if (Math.abs(det) < 1e-9) return null;
    return {
      u: (rx * wy - ry * wx) / det,
      v: (vx * ry - vy * rx) / det,
    };
  }

  function _overlayLatLngBounds(corners) {
    if (!_cornersValid(corners) || typeof L === 'undefined') return null;
    const br = [
      corners.tr[0] + corners.bl[0] - corners.tl[0],
      corners.tr[1] + corners.bl[1] - corners.tl[1],
    ];
    return L.latLngBounds([corners.tl, corners.tr, corners.bl, br]);
  }

  // -------------------------------------------------------------------------
  // Map Layer Syncing (Lazy Image Loading — only instantiated when active)
  // -------------------------------------------------------------------------
  function _getEffectiveCorners(ov) {
    if (calState && Number(calState.overlayId) === Number(ov.id)) {
      return calState.draftCorners;
    }
    if (_cornersValid(ov.corners)) return ov.corners;
    const mainMap = registeredMaps['m-map-canvas'];
    return computeDefaultViewportCorners(mainMap, 1200, 900);
  }

  function _overlayInTimelineWindow(ov) {
    if (!window.TW.state.syncMapToTimeline || !window.TW.state.timelineWindowJdn) return true;
    if (ov.map_date_jdn === null || ov.map_date_jdn === undefined) return true;
    const win = window.TW.state.timelineWindowJdn;
    const jdn = Number(ov.map_date_jdn);
    return jdn >= win.startJdn && jdn <= win.endJdn;
  }

  function _syncMapLayers(elementId) {
    const map = registeredMaps[elementId];
    const layerMap = mapLayers[elementId];
    const Cls = _getOverlayClass();
    if (!map || !layerMap || !Cls) return;

    const byId = new Map(overlays.map(o => [Number(o.id), o]));

    // Remove deactivated, deleted, or out-of-window layers
    Array.from(layerMap.entries()).forEach(([id, layer]) => {
      const ov = byId.get(id);
      if (!activeIds.has(id) || !ov || !_overlayInTimelineWindow(ov)) {
        map.removeLayer(layer);
        layerMap.delete(id);
      }
    });

    // Add or update active layers
    activeIds.forEach(id => {
      const ov = byId.get(id);
      if (!ov || !ov.image_url || !_overlayInTimelineWindow(ov)) return;
      const corners = _getEffectiveCorners(ov);
      const op = opacities[id] ?? ov.default_opacity ?? 0.75;
      const z = zOrders[id] ?? ov.z_order ?? 0;

      let layer = layerMap.get(id);
      if (!layer) {
        layer = new Cls(ov.image_url, corners.tl, corners.tr, corners.bl, {
          opacity: op,
          zIndex: z,
        });
        layer.addTo(map);
        layerMap.set(id, layer);
      } else {
        layer.setUrl(ov.image_url);
        layer.setCorners(corners.tl, corners.tr, corners.bl);
        layer.setOpacity(op);
        layer.setZIndex(z);
      }
    });
  }

  function syncAllMaps() {
    _syncMapLayers('m-map-canvas');
    _syncMapLayers('m-split-map-canvas');
  }

  function onMapRendered(elementId, leafletMap) {
    if (elementId !== 'm-map-canvas' && elementId !== 'm-split-map-canvas') return;
    registeredMaps[elementId] = leafletMap;
    _syncMapLayers(elementId);
    _wirePanelUI();
    _renderPanel();
    _renderCompareStrip();
  }

  // -------------------------------------------------------------------------
  // Data Fetching & Deterministic Year -> Title Sorting
  // -------------------------------------------------------------------------
  function _sortOverlays() {
    const parseIso = window.TW.utils?.parseHistoricalIso;
    overlays.sort((a, b) => {
      const aDate = a.map_date ? String(a.map_date) : '';
      const bDate = b.map_date ? String(b.map_date) : '';
      const aParsed = aDate && parseIso ? parseIso(aDate) : null;
      const bParsed = bDate && parseIso ? parseIso(bDate) : null;
      const aMissing = !aParsed;
      const bMissing = !bParsed;
      if (aMissing !== bMissing) return aMissing ? 1 : -1;
      if (aParsed && bParsed && aParsed.year !== bParsed.year) {
        return aParsed.year - bParsed.year;
      }
      const titleCmp = String(a.title || '').localeCompare(String(b.title || ''), undefined, {
        numeric: true,
        sensitivity: 'base',
      });
      if (titleCmp !== 0) return titleCmp;
      if (aParsed && bParsed) {
        const mdA = aParsed.month * 100 + aParsed.day;
        const mdB = bParsed.month * 100 + bParsed.day;
        if (mdA !== mdB) return mdA - mdB;
      }
      return Number(a.id || 0) - Number(b.id || 0);
    });
  }

  async function loadForActiveTimelines() {
    const url = window.TIMEWRIT_CONFIG?.urls?.mapOverlays;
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
      overlays = data.overlays || [];
      _sortOverlays();

      const validIds = new Set(overlays.map(o => Number(o.id)));
      Array.from(activeIds).forEach(id => {
        if (!validIds.has(id)) activeIds.delete(id);
      });
      if (calState && !validIds.has(Number(calState.overlayId))) {
        _teardownCalibration();
      }

      overlays.forEach(o => {
        const oid = Number(o.id);
        if (!(oid in opacities)) opacities[oid] = o.default_opacity ?? 0.75;
        if (!(oid in zOrders)) {
          zOrders[oid] = o.z_order ?? 0;
          if (zOrders[oid] > maxZ) maxZ = zOrders[oid];
        }
      });

      _wirePanelUI();
      _renderPanel();
      _renderCompareStrip();
      syncAllMaps();
      window.TW.mapMarkup?.syncVisibility();
      if (window.TW.state.activeView === 'snapshot') {
        window.TW.views?.refreshSnapshotMapBanner?.();
      }
    } catch (err) {
      console.error('Failed to load map overlays:', err);
    }
  }

  // -------------------------------------------------------------------------
  // Floating Historical Maps Panel & Quick-Compare Strip
  // -------------------------------------------------------------------------
  function _zoomToOverlay(id) {
    const ov = overlays.find(o => Number(o.id) === Number(id));
    if (!ov) return;
    const oid = Number(ov.id);
    if (!activeIds.has(oid)) {
      activeIds.add(oid);
      _renderPanel();
      _renderCompareStrip();
      syncAllMaps();
      window.TW.mapMarkup?.syncVisibility();
    }
    const map = registeredMaps['m-map-canvas'];
    if (map && _cornersValid(ov.corners)) {
      const bounds = _overlayLatLngBounds(ov.corners);
      if (bounds) map.fitBounds(bounds, { padding: [36, 36], maxZoom: 19 });
    }
  }

  function _bringToFront(id) {
    const oid = Number(id);
    zOrders[oid] = ++maxZ;
    syncAllMaps();
    window.TW.editor?.showToast('Moved map overlay to front of stack.');
  }

  function _buildDrawerTree(items) {
    const root = {
      name: '',
      path: '',
      children: new Map(),
      items: [],
      totalCount: 0,
      activeCount: 0,
      allIds: [],
      editableIds: [],
    };
    const unfiled = [];

    items.forEach(ov => {
      const norm = _normalizeFolderPath(ov.folder_path);
      if (!norm) {
        unfiled.push(ov);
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
            activeCount: 0,
            allIds: [],
            editableIds: [],
          });
        }
        node = node.children.get(part);
      });
      node.items.push(ov);
    });

    function finalize(node) {
      let total = node.items.length;
      let active = 0;
      const allIds = [];
      const editableIds = [];

      node.items.forEach(ov => {
        const oid = Number(ov.id);
        allIds.push(oid);
        if (ov.can_edit) editableIds.push(oid);
        if (activeIds.has(oid)) active += 1;
      });

      const sortedChildren = Array.from(node.children.values()).sort((a, b) =>
        a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' })
      );
      sortedChildren.forEach(child => {
        finalize(child);
        total += child.totalCount;
        active += child.activeCount;
        allIds.push(...child.allIds);
        editableIds.push(...child.editableIds);
      });

      node.sortedChildren = sortedChildren;
      node.totalCount = total;
      node.activeCount = active;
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

  function _getOverlaysForStrip(windowOverlays) {
    if (!windowOverlays.length) return { items: [], contextLabel: '' };
    const hasFolders = overlays.some(ov => Boolean(_normalizeFolderPath(ov.folder_path)));

    if (activeIds.size > 0) {
      const activeInWin = windowOverlays.filter(ov => activeIds.has(Number(ov.id)));
      const folderSet = new Set(activeInWin.map(ov => _normalizeFolderPath(ov.folder_path)));
      if (folderSet.size === 1) {
        const fp = Array.from(folderSet)[0];
        if (fp) {
          return {
            items: windowOverlays.filter(ov => _normalizeFolderPath(ov.folder_path) === fp),
            contextLabel: fp,
          };
        }
      }
      if (hasFolders || windowOverlays.length > 8) {
        return { items: activeInWin, contextLabel: 'Active' };
      }
      return { items: windowOverlays, contextLabel: '' };
    }

    if (activeDrawerPath) {
      const drawerItems = activeDrawerPath === '__unfiled__'
        ? windowOverlays.filter(ov => !_normalizeFolderPath(ov.folder_path))
        : windowOverlays.filter(ov => {
            const fp = _normalizeFolderPath(ov.folder_path);
            return fp === activeDrawerPath || fp.startsWith(`${activeDrawerPath}/`);
          });
      if (drawerItems.length >= 2) {
        return {
          items: drawerItems,
          contextLabel: activeDrawerPath === '__unfiled__' ? 'Unfiled' : activeDrawerPath,
        };
      }
    }

    if (hasFolders || windowOverlays.length > 8) {
      return { items: [], contextLabel: '' };
    }
    return { items: windowOverlays, contextLabel: '' };
  }

  function _renderCompareStrip() {
    const strip = document.getElementById('m-overlays-strip');
    if (!strip) return;
    const windowOverlays = overlays.filter(_overlayInTimelineWindow);
    const { items: stripOverlays, contextLabel } = _getOverlaysForStrip(windowOverlays);
    if (stripOverlays.length < 2 || calState) {
      strip.classList.add('hidden');
      strip.innerHTML = '';
      return;
    }

    const { escapeHtml, formatDate } = window.TW.utils;
    const allOff = activeIds.size === 0;
    const ctxChip = contextLabel
      ? `<span class="tw-strip-context" title="Current drawer">${escapeHtml(contextLabel)}</span>`
      : '';
    const pills = [
      ctxChip,
      `<button type="button" class="tw-strip-btn ${allOff ? 'active' : ''}" data-strip-id="none">Base Only</button>`,
      ...stripOverlays.map(ov => {
        const oid = Number(ov.id);
        const dateStr = ov.map_date ? formatDate(ov.map_date, 'exact', ov.map_date_granularity || 'year') : (ov.map_date_label || '');
        const label = dateStr
          ? `${dateStr} · ${ov.title}`
          : ov.title;
        const shortLabel = label.length > 28 ? `${label.slice(0, 26)}…` : label;
        const isSoloActive = activeIds.has(oid) && activeIds.size === 1;
        return `<button type="button" class="tw-strip-btn ${isSoloActive ? 'active' : ''}" data-strip-id="${oid}" title="${escapeHtml(label)}">${escapeHtml(shortLabel)}</button>`;
      }),
    ].filter(Boolean);

    strip.innerHTML = pills.join('');
    strip.classList.remove('hidden');
  }

  async function _moveOverlaysToFolder(overlayIds, rawFolderPath) {
    const ids = (overlayIds || []).map(Number).filter(n => Number.isFinite(n) && n > 0);
    if (!ids.length) {
      window.TW.editor?.showToast('Select at least one map to move.', true);
      return false;
    }
    const moveUrl = window.TIMEWRIT_CONFIG?.urls?.moveMapOverlays || '/api/map-overlays/move/';
    const folderPath = _normalizeFolderPath(rawFolderPath);

    try {
      const resp = await fetch(moveUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': window.TW.utils.getCsrfToken(),
        },
        body: JSON.stringify({ overlay_ids: ids, folder_path: folderPath }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Could not move map overlays');

      const updatedById = new Map((data.overlays || []).map(o => [Number(o.id), o]));
      overlays = overlays.map(o => updatedById.get(Number(o.id)) || o);
      _sortOverlays();

      if (folderPath) _openAncestors(folderPath);
      else activeDrawerPath = '__unfiled__';

      quickMoveOverlayId = null;
      selectedMoveIds.clear();
      bulkSelectMode = false;
      _saveDrawerState();
      _renderPanel();
      _renderCompareStrip();

      const label = folderPath || 'Unfiled';
      window.TW.editor?.showToast(`Moved ${ids.length} map${ids.length === 1 ? '' : 's'} to "${label}".`);
      return true;
    } catch (err) {
      window.TW.editor?.showToast(err.message || 'Move failed', true);
      return false;
    }
  }

  function _renderOverlayRowHtml(ov, folderChoices) {
    const { escapeHtml, formatDate } = window.TW.utils;
    const oid = Number(ov.id);
    const checked = activeIds.has(oid);
    const selectedForMove = selectedMoveIds.has(oid);
    const opPct = Math.round((opacities[oid] ?? ov.default_opacity ?? 0.75) * 100);
    const dateStr = ov.map_date ? formatDate(ov.map_date, 'exact', ov.map_date_granularity || 'year') : (ov.map_date_label || '');
    const yearBadge = dateStr ? `<span class="tw-ov-year">${escapeHtml(dateStr)}</span>` : '';
    const sketchBadge = ov.map_type === 'sketch' ? `<span class="tw-ov-sketch">Sketch</span>` : '';
    const privIcon = ov.is_private
      ? `<i class="fa-solid fa-lock" title="Private overlay" style="font-size:10px;color:var(--rose);"></i>`
      : '';
    const srcLink = ov.source_id
      ? `<a href="/sources/${ov.source_id}/" target="_blank" rel="noopener" class="tw-ov-src-link" title="${escapeHtml(ov.source_title)}"><i class="fa-solid fa-book-open"></i> ${escapeHtml(ov.source_title)}</a>`
      : '';

    const showQuickMove = quickMoveOverlayId === oid && ov.can_edit;
    const quickChips = showQuickMove
      ? folderChoices
          .filter(p => p !== _normalizeFolderPath(ov.folder_path))
          .slice(0, 6)
          .map(p => `<button type="button" class="tw-ov-qm-chip" data-qm-chip="${oid}" data-qm-path="${escapeHtml(p)}">${escapeHtml(p)}</button>`)
          .join('')
      : '';

    return `
      <div class="tw-ov-item ${checked ? 'active' : ''}" data-ov-id="${oid}">
        <div class="tw-ov-row">
          ${bulkSelectMode && ov.can_edit ? `
            <input type="checkbox" class="tw-ov-select-cb m-ov-select-cb" data-ov-select="${oid}" ${selectedForMove ? 'checked' : ''} title="Select for bulk move">
          ` : ''}
          <label class="tw-ov-check">
            <input type="checkbox" class="m-ov-toggle-cb" data-ov-toggle="${oid}" ${checked ? 'checked' : ''}>
            <span class="tw-ov-title-wrap">
              ${yearBadge}
              <span class="tw-ov-title" title="${escapeHtml(ov.title)}">${escapeHtml(ov.title)}</span>
              ${sketchBadge}
              ${privIcon}
            </span>
          </label>
          <div class="tw-ov-actions">
            <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-ov-act" data-ov-focus="${oid}" title="Focus / Zoom to Map"><i class="fa-solid fa-crosshairs"></i></button>
            <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-ov-act" data-ov-front="${oid}" title="Bring to Front"><i class="fa-solid fa-arrow-up-from-bracket"></i></button>
            ${ov.can_edit ? `
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-ov-act" data-ov-move="${oid}" title="Move to Drawer / Folder"><i class="fa-solid fa-folder-open"></i></button>
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-ov-act" data-ov-calibrate="${oid}" title="Calibrate Alignment on Map"><i class="fa-solid fa-compass-drafting"></i></button>
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-ov-act" data-ov-edit="${oid}" title="Edit Details / Replace Image"><i class="fa-solid fa-pen"></i></button>
            ` : ''}
          </div>
        </div>
        ${showQuickMove ? `
          <div class="tw-ov-quickmove" data-qm-wrap="${oid}">
            <div class="tw-ov-bulk-row">
              <input type="text" class="tw-input m-ov-quickmove-input" data-qm-input="${oid}" list="m-ov-folder-list" value="${escapeHtml(ov.folder_path || '')}" placeholder="e.g. Bisbee/1902 (blank = Unfiled)" style="flex:1;padding:3px 7px;font-size:11px;" autocomplete="off">
              <button type="button" class="tw-btn tw-btn-primary" data-qm-submit="${oid}" style="padding:3px 8px;font-size:11px;">Move</button>
              <button type="button" class="tw-btn tw-btn-ghost" data-qm-cancel="${oid}" style="padding:3px 6px;font-size:11px;">Cancel</button>
            </div>
            ${quickChips ? `<div class="tw-ov-quickmove-chips">${quickChips}</div>` : ''}
          </div>
        ` : ''}
        ${checked ? `
          <div class="tw-ov-details">
            <div class="tw-ov-slider-row">
              <i class="fa-solid fa-droplet" style="font-size:10px;color:var(--text-muted);"></i>
              <input type="range" class="m-ov-opacity-slider" data-ov-opacity="${oid}" min="5" max="100" value="${opPct}" style="flex:1;accent-color:var(--accent);">
              <span class="tw-cal-mono" style="min-width:34px;text-align:right;">${opPct}%</span>
            </div>
            ${srcLink}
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
      node.editableIds.every(id => selectedMoveIds.has(id));
    const allActive = node.totalCount > 0 && node.activeCount >= node.totalCount;
    const visLabel = allActive ? 'Hide all' : 'Show all';

    const childrenHtml = isOpen
      ? [
          ...node.sortedChildren.map(child => _renderDrawerNodeHtml(child, depth + 1, forceOpen, folderChoices)),
          ...node.items.map(ov => _renderOverlayRowHtml(ov, folderChoices)),
        ].join('')
      : '';

    return `
      <div class="tw-ov-drawer ${isOpen ? 'open' : ''} ${isCurrent ? 'current' : ''}" data-drawer-path="${escapeHtml(node.path)}">
        <div class="tw-ov-drawer-header">
          ${bulkSelectMode && node.editableIds.length ? `
            <input type="checkbox" class="tw-ov-select-cb" data-drawer-select="${escapeHtml(node.path)}" ${allEditableSelected ? 'checked' : ''} title="Select all in drawer">
          ` : ''}
          <button type="button" class="tw-ov-drawer-toggle" data-drawer-toggle="${escapeHtml(node.path)}">
            <i class="fa-solid fa-chevron-${isOpen ? 'down' : 'right'} tw-ov-drawer-chevron"></i>
            <i class="fa-solid fa-folder${isOpen ? '-open' : ''}" style="color:var(--accent);font-size:11.5px;"></i>
            <span class="tw-ov-drawer-name" title="${escapeHtml(node.path)}">${escapeHtml(node.name)}</span>
            <span class="tw-ov-drawer-count">${node.totalCount}</span>
          </button>
          <button type="button" class="tw-btn tw-btn-ghost tw-ov-drawer-vis-btn ${allActive ? 'active' : ''}" data-drawer-vis="${escapeHtml(node.path)}" title="${visLabel} overlays in this drawer">
            ${visLabel}
          </button>
        </div>
        ${isOpen ? `<div class="tw-ov-drawer-body">${childrenHtml}</div>` : ''}
      </div>`;
  }

  function _updateBulkBarUI() {
    const selectBtn = document.getElementById('m-overlays-select-btn');
    const bulkBar = document.getElementById('m-overlays-bulk-bar');
    const bulkCount = document.getElementById('m-overlays-bulk-count');
    const hasEditable = overlays.some(o => Boolean(o.can_edit));

    if (selectBtn) {
      selectBtn.classList.toggle('hidden', !hasEditable);
      selectBtn.classList.toggle('active', bulkSelectMode);
    }
    if (bulkBar) {
      bulkBar.classList.toggle('hidden', !bulkSelectMode || !hasEditable);
    }
    if (bulkCount) {
      bulkCount.textContent = `${selectedMoveIds.size} selected`;
    }
  }

  function _renderPanel() {
    const wrap = document.getElementById('m-overlays-wrap');
    const countEl = document.getElementById('m-overlays-count');
    const listEl = document.getElementById('m-overlays-list');
    const searchWrap = document.getElementById('m-overlays-search-wrap');
    const searchInp = document.getElementById('m-overlays-search');
    if (!wrap || !listEl) return;

    const canEditTools = Boolean(window.TIMEWRIT_CONFIG?.canEditWorkspace || window.TIMEWRIT_CONFIG?.isStaff);
    if (!overlays.length && !canEditTools) {
      wrap.classList.add('hidden');
      return;
    }
    wrap.classList.remove('hidden');

    _populateFolderDatalist();
    _updateBulkBarUI();

    if (countEl) {
      countEl.textContent = activeIds.size
        ? `${activeIds.size}/${overlays.length}`
        : String(overlays.length);
    }

    if (searchWrap) {
      const showSearch = overlays.length >= 6;
      searchWrap.classList.toggle('hidden', !showSearch);
      if (!showSearch && overlayFilterText) {
        overlayFilterText = '';
        if (searchInp) searchInp.value = '';
      }
    }

    if (!overlays.length) {
      listEl.innerHTML = `<div style="padding:14px;font-size:12px;color:var(--text-muted);line-height:1.45;">
        No historical map overlays for the selected timeline yet.${canEditTools ? ' Click <strong>Add Map</strong> to upload &amp; crop a Sanborn sheet or sketch.' : ''}
      </div>`;
      return;
    }

    const { escapeHtml, formatDate } = window.TW.utils;
    const q = overlayFilterText.trim().toLowerCase();
    const inWinOverlays = overlays.filter(_overlayInTimelineWindow);
    const visibleOverlays = q
      ? inWinOverlays.filter(ov => {
          const dateStr = ov.map_date ? formatDate(ov.map_date, 'exact', ov.map_date_granularity || 'year') : (ov.map_date_label || '');
          const hay = `${ov.folder_path || ''} ${ov.title || ''} ${dateStr} ${ov.map_date || ''}`.toLowerCase();
          return hay.includes(q);
        })
      : inWinOverlays;

    if (!visibleOverlays.length) {
      listEl.innerHTML = `<div style="padding:14px;font-size:12px;color:var(--text-muted);font-style:italic;">No maps matching "${escapeHtml(overlayFilterText.trim())}".</div>`;
      return;
    }

    const folderChoices = _getAllFolderPaths();
    const { root, unfiled } = _buildDrawerTree(visibleOverlays);
    const hasFolders = root.sortedChildren.length > 0;
    const prevScrollTop = listEl.scrollTop;

    if (!hasFolders) {
      listEl.innerHTML = unfiled.map(ov => _renderOverlayRowHtml(ov, folderChoices)).join('');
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
        activeCount: unfiled.filter(ov => activeIds.has(Number(ov.id))).length,
        allIds: unfiled.map(ov => Number(ov.id)),
        editableIds: unfiled.filter(ov => ov.can_edit).map(ov => Number(ov.id)),
      };
      parts.push(_renderDrawerNodeHtml(unfiledNode, 0, forceOpen, folderChoices));
    }
    listEl.innerHTML = parts.join('');
    listEl.scrollTop = prevScrollTop;
  }

  function _wirePanelUI() {
    if (panelWired) return;
    panelWired = true;

    const toggleBtn = document.getElementById('m-overlays-toggle');
    const panel = document.getElementById('m-overlays-panel');
    const addBtn = document.getElementById('m-overlays-add-btn');
    const selectBtn = document.getElementById('m-overlays-select-btn');
    const bulkFolderInp = document.getElementById('m-overlays-bulk-folder');
    const bulkMoveBtn = document.getElementById('m-overlays-bulk-move-btn');
    const bulkClearBtn = document.getElementById('m-overlays-bulk-clear-btn');
    const searchInp = document.getElementById('m-overlays-search');
    const listEl = document.getElementById('m-overlays-list');
    const stripEl = document.getElementById('m-overlays-strip');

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
      document.getElementById('m-markup-panel')?.classList.add('hidden');
      panel?.classList.toggle('hidden');
    });

    addBtn?.addEventListener('click', () => {
      panel?.classList.add('hidden');
      openCreateModal();
    });

    selectBtn?.addEventListener('click', () => {
      bulkSelectMode = !bulkSelectMode;
      if (!bulkSelectMode) selectedMoveIds.clear();
      _renderPanel();
    });

    bulkClearBtn?.addEventListener('click', () => {
      bulkSelectMode = false;
      selectedMoveIds.clear();
      _renderPanel();
    });

    bulkMoveBtn?.addEventListener('click', () => {
      _moveOverlaysToFolder(Array.from(selectedMoveIds), bulkFolderInp?.value || '');
    });

    bulkFolderInp?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        _moveOverlaysToFolder(Array.from(selectedMoveIds), bulkFolderInp.value || '');
      }
    });

    searchInp?.addEventListener('input', () => {
      overlayFilterText = searchInp.value || '';
      _renderPanel();
    });

    listEl?.addEventListener('change', (e) => {
      const drawerSelCb = e.target.closest('[data-drawer-select]');
      if (drawerSelCb) {
        const dPath = drawerSelCb.dataset.drawerSelect;
        const inWin = overlays.filter(_overlayInTimelineWindow);
        const { root, unfiled } = _buildDrawerTree(inWin);
        let ids = [];
        if (dPath === '__unfiled__') {
          ids = unfiled.filter(ov => ov.can_edit).map(ov => Number(ov.id));
        } else {
          const node = _findDrawerNode(root, dPath);
          if (node) ids = node.editableIds;
        }
        ids.forEach(id => {
          if (drawerSelCb.checked) selectedMoveIds.add(id);
          else selectedMoveIds.delete(id);
        });
        _renderPanel();
        return;
      }

      const selCb = e.target.closest('.m-ov-select-cb');
      if (selCb) {
        const oid = Number(selCb.dataset.ovSelect);
        if (selCb.checked) selectedMoveIds.add(oid);
        else selectedMoveIds.delete(oid);
        _updateBulkBarUI();
        return;
      }

      const cb = e.target.closest('.m-ov-toggle-cb');
      if (cb) {
        const oid = Number(cb.dataset.ovToggle);
        if (cb.checked) activeIds.add(oid);
        else {
          activeIds.delete(oid);
          if (calState && Number(calState.overlayId) === oid) {
            cancelCalibration();
          }
        }
        _renderPanel();
        _renderCompareStrip();
        syncAllMaps();
        window.TW.mapMarkup?.syncVisibility();
      }
    });

    listEl?.addEventListener('input', (e) => {
      const slider = e.target.closest('.m-ov-opacity-slider');
      if (!slider) return;
      const oid = Number(slider.dataset.ovOpacity);
      const val = Math.max(0.05, Math.min(1, Number(slider.value) / 100));
      opacities[oid] = val;
      const readout = slider.nextElementSibling;
      if (readout) readout.textContent = `${Math.round(val * 100)}%`;
      ['m-map-canvas', 'm-split-map-canvas'].forEach(eid => {
        const layer = mapLayers[eid]?.get(oid);
        if (layer) layer.setOpacity(val);
      });
      if (calState && Number(calState.overlayId) === oid) {
        const calSlider = document.getElementById('m-cal-opacity');
        const calVal = document.getElementById('m-cal-opacity-val');
        if (calSlider) calSlider.value = String(Math.round(val * 100));
        if (calVal) calVal.textContent = `${Math.round(val * 100)}%`;
      }
    });

    listEl?.addEventListener('keydown', (e) => {
      const qmInput = e.target.closest('.m-ov-quickmove-input');
      if (qmInput && e.key === 'Enter') {
        e.preventDefault();
        const oid = Number(qmInput.dataset.qmInput);
        _moveOverlaysToFolder([oid], qmInput.value || '');
      } else if (qmInput && e.key === 'Escape') {
        e.preventDefault();
        quickMoveOverlayId = null;
        _renderPanel();
      }
    });

    listEl?.addEventListener('click', (e) => {
      const drawerVisBtn = e.target.closest('[data-drawer-vis]');
      if (drawerVisBtn) {
        e.stopPropagation();
        const dPath = drawerVisBtn.dataset.drawerVis;
        const inWin = overlays.filter(_overlayInTimelineWindow);
        const { root, unfiled } = _buildDrawerTree(inWin);
        let ids = [];
        if (dPath === '__unfiled__') {
          ids = unfiled.map(ov => Number(ov.id));
        } else {
          const node = _findDrawerNode(root, dPath);
          if (node) ids = node.allIds;
        }
        if (ids.length) {
          const allActive = ids.every(id => activeIds.has(id));
          if (allActive) {
            ids.forEach(id => {
              activeIds.delete(id);
              if (calState && Number(calState.overlayId) === id) {
                cancelCalibration();
              }
            });
          } else {
            ids.forEach(id => activeIds.add(id));
          }
          activeDrawerPath = dPath;
          _saveDrawerState();
          _renderPanel();
          _renderCompareStrip();
          syncAllMaps();
          window.TW.mapMarkup?.syncVisibility();
        }
        return;
      }

      const drawerToggle = e.target.closest('[data-drawer-toggle]');
      if (drawerToggle) {
        const dPath = drawerToggle.dataset.drawerToggle;
        if (openDrawers.has(dPath)) {
          openDrawers.delete(dPath);
          if (activeDrawerPath === dPath) activeDrawerPath = '';
        } else {
          openDrawers.add(dPath);
          activeDrawerPath = dPath;
        }
        _saveDrawerState();
        _renderPanel();
        _renderCompareStrip();
        return;
      }

      const qmChip = e.target.closest('[data-qm-chip]');
      if (qmChip) {
        const oid = Number(qmChip.dataset.qmChip);
        const targetPath = qmChip.dataset.qmPath || '';
        _moveOverlaysToFolder([oid], targetPath);
        return;
      }

      const qmSubmit = e.target.closest('[data-qm-submit]');
      if (qmSubmit) {
        const oid = Number(qmSubmit.dataset.qmSubmit);
        const inp = listEl.querySelector(`.m-ov-quickmove-input[data-qm-input="${oid}"]`);
        _moveOverlaysToFolder([oid], inp?.value || '');
        return;
      }

      const qmCancel = e.target.closest('[data-qm-cancel]');
      if (qmCancel) {
        quickMoveOverlayId = null;
        _renderPanel();
        return;
      }

      const moveBtn = e.target.closest('[data-ov-move]');
      if (moveBtn) {
        const oid = Number(moveBtn.dataset.ovMove);
        quickMoveOverlayId = quickMoveOverlayId === oid ? null : oid;
        _renderPanel();
        if (quickMoveOverlayId !== null) {
          const inp = listEl.querySelector(`.m-ov-quickmove-input[data-qm-input="${oid}"]`);
          inp?.focus();
          inp?.select();
        }
        return;
      }

      const focusBtn = e.target.closest('[data-ov-focus]');
      if (focusBtn) {
        _zoomToOverlay(Number(focusBtn.dataset.ovFocus));
        return;
      }
      const frontBtn = e.target.closest('[data-ov-front]');
      if (frontBtn) {
        _bringToFront(Number(frontBtn.dataset.ovFront));
        return;
      }
      const calBtn = e.target.closest('[data-ov-calibrate]');
      if (calBtn) {
        panel?.classList.add('hidden');
        startCalibration(Number(calBtn.dataset.ovCalibrate));
        return;
      }
      const editBtn = e.target.closest('[data-ov-edit]');
      if (editBtn) {
        panel?.classList.add('hidden');
        openEditModal(Number(editBtn.dataset.ovEdit));
      }
    });

    stripEl?.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-strip-id]');
      if (!btn) return;
      const target = btn.dataset.stripId;
      activeIds.clear();
      if (target !== 'none') {
        const oid = Number(target);
        activeIds.add(oid);
        const ov = overlays.find(o => Number(o.id) === oid);
        const map = registeredMaps['m-map-canvas'];
        if (map && ov && _cornersValid(ov.corners)) {
          const ovBounds = _overlayLatLngBounds(ov.corners);
          if (ovBounds && !map.getBounds().intersects(ovBounds)) {
            map.fitBounds(ovBounds, { padding: [36, 36], maxZoom: 19 });
          }
        }
      }
      _renderPanel();
      _renderCompareStrip();
      syncAllMaps();
      window.TW.mapMarkup?.syncVisibility();
    });
  }

  // -------------------------------------------------------------------------
  // Add / Edit Modal + Client-Side Cropper (Cropper.js)
  // -------------------------------------------------------------------------
  function _destroyCropper() {
    if (cropperInstance) {
      try { cropperInstance.destroy(); } catch { /* ignore */ }
      cropperInstance = null;
    }
    if (cropObjectUrl) {
      URL.revokeObjectURL(cropObjectUrl);
      cropObjectUrl = null;
    }
    cropBaseRot90 = 0;
    cropStraightenDeg = 0;
    currentFileMime = '';
  }

  function _resetCropStageUI(existingImageUrl = '') {
    const emptyEl = document.getElementById('m-ov-crop-empty');
    const existingEl = document.getElementById('m-ov-existing-preview');
    const cropBox = document.getElementById('m-ov-crop-box');
    const cropImg = document.getElementById('m-ov-crop-img');
    const toolsEl = document.getElementById('m-ov-crop-tools');
    const dimsEl = document.getElementById('m-ov-crop-dims');
    const straightInp = document.getElementById('m-ov-straighten');
    const straightVal = document.getElementById('m-ov-straighten-val');

    _destroyCropper();
    cropBox?.classList.add('hidden');
    if (cropImg) {
      cropImg.classList.add('hidden');
      cropImg.removeAttribute('src');
    }
    toolsEl?.classList.add('hidden');
    if (dimsEl) dimsEl.textContent = '';
    if (straightInp) straightInp.value = '0';
    if (straightVal) straightVal.textContent = '0.0°';

    if (existingImageUrl && existingEl) {
      existingEl.src = existingImageUrl;
      existingEl.classList.remove('hidden');
      emptyEl?.classList.add('hidden');
    } else {
      existingEl?.classList.add('hidden');
      existingEl?.removeAttribute('src');
      emptyEl?.classList.remove('hidden');
    }
  }

  function _loadFileIntoCropper(file) {
    const emptyEl = document.getElementById('m-ov-crop-empty');
    const existingEl = document.getElementById('m-ov-existing-preview');
    const cropBox = document.getElementById('m-ov-crop-box');
    const cropImg = document.getElementById('m-ov-crop-img');
    const toolsEl = document.getElementById('m-ov-crop-tools');
    const dimsEl = document.getElementById('m-ov-crop-dims');
    const straightInp = document.getElementById('m-ov-straighten');
    const straightVal = document.getElementById('m-ov-straighten-val');
    if (!cropImg || !file) return;

    _destroyCropper();
    currentFileMime = file.type || '';
    if (straightInp) straightInp.value = '0';
    if (straightVal) straightVal.textContent = '0.0°';

    emptyEl?.classList.add('hidden');
    existingEl?.classList.add('hidden');
    cropBox?.classList.remove('hidden');
    cropImg.classList.remove('hidden');
    toolsEl?.classList.remove('hidden');

    cropObjectUrl = URL.createObjectURL(file);
    cropImg.onload = () => {
      if (typeof Cropper === 'undefined') {
        if (dimsEl) dimsEl.textContent = `Original: ${cropImg.naturalWidth} × ${cropImg.naturalHeight} px`;
        return;
      }
      cropperInstance = new Cropper(cropImg, {
        viewMode: 1,
        autoCropArea: 0.98,
        responsive: true,
        background: false,
        rotatable: true,
        scalable: false,
        zoomable: true,
        crop: (event) => {
          if (!dimsEl) return;
          const cw = Math.max(1, Math.round(event.detail.width || 0));
          const ch = Math.max(1, Math.round(event.detail.height || 0));
          const capped = Math.max(cw, ch) > 4096 ? ' (scaled to ≤4096px max)' : '';
          dimsEl.textContent = `Output: ${cw} × ${ch} px${capped}`;
        },
      });
    };
    cropImg.src = cropObjectUrl;
  }

  function closeModal() {
    const modal = document.getElementById('m-overlay-modal');
    if (modal) modal.classList.add('hidden');
    _destroyCropper();
    editingOverlayId = null;
  }

  async function _openModal(overlayObj = null) {
    const modal = document.getElementById('m-overlay-modal');
    if (!modal) return;
    _wireModal();

    if (typeof L !== 'undefined' && !registeredMaps['m-map-canvas'] && window.TW.views?.renderMap) {
      window.TW.views.renderMap();
    }

    let opts = { timelines: [], sources: [] };
    try {
      opts = await window.TW.editor.loadEditorOptions();
    } catch (err) {
      window.TW.editor?.showToast(err.message, true);
      return;
    }

    editingOverlayId = overlayObj ? Number(overlayObj.id) : null;
    const isNew = !editingOverlayId;

    const titleHead = document.getElementById('m-ov-modal-title');
    const fileLabel = document.getElementById('m-ov-file-label');
    const fileInp = document.getElementById('m-ov-file');
    const errEl = document.getElementById('m-ov-error');
    const delBtn = document.getElementById('m-ov-delete');
    const subBtn = document.getElementById('m-ov-submit');

    if (titleHead) {
      titleHead.innerHTML = isNew
        ? '<i class="fa-solid fa-map" style="color:var(--accent);margin-right:8px;"></i>Add Historical Map Overlay'
        : '<i class="fa-solid fa-pen" style="color:var(--accent);margin-right:8px;"></i>Edit Historical Map Overlay';
    }
    if (fileLabel) {
      fileLabel.textContent = isNew
        ? 'Map Image File (JPG, PNG, WebP) *'
        : 'Replace Map Image (Optional — leave empty to keep current)';
    }
    if (fileInp) fileInp.value = '';
    errEl?.classList.add('hidden');
    delBtn?.classList.toggle('hidden', isNew);
    if (subBtn) {
      subBtn.disabled = false;
      subBtn.innerHTML = isNew
        ? '<i class="fa-solid fa-crop-simple"></i> Crop &amp; Place on Map'
        : '<i class="fa-solid fa-check"></i> Save Changes';
    }

    const activeTls = window.TW.api.getSelectedTimelines();
    const defaultTl = overlayObj ? overlayObj.timeline_id : (activeTls.length ? Number(activeTls[0]) : null);

    const tlSel = document.getElementById('m-ov-timeline');
    const srcSel = document.getElementById('m-ov-source');
    if (tlSel && window.TW.editor?.buildEntityOptionsHtml) {
      tlSel.innerHTML = window.TW.editor.buildEntityOptionsHtml(
        opts.timelines, defaultTl, '— No Timeline —', '+ Add New Timeline…'
      );
      tlSel.dataset.prevValue = tlSel.value || '';
      window.TW.editor.wireQuickCreateSelect(tlSel, 'timeline');
    }
    if (srcSel && window.TW.editor?.buildEntityOptionsHtml) {
      srcSel.innerHTML = window.TW.editor.buildEntityOptionsHtml(
        opts.sources, overlayObj?.source_id || null, '— None (Optional) —', '+ Add New Source…'
      );
      srcSel.dataset.prevValue = srcSel.value || '';
      window.TW.editor.wireQuickCreateSelect(srcSel, 'source');
    }

    _populateFolderDatalist();
    document.getElementById('m-ov-title').value = overlayObj ? (overlayObj.title || '') : '';
    const folderInp = document.getElementById('m-ov-folder');
    if (folderInp) folderInp.value = overlayObj ? (overlayObj.folder_path || '') : '';
    document.getElementById('m-ov-type').value = overlayObj ? (overlayObj.map_type || 'survey') : 'survey';
    document.getElementById('m-ov-desc').value = overlayObj ? (overlayObj.description || '') : '';
    document.getElementById('m-ov-private').checked = Boolean(overlayObj?.is_private);

    const dateInp = document.getElementById('m-ov-date');
    if (dateInp) {
      if (overlayObj && overlayObj.map_date) {
        const mIso = String(overlayObj.map_date);
        const p = window.TW.utils.parseHistoricalIso(mIso);
        if (p && overlayObj.map_date_granularity === 'year') {
          dateInp.value = p.year <= 0 ? `${1 - p.year} BCE` : String(p.year).padStart(4, '0');
        } else if (p && overlayObj.map_date_granularity === 'month') {
          dateInp.value = p.year <= 0
            ? `${1 - p.year}-${String(p.month).padStart(2, '0')} BCE`
            : `${String(p.year).padStart(4, '0')}-${String(p.month).padStart(2, '0')}`;
        } else {
          dateInp.value = overlayObj.map_date;
        }
      } else {
        dateInp.value = '';
      }
    }

    const opPct = Math.round(((overlayObj?.default_opacity ?? 0.75)) * 100);
    const opInp = document.getElementById('m-ov-opacity');
    const opVal = document.getElementById('m-ov-opacity-val');
    if (opInp) opInp.value = String(opPct);
    if (opVal) opVal.textContent = `${opPct}%`;

    _resetCropStageUI(overlayObj?.image_url || '');
    modal.classList.remove('hidden');
    document.getElementById('m-ov-title')?.focus();
  }

  function openCreateModal() {
    _openModal(null);
  }

  function openEditModal(overlayId) {
    const ov = overlays.find(o => Number(o.id) === Number(overlayId));
    if (ov) _openModal(ov);
  }

  function _exportCroppedBlob() {
    return new Promise((resolve, reject) => {
      const fileInp = document.getElementById('m-ov-file');
      const rawFile = fileInp?.files?.[0] || null;
      if (!rawFile) {
        resolve(null);
        return;
      }
      if (!cropperInstance) {
        resolve({ blob: rawFile, width: 1200, height: 900, filename: rawFile.name });
        return;
      }

      const canvas = cropperInstance.getCroppedCanvas({
        maxWidth: 4096,
        maxHeight: 4096,
        imageSmoothingEnabled: true,
        imageSmoothingQuality: 'high',
      });
      if (!canvas) {
        reject(new Error('Could not crop selected image.'));
        return;
      }

      const needsAlpha =
        currentFileMime === 'image/png' ||
        currentFileMime === 'image/webp' ||
        Math.abs(cropStraightenDeg) > 0.01;
      const outMime = needsAlpha ? 'image/png' : 'image/jpeg';
      const ext = needsAlpha ? 'png' : 'jpg';
      let baseName = (rawFile.name || 'map_overlay').replace(/\.[^.]+$/, '');
      if (baseName.length > 60) {
        baseName = `${baseName.slice(0, 32)}_${baseName.slice(-24)}`;
      }

      canvas.toBlob((blob) => {
        if (!blob) {
          reject(new Error('Failed to encode cropped map image.'));
          return;
        }
        resolve({
          blob,
          width: canvas.width,
          height: canvas.height,
          filename: `${baseName}_cropped.${ext}`,
        });
      }, outMime, 0.90);
    });
  }

  function _wireModal() {
    if (modalWired) return;
    modalWired = true;

    const modal = document.getElementById('m-overlay-modal');
    const form = document.getElementById('m-ov-form');
    const fileInp = document.getElementById('m-ov-file');
    const opInp = document.getElementById('m-ov-opacity');
    const opVal = document.getElementById('m-ov-opacity-val');
    const straightInp = document.getElementById('m-ov-straighten');
    const straightVal = document.getElementById('m-ov-straighten-val');
    const errEl = document.getElementById('m-ov-error');
    const subBtn = document.getElementById('m-ov-submit');
    const delBtn = document.getElementById('m-ov-delete');

    document.getElementById('m-ov-close')?.addEventListener('click', closeModal);
    document.getElementById('m-ov-cancel')?.addEventListener('click', closeModal);
    modal?.addEventListener('click', (e) => {
      if (e.target === modal) closeModal();
    });

    fileInp?.addEventListener('change', () => {
      const f = fileInp.files?.[0];
      if (!f) return;
      _loadFileIntoCropper(f);
      const titleInp = document.getElementById('m-ov-title');
      if (titleInp && !titleInp.value.trim()) {
        titleInp.value = f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
      }
    });

    opInp?.addEventListener('input', () => {
      if (opVal) opVal.textContent = `${opInp.value}%`;
    });

    const applyCropRotation = () => {
      if (straightVal) straightVal.textContent = `${cropStraightenDeg.toFixed(1)}°`;
      cropperInstance?.rotateTo(cropBaseRot90 + cropStraightenDeg);
    };

    document.getElementById('m-ov-rot-ccw')?.addEventListener('click', () => {
      cropBaseRot90 -= 90;
      applyCropRotation();
    });
    document.getElementById('m-ov-rot-cw')?.addEventListener('click', () => {
      cropBaseRot90 += 90;
      applyCropRotation();
    });
    straightInp?.addEventListener('input', () => {
      cropStraightenDeg = Number(straightInp.value) || 0;
      applyCropRotation();
    });
    document.getElementById('m-ov-straighten-zero')?.addEventListener('click', () => {
      cropStraightenDeg = 0;
      if (straightInp) straightInp.value = '0';
      applyCropRotation();
    });
    document.getElementById('m-ov-zoom-in')?.addEventListener('click', () => cropperInstance?.zoom(0.15));
    document.getElementById('m-ov-zoom-out')?.addEventListener('click', () => cropperInstance?.zoom(-0.15));
    document.getElementById('m-ov-crop-full')?.addEventListener('click', () => {
      if (!cropperInstance) return;
      cropBaseRot90 = 0;
      cropStraightenDeg = 0;
      if (straightInp) straightInp.value = '0';
      if (straightVal) straightVal.textContent = '0.0°';
      cropperInstance.reset();
      const canvasData = cropperInstance.getCanvasData();
      if (canvasData && canvasData.width && canvasData.height) {
        cropperInstance.setCropBoxData({
          left: canvasData.left,
          top: canvasData.top,
          width: canvasData.width,
          height: canvasData.height,
        });
      }
    });

    delBtn?.addEventListener('click', async () => {
      if (!editingOverlayId) return;
      if (!window.confirm('Delete this historical map overlay permanently?')) return;
      delBtn.disabled = true;
      try {
        const resp = await fetch(`/api/map-overlays/${editingOverlayId}/delete/`, {
          method: 'POST',
          headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Could not delete overlay');
        const deletedId = editingOverlayId;
        if (calState && Number(calState.overlayId) === deletedId) _teardownCalibration();
        activeIds.delete(deletedId);
        overlays = overlays.filter(o => Number(o.id) !== deletedId);
        closeModal();
        _renderPanel();
        _renderCompareStrip();
        syncAllMaps();
        window.TW.mapMarkup?.syncVisibility();
        window.TW.editor?.showToast('Historical map overlay deleted.');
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
      const saveUrl = window.TIMEWRIT_CONFIG?.urls?.saveMapOverlay;
      if (!saveUrl) return;

      const isNew = !editingOverlayId;
      const fileSelected = Boolean(fileInp?.files?.[0]);
      if (isNew && !fileSelected) {
        if (errEl) {
          errEl.textContent = 'Please select a map image file first.';
          errEl.classList.remove('hidden');
        }
        return;
      }

      if (subBtn) subBtn.disabled = true;
      try {
        const cropped = await _exportCroppedBlob();
        const payload = {
          title: document.getElementById('m-ov-title').value.trim(),
          folder_path: _normalizeFolderPath(document.getElementById('m-ov-folder')?.value || ''),
          timeline_id: document.getElementById('m-ov-timeline').value
            ? Number(document.getElementById('m-ov-timeline').value)
            : null,
          map_date: document.getElementById('m-ov-date').value.trim(),
          map_type: document.getElementById('m-ov-type').value,
          source_id: document.getElementById('m-ov-source').value
            ? Number(document.getElementById('m-ov-source').value)
            : null,
          default_opacity: Number(opInp?.value || 75) / 100,
          description: document.getElementById('m-ov-desc').value,
          is_private: Boolean(document.getElementById('m-ov-private').checked),
        };
        if (editingOverlayId) payload.id = editingOverlayId;

        const mainMap = registeredMaps['m-map-canvas'];
        if (isNew) {
          payload.corners = computeDefaultViewportCorners(
            mainMap,
            cropped?.width || 1200,
            cropped?.height || 900
          );
        } else if (cropped && !_cornersValid(overlays.find(o => Number(o.id) === editingOverlayId)?.corners)) {
          payload.corners = computeDefaultViewportCorners(mainMap, cropped.width, cropped.height);
        }

        let resp;
        if (cropped) {
          const fd = new FormData();
          fd.append('payload', JSON.stringify(payload));
          fd.append('image', cropped.blob, cropped.filename);
          resp = await fetch(saveUrl, {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: fd,
          });
        } else {
          resp = await fetch(saveUrl, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify(payload),
          });
        }

        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Could not save map overlay');
        const saved = data.overlay;
        const oid = Number(saved.id);

        const idx = overlays.findIndex(o => Number(o.id) === oid);
        if (idx >= 0) overlays[idx] = saved;
        else overlays.push(saved);
        _sortOverlays();

        opacities[oid] = saved.default_opacity ?? 0.75;
        if (saved.folder_path) _openAncestors(saved.folder_path);
        closeModal();
        _renderPanel();
        _renderCompareStrip();

        if (isNew) {
          activeIds.add(oid);
          _renderPanel();
          _renderCompareStrip();
          syncAllMaps();
          window.TW.mapMarkup?.syncVisibility();
          startCalibration(oid);
          window.TW.editor?.showToast('Map uploaded! Drag handles or use Snap 2 Landmarks to align.');
        } else {
          syncAllMaps();
          window.TW.mapMarkup?.syncVisibility();
          window.TW.editor?.showToast('Historical map overlay updated!');
        }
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

  // -------------------------------------------------------------------------
  // Live On-Map Calibration Mode (Move / Scale / Rotate + 2-Pin Snap + 3-Corner)
  // -------------------------------------------------------------------------
  function isCalibrating() {
    return Boolean(calState);
  }

  function _clearSnapMode() {
    if (!calState) return;
    const map = registeredMaps['m-map-canvas'];
    if (map) {
      map.off('click', _onSnapClick);
      map.getContainer().style.cursor = '';
    }
    calState.snapStep = 0;
    calState.snapData = {};
    calState.snapGroup?.clearLayers();

    const banner = document.getElementById('m-cal-snap-banner');
    const snapBtn = document.getElementById('m-cal-snap-btn');
    banner?.classList.add('hidden');
    if (banner) banner.textContent = '';
    if (snapBtn) {
      snapBtn.classList.remove('tw-btn-primary');
      snapBtn.classList.add('tw-btn-soft');
      snapBtn.innerHTML = '<i class="fa-solid fa-bullseye"></i> Snap 2 Landmarks';
    }
  }

  function _teardownCalibration() {
    if (!calState) return;
    _clearSnapMode();
    const map = registeredMaps['m-map-canvas'];
    if (map) {
      if (calState.handleGroup) map.removeLayer(calState.handleGroup);
      if (calState.snapGroup) map.removeLayer(calState.snapGroup);
    }
    calState = null;
    document.getElementById('m-cal-bar')?.classList.add('hidden');
    _renderCompareStrip();
  }

  function _syncCalibrationLayerVisuals() {
    if (!calState) return;
    const oid = Number(calState.overlayId);
    const layer = mapLayers['m-map-canvas']?.get(oid);
    if (layer) {
      layer.setCorners(calState.draftCorners.tl, calState.draftCorners.tr, calState.draftCorners.bl);
    }
    if (calState.outlinePoly) {
      const c = calState.draftCorners;
      const br = [c.tr[0] + c.bl[0] - c.tl[0], c.tr[1] + c.bl[1] - c.tl[1]];
      calState.outlinePoly.setLatLngs([c.tl, c.tr, br, c.bl]);
    }
  }

  function _syncCalDockReadouts() {
    if (!calState) return;
    const map = registeredMaps['m-map-canvas'];
    const deg = _getAngleDeg(map, calState.draftCorners);
    const rotSlider = document.getElementById('m-cal-rotate');
    const rotVal = document.getElementById('m-cal-rotate-val');
    if (rotSlider) rotSlider.value = String(Math.round(deg * 2) / 2);
    if (rotVal) rotVal.textContent = `${deg.toFixed(1)}°`;

    const opPct = Math.round((opacities[Number(calState.overlayId)] ?? 0.75) * 100);
    const opSlider = document.getElementById('m-cal-opacity');
    const opVal = document.getElementById('m-cal-opacity-val');
    if (opSlider) opSlider.value = String(opPct);
    if (opVal) opVal.textContent = `${opPct}%`;

    const freeBtn = document.getElementById('m-cal-free-btn');
    if (freeBtn) {
      freeBtn.classList.toggle('tw-btn-primary', Boolean(calState.freeStretch));
    }
  }

  function _makeHandleIcon(html, title) {
    return L.divIcon({
      className: 'tw-cal-handle-wrap',
      iconSize: [28, 28],
      iconAnchor: [14, 14],
      html: `<div class="tw-cal-handle" title="${title}">${html}</div>`,
    });
  }

  function _redrawCalHandles() {
    if (!calState) return;
    const map = registeredMaps['m-map-canvas'];
    if (!map || !calState.handleGroup) return;

    calState.handleGroup.clearLayers();
    const c = calState.draftCorners;
    const br = [c.tr[0] + c.bl[0] - c.tl[0], c.tr[1] + c.bl[1] - c.tl[1]];
    calState.outlinePoly = L.polygon([c.tl, c.tr, br, c.bl], {
      color: '#2563eb',
      weight: 2,
      dashArray: '6, 5',
      fill: false,
      interactive: false,
    }).addTo(calState.handleGroup);

    if (calState.snapStep > 0) return;

    if (calState.freeStretch) {
      [['tl', 'TL'], ['tr', 'TR'], ['bl', 'BL']].forEach(([key, label]) => {
        const m = L.marker(c[key], {
          draggable: true,
          icon: _makeHandleIcon(`<span style="font-size:10px;font-weight:800;">${label}</span>`, `Drag ${label} corner`),
        }).addTo(calState.handleGroup);

        m.on('drag', (ev) => {
          const ll = ev.target.getLatLng();
          calState.draftCorners[key] = [ll.lat, ll.lng];
          _syncCalibrationLayerVisuals();
          _syncCalDockReadouts();
        });
        m.on('dragend', () => _redrawCalHandles());
      });
      return;
    }

    // Standard locked-aspect handles: Center Move, BR Scale, Top Rotate
    const proj = _projectCorners(map, c);
    const centerPt = _centerProjected(proj);
    const centerLL = map.unproject(centerPt, REF_ZOOM);
    const brPt = _brProjected(proj);
    const brLL = map.unproject(brPt, REF_ZOOM);

    // Outward top midpoint handle for rotation
    const topMid = L.point((proj.tl.x + proj.tr.x) / 2, (proj.tl.y + proj.tr.y) / 2);
    const leftEdgeVec = L.point(proj.tl.x - proj.bl.x, proj.tl.y - proj.bl.y);
    const leftLen = Math.hypot(leftEdgeVec.x, leftEdgeVec.y) || 1;
    const scaleOffset = Math.max(16, leftLen * 0.14);
    const rotPt = L.point(
      topMid.x + (leftEdgeVec.x / leftLen) * scaleOffset,
      topMid.y + (leftEdgeVec.y / leftLen) * scaleOffset
    );
    const rotLL = map.unproject(rotPt, REF_ZOOM);

    const moveMarker = L.marker(centerLL, {
      draggable: true,
      icon: _makeHandleIcon('<i class="fa-solid fa-arrows-up-down-left-right"></i>', 'Drag to move overlay'),
    }).addTo(calState.handleGroup);

    const scaleMarker = L.marker(brLL, {
      draggable: true,
      icon: _makeHandleIcon('<i class="fa-solid fa-up-right-and-down-left-from-center"></i>', 'Drag to scale uniformly'),
    }).addTo(calState.handleGroup);

    const rotMarker = L.marker(rotLL, {
      draggable: true,
      icon: _makeHandleIcon('<i class="fa-solid fa-rotate-right"></i>', 'Drag to rotate overlay'),
    }).addTo(calState.handleGroup);

    let dragSnap = null;

    moveMarker.on('dragstart', () => {
      const p = _projectCorners(map, calState.draftCorners);
      dragSnap = { startCenter: _centerProjected(p), corners: p };
    });
    moveMarker.on('drag', (ev) => {
      if (!dragSnap) return;
      const curPt = map.project(ev.target.getLatLng(), REF_ZOOM);
      const delta = curPt.subtract(dragSnap.startCenter);
      calState.draftCorners = _unprojectCorners(map, {
        tl: dragSnap.corners.tl.add(delta),
        tr: dragSnap.corners.tr.add(delta),
        bl: dragSnap.corners.bl.add(delta),
      });
      _syncCalibrationLayerVisuals();
      const np = _projectCorners(map, calState.draftCorners);
      scaleMarker.setLatLng(map.unproject(_brProjected(np), REF_ZOOM));
      const tm = L.point((np.tl.x + np.tr.x) / 2, (np.tl.y + np.tr.y) / 2);
      const le = L.point(np.tl.x - np.bl.x, np.tl.y - np.bl.y);
      const llLen = Math.hypot(le.x, le.y) || 1;
      const off = Math.max(16, llLen * 0.14);
      rotMarker.setLatLng(map.unproject(L.point(tm.x + (le.x / llLen) * off, tm.y + (le.y / llLen) * off), REF_ZOOM));
    });
    moveMarker.on('dragend', () => { dragSnap = null; _redrawCalHandles(); });

    scaleMarker.on('dragstart', () => {
      const p = _projectCorners(map, calState.draftCorners);
      const ctr = _centerProjected(p);
      const brP = _brProjected(p);
      dragSnap = { center: ctr, startDist: Math.max(1, ctr.distanceTo(brP)), corners: p };
    });
    scaleMarker.on('drag', (ev) => {
      if (!dragSnap) return;
      const curPt = map.project(ev.target.getLatLng(), REF_ZOOM);
      const k = Math.max(0.1, Math.min(10, dragSnap.center.distanceTo(curPt) / dragSnap.startDist));
      calState.draftCorners = _unprojectCorners(map, {
        tl: _scalePt(dragSnap.corners.tl, dragSnap.center, k),
        tr: _scalePt(dragSnap.corners.tr, dragSnap.center, k),
        bl: _scalePt(dragSnap.corners.bl, dragSnap.center, k),
      });
      _syncCalibrationLayerVisuals();
      const np = _projectCorners(map, calState.draftCorners);
      const tm = L.point((np.tl.x + np.tr.x) / 2, (np.tl.y + np.tr.y) / 2);
      const le = L.point(np.tl.x - np.bl.x, np.tl.y - np.bl.y);
      const llLen = Math.hypot(le.x, le.y) || 1;
      const off = Math.max(16, llLen * 0.14);
      rotMarker.setLatLng(map.unproject(L.point(tm.x + (le.x / llLen) * off, tm.y + (le.y / llLen) * off), REF_ZOOM));
    });
    scaleMarker.on('dragend', () => { dragSnap = null; _redrawCalHandles(); });

    rotMarker.on('dragstart', () => {
      const p = _projectCorners(map, calState.draftCorners);
      const ctr = _centerProjected(p);
      const hPt = map.project(rotMarker.getLatLng(), REF_ZOOM);
      dragSnap = {
        center: ctr,
        startAngle: Math.atan2(hPt.y - ctr.y, hPt.x - ctr.x),
        corners: p,
      };
    });
    rotMarker.on('drag', (ev) => {
      if (!dragSnap) return;
      const curPt = map.project(ev.target.getLatLng(), REF_ZOOM);
      const curAngle = Math.atan2(curPt.y - dragSnap.center.y, curPt.x - dragSnap.center.x);
      const deltaRad = curAngle - dragSnap.startAngle;
      calState.draftCorners = _unprojectCorners(map, {
        tl: _rotatePt(dragSnap.corners.tl, dragSnap.center, deltaRad),
        tr: _rotatePt(dragSnap.corners.tr, dragSnap.center, deltaRad),
        bl: _rotatePt(dragSnap.corners.bl, dragSnap.center, deltaRad),
      });
      _syncCalibrationLayerVisuals();
      const np = _projectCorners(map, calState.draftCorners);
      scaleMarker.setLatLng(map.unproject(_brProjected(np), REF_ZOOM));
      _syncCalDockReadouts();
    });
    rotMarker.on('dragend', () => { dragSnap = null; _redrawCalHandles(); });
  }

  function _setTempSnapOpacity(opacityVal) {
    if (!calState) return;
    const layer = mapLayers['m-map-canvas']?.get(Number(calState.overlayId));
    if (layer) layer.setOpacity(opacityVal);
  }

  function _dropSnapMarker(latlng, label, bg) {
    if (!calState || !calState.snapGroup) return;
    L.marker(latlng, {
      interactive: false,
      icon: L.divIcon({
        className: 'tw-cal-snap-pin-wrap',
        iconSize: [24, 24],
        iconAnchor: [12, 12],
        html: `<div class="tw-cal-snap-pin" style="background:${bg};">${label}</div>`,
      }),
    }).addTo(calState.snapGroup);
  }

  function _onSnapClick(ev) {
    if (!calState || calState.snapStep === 0) return;
    const map = registeredMaps['m-map-canvas'];
    const layer = mapLayers['m-map-canvas']?.get(Number(calState.overlayId));
    if (!map || !layer) return;

    const banner = document.getElementById('m-cal-snap-banner');
    const pt = map.project(ev.latlng, REF_ZOOM);

    if (calState.snapStep === 1) {
      const p = _projectCorners(map, calState.draftCorners);
      const uv = _invertAffineUV(p.tl, p.tr, p.bl, pt);
      if (!uv) {
        window.TW.editor?.showToast('Overlay geometry collapsed — click Reset Fit first.', true);
        return;
      }
      calState.snapData.u1 = uv.u;
      calState.snapData.v1 = uv.v;
      _dropSnapMarker(ev.latlng, '1M', '#2563eb');
      calState.snapStep = 2;
      _setTempSnapOpacity(0.22);
      if (banner) banner.textContent = 'Step 2/4: Now click that SAME Landmark #1 on the real basemap';
      return;
    }

    if (calState.snapStep === 2) {
      calState.snapData.t1 = pt;
      _dropSnapMarker(ev.latlng, '1R', '#059669');
      calState.snapStep = 3;
      _setTempSnapOpacity(0.85);
      if (banner) banner.textContent = 'Step 3/4: Click Landmark #2 across the historical map';
      return;
    }

    if (calState.snapStep === 3) {
      const p = _projectCorners(map, calState.draftCorners);
      const uv = _invertAffineUV(p.tl, p.tr, p.bl, pt);
      if (!uv) return;
      calState.snapData.u2 = uv.u;
      calState.snapData.v2 = uv.v;
      _dropSnapMarker(ev.latlng, '2M', '#2563eb');
      calState.snapStep = 4;
      _setTempSnapOpacity(0.22);
      if (banner) banner.textContent = 'Step 4/4: Now click that SAME Landmark #2 on the real basemap';
      return;
    }

    if (calState.snapStep === 4) {
      const { u1, v1, t1, u2, v2 } = calState.snapData;
      const t2 = pt;
      const { w: natW, h: natH } = layer.getNaturalSize();
      const q1x = u1 * natW;
      const q1y = v1 * natH;
      const q2x = u2 * natW;
      const q2y = v2 * natH;

      const dqx = q2x - q1x;
      const dqy = q2y - q1y;
      const denom = dqx * dqx + dqy * dqy;
      if (denom < 25) {
        window.TW.editor?.showToast('Landmarks on historical map are too close together — pick two points farther apart.', true);
        return;
      }

      const dtx = t2.x - t1.x;
      const dty = t2.y - t1.y;
      if (dtx * dtx + dty * dty < 4) {
        window.TW.editor?.showToast('Target points on basemap are too close — try again.', true);
        return;
      }

      const A = (dqx * dtx + dqy * dty) / denom;
      const B = (dqx * dty - dqy * dtx) / denom;
      const mapPt = (x, y) => L.point(
        t1.x + A * (x - q1x) - B * (y - q1y),
        t1.y + B * (x - q1x) + A * (y - q1y)
      );

      calState.draftCorners = {
        tl: (() => { const g = map.unproject(mapPt(0, 0), REF_ZOOM); return [g.lat, g.lng]; })(),
        tr: (() => { const g = map.unproject(mapPt(natW, 0), REF_ZOOM); return [g.lat, g.lng]; })(),
        bl: (() => { const g = map.unproject(mapPt(0, natH), REF_ZOOM); return [g.lat, g.lng]; })(),
      };

      const savedOp = opacities[Number(calState.overlayId)] ?? 0.75;
      _setTempSnapOpacity(savedOp);
      _clearSnapMode();
      _syncCalibrationLayerVisuals();
      _redrawCalHandles();
      _syncCalDockReadouts();

      const bounds = _overlayLatLngBounds(calState.draftCorners);
      if (bounds) map.fitBounds(bounds, { padding: [48, 48], maxZoom: 20 });
      window.TW.editor?.showToast('Aligned via 2 landmarks! Fine-tune if needed, then click Save Alignment.');
    }
  }

  function _startSnapMode() {
    if (!calState) return;
    if (calState.snapStep > 0) {
      const savedOp = opacities[Number(calState.overlayId)] ?? 0.75;
      _setTempSnapOpacity(savedOp);
      _clearSnapMode();
      _redrawCalHandles();
      return;
    }
    const map = registeredMaps['m-map-canvas'];
    if (!map) return;

    calState.snapStep = 1;
    calState.snapData = {};
    if (!calState.snapGroup) calState.snapGroup = L.layerGroup().addTo(map);
    else calState.snapGroup.clearLayers();

    _redrawCalHandles(); // hide normal drag handles during snap clicking
    _setTempSnapOpacity(0.85);
    map.getContainer().style.cursor = 'crosshair';
    map.on('click', _onSnapClick);

    const banner = document.getElementById('m-cal-snap-banner');
    const snapBtn = document.getElementById('m-cal-snap-btn');
    if (banner) {
      banner.textContent = 'Step 1/4: Click Landmark #1 on the historical map';
      banner.classList.remove('hidden');
    }
    if (snapBtn) {
      snapBtn.classList.remove('tw-btn-soft');
      snapBtn.classList.add('tw-btn-primary');
      snapBtn.innerHTML = '<i class="fa-solid fa-xmark"></i> Exit Snap';
    }
  }

  function _rotateCalibrationByDelta(deltaDeg) {
    if (!calState) return;
    const map = registeredMaps['m-map-canvas'];
    if (!map) return;
    const proj = _projectCorners(map, calState.draftCorners);
    const ctr = _centerProjected(proj);
    const rad = deltaDeg * (Math.PI / 180);
    calState.draftCorners = _unprojectCorners(map, {
      tl: _rotatePt(proj.tl, ctr, rad),
      tr: _rotatePt(proj.tr, ctr, rad),
      bl: _rotatePt(proj.bl, ctr, rad),
    });
    _syncCalibrationLayerVisuals();
    _redrawCalHandles();
    _syncCalDockReadouts();
  }

  function _rotateCalibrationToDeg(targetDeg) {
    if (!calState) return;
    const map = registeredMaps['m-map-canvas'];
    if (!map) return;
    const curDeg = _getAngleDeg(map, calState.draftCorners);
    _rotateCalibrationByDelta(targetDeg - curDeg);
  }

  function _scaleCalibrationByFactor(factor) {
    if (!calState) return;
    const map = registeredMaps['m-map-canvas'];
    if (!map) return;
    const proj = _projectCorners(map, calState.draftCorners);
    const ctr = _centerProjected(proj);
    calState.draftCorners = _unprojectCorners(map, {
      tl: _scalePt(proj.tl, ctr, factor),
      tr: _scalePt(proj.tr, ctr, factor),
      bl: _scalePt(proj.bl, ctr, factor),
    });
    _syncCalibrationLayerVisuals();
    _redrawCalHandles();
  }

  function _wireCalDock() {
    if (calWired) return;
    calWired = true;

    document.getElementById('m-cal-cancel')?.addEventListener('click', cancelCalibration);
    document.getElementById('m-cal-save')?.addEventListener('click', saveCalibration);

    document.getElementById('m-cal-opacity')?.addEventListener('input', (e) => {
      if (!calState) return;
      const val = Math.max(0.05, Math.min(1, Number(e.target.value) / 100));
      const oid = Number(calState.overlayId);
      opacities[oid] = val;
      const layer = mapLayers['m-map-canvas']?.get(oid);
      if (layer) layer.setOpacity(val);
      const ovVal = document.getElementById('m-cal-opacity-val');
      if (ovVal) ovVal.textContent = `${Math.round(val * 100)}%`;
      _renderPanel();
    });

    document.getElementById('m-cal-rotate')?.addEventListener('input', (e) => {
      _rotateCalibrationToDeg(Number(e.target.value) || 0);
    });
    document.getElementById('m-cal-rot-dec')?.addEventListener('click', () => _rotateCalibrationByDelta(-0.5));
    document.getElementById('m-cal-rot-inc')?.addEventListener('click', () => _rotateCalibrationByDelta(0.5));
    document.getElementById('m-cal-scale-down')?.addEventListener('click', () => _scaleCalibrationByFactor(0.98));
    document.getElementById('m-cal-scale-up')?.addEventListener('click', () => _scaleCalibrationByFactor(1.02));
    document.getElementById('m-cal-snap-btn')?.addEventListener('click', _startSnapMode);

    document.getElementById('m-cal-free-btn')?.addEventListener('click', () => {
      if (!calState) return;
      calState.freeStretch = !calState.freeStretch;
      if (calState.snapStep > 0) _clearSnapMode();
      _redrawCalHandles();
      _syncCalDockReadouts();
    });

    document.getElementById('m-cal-reset-btn')?.addEventListener('click', () => {
      if (!calState) return;
      const map = registeredMaps['m-map-canvas'];
      const layer = mapLayers['m-map-canvas']?.get(Number(calState.overlayId));
      if (!map || !layer) return;
      const { w, h } = layer.getNaturalSize();
      calState.draftCorners = computeDefaultViewportCorners(map, w, h);
      if (calState.snapStep > 0) _clearSnapMode();
      _syncCalibrationLayerVisuals();
      _redrawCalHandles();
      _syncCalDockReadouts();
    });
  }

  function startCalibration(overlayId) {
    const ov = overlays.find(o => Number(o.id) === Number(overlayId));
    if (!ov) return;
    window.TW.mapMarkup?.cancelDrawMode();
    if (calState) cancelCalibration();

    _wireCalDock();
    if (window.TW.state.activeView !== 'map' && window.TW.app?.switchView) {
      window.TW.app.switchView('map');
    }

    const oid = Number(ov.id);
    if (!activeIds.has(oid)) activeIds.add(oid);

    const map = registeredMaps['m-map-canvas'];
    const initialCorners = _cornersValid(ov.corners)
      ? _cloneCorners(ov.corners)
      : computeDefaultViewportCorners(map, 1200, 900);

    calState = {
      overlayId: oid,
      originalCorners: _cloneCorners(initialCorners),
      draftCorners: _cloneCorners(initialCorners),
      originalOpacity: opacities[oid] ?? ov.default_opacity ?? 0.75,
      freeStretch: false,
      snapStep: 0,
      snapData: {},
      handleGroup: map ? L.layerGroup().addTo(map) : null,
      snapGroup: map ? L.layerGroup().addTo(map) : null,
      outlinePoly: null,
    };

    syncAllMaps();
    if (map) {
      if (_cornersValid(ov.corners)) {
        const b = _overlayLatLngBounds(ov.corners);
        if (b && !map.getBounds().intersects(b)) {
          map.fitBounds(b, { padding: [48, 48], maxZoom: 19 });
        }
      }
      _redrawCalHandles();
    }

    const titleEl = document.getElementById('m-cal-title');
    if (titleEl) titleEl.textContent = `Calibrating: ${ov.title}`;
    document.getElementById('m-cal-bar')?.classList.remove('hidden');
    _syncCalDockReadouts();
    _renderPanel();
    _renderCompareStrip();
  }

  function cancelCalibration() {
    if (!calState) return;
    const oid = Number(calState.overlayId);
    const origCorners = calState.originalCorners;
    const origOp = calState.originalOpacity;
    _teardownCalibration();
    opacities[oid] = origOp;
    const ov = overlays.find(o => Number(o.id) === oid);
    if (ov && _cornersValid(origCorners)) {
      ov.corners = _cloneCorners(origCorners);
    }
    _renderPanel();
    syncAllMaps();
  }

  async function saveCalibration() {
    if (!calState) return;
    const saveUrl = window.TIMEWRIT_CONFIG?.urls?.saveMapOverlay;
    if (!saveUrl) return;
    const saveBtn = document.getElementById('m-cal-save');
    const oid = Number(calState.overlayId);
    const cornersToSave = _cloneCorners(calState.draftCorners);
    const opToSave = opacities[oid] ?? 0.75;

    if (saveBtn) saveBtn.disabled = true;
    try {
      const resp = await fetch(saveUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
        body: JSON.stringify({
          id: oid,
          corners: cornersToSave,
          default_opacity: opToSave,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Could not save alignment');

      const saved = data.overlay;
      const idx = overlays.findIndex(o => Number(o.id) === oid);
      if (idx >= 0) overlays[idx] = saved;
      _teardownCalibration();
      _renderPanel();
      _renderCompareStrip();
      syncAllMaps();
      window.TW.editor?.showToast('Map alignment saved!');
    } catch (err) {
      window.TW.editor?.showToast(err.message, true);
    } finally {
      if (saveBtn) saveBtn.disabled = false;
    }
  }

  function handleEscape() {
    if (pickState) {
      cancelCoordPicker();
      return true;
    }
    if (calState && calState.snapStep > 0) {
      const savedOp = opacities[Number(calState.overlayId)] ?? 0.75;
      _setTempSnapOpacity(savedOp);
      _clearSnapMode();
      _redrawCalHandles();
      window.TW.editor?.showToast('2-Pin Landmark Snap canceled.');
      return true;
    }
    return false;
  }

  function activateOverlay(overlayId) {
    const oid = Number(overlayId);
    if (!overlays.some(o => Number(o.id) === oid)) return false;
    if (!activeIds.has(oid)) {
      activeIds.add(oid);
      _renderPanel();
      _renderCompareStrip();
      syncAllMaps();
      window.TW.mapMarkup?.syncVisibility();
    }
    return true;
  }

  function soloOverlay(overlayId, opts = {}) {
    const oid = Number(overlayId);
    const ov = overlays.find(o => Number(o.id) === oid);
    if (!ov) return false;
    const { fitMap = true, targetMapId = 'm-map-canvas' } = opts;

    activeIds.clear();
    activeIds.add(oid);
    _renderPanel();
    _renderCompareStrip();
    syncAllMaps();
    window.TW.mapMarkup?.syncVisibility();

    if (fitMap && _cornersValid(ov.corners)) {
      const targetMap = registeredMaps[targetMapId];
      const bounds = _overlayLatLngBounds(ov.corners);
      if (targetMap && bounds) {
        targetMap.invalidateSize();
        targetMap.fitBounds(bounds, { padding: [36, 36], maxZoom: 19 });
      }
    }
    return true;
  }

  // -------------------------------------------------------------------------
  // Date-Aware Era Map Lookup (Playback & Time-Slice Snapshot)
  // -------------------------------------------------------------------------
  function getBestOverlayForDate(isoDateStr) {
    if (!isoDateStr || !overlays.length) return null;
    const { isoToTimeMs, formatDate } = window.TW.utils;
    const targetMs = isoToTimeMs(isoDateStr);
    if (Number.isNaN(targetMs)) return null;

    const dated = overlays
      .map(o => ({ ov: o, ms: o.map_date ? isoToTimeMs(o.map_date) : NaN }))
      .filter(x => !Number.isNaN(x.ms))
      .sort((a, b) => a.ms - b.ms);
    if (!dated.length) return null;

    let bestPrior = null;
    for (const item of dated) {
      if (item.ms <= targetMs) bestPrior = item.ov;
    }
    if (bestPrior) return bestPrior;

    // Fallback when target date is up to 5 years earlier than the earliest dated map
    const fiveYearsMs = 5 * 365.25 * 24 * 60 * 60 * 1000;
    if (dated[0].ms - targetMs <= fiveYearsMs) {
      return dated[0].ov;
    }
    return null;
  }

  let pbHintWired = false;
  function _wirePlaybackHint() {
    if (pbHintWired) return;
    pbHintWired = true;
    const btn = document.getElementById('m-pb-map-hint-btn');
    btn?.addEventListener('click', () => {
      const oid = Number(btn.dataset.overlayId);
      if (!oid) return;
      const inTimeline = window.TW.state.activeView !== 'map';
      const needOpenSplit = inTimeline && !window.TW.state.splitMap;
      if (needOpenSplit) {
        window.TW.app?.setSplitMap?.(true);
      }
      const targetMapId = inTimeline ? 'm-split-map-canvas' : 'm-map-canvas';
      setTimeout(() => {
        soloOverlay(oid, { fitMap: true, targetMapId });
        btn.textContent = 'Active';
      }, needOpenSplit ? 90 : 0);
    });
  }

  function onPlaybackDate(isoDateStr) {
    const hintEl = document.getElementById('m-pb-map-hint');
    const textEl = document.getElementById('m-pb-map-hint-text');
    const btnEl = document.getElementById('m-pb-map-hint-btn');
    const autoCb = document.getElementById('m-pb-map-autosync');
    if (!hintEl || !textEl || !btnEl) return;

    _wirePlaybackHint();
    if (!isoDateStr) {
      hintEl.classList.add('hidden');
      return;
    }

    const match = getBestOverlayForDate(isoDateStr);
    if (!match) {
      hintEl.classList.add('hidden');
      return;
    }

    const oid = Number(match.id);
    textEl.textContent = match.map_date_label ? `${match.map_date_label} · ${match.title}` : match.title;
    btnEl.dataset.overlayId = String(oid);

    if (autoCb && autoCb.checked && !(activeIds.size === 1 && activeIds.has(oid))) {
      soloOverlay(oid, { fitMap: false });
    }

    const isShown = activeIds.size === 1 && activeIds.has(oid) &&
      (window.TW.state.activeView === 'map' || window.TW.state.splitMap);
    btnEl.textContent = isShown ? 'Active' : 'Show';
    hintEl.classList.remove('hidden');
  }

  // -------------------------------------------------------------------------
  // Location Coordinate Picker Mode (Capture [lat, lng] from Map / Overlays)
  // -------------------------------------------------------------------------
  let pickState = null;
  let pickBarWired = false;

  function isPickingCoords() {
    return Boolean(pickState);
  }

  function _parseLatLngText(raw) {
    if (!raw) return null;
    const parts = String(raw).split(',').map(s => parseFloat(s.trim()));
    if (parts.length !== 2 || Number.isNaN(parts[0]) || Number.isNaN(parts[1])) return null;
    if (parts[0] < -90 || parts[0] > 90 || parts[1] < -180 || parts[1] > 180) return null;
    return [parts[0], parts[1]];
  }

  function _onPickMove(ev) {
    const liveEl = document.getElementById('m-pick-coords-live');
    if (liveEl && ev?.latlng) {
      liveEl.textContent = `${ev.latlng.lat.toFixed(6)}, ${ev.latlng.lng.toFixed(6)}`;
    }
  }

  function _restoreInspectorAfterPick() {
    document.getElementById('m-inspector-backdrop')?.classList.remove('hidden');
    document.getElementById('m-inspector')?.classList.add('open');
  }

  function _teardownCoordPicker() {
    if (!pickState) return;
    const map = registeredMaps['m-map-canvas'];
    if (map) {
      map.off('mousemove', _onPickMove);
      map.off('click', _onPickClick);
      map.getContainer().style.cursor = '';
      if (pickState.refMarker) {
        map.removeLayer(pickState.refMarker);
      }
    }
    pickState = null;
    document.getElementById('m-pick-bar')?.classList.add('hidden');
    const liveEl = document.getElementById('m-pick-coords-live');
    if (liveEl) liveEl.textContent = '—';
  }

  function _onPickClick(ev) {
    if (!pickState || !ev?.latlng) return;
    const coordStr = `${ev.latlng.lat.toFixed(6)}, ${ev.latlng.lng.toFixed(6)}`;
    const cb = pickState.onPick;
    _teardownCoordPicker();
    _restoreInspectorAfterPick();
    if (cb) cb(coordStr);
  }

  function cancelCoordPicker() {
    if (!pickState) return;
    const cb = pickState.onCancel;
    _teardownCoordPicker();
    _restoreInspectorAfterPick();
    if (cb) cb();
  }

  function startCoordPicker(opts = {}) {
    if (calState) cancelCalibration();
    window.TW.mapMarkup?.cancelDrawMode?.();
    if (pickState) _teardownCoordPicker();

    if (!pickBarWired) {
      pickBarWired = true;
      document.getElementById('m-pick-cancel')?.addEventListener('click', cancelCoordPicker);
    }

    // Set pickState before switching view so initial renderMap skips resetting bounds
    pickState = {
      onPick: opts.onPick || null,
      onCancel: opts.onCancel || null,
      refMarker: null,
    };

    document.getElementById('m-inspector')?.classList.remove('open');
    document.getElementById('m-inspector-backdrop')?.classList.add('hidden');

    if (window.TW.state.activeView !== 'map' && window.TW.app?.switchView) {
      window.TW.app.switchView('map');
    }

    const map = registeredMaps['m-map-canvas'];
    if (!map) return;

    map.getContainer().style.cursor = 'crosshair';
    map.on('mousemove', _onPickMove);
    map.on('click', _onPickClick);

    const parsed = _parseLatLngText(opts.initialCoords);
    if (parsed && typeof L !== 'undefined') {
      pickState.refMarker = L.circleMarker(parsed, {
        radius: 7,
        color: '#d97706',
        fillColor: '#fbbf24',
        fillOpacity: 0.9,
        weight: 2,
      }).bindTooltip('Current coordinates').addTo(map);
      setTimeout(() => {
        map.invalidateSize();
        map.setView(parsed, Math.max(map.getZoom(), 16));
      }, 60);
    } else {
      setTimeout(() => map.invalidateSize(), 60);
    }

    document.getElementById('m-pick-bar')?.classList.remove('hidden');
  }

  function createOverlayLayer(ov, opacityOverride = null) {
    const LayerCls = _getOverlayClass();
    if (!LayerCls || !ov || !_cornersValid(ov.corners) || !ov.image_url) return null;
    const opacity = opacityOverride !== null && opacityOverride !== undefined
      ? Number(opacityOverride)
      : (ov.default_opacity ?? 0.75);
    return new LayerCls(ov.image_url, ov.corners.tl, ov.corners.tr, ov.corners.bl, {
      opacity,
      zIndex: ov.z_order ?? 0,
    });
  }

  function getOverlayBounds(ov) {
    if (typeof L === 'undefined' || !ov || !_cornersValid(ov.corners)) return null;
    const tl = ov.corners.tl;
    const tr = ov.corners.tr;
    const bl = ov.corners.bl;
    const br = [tr[0] + bl[0] - tl[0], tr[1] + bl[1] - tl[1]];
    return L.latLngBounds([tl, tr, bl, br]);
  }

  function syncToTimelineWindow() {
    _renderPanel();
    _renderCompareStrip();
    syncAllMaps();
  }

  window.TW.mapOverlays = {
    loadForActiveTimelines,
    onMapRendered,
    syncToTimelineWindow,
    openCreateModal,
    openEditModal,
    closeModal,
    startCalibration,
    cancelCalibration,
    saveCalibration,
    isCalibrating,
    handleEscape,
    activateOverlay,
    soloOverlay,
    getBestOverlayForDate,
    onPlaybackDate,
    startCoordPicker,
    cancelCoordPicker,
    isPickingCoords,
    createOverlayLayer,
    getOverlayBounds,
    getOverlays: () => overlays.slice(),
    getActiveOverlayIds: () => new Set(activeIds),
  };
})();
