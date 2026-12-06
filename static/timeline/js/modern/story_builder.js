(function () {
  'use strict';

  window.TW = window.TW || {};

  let wired = false;
  let editingId = null;
  let coverUrl = null;
  let clearCover = false;
  let steps = [];
  let nextUid = 1;
  let optsCache = null;
  let onSavedCb = null;
  let saving = false;

  function _modal() {
    return document.getElementById('m-story-builder-modal');
  }

  function _showError(msg) {
    const el = document.getElementById('m-sb-error');
    if (!el) return;
    if (!msg) {
      el.textContent = '';
      el.classList.add('hidden');
      return;
    }
    el.textContent = msg;
    el.classList.remove('hidden');
    el.scrollIntoView({ block: 'nearest' });
  }

  function _renderCoverPreview() {
    const box = document.getElementById('m-sb-cover-preview');
    const fileInput = document.getElementById('m-sb-cover-file');
    if (!box) return;
    const { escapeHtml } = window.TW.utils;
    const stagedFile = fileInput && fileInput.files && fileInput.files[0];

    if (stagedFile) {
      box.innerHTML = `<div style="margin-top:6px;font-size:11.5px;color:var(--emerald);font-weight:600;"><i class="fa-solid fa-image" style="margin-right:4px;"></i>Selected cover file: ${escapeHtml(stagedFile.name)}</div>`;
      return;
    }

    if (coverUrl) {
      box.innerHTML = `
        <div class="tw-sb-thumb-row">
          <img src="${escapeHtml(coverUrl)}" alt="Cover preview">
          <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
            <input type="checkbox" id="m-sb-cover-clear" ${clearCover ? 'checked' : ''}>
            <span>Remove cover photograph</span>
          </label>
        </div>`;
      document.getElementById('m-sb-cover-clear')?.addEventListener('change', (e) => {
        clearCover = Boolean(e.target.checked);
      });
      return;
    }

    box.innerHTML = '';
  }

  function _renderTags(selectedIds = []) {
    const box = document.getElementById('m-sb-tags');
    if (!box) return;
    const { escapeHtml } = window.TW.utils;
    const tags = (window.TW.editor?.getCachedOptions?.()?.tags) || (optsCache && optsCache.tags) || [];
    const selSet = new Set((selectedIds || []).map(Number));
    if (!tags.length) {
      box.innerHTML = '<span style="font-size:11.5px;color:var(--text-muted);">No tags created yet.</span>';
      return;
    }
    box.innerHTML = `<div style="display:flex;flex-wrap:wrap;gap:6px;">${tags.map(t => `
      <label class="tw-chip" style="cursor:pointer;">
        <input type="checkbox" name="sb-tag" value="${t.id}" ${selSet.has(Number(t.id)) ? 'checked' : ''}>
        <span>${escapeHtml(t.name)}</span>
      </label>`).join('')}</div>`;
  }

  function _syncStepsFromDom() {
    const listEl = document.getElementById('m-sb-stops-list');
    if (!listEl) return;
    const cards = Array.from(listEl.querySelectorAll('.tw-sb-stop'));
    cards.forEach((card, idx) => {
      const st = steps[idx];
      if (!st) return;
      const evSel = card.querySelector('.tw-sb-event');
      if (evSel) st.event_id = (evSel.value && evSel.value !== '__new__') ? evSel.value : '';
      const filterInp = card.querySelector('.tw-sb-ev-filter');
      if (filterInp) st.event_filter = filterInp.value || '';
      const headInp = card.querySelector('.tw-sb-heading');
      if (headInp) st.heading = headInp.value || '';
      const narInp = card.querySelector('.tw-sb-narrative');
      if (narInp) st.narrative = narInp.value || '';
      const repCb = card.querySelector('.tw-sb-replace');
      st.replace_event_description = repCb ? Boolean(repCb.checked) : false;
      const ovSel = card.querySelector('.tw-sb-overlay');
      if (ovSel) st.map_overlay_id = ovSel.value || '';
      const zoomInp = card.querySelector('.tw-sb-zoom');
      if (zoomInp) st.map_zoom = zoomInp.value || '';
      const capInp = card.querySelector('.tw-sb-img-cap');
      if (capInp) st.image_caption = capInp.value || '';
      const clearCb = card.querySelector('.tw-sb-img-clear');
      st.clear_image = clearCb ? Boolean(clearCb.checked) : false;
    });
  }

  function _applyEventFilter(selectEl, query) {
    const q = String(query || '').trim().toLowerCase();
    const curVal = selectEl.value;
    Array.from(selectEl.options).forEach(opt => {
      if (!opt.value || opt.value === '__new__' || opt.disabled || opt.value === curVal) {
        opt.hidden = false;
        return;
      }
      opt.hidden = Boolean(q) && !opt.textContent.toLowerCase().includes(q);
    });
  }

  function _renderStops() {
    const listEl = document.getElementById('m-sb-stops-list');
    const countEl = document.getElementById('m-sb-stop-count');
    if (!listEl) return;

    const n = steps.length;
    if (countEl) {
      countEl.textContent = `${n} stop${n === 1 ? '' : 's'}`;
    }

    if (!n) {
      listEl.innerHTML = `
        <div class="tw-sb-empty">
          No stops added yet. Click <strong>+ Event Stop</strong> to anchor a timeline event or <strong>+ Narrative Slide</strong> for an editorial chapter card.
        </div>`;
      return;
    }

    const { escapeHtml } = window.TW.utils;
    const events = (window.TW.editor?.getCachedOptions?.()?.events) || (optsCache && optsCache.events) || [];
    const overlays = (optsCache && optsCache.map_overlays) || [];

    listEl.innerHTML = steps.map((st, idx) => {
      const isEvent = st.kind === 'event';
      const hasMedia = Boolean(st.map_overlay_id || st.map_zoom || st.image_url || st.image_file || st.image_caption);

      const evOpts = window.TW.editor?.buildEntityOptionsHtml
        ? window.TW.editor.buildEntityOptionsHtml(events, st.event_id, '— Select Event * —', '+ Add New Event…')
        : ['<option value="">— Select Event * —</option>']
            .concat(events.map(ev =>
              `<option value="${ev.id}" ${String(ev.id) === String(st.event_id) ? 'selected' : ''}>${escapeHtml(ev.name)}</option>`
            )).join('');

      const ovOpts = ['<option value="">— Auto / None —</option>']
        .concat(overlays.map(ov =>
          `<option value="${ov.id}" ${String(ov.id) === String(st.map_overlay_id) ? 'selected' : ''}>${escapeHtml(ov.name)}</option>`
        )).join('');

      const stagedHtml = st.image_file
        ? `<div class="tw-sb-thumb-row">
             <span style="font-size:11.5px;color:var(--emerald);font-weight:600;"><i class="fa-solid fa-paperclip" style="margin-right:4px;"></i>Staged: ${escapeHtml(st.image_file.name)}</span>
             <button type="button" class="tw-btn tw-btn-ghost tw-sb-img-unstage" data-sb-idx="${idx}" style="padding:2px 7px;font-size:11px;color:var(--rose);">Clear staged</button>
           </div>`
        : '';

      const existingThumbHtml = (!st.image_file && st.image_url)
        ? `<div class="tw-sb-thumb-row">
             <img src="${escapeHtml(st.image_url)}" alt="Stop image preview">
             <label style="display:inline-flex;align-items:center;gap:6px;font-size:11.5px;cursor:pointer;">
               <input type="checkbox" class="tw-sb-img-clear" ${st.clear_image ? 'checked' : ''}>
               <span>Remove current image</span>
             </label>
           </div>`
        : '';

      return `
        <div class="tw-sb-stop ${isEvent ? '' : 'tw-sb-stop-interlude'}" data-sb-idx="${idx}">
          <div class="tw-sb-stop-head">
            <div style="display:flex;align-items:center;gap:7px;">
              <span class="tw-sb-seq">#${idx + 1}</span>
              <span class="tw-sb-stop-kind">
                <i class="fa-solid ${isEvent ? 'fa-calendar-day' : 'fa-paragraph'}" style="color:${isEvent ? 'var(--accent)' : 'var(--purple)'};"></i>
                ${isEvent ? 'Event Stop' : 'Narrative Slide'}
              </span>
            </div>
            <div class="tw-sb-stop-actions">
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon" data-sb-move="up" data-sb-idx="${idx}" title="Move Up" style="width:26px;height:26px;" ${idx === 0 ? 'disabled' : ''}>
                <i class="fa-solid fa-arrow-up"></i>
              </button>
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon" data-sb-move="down" data-sb-idx="${idx}" title="Move Down" style="width:26px;height:26px;" ${idx === n - 1 ? 'disabled' : ''}>
                <i class="fa-solid fa-arrow-down"></i>
              </button>
              <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon" data-sb-remove="${idx}" title="Remove Stop" style="width:26px;height:26px;color:var(--rose);">
                <i class="fa-solid fa-xmark"></i>
              </button>
            </div>
          </div>

          <div class="tw-sb-stop-body">
            ${isEvent ? `
              <div class="tw-form-field">
                <label>Linked Timeline Event *</label>
                <div style="display:grid;grid-template-columns:160px 1fr;gap:6px;">
                  <input type="text" class="tw-input tw-sb-ev-filter" placeholder="Filter events..." value="${escapeHtml(st.event_filter || '')}">
                  <select class="tw-select tw-sb-event" style="width:100%;">${evOpts}</select>
                </div>
              </div>` : ''}

            <div class="tw-form-field">
              <label>${isEvent ? 'Chapter / Slide Heading (optional)' : 'Chapter Heading * (or provide Narrative below)'}</label>
              <input type="text" class="tw-input tw-sb-heading" placeholder="${isEvent ? 'Optional chapter banner above event title' : 'e.g. Part II — Prelude on Fremont Street'}" value="${escapeHtml(st.heading || '')}">
            </div>

            <div class="tw-form-field">
              <label>${isEvent ? 'Editorial Commentary (Markdown, optional)' : 'Narrative Text (Markdown)'}</label>
              <textarea rows="${isEvent ? 2 : 3}" class="tw-textarea tw-sb-narrative" placeholder="${isEvent ? 'Optional framing commentary shown above the event description...' : 'Write prose, context, or historiography for this narrative slide...'}">${escapeHtml(st.narrative || '')}</textarea>
            </div>

            ${isEvent ? `
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;color:var(--text-secondary);">
                <input type="checkbox" class="tw-sb-replace" ${st.replace_event_description ? 'checked' : ''}>
                <span>Replace event summary on tour slide (keeps event description in collapsible drawer)</span>
              </label>` : ''}

            <details class="tw-sb-media-details" ${hasMedia ? 'open' : ''}>
              <summary><i class="fa-regular fa-map" style="margin-right:5px;"></i>Map Overlay, Zoom &amp; Archival Image</summary>
              <div style="display:flex;flex-direction:column;gap:8px;margin-top:8px;">
                <div class="tw-sb-grid-2">
                  <div class="tw-form-field">
                    <label>Spotlight Historical Map</label>
                    <select class="tw-select tw-sb-overlay" style="width:100%;">${ovOpts}</select>
                  </div>
                  <div class="tw-form-field">
                    <label>Map Zoom Override (1–21)</label>
                    <input type="number" min="1" max="21" class="tw-input tw-sb-zoom" placeholder="Auto" value="${escapeHtml(st.map_zoom || '')}">
                  </div>
                </div>
                <div class="tw-sb-grid-2">
                  <div class="tw-form-field">
                    <label>Stop Archival Image</label>
                    <input type="file" accept="image/*" class="tw-sb-img-file" style="font-size:12px;">
                    ${stagedHtml}
                    ${existingThumbHtml}
                  </div>
                  <div class="tw-form-field">
                    <label>Image Caption</label>
                    <input type="text" class="tw-input tw-sb-img-cap" placeholder="Optional photo caption" value="${escapeHtml(st.image_caption || '')}">
                  </div>
                </div>
              </div>
            </details>
          </div>
        </div>`;
    }).join('');

    // Wire quick-create & re-apply active event filter queries after render
    listEl.querySelectorAll('.tw-sb-stop').forEach((card, idx) => {
      const filterInp = card.querySelector('.tw-sb-ev-filter');
      const evSel = card.querySelector('.tw-sb-event');
      if (evSel && window.TW.editor?.wireQuickCreateSelect) {
        window.TW.editor.wireQuickCreateSelect(evSel, 'event');
        evSel.addEventListener('change', () => {
          if (evSel.value === '__new__') return;
          if (steps[idx]) steps[idx].event_id = evSel.value || '';
        });
      }
      if (filterInp && evSel && filterInp.value.trim()) {
        _applyEventFilter(evSel, filterInp.value);
      }
    });
  }

  function _addStop(kind) {
    _syncStepsFromDom();
    steps.push({
      uid: nextUid++,
      id: null,
      kind: kind === 'event' ? 'event' : 'interlude',
      event_id: '',
      event_filter: '',
      heading: '',
      narrative: '',
      replace_event_description: false,
      image_url: null,
      clear_image: false,
      image_file: null,
      image_caption: '',
      map_overlay_id: '',
      map_zoom: '',
    });
    _renderStops();
    const listEl = document.getElementById('m-sb-stops-list');
    const lastCard = listEl?.querySelector('.tw-sb-stop:last-child');
    lastCard?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    (lastCard?.querySelector('.tw-sb-event') || lastCard?.querySelector('.tw-sb-heading'))?.focus();
  }

  function _upsertStoryRowInPopover(story) {
    const list = document.getElementById('m-stories-list');
    if (!list || !story || !story.id) return;
    const { escapeHtml } = window.TW.utils;

    list.querySelector('.tw-stories-empty')?.remove();

    const existingCb = Array.from(list.querySelectorAll('.m-story-cb')).find(
      cb => Number(cb.value) === Number(story.id)
    );
    const wasChecked = existingCb ? existingCb.checked : false;
    if (existingCb) {
      existingCb.closest('.tw-check-row')?.remove();
    }

    const row = document.createElement('div');
    row.className = 'tw-check-row';
    row.style.justifyContent = 'space-between';
    row.innerHTML = `
      <label style="display:flex;align-items:center;gap:8px;min-width:0;flex:1;cursor:pointer;">
        <input type="checkbox" class="m-story-cb" value="${story.id}" data-name="${escapeHtml(story.title)}" ${wasChecked ? 'checked' : ''}>
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(story.title)}</span>
      </label>
      <div style="display:flex;align-items:center;gap:2px;flex-shrink:0;">
        <button type="button" class="tw-btn tw-btn-ghost" data-edit-story="${story.id}" title="Edit Story &amp; Stops" style="padding:2px 6px;font-size:10.5px;color:var(--text-secondary);">
          <i class="fa-solid fa-pen"></i>
        </button>
        <button type="button" class="tw-btn tw-btn-ghost" data-tour-story="${story.id}" title="Start Guided Map Tour for this Story" style="padding:2px 7px;font-size:10.5px;color:var(--emerald);">
          <i class="fa-solid fa-play"></i> Tour
        </button>
      </div>`;

    const existingRows = Array.from(list.querySelectorAll('.tw-check-row'));
    const lowerTitle = String(story.title || '').toLowerCase();
    const insertBefore = existingRows.find(r => {
      const name = (r.querySelector('.m-story-cb')?.dataset.name || '').toLowerCase();
      return lowerTitle.localeCompare(name) < 0;
    });
    if (insertBefore) {
      list.insertBefore(row, insertBefore);
    } else {
      list.appendChild(row);
    }
  }

  function _removeStoryRowFromPopover(storyId) {
    const list = document.getElementById('m-stories-list');
    if (!list) return false;
    const cb = Array.from(list.querySelectorAll('.m-story-cb')).find(
      el => Number(el.value) === Number(storyId)
    );
    const wasChecked = Boolean(cb && cb.checked);
    if (cb) {
      cb.closest('.tw-check-row')?.remove();
    }
    if (!list.querySelector('.tw-check-row')) {
      list.innerHTML = '<div class="tw-stories-empty" style="padding:12px;font-size:12px;color:var(--text-muted);font-style:italic;">No stories found.</div>';
    }
    return wasChecked;
  }

  async function _saveStory(previewAfter = false) {
    if (saving) return;
    _showError('');
    _syncStepsFromDom();

    const title = (document.getElementById('m-sb-title')?.value || '').trim();
    if (!title) {
      _showError('Story title is required.');
      document.getElementById('m-sb-title')?.focus();
      return;
    }

    const seenEvents = new Set();
    for (let i = 0; i < steps.length; i++) {
      const st = steps[i];
      if (st.kind === 'event' && !st.event_id) {
        _showError(`Stop #${i + 1} is an Event Stop — please select an event or remove it.`);
        return;
      }
      if (!st.event_id && !st.heading.trim() && !st.narrative.trim()) {
        _showError(`Stop #${i + 1} must either select an event or include a heading or narrative.`);
        return;
      }
      if (st.event_id) {
        if (seenEvents.has(String(st.event_id))) {
          _showError('Each event can only appear once in a story.');
          return;
        }
        seenEvents.add(String(st.event_id));
      }
      if (st.map_zoom !== '' && st.map_zoom !== null && st.map_zoom !== undefined) {
        const z = Number(st.map_zoom);
        if (!Number.isInteger(z) || z < 1 || z > 21) {
          _showError(`Stop #${i + 1} map zoom must be a whole number between 1 and 21.`);
          return;
        }
      }
    }

    const form = document.getElementById('m-sb-form');
    const tagIds = Array.from(form.querySelectorAll('input[name="sb-tag"]:checked')).map(el => Number(el.value));

    const privateNoteText = (document.getElementById('m-sb-notes')?.value || '').trim();
    const existingNotes = (form._sourcedNotes || []).filter(n => !(n && n.is_private && n.note_type === 'note'));
    const existingPrivate = (form._sourcedNotes || []).find(n => n && n.is_private && n.note_type === 'note');
    const nextNotes = existingNotes.map(n => ({
      id: n.id,
      note_type: n.note_type || 'fact',
      label: n.label || '',
      date_context: n.date_context || '',
      text: n.text || '',
      source_id: n.source_id || null,
      citation_detail: n.citation_detail || '',
      dispute_group: n.dispute_group || '',
      is_private: Boolean(n.is_private),
    }));
    if (privateNoteText) {
      nextNotes.push({
        id: existingPrivate ? existingPrivate.id : undefined,
        note_type: 'note',
        label: 'Researcher Note',
        text: privateNoteText,
        is_private: true,
      });
    }

    const tlVal = document.getElementById('m-sb-timeline')?.value;
    const payload = {
      id: editingId,
      title,
      timeline_id: (tlVal && tlVal !== '__new__') ? Number(tlVal) : null,
      description: document.getElementById('m-sb-description')?.value || '',
      conclusion: document.getElementById('m-sb-conclusion')?.value || '',
      color: document.getElementById('m-sb-color')?.value || '#8B5CF6',
      is_private: Boolean(document.getElementById('m-sb-private')?.checked),
      needs_research: Boolean(document.getElementById('m-sb-research')?.checked),
      sourced_notes: nextNotes,
      clear_cover_image: clearCover,
      tag_ids: tagIds,
      steps: steps.map(st => ({
        id: st.id || null,
        event_id: st.event_id ? Number(st.event_id) : null,
        heading: st.heading || '',
        narrative: st.narrative || '',
        replace_event_description: st.kind === 'event' && Boolean(st.replace_event_description),
        image_caption: st.image_caption || '',
        map_overlay_id: st.map_overlay_id ? Number(st.map_overlay_id) : null,
        map_zoom: (st.map_zoom !== '' && st.map_zoom !== null && st.map_zoom !== undefined) ? Number(st.map_zoom) : null,
        clear_image: Boolean(st.clear_image),
      })),
    };

    const fd = new FormData();
    fd.append('payload', JSON.stringify(payload));
    const coverInput = document.getElementById('m-sb-cover-file');
    if (coverInput && coverInput.files && coverInput.files[0]) {
      fd.append('cover_image', coverInput.files[0]);
    }
    steps.forEach((st, idx) => {
      if (st.image_file) {
        fd.append(`step_image_${idx}`, st.image_file);
      }
    });

    const saveBtn = document.getElementById('m-sb-save');
    const previewBtn = document.getElementById('m-sb-save-preview');
    saving = true;
    if (saveBtn) saveBtn.disabled = true;
    if (previewBtn) previewBtn.disabled = true;

    try {
      const resp = await fetch(window.TIMEWRIT_CONFIG.urls.saveStory, {
        method: 'POST',
        headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
        body: fd,
      });
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.error || 'Unable to save story');
      }

      const savedStory = data.story;
      const isCreate = !editingId;
      const savedCb = onSavedCb;

      _upsertStoryRowInPopover(savedStory);
      closeModal();
      window.TW.editor?.showToast(isCreate ? 'Story created!' : 'Story saved!');

      await window.TW.app?.refresh?.({ preserveWindow: true });

      if (previewAfter) {
        window.TW.views?.openStoryTour(savedStory.id);
      } else if (typeof savedCb === 'function') {
        savedCb(savedStory);
      }
    } catch (err) {
      _showError(err.message || 'Unable to save story.');
    } finally {
      saving = false;
      if (saveBtn) saveBtn.disabled = false;
      if (previewBtn) previewBtn.disabled = false;
    }
  }

  async function _deleteStory() {
    if (!editingId || saving) return;
    if (!window.confirm('Delete this story and all its stops? Linked timeline events will NOT be deleted.')) {
      return;
    }
    _showError('');
    const delBtn = document.getElementById('m-sb-delete');
    saving = true;
    if (delBtn) delBtn.disabled = true;

    try {
      const targetId = editingId;
      const resp = await fetch(`/api/stories/${targetId}/delete/`, {
        method: 'POST',
        headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.error || 'Unable to delete story');
      }

      const wasChecked = _removeStoryRowFromPopover(targetId);
      if (window.TW.views?.getActiveTourStoryId?.() === targetId) {
        window.TW.views.closeStoryTour();
      }
      closeModal();
      window.TW.editor?.showToast('Story deleted.');
      if (wasChecked) {
        await window.TW.app?.refresh?.({ preserveWindow: true });
      }
    } catch (err) {
      _showError(err.message || 'Unable to delete story.');
    } finally {
      saving = false;
      if (delBtn) delBtn.disabled = false;
    }
  }

  function _wireOnce() {
    if (wired) return;
    wired = true;

    document.getElementById('m-sb-close')?.addEventListener('click', closeModal);
    document.getElementById('m-sb-cancel')?.addEventListener('click', closeModal);
    document.getElementById('m-sb-add-event')?.addEventListener('click', () => _addStop('event'));
    document.getElementById('m-sb-add-interlude')?.addEventListener('click', () => _addStop('interlude'));
    document.getElementById('m-sb-delete')?.addEventListener('click', _deleteStory);
    document.getElementById('m-sb-save-preview')?.addEventListener('click', () => _saveStory(true));
    document.getElementById('m-sb-add-tag')?.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const det = e.currentTarget.closest('details');
      if (det) det.open = true;
      window.TW.editor?.openQuickCreateModal?.('tag', {
        onCreated: (item) => {
          const selectedIds = Array.from(document.querySelectorAll('#m-sb-tags input[name="sb-tag"]:checked')).map(c => Number(c.value));
          selectedIds.push(Number(item.id));
          _renderTags(selectedIds);
        },
      });
    });

    document.getElementById('m-sb-form')?.addEventListener('submit', (e) => {
      e.preventDefault();
      _saveStory(false);
    });

    document.getElementById('m-sb-cover-file')?.addEventListener('change', (e) => {
      if (e.target.files && e.target.files[0]) {
        clearCover = false;
      }
      _renderCoverPreview();
    });

    const stopsList = document.getElementById('m-sb-stops-list');
    stopsList?.addEventListener('click', (e) => {
      const moveBtn = e.target.closest('[data-sb-move]');
      if (moveBtn) {
        const idx = Number(moveBtn.dataset.sbIdx);
        const dir = moveBtn.dataset.sbMove;
        _syncStepsFromDom();
        if (dir === 'up' && idx > 0) {
          const tmp = steps[idx - 1];
          steps[idx - 1] = steps[idx];
          steps[idx] = tmp;
          _renderStops();
        } else if (dir === 'down' && idx < steps.length - 1) {
          const tmp = steps[idx + 1];
          steps[idx + 1] = steps[idx];
          steps[idx] = tmp;
          _renderStops();
        }
        return;
      }

      const remBtn = e.target.closest('[data-sb-remove]');
      if (remBtn) {
        const idx = Number(remBtn.dataset.sbRemove);
        _syncStepsFromDom();
        steps.splice(idx, 1);
        _renderStops();
        return;
      }

      const unstageBtn = e.target.closest('.tw-sb-img-unstage');
      if (unstageBtn) {
        const idx = Number(unstageBtn.dataset.sbIdx);
        _syncStepsFromDom();
        if (steps[idx]) {
          steps[idx].image_file = null;
          _renderStops();
        }
      }
    });

    stopsList?.addEventListener('input', (e) => {
      const filterInp = e.target.closest('.tw-sb-ev-filter');
      if (filterInp) {
        const card = filterInp.closest('.tw-sb-stop');
        const sel = card?.querySelector('.tw-sb-event');
        if (sel) _applyEventFilter(sel, filterInp.value);
      }
    });

    stopsList?.addEventListener('change', (e) => {
      const fileInp = e.target.closest('.tw-sb-img-file');
      if (fileInp) {
        const card = fileInp.closest('.tw-sb-stop');
        const idx = Number(card?.dataset.sbIdx);
        _syncStepsFromDom();
        if (steps[idx]) {
          steps[idx].image_file = fileInp.files && fileInp.files[0] ? fileInp.files[0] : null;
          if (steps[idx].image_file) {
            steps[idx].clear_image = false;
          }
          _renderStops();
        }
      }
    });

    _modal()?.addEventListener('click', (e) => {
      if (e.target === _modal()) {
        closeModal();
      }
    });
  }

  async function openCreate(options = {}) {
    _wireOnce();
    editingId = null;
    coverUrl = null;
    clearCover = false;
    steps = [];
    onSavedCb = options.onSaved || null;
    _showError('');

    const titleEl = document.getElementById('m-sb-modal-title');
    if (titleEl) {
      titleEl.innerHTML = '<i class="fa-solid fa-feather" style="color:var(--rose);margin-right:8px;"></i>New Story';
    }
    const adminLink = document.getElementById('m-sb-admin-link');
    adminLink?.classList.add('hidden');
    document.getElementById('m-sb-delete')?.classList.add('hidden');

    document.getElementById('m-sb-title').value = '';
    document.getElementById('m-sb-color').value = '#8B5CF6';
    document.getElementById('m-sb-private').checked = false;
    const researchEl = document.getElementById('m-sb-research');
    if (researchEl) researchEl.checked = false;
    const notesEl = document.getElementById('m-sb-notes');
    if (notesEl) notesEl.value = '';
    document.getElementById('m-sb-cover-file').value = '';
    document.getElementById('m-sb-description').value = '';
    document.getElementById('m-sb-conclusion').value = '';

    try {
      optsCache = await window.TW.editor.loadEditorOptions(true);
    } catch (err) {
      window.TW.editor?.showToast(err.message || 'Unable to load workspace options.', true);
      return;
    }

    _renderCoverPreview();
    _renderTags([]);
    const tlSel = document.getElementById('m-sb-timeline');
    if (tlSel && window.TW.editor?.buildEntityOptionsHtml) {
      const selectedTls = window.TW.api?.getSelectedTimelines?.() || [];
      const editableIds = new Set((optsCache.timelines || []).map(t => Number(t.id)));
      const defaultTl = selectedTls.map(Number).find(id => editableIds.has(id)) || '';
      tlSel.innerHTML = window.TW.editor.buildEntityOptionsHtml(optsCache.timelines || [], defaultTl, '— No Primary Timeline —', '+ Add New Timeline…');
      tlSel.dataset.prevValue = tlSel.value || '';
      window.TW.editor.wireQuickCreateSelect?.(tlSel, 'timeline');
    }
    _renderStops();

    _modal()?.classList.remove('hidden');
    document.getElementById('m-sb-title')?.focus();
  }

  async function openEdit(storyId, options = {}) {
    _wireOnce();
    editingId = Number(storyId);
    coverUrl = null;
    clearCover = false;
    steps = [];
    onSavedCb = options.onSaved || null;
    _showError('');

    const titleEl = document.getElementById('m-sb-modal-title');
    if (titleEl) {
      titleEl.innerHTML = '<i class="fa-solid fa-feather" style="color:var(--rose);margin-right:8px;"></i>Edit Story';
    }

    try {
      const [opts, detailResp] = await Promise.all([
        window.TW.editor.loadEditorOptions(true),
        fetch(`/api/stories/${editingId}/edit/`),
      ]);
      if (!detailResp.ok) {
        const errData = await detailResp.json().catch(() => ({}));
        throw new Error(errData.error || 'Unable to load story details.');
      }
      const detail = await detailResp.json();
      optsCache = opts;

      const s = detail.story || {};
      coverUrl = s.cover_image || null;
      document.getElementById('m-sb-title').value = s.title || '';
      document.getElementById('m-sb-color').value = /^#[0-9a-fA-F]{6}$/.test(s.color || '') ? s.color : '#8B5CF6';
      document.getElementById('m-sb-private').checked = Boolean(s.is_private);
      const researchEl = document.getElementById('m-sb-research');
      if (researchEl) researchEl.checked = Boolean(s.needs_research);
      const sbForm = document.getElementById('m-sb-form');
      if (sbForm) sbForm._sourcedNotes = s.sourced_notes || [];
      const notesEl = document.getElementById('m-sb-notes');
      const privNote = (s.sourced_notes || []).find(n => n && n.is_private && n.note_type === 'note');
      if (notesEl) notesEl.value = privNote ? (privNote.text || '') : '';
      document.getElementById('m-sb-cover-file').value = '';
      document.getElementById('m-sb-description').value = s.description || '';
      document.getElementById('m-sb-conclusion').value = s.conclusion || '';

      const adminLink = document.getElementById('m-sb-admin-link');
      if (adminLink && window.TIMEWRIT_CONFIG?.isStaff) {
        adminLink.href = `/admin/timeline/story/${editingId}/change/`;
        adminLink.classList.remove('hidden');
      } else {
        adminLink?.classList.add('hidden');
      }
      document.getElementById('m-sb-delete')?.classList.remove('hidden');

      steps = (detail.steps || []).map(st => ({
        uid: nextUid++,
        id: st.id,
        kind: st.event_id ? 'event' : 'interlude',
        event_id: st.event_id ? String(st.event_id) : '',
        event_filter: '',
        heading: st.heading || '',
        narrative: st.narrative || '',
        replace_event_description: Boolean(st.replace_event_description),
        image_url: st.image || null,
        clear_image: false,
        image_file: null,
        image_caption: st.image_caption || '',
        map_overlay_id: st.map_overlay_id ? String(st.map_overlay_id) : '',
        map_zoom: (st.map_zoom !== null && st.map_zoom !== undefined) ? String(st.map_zoom) : '',
      }));

      _renderCoverPreview();
      _renderTags(s.tag_ids || []);
      const tlSel = document.getElementById('m-sb-timeline');
      if (tlSel && window.TW.editor?.buildEntityOptionsHtml) {
        tlSel.innerHTML = window.TW.editor.buildEntityOptionsHtml(optsCache.timelines || [], s.timeline_id || '', '— No Primary Timeline —', '+ Add New Timeline…');
        tlSel.dataset.prevValue = tlSel.value || '';
        window.TW.editor.wireQuickCreateSelect?.(tlSel, 'timeline');
      }
      _renderStops();

      _modal()?.classList.remove('hidden');
      document.getElementById('m-sb-title')?.focus();
    } catch (err) {
      window.TW.editor?.showToast(err.message || 'Unable to open Story Builder.', true);
    }
  }

  function closeModal() {
    _modal()?.classList.add('hidden');
    _showError('');
  }

  function handleEscape() {
    const m = _modal();
    if (m && !m.classList.contains('hidden')) {
      closeModal();
      return true;
    }
    return false;
  }

  window.TW.storyBuilder = {
    openCreate,
    openEdit,
    closeModal,
    handleEscape,
  };
})();
