(function () {
  'use strict';

  window.TW = window.TW || {};

  let optionsCache = null;

  const PRECISIONS = [
    ['exact', 'Exact'],
    ['circa', 'Circa (c.)'],
    ['before', 'Before (bef.)'],
    ['after', 'After (aft.)'],
    ['decade', 'Decade'],
  ];

  const GRANULARITIES = [
    ['day', 'Day'],
    ['month', 'Month'],
    ['year', 'Year'],
  ];

  const STATUSES = [
    ['verified', 'Verified'],
    ['unverified', 'Unverified'],
    ['estimate', 'Rough Estimate'],
    ['disputed', 'Disputed'],
  ];

  const GENDERS = [
    ['unknown', 'Unknown'],
    ['male', 'Male'],
    ['female', 'Female'],
    ['non-binary', 'Non-binary'],
    ['intersex', 'Intersex'],
    ['other', 'Other'],
  ];

  function showToast(msg, isError = false) {
    const el = document.getElementById('m-toast');
    if (!el) return;
    el.textContent = msg;
    el.className = `tw-toast ${isError ? 'tw-toast-error' : 'tw-toast-ok'}`;
    el.classList.remove('hidden');
    clearTimeout(el._timer);
    el._timer = setTimeout(() => el.classList.add('hidden'), 3200);
  }

  async function loadEditorOptions(force = false) {
    if (optionsCache && !force) return optionsCache;
    const resp = await fetch(window.TIMEWRIT_CONFIG.urls.editorOptions);
    if (!resp.ok) throw new Error('Unable to load editor options');
    optionsCache = await resp.json();
    return optionsCache;
  }

  function _selectOpts(pairs, selected) {
    const { escapeHtml } = window.TW.utils;
    return pairs.map(([val, label]) =>
      `<option value="${escapeHtml(val)}" ${String(val) === String(selected || '') ? 'selected' : ''}>${escapeHtml(label)}</option>`
    ).join('');
  }

  function _entitySelect(list, selectedId, blankLabel = '— None —') {
    const { escapeHtml } = window.TW.utils;
    const opts = [`<option value="">${escapeHtml(blankLabel)}</option>`];
    (list || []).forEach(item => {
      opts.push(`<option value="${item.id}" ${Number(item.id) === Number(selectedId) ? 'selected' : ''}>${escapeHtml(item.name)}</option>`);
    });
    return opts.join('');
  }

  function _multiChecklist(name, list, selectedIds, searchable = false) {
    const { escapeHtml } = window.TW.utils;
    const selSet = new Set((selectedIds || []).map(Number));
    const searchHtml = searchable
      ? `<input type="text" class="tw-input m-checklist-search" data-target="${name}" placeholder="Filter..." style="padding:4px 8px;font-size:11.5px;margin-bottom:6px;">`
      : '';
    const rows = (list || []).map(item => `
      <label class="tw-check-row m-cl-row" data-cl-group="${name}" data-cl-label="${escapeHtml(item.name.toLowerCase())}" style="padding:3px 6px;font-size:12px;">
        <input type="checkbox" name="${name}" value="${item.id}" ${selSet.has(Number(item.id)) ? 'checked' : ''}>
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(item.name)}</span>
      </label>`).join('');
    return `${searchHtml}<div class="tw-filter-scroll" style="max-height:130px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:6px;padding:4px;">${rows || '<span style="font-size:11.5px;color:var(--text-muted);padding:4px;">None available</span>'}</div>`;
  }

  function _wireChecklistFilters(container) {
    container.querySelectorAll('.m-checklist-search').forEach(inp => {
      inp.addEventListener('input', () => {
        const q = inp.value.trim().toLowerCase();
        const grp = inp.dataset.target;
        container.querySelectorAll(`.m-cl-row[data-cl-group="${grp}"]`).forEach(row => {
          row.style.display = !q || row.dataset.clLabel.includes(q) ? '' : 'none';
        });
      });
    });
  }

  function _imageFieldHtml(currentUrl) {
    const { escapeHtml } = window.TW.utils;
    return `
      <div class="tw-form-field">
        <label>Primary Image</label>
        <div class="tw-img-picker">
          <div class="tw-img-preview-box">
            <img id="m-img-preview" src="${currentUrl ? escapeHtml(currentUrl) : ''}" alt="" class="${currentUrl ? '' : 'hidden'}">
            <i id="m-img-placeholder" class="fa-regular fa-image ${currentUrl ? 'hidden' : ''}"></i>
          </div>
          <div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:6px;">
            <input type="file" name="image" id="m-img-input" accept="image/*" style="font-size:12px;">
            ${currentUrl ? `<label class="tw-check-row" style="padding:0;font-size:11.5px;color:var(--rose);"><input type="checkbox" name="clear_image" id="m-img-clear"> Remove current image</label>` : ''}
          </div>
        </div>
      </div>`;
  }

  function _wireImagePreview(container) {
    const input = container.querySelector('#m-img-input');
    const preview = container.querySelector('#m-img-preview');
    const placeholder = container.querySelector('#m-img-placeholder');
    const clearCb = container.querySelector('#m-img-clear');
    if (!input || !preview || !placeholder) return;

    input.addEventListener('change', () => {
      const file = input.files && input.files[0];
      if (file) {
        preview.src = URL.createObjectURL(file);
        preview.classList.remove('hidden');
        placeholder.classList.add('hidden');
        if (clearCb) clearCb.checked = false;
      }
    });

    if (clearCb) {
      clearCb.addEventListener('change', () => {
        if (clearCb.checked) {
          input.value = '';
          preview.classList.add('hidden');
          placeholder.classList.remove('hidden');
        } else if (preview.getAttribute('src')) {
          preview.classList.remove('hidden');
          placeholder.classList.add('hidden');
        }
      });
    }
  }

  function _postMultipartSave(url, payload, form) {
    const fd = new FormData();
    const clearCb = form.querySelector('input[name="clear_image"]');
    if (clearCb && clearCb.checked) payload.clear_image = true;
    fd.append('payload', JSON.stringify(payload));
    const fileInput = form.querySelector('input[name="image"]');
    if (fileInput && fileInput.files && fileInput.files[0]) {
      fd.append('image', fileInput.files[0]);
    }
    return fetch(url, {
      method: 'POST',
      headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
      body: fd,
    });
  }

  function _sourcesFieldHtml(sourcesList, selectedIds) {
    return `
      <div class="tw-form-field">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <label>Primary Sources (Citations)</label>
          <button type="button" class="tw-btn tw-btn-ghost m-toggle-quick-source" style="padding:2px 6px;font-size:11px;color:var(--accent-text);">+ New Source</button>
        </div>
        <div class="m-quick-source-box hidden" style="padding:8px;background:var(--accent-soft);border:1px solid var(--accent-border);border-radius:6px;margin-bottom:6px;display:flex;flex-direction:column;gap:6px;">
          <input type="text" class="tw-input m-qs-title" placeholder="Source title * (e.g. Tombstone Epitaph, Oct 27, 1881)" style="padding:5px 8px;font-size:12px;">
          <div class="tw-form-row">
            <input type="text" class="tw-input m-qs-author" placeholder="Author (optional)" style="padding:5px 8px;font-size:12px;">
            <input type="text" class="tw-input m-qs-date" placeholder="Pub. Date (optional)" style="padding:5px 8px;font-size:12px;">
          </div>
          <div class="tw-form-row">
            <select class="tw-select m-qs-tier" style="width:100%;font-size:12px;" title="Source Reliability Tier">
              <option value="unspecified">Tier: Unspecified</option>
              <option value="primary">Primary Record (Official / Eyewitness)</option>
              <option value="contemporary">Contemporary Press / Letter</option>
              <option value="memoir">Later Memoir / Recollection</option>
              <option value="secondary">Secondary History / Biography</option>
              <option value="folklore">Folklore / Unverified Legend</option>
            </select>
            <input type="url" class="tw-input m-qs-url" placeholder="URL (optional)" style="padding:5px 8px;font-size:12px;">
          </div>
          <div style="display:flex;justify-content:flex-end;">
            <button type="button" class="tw-btn tw-btn-primary m-qs-save" style="padding:5px 10px;font-size:11.5px;">Add Source</button>
          </div>
        </div>
        ${_multiChecklist('description_source_ids', sourcesList, selectedIds, true)}
      </div>`;
  }

  function _wireQuickSourceAdd(container) {
    const toggleBtn = container.querySelector('.m-toggle-quick-source');
    const box = container.querySelector('.m-quick-source-box');
    const saveBtn = container.querySelector('.m-qs-save');
    if (!toggleBtn || !box || !saveBtn) return;

    toggleBtn.addEventListener('click', () => box.classList.toggle('hidden'));
    saveBtn.addEventListener('click', async () => {
      const titleInp = box.querySelector('.m-qs-title');
      const title = titleInp.value.trim();
      if (!title) { showToast('Enter a source title first.', true); return; }
      saveBtn.disabled = true;
      try {
        const resp = await fetch(window.TIMEWRIT_CONFIG.urls.saveSource, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          body: JSON.stringify({
            title,
            author: box.querySelector('.m-qs-author').value.trim(),
            publication_date: box.querySelector('.m-qs-date').value.trim(),
            source_tier: box.querySelector('.m-qs-tier').value,
            url: box.querySelector('.m-qs-url').value.trim(),
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Could not create source');
        const src = data.source;
        if (optionsCache && optionsCache.sources) optionsCache.sources.unshift(src);

        // Prepend checked row directly into the sources checklist
        const listEl = box.parentElement.querySelector('.tw-filter-scroll');
        if (listEl) {
          const { escapeHtml } = window.TW.utils;
          const lbl = document.createElement('label');
          lbl.className = 'tw-check-row m-cl-row';
          lbl.dataset.clGroup = 'description_source_ids';
          lbl.dataset.clLabel = src.name.toLowerCase();
          lbl.style.cssText = 'padding:3px 6px;font-size:12px;';
          lbl.innerHTML = `<input type="checkbox" name="description_source_ids" value="${src.id}" checked><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(src.name)}</span>`;
          listEl.prepend(lbl);
        }
        titleInp.value = '';
        box.querySelector('.m-qs-author').value = '';
        box.querySelector('.m-qs-date').value = '';
        box.querySelector('.m-qs-tier').value = 'unspecified';
        box.querySelector('.m-qs-url').value = '';
        box.classList.add('hidden');
        showToast('Source created & attached!');
      } catch (err) {
        showToast(err.message, true);
      } finally {
        saveBtn.disabled = false;
      }
    });
  }

  function _openEditorShell(eyebrow, title, adminUrl, formHtml) {
    const drawer = document.getElementById('m-inspector');
    const backdrop = document.getElementById('m-inspector-backdrop');
    document.getElementById('m-inspector-eyebrow').textContent = eyebrow;
    document.getElementById('m-inspector-title').textContent = title;
    document.getElementById('m-inspector-edit-btn')?.classList.add('hidden');

    const adminLink = document.getElementById('m-inspector-admin-link');
    if (adminLink) {
      if (adminUrl) {
        adminLink.href = adminUrl;
        adminLink.classList.remove('hidden');
      } else {
        adminLink.classList.add('hidden');
      }
    }

    const body = document.getElementById('m-inspector-body');
    body.innerHTML = formHtml;
    _wireChecklistFilters(body);
    _wireImagePreview(body);
    _wireQuickSourceAdd(body);

    backdrop.classList.remove('hidden');
    drawer.classList.add('open');
    return body;
  }

  // -------------------------------------------------------------------------
  // 1. Inline Event Editor (Create / Edit)
  // -------------------------------------------------------------------------
  async function openEventEditor(eventId = null) {
    const isNew = !eventId;
    const adminUrl = isNew
      ? '/admin/timeline/timelineevent/add/'
      : `/admin/timeline/timelineevent/${eventId}/change/`;

    _openEditorShell(isNew ? 'New Event' : 'Edit Event', 'Loading...', adminUrl,
      `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading editor...</div>`);

    try {
      const [opts, detail] = await Promise.all([
        loadEditorOptions(),
        isNew ? Promise.resolve(null) : fetch(`/api/events/${eventId}/`).then(r => r.json()),
      ]);
      const ev = detail ? detail.event : {
        event_title: '',
        description: '',
        start_date: '',
        start_date_precision: 'exact',
        start_date_granularity: 'day',
        end_date: '',
        end_date_precision: 'exact',
        end_date_granularity: 'day',
        location_id: '',
        end_location_id: '',
        status: 'unverified',
        is_private: false,
        needs_research: false,
        link: '',
        researcher_notes: '',
        timeline_ids: window.TW.api.getSelectedTimelines().map(Number),
        person_ids: [],
        tag_ids: [],
      };

      const { escapeHtml } = window.TW.utils;
      const parentEventChoices = (opts.events || []).filter(e => Number(e.id) !== Number(eventId));
      const html = `
        <form id="m-inline-edit-form" class="tw-edit-form">
          <div class="tw-form-field">
            <label>Title *</label>
            <input type="text" name="title" class="tw-input" value="${escapeHtml(ev.event_title || ev.content || '')}" required>
          </div>

          <div class="tw-form-field">
            <label>Parent Event (Optional — Nest Under)</label>
            <select name="parent_id" class="tw-select" style="width:100%;">${_entitySelect(parentEventChoices, ev.parent_id, '— Top-Level Event —')}</select>
          </div>

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Status</label>
              <select name="status" class="tw-select" style="width:100%;">${_selectOpts(STATUSES, ev.status)}</select>
            </div>
            <div class="tw-form-field" style="justify-content:flex-end;gap:12px;flex-direction:row;align-items:center;padding-top:16px;">
              <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private" ${ev.is_private ? 'checked' : ''}> Private</label>
              <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="needs_research" ${ev.needs_research ? 'checked' : ''}> Needs Research</label>
            </div>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Start Date *</label>
              <input type="date" name="start_date" class="tw-input" value="${escapeHtml(ev.start_date || '')}" required>
            </div>
            <div class="tw-form-field">
              <label>Precision</label>
              <select name="start_date_precision" class="tw-select" style="width:100%;">${_selectOpts(PRECISIONS, ev.start_date_precision)}</select>
            </div>
            <div class="tw-form-field">
              <label>Granularity</label>
              <select name="start_date_granularity" class="tw-select" style="width:100%;">${_selectOpts(GRANULARITIES, ev.start_date_granularity)}</select>
            </div>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>End Date</label>
              <input type="date" name="end_date" class="tw-input" value="${escapeHtml(ev.end_date || '')}">
            </div>
            <div class="tw-form-field">
              <label>Precision</label>
              <select name="end_date_precision" class="tw-select" style="width:100%;">${_selectOpts(PRECISIONS, ev.end_date_precision)}</select>
            </div>
            <div class="tw-form-field">
              <label>Granularity</label>
              <select name="end_date_granularity" class="tw-select" style="width:100%;">${_selectOpts(GRANULARITIES, ev.end_date_granularity)}</select>
            </div>
          </div>

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Location</label>
              <select name="location_id" class="tw-select" style="width:100%;">${_entitySelect(opts.locations, ev.location_id)}</select>
            </div>
            <div class="tw-form-field">
              <label>Destination (Journey)</label>
              <select name="end_location_id" class="tw-select" style="width:100%;">${_entitySelect(opts.locations, ev.end_location_id)}</select>
            </div>
          </div>

          ${_imageFieldHtml(ev.image)}

          ${!isNew ? `
          <div class="tw-form-field">
            <label>Additional Gallery Photos</label>
            <div id="m-ev-gallery-list" style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
              ${(ev.gallery_images || []).map(g => `
                <div class="m-gal-item" data-gal-id="${g.id}" style="position:relative;width:72px;">
                  <img src="${escapeHtml(g.url)}" alt="${escapeHtml(g.caption || '')}" title="${escapeHtml(g.caption || '')}" style="width:72px;height:56px;object-fit:cover;border-radius:6px;border:1px solid var(--border-subtle);display:block;">
                  <button type="button" data-del-gal="${g.id}" title="Delete gallery photo" style="position:absolute;top:-5px;right:-5px;width:18px;height:18px;border-radius:999px;border:none;background:var(--rose);color:#fff;font-size:11px;line-height:1;cursor:pointer;display:flex;align-items:center;justify-content:center;">&times;</button>
                  ${g.caption ? `<div style="font-size:9.5px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;">${escapeHtml(g.caption)}</div>` : ''}
                </div>`).join('')}
            </div>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding:8px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:6px;">
              <input type="file" id="m-gal-file" accept="image/*" style="font-size:11.5px;flex:1;min-width:140px;">
              <input type="text" id="m-gal-caption" class="tw-input" placeholder="Caption (optional)" style="padding:4px 8px;font-size:11.5px;width:150px;">
              <button type="button" id="m-gal-upload-btn" class="tw-btn tw-btn-soft" style="padding:4px 9px;font-size:11.5px;"><i class="fa-solid fa-plus"></i> Add Photo</button>
            </div>
          </div>` : ''}

          <div class="tw-form-field">
            <label>Description (Markdown)</label>
            <textarea name="description" rows="5" class="tw-textarea">${escapeHtml(ev.description || '')}</textarea>
          </div>

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Timelines</label>
              ${_multiChecklist('timeline_ids', opts.timelines, ev.timeline_ids)}
            </div>
            <div class="tw-form-field">
              <label>People Involved</label>
              ${_multiChecklist('person_ids', opts.people, ev.person_ids, true)}
            </div>
          </div>

          ${_sourcesFieldHtml(opts.sources, ev.description_source_ids)}

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Wikipedia URL</label>
              <input type="url" name="wikipedia_url" class="tw-input" value="${escapeHtml(ev.wikipedia_url || '')}" placeholder="https://en.wikipedia.org/wiki/...">
            </div>
            <div class="tw-form-field">
              <label>External Reference URL</label>
              <input type="url" name="link" class="tw-input" value="${escapeHtml(ev.link || '')}" placeholder="https://...">
            </div>
          </div>

          <div class="tw-form-field">
            <label>Private Researcher Notes</label>
            <textarea name="researcher_notes" rows="2" class="tw-textarea">${escapeHtml(ev.researcher_notes || '')}</textarea>
          </div>

          <div id="m-edit-error" style="color:var(--rose);font-size:12px;display:none;"></div>

          <div class="tw-edit-footer">
            <a href="${adminUrl}" target="_blank" class="tw-btn tw-btn-ghost" style="font-size:11.5px;">
              <i class="fa-solid fa-arrow-up-right-from-square"></i> Full Admin
            </a>
            <div style="display:flex;gap:8px;">
              <button type="button" id="m-edit-cancel" class="tw-btn">Cancel</button>
              <button type="submit" id="m-edit-save" class="tw-btn tw-btn-primary"><i class="fa-solid fa-check"></i> Save Event</button>
            </div>
          </div>
        </form>`;

      const body = _openEditorShell(isNew ? 'Create Event' : 'Editing Event', isNew ? 'New Historical Event' : (ev.event_title || ev.content), adminUrl, html);
      body.querySelector('#m-edit-cancel').onclick = () => isNew ? window.TW.inspector.closeDrawer() : window.TW.inspector.openEvent(eventId);

      // Wire Inline Event Gallery upload / delete
      if (!isNew) {
        const galList = body.querySelector('#m-ev-gallery-list');
        const galBtn = body.querySelector('#m-gal-upload-btn');
        const galFile = body.querySelector('#m-gal-file');
        const galCap = body.querySelector('#m-gal-caption');

        const bindGalDelete = (btn) => {
          btn.onclick = async () => {
            const imgId = Number(btn.dataset.delGal);
            if (!window.confirm('Delete this gallery photo?')) return;
            try {
              const r = await fetch(`/api/events/gallery/${imgId}/delete/`, {
                method: 'POST',
                headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
              });
              if (!r.ok) throw new Error('Could not delete gallery photo');
              btn.closest('.m-gal-item')?.remove();
              showToast('Gallery photo removed.');
              window.TW.app.refresh({ preserveWindow: true });
            } catch (err) {
              showToast(err.message, true);
            }
          };
        };
        galList?.querySelectorAll('[data-del-gal]').forEach(bindGalDelete);

        if (galBtn && galFile) {
          galBtn.onclick = async () => {
            const file = galFile.files && galFile.files[0];
            if (!file) { showToast('Choose an image file first.', true); return; }
            galBtn.disabled = true;
            try {
              const fd = new FormData();
              fd.append('image', file);
              fd.append('caption', galCap ? galCap.value.trim() : '');
              const r = await fetch(`/api/events/${eventId}/gallery/add/`, {
                method: 'POST',
                headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
                body: fd,
              });
              const data = await r.json();
              if (!r.ok) throw new Error(data.error || 'Upload failed');
              const g = data.image;
              const div = document.createElement('div');
              div.className = 'm-gal-item';
              div.dataset.galId = g.id;
              div.style.cssText = 'position:relative;width:72px;';
              div.innerHTML = `
                <img src="${escapeHtml(g.url)}" alt="${escapeHtml(g.caption || '')}" title="${escapeHtml(g.caption || '')}" style="width:72px;height:56px;object-fit:cover;border-radius:6px;border:1px solid var(--border-subtle);display:block;">
                <button type="button" data-del-gal="${g.id}" title="Delete gallery photo" style="position:absolute;top:-5px;right:-5px;width:18px;height:18px;border-radius:999px;border:none;background:var(--rose);color:#fff;font-size:11px;line-height:1;cursor:pointer;display:flex;align-items:center;justify-content:center;">&times;</button>
                ${g.caption ? `<div style="font-size:9.5px;color:var(--text-muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px;">${escapeHtml(g.caption)}</div>` : ''}`;
              galList?.appendChild(div);
              bindGalDelete(div.querySelector('[data-del-gal]'));
              galFile.value = '';
              if (galCap) galCap.value = '';
              showToast('Gallery photo added!');
              window.TW.app.refresh({ preserveWindow: true });
            } catch (err) {
              showToast(err.message, true);
            } finally {
              galBtn.disabled = false;
            }
          };
        }
      }

      body.querySelector('#m-inline-edit-form').onsubmit = async (e) => {
        e.preventDefault();
        const form = e.target;
        const btn = form.querySelector('#m-edit-save');
        const errEl = form.querySelector('#m-edit-error');
        btn.disabled = true;
        errEl.style.display = 'none';

        const payload = {
          id: eventId || undefined,
          title: form.title.value,
          parent_id: form.parent_id.value ? Number(form.parent_id.value) : null,
          status: form.status.value,
          is_private: form.is_private.checked,
          needs_research: form.needs_research.checked,
          start_date: form.start_date.value,
          start_date_precision: form.start_date_precision.value,
          start_date_granularity: form.start_date_granularity.value,
          end_date: form.end_date.value || null,
          end_date_precision: form.end_date_precision.value,
          end_date_granularity: form.end_date_granularity.value,
          location_id: form.location_id.value ? Number(form.location_id.value) : null,
          end_location_id: form.end_location_id.value ? Number(form.end_location_id.value) : null,
          description: form.description.value,
          link: form.link.value,
          wikipedia_url: form.wikipedia_url.value,
          researcher_notes: form.researcher_notes.value,
          timeline_ids: Array.from(form.querySelectorAll('input[name="timeline_ids"]:checked')).map(c => Number(c.value)),
          person_ids: Array.from(form.querySelectorAll('input[name="person_ids"]:checked')).map(c => Number(c.value)),
          description_source_ids: Array.from(form.querySelectorAll('input[name="description_source_ids"]:checked')).map(c => Number(c.value)),
        };

        try {
          const resp = await _postMultipartSave(window.TIMEWRIT_CONFIG.urls.saveEvent, payload, form);
          const res = await resp.json();
          if (!resp.ok) throw new Error(res.error || 'Save failed');
          optionsCache = null;
          showToast(isNew ? 'Event created!' : 'Event saved!');
          await window.TW.app.refresh({ preserveWindow: true });
          window.TW.inspector.openEvent(res.id);
        } catch (err) {
          errEl.textContent = err.message;
          errEl.style.display = 'block';
          btn.disabled = false;
        }
      };
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // -------------------------------------------------------------------------
  // 2. Inline Person Editor (Create / Edit)
  // -------------------------------------------------------------------------
  async function openPersonEditor(personId = null) {
    const isNew = !personId;
    const adminUrl = isNew
      ? '/admin/timeline/person/add/'
      : `/admin/timeline/person/${personId}/change/`;

    _openEditorShell(isNew ? 'New Person' : 'Edit Person', 'Loading...', adminUrl,
      `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading editor...</div>`);

    try {
      const [opts, p] = await Promise.all([
        loadEditorOptions(),
        isNew ? Promise.resolve({}) : window.TW.api.fetchPersonDetail(personId),
      ]);

      const { escapeHtml } = window.TW.utils;
      const html = `
        <form id="m-inline-edit-form" class="tw-edit-form">
          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Full Name *</label>
              <input type="text" name="name" class="tw-input" value="${escapeHtml(p.name || '')}" required>
            </div>
            <div class="tw-form-field">
              <label>Disambiguation</label>
              <input type="text" name="disambiguation" class="tw-input" value="${escapeHtml(p.disambiguation || '')}" placeholder="e.g. 'The Younger'">
            </div>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Gender</label>
              <select name="gender" class="tw-select" style="width:100%;">${_selectOpts(GENDERS, p.gender || 'unknown')}</select>
            </div>
            <div class="tw-form-field">
              <label>Status</label>
              <select name="status" class="tw-select" style="width:100%;">${_selectOpts(STATUSES, p.status || 'unverified')}</select>
            </div>
            <div class="tw-form-field" style="justify-content:flex-end;gap:8px;flex-direction:row;align-items:center;padding-top:16px;">
              <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private" ${p.is_private ? 'checked' : ''}> Private</label>
              <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="needs_research" ${p.needs_research ? 'checked' : ''}> Research</label>
            </div>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Birth Date</label>
              <input type="date" name="birth_date" class="tw-input" value="${escapeHtml(p.birth_date || '')}">
            </div>
            <div class="tw-form-field">
              <label>Precision</label>
              <select name="birth_date_precision" class="tw-select" style="width:100%;">${_selectOpts(PRECISIONS, p.birth_date_precision || 'exact')}</select>
            </div>
            <div class="tw-form-field">
              <label>Granularity</label>
              <select name="birth_date_granularity" class="tw-select" style="width:100%;">${_selectOpts(GRANULARITIES, p.birth_date_granularity || 'day')}</select>
            </div>
          </div>

          <div class="tw-form-field">
            <label>Birth Location</label>
            <select name="birth_location_id" class="tw-select" style="width:100%;">${_entitySelect(opts.locations, p.birth_location_id)}</select>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Death Date</label>
              <input type="date" name="death_date" class="tw-input" value="${escapeHtml(p.death_date || '')}">
            </div>
            <div class="tw-form-field">
              <label>Precision</label>
              <select name="death_date_precision" class="tw-select" style="width:100%;">${_selectOpts(PRECISIONS, p.death_date_precision || 'exact')}</select>
            </div>
            <div class="tw-form-field">
              <label>Granularity</label>
              <select name="death_date_granularity" class="tw-select" style="width:100%;">${_selectOpts(GRANULARITIES, p.death_date_granularity || 'day')}</select>
            </div>
          </div>

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Death Location</label>
              <select name="death_location_id" class="tw-select" style="width:100%;">${_entitySelect(opts.locations, p.death_location_id)}</select>
            </div>
            <div class="tw-form-field">
              <label>Burial Site</label>
              <input type="text" name="burial_location" class="tw-input" value="${escapeHtml(p.burial_location || '')}">
            </div>
          </div>

          ${_imageFieldHtml(p.image)}

          <div class="tw-form-field">
            <label>Biography (Markdown)</label>
            <textarea name="description" rows="4" class="tw-textarea">${escapeHtml(p.description || '')}</textarea>
          </div>

          ${_sourcesFieldHtml(opts.sources, p.description_source_ids)}

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Wikipedia URL</label>
              <input type="url" name="wikipedia_url" class="tw-input" value="${escapeHtml(p.wikipedia_url || '')}" placeholder="https://en.wikipedia.org/wiki/...">
            </div>
            <div class="tw-form-field">
              <label>External Reference URL</label>
              <input type="url" name="link" class="tw-input" value="${escapeHtml(p.link || '')}" placeholder="https://...">
            </div>
          </div>

          <div class="tw-form-field">
            <label>Private Researcher Notes</label>
            <textarea name="researcher_notes" rows="2" class="tw-textarea">${escapeHtml(p.researcher_notes || '')}</textarea>
          </div>

          <div id="m-edit-error" style="color:var(--rose);font-size:12px;display:none;"></div>

          <div class="tw-edit-footer">
            <a href="${adminUrl}" target="_blank" class="tw-btn tw-btn-ghost" style="font-size:11.5px;">
              <i class="fa-solid fa-arrow-up-right-from-square"></i> Full Admin
            </a>
            <div style="display:flex;gap:8px;">
              <button type="button" id="m-edit-cancel" class="tw-btn">Cancel</button>
              <button type="submit" id="m-edit-save" class="tw-btn tw-btn-primary"><i class="fa-solid fa-check"></i> Save Person</button>
            </div>
          </div>
        </form>`;

      const body = _openEditorShell(isNew ? 'Create Person' : 'Editing Person', isNew ? 'New Historical Person' : p.name, adminUrl, html);
      body.querySelector('#m-edit-cancel').onclick = () => isNew ? window.TW.inspector.closeDrawer() : window.TW.inspector.openPerson(personId);
      body.querySelector('#m-inline-edit-form').onsubmit = async (e) => {
        e.preventDefault();
        const form = e.target;
        const btn = form.querySelector('#m-edit-save');
        const errEl = form.querySelector('#m-edit-error');
        btn.disabled = true;
        errEl.style.display = 'none';

        const payload = {
          id: personId || undefined,
          name: form.name.value,
          disambiguation: form.disambiguation.value,
          gender: form.gender.value,
          status: form.status.value,
          is_private: form.is_private.checked,
          needs_research: form.needs_research.checked,
          birth_date: form.birth_date.value || null,
          birth_date_precision: form.birth_date_precision.value,
          birth_date_granularity: form.birth_date_granularity.value,
          birth_location_id: form.birth_location_id.value ? Number(form.birth_location_id.value) : null,
          death_date: form.death_date.value || null,
          death_date_precision: form.death_date_precision.value,
          death_date_granularity: form.death_date_granularity.value,
          death_location_id: form.death_location_id.value ? Number(form.death_location_id.value) : null,
          burial_location: form.burial_location.value,
          description: form.description.value,
          link: form.link.value,
          wikipedia_url: form.wikipedia_url.value,
          researcher_notes: form.researcher_notes.value,
          description_source_ids: Array.from(form.querySelectorAll('input[name="description_source_ids"]:checked')).map(c => Number(c.value)),
        };

        try {
          const resp = await _postMultipartSave(window.TIMEWRIT_CONFIG.urls.savePerson, payload, form);
          const res = await resp.json();
          if (!resp.ok) throw new Error(res.error || 'Save failed');
          optionsCache = null;
          showToast(isNew ? 'Person created!' : 'Person saved!');
          await window.TW.app.refresh({ preserveWindow: true });
          window.TW.inspector.openPerson(res.id);
        } catch (err) {
          errEl.textContent = err.message;
          errEl.style.display = 'block';
          btn.disabled = false;
        }
      };
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // -------------------------------------------------------------------------
  // 3. Inline Location Editor (Create / Edit)
  // -------------------------------------------------------------------------
  async function openLocationEditor(locationId = null) {
    const isNew = !locationId;
    const adminUrl = isNew
      ? '/admin/timeline/location/add/'
      : `/admin/timeline/location/${locationId}/change/`;

    _openEditorShell(isNew ? 'New Location' : 'Edit Location', 'Loading...', adminUrl,
      `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading editor...</div>`);

    try {
      const [opts, loc] = await Promise.all([
        loadEditorOptions(),
        isNew ? Promise.resolve({}) : window.TW.api.fetchLocationDetail(locationId),
      ]);

      const { escapeHtml } = window.TW.utils;
      const parentChoices = (opts.locations || []).filter(l => Number(l.id) !== Number(locationId));
      const html = `
        <form id="m-inline-edit-form" class="tw-edit-form">
          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Location Name *</label>
              <input type="text" name="name" class="tw-input" value="${escapeHtml(loc.name || '')}" required>
            </div>
            <div class="tw-form-field">
              <label>Parent Region</label>
              <select name="parent_id" class="tw-select" style="width:100%;">${_entitySelect(parentChoices, loc.parent_id)}</select>
            </div>
          </div>

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Coordinates (lat, lng)</label>
              <input type="text" name="coordinates" class="tw-input" value="${escapeHtml(loc.coordinates || '')}" placeholder="e.g. 31.7126, -110.0676">
            </div>
            <div class="tw-form-field">
              <label>Status</label>
              <select name="status" class="tw-select" style="width:100%;">${_selectOpts(STATUSES, loc.status || 'unverified')}</select>
            </div>
          </div>

          <div style="display:flex;gap:16px;align-items:center;">
            <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private" ${loc.is_private ? 'checked' : ''}> Private</label>
            <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="needs_research" ${loc.needs_research ? 'checked' : ''}> Needs Research</label>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Established</label>
              <input type="date" name="established_date" class="tw-input" value="${escapeHtml(loc.established_date || '')}">
            </div>
            <div class="tw-form-field">
              <label>Precision</label>
              <select name="established_date_precision" class="tw-select" style="width:100%;">${_selectOpts(PRECISIONS, loc.established_date_precision || 'exact')}</select>
            </div>
            <div class="tw-form-field">
              <label>Granularity</label>
              <select name="established_date_granularity" class="tw-select" style="width:100%;">${_selectOpts(GRANULARITIES, loc.established_date_granularity || 'day')}</select>
            </div>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Ceased</label>
              <input type="date" name="ceased_date" class="tw-input" value="${escapeHtml(loc.ceased_date || '')}">
            </div>
            <div class="tw-form-field">
              <label>Precision</label>
              <select name="ceased_date_precision" class="tw-select" style="width:100%;">${_selectOpts(PRECISIONS, loc.ceased_date_precision || 'exact')}</select>
            </div>
            <div class="tw-form-field">
              <label>Granularity</label>
              <select name="ceased_date_granularity" class="tw-select" style="width:100%;">${_selectOpts(GRANULARITIES, loc.ceased_date_granularity || 'day')}</select>
            </div>
          </div>

          ${_imageFieldHtml(loc.image)}

          <div class="tw-form-field">
            <label>Description (Markdown)</label>
            <textarea name="description" rows="4" class="tw-textarea">${escapeHtml(loc.description || '')}</textarea>
          </div>

          ${_sourcesFieldHtml(opts.sources, loc.description_source_ids)}

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Wikipedia URL</label>
              <input type="url" name="wikipedia_url" class="tw-input" value="${escapeHtml(loc.wikipedia_url || '')}" placeholder="https://en.wikipedia.org/wiki/...">
            </div>
            <div class="tw-form-field">
              <label>External Reference URL</label>
              <input type="url" name="link" class="tw-input" value="${escapeHtml(loc.link || '')}" placeholder="https://...">
            </div>
          </div>

          <div class="tw-form-field">
            <label>Private Researcher Notes</label>
            <textarea name="researcher_notes" rows="2" class="tw-textarea">${escapeHtml(loc.researcher_notes || '')}</textarea>
          </div>

          <div id="m-edit-error" style="color:var(--rose);font-size:12px;display:none;"></div>

          <div class="tw-edit-footer">
            <a href="${adminUrl}" target="_blank" class="tw-btn tw-btn-ghost" style="font-size:11.5px;">
              <i class="fa-solid fa-arrow-up-right-from-square"></i> Full Admin
            </a>
            <div style="display:flex;gap:8px;">
              <button type="button" id="m-edit-cancel" class="tw-btn">Cancel</button>
              <button type="submit" id="m-edit-save" class="tw-btn tw-btn-primary"><i class="fa-solid fa-check"></i> Save Location</button>
            </div>
          </div>
        </form>`;

      const body = _openEditorShell(isNew ? 'Create Location' : 'Editing Location', isNew ? 'New Historical Location' : loc.name, adminUrl, html);
      body.querySelector('#m-edit-cancel').onclick = () => isNew ? window.TW.inspector.closeDrawer() : window.TW.inspector.openLocation(locationId);
      body.querySelector('#m-inline-edit-form').onsubmit = async (e) => {
        e.preventDefault();
        const form = e.target;
        const btn = form.querySelector('#m-edit-save');
        const errEl = form.querySelector('#m-edit-error');
        btn.disabled = true;
        errEl.style.display = 'none';

        const payload = {
          id: locationId || undefined,
          name: form.name.value,
          parent_id: form.parent_id.value ? Number(form.parent_id.value) : null,
          coordinates: form.coordinates.value,
          status: form.status.value,
          is_private: form.is_private.checked,
          needs_research: form.needs_research.checked,
          established_date: form.established_date.value || null,
          established_date_precision: form.established_date_precision.value,
          established_date_granularity: form.established_date_granularity.value,
          ceased_date: form.ceased_date.value || null,
          ceased_date_precision: form.ceased_date_precision.value,
          ceased_date_granularity: form.ceased_date_granularity.value,
          description: form.description.value,
          link: form.link.value,
          wikipedia_url: form.wikipedia_url.value,
          researcher_notes: form.researcher_notes.value,
          description_source_ids: Array.from(form.querySelectorAll('input[name="description_source_ids"]:checked')).map(c => Number(c.value)),
        };

        try {
          const resp = await _postMultipartSave(window.TIMEWRIT_CONFIG.urls.saveLocation, payload, form);
          const res = await resp.json();
          if (!resp.ok) throw new Error(res.error || 'Save failed');
          optionsCache = null;
          showToast(isNew ? 'Location created!' : 'Location saved!');
          await window.TW.app.refresh({ preserveWindow: true });
          window.TW.inspector.openLocation(res.id);
        } catch (err) {
          errEl.textContent = err.message;
          errEl.style.display = 'block';
          btn.disabled = false;
        }
      };
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // -------------------------------------------------------------------------
  // Spreadsheet-Style Bulk Event Entry Modal
  // -------------------------------------------------------------------------
  let bulkWired = false;
  let bulkOptions = null;

  function _renumberBulkRows() {
    const tbody = document.getElementById('m-bulk-tbody');
    if (!tbody) return;
    Array.from(tbody.querySelectorAll('tr.m-bulk-row')).forEach((tr, idx) => {
      const numCell = tr.querySelector('.m-bulk-idx');
      if (numCell) numCell.textContent = idx + 1;
    });
  }

  function _appendBulkRow(seed = {}) {
    const tbody = document.getElementById('m-bulk-tbody');
    if (!tbody || !bulkOptions) return;
    const { escapeHtml } = window.TW.utils;
    const selectedPeople = new Set((seed.person_ids || []).map(Number));

    const tr = document.createElement('tr');
    tr.className = 'm-bulk-row';
    tr.style.borderBottom = '1px solid var(--border-subtle)';
    tr.innerHTML = `
      <td class="m-bulk-idx" style="padding:5px 4px;color:var(--text-muted);font-weight:600;text-align:center;"></td>
      <td style="padding:4px;"><input type="text" class="tw-input m-bk-title" value="${escapeHtml(seed.title || '')}" placeholder="Event title" style="padding:5px 7px;font-size:12px;"></td>
      <td style="padding:4px;"><input type="date" class="tw-input m-bk-start" value="${escapeHtml(seed.start_date || '')}" style="padding:5px 6px;font-size:11.5px;"></td>
      <td style="padding:4px;"><input type="date" class="tw-input m-bk-end" value="${escapeHtml(seed.end_date || '')}" style="padding:5px 6px;font-size:11.5px;"></td>
      <td style="padding:4px;"><select class="tw-select m-bk-loc" style="width:100%;font-size:11.5px;">${_entitySelect(bulkOptions.locations, seed.location_id, '— Location —')}</select></td>
      <td style="padding:4px;position:relative;">
        <button type="button" class="tw-btn m-bk-people-btn" style="width:100%;justify-content:space-between;padding:5px 7px;font-size:11.5px;">
          <span class="m-bk-people-lbl">${selectedPeople.size ? `${selectedPeople.size} selected` : 'People...'}</span>
          <i class="fa-solid fa-chevron-down" style="font-size:9px;opacity:.6;"></i>
        </button>
        <div class="m-bk-people-pop hidden" style="position:absolute;top:100%;left:4px;z-index:40;width:210px;background:var(--bg-surface);border:1px solid var(--border-default);border-radius:8px;box-shadow:var(--shadow-lg);padding:6px;">
          <input type="text" class="tw-input m-bk-people-search" placeholder="Filter people..." style="padding:4px 7px;font-size:11px;margin-bottom:4px;">
          <div style="max-height:150px;overflow-y:auto;display:flex;flex-direction:column;gap:2px;">
            ${(bulkOptions.people || []).map(p => `
              <label class="tw-check-row m-bk-p-row" data-p-label="${escapeHtml(p.name.toLowerCase())}" style="padding:2px 4px;font-size:11.5px;">
                <input type="checkbox" class="m-bk-p-cb" value="${p.id}" ${selectedPeople.has(Number(p.id)) ? 'checked' : ''}>
                <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(p.name)}</span>
              </label>`).join('') || '<span style="font-size:11px;color:var(--text-muted);padding:4px;">No people</span>'}
          </div>
        </div>
      </td>
      <td style="padding:4px;"><select class="tw-select m-bk-src" style="width:100%;font-size:11.5px;">${_entitySelect(bulkOptions.sources, seed.source_id, '— Default —')}</select></td>
      <td style="padding:4px;"><select class="tw-select m-bk-status" style="width:100%;font-size:11.5px;">${_selectOpts(STATUSES, seed.status || 'unverified')}</select></td>
      <td style="padding:4px;"><input type="text" class="tw-input m-bk-desc" value="${escapeHtml(seed.description || '')}" placeholder="Short account..." style="padding:5px 7px;font-size:12px;"></td>
      <td style="padding:4px;white-space:nowrap;text-align:right;">
        <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-bk-dup" title="Duplicate row" style="width:24px;height:24px;"><i class="fa-regular fa-copy" style="font-size:11px;"></i></button>
        <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-bk-del" title="Remove row" style="width:24px;height:24px;color:var(--rose);"><i class="fa-solid fa-trash" style="font-size:10px;"></i></button>
      </td>`;

    const pBtn = tr.querySelector('.m-bk-people-btn');
    const pPop = tr.querySelector('.m-bk-people-pop');
    const pLbl = tr.querySelector('.m-bk-people-lbl');
    const pSearch = tr.querySelector('.m-bk-people-search');

    pBtn.onclick = (e) => {
      e.stopPropagation();
      const wasOpen = !pPop.classList.contains('hidden');
      tbody.querySelectorAll('.m-bk-people-pop').forEach(el => el.classList.add('hidden'));
      if (!wasOpen) {
        pPop.classList.remove('hidden');
        pSearch?.focus();
      }
    };
    pPop.onclick = (e) => e.stopPropagation();
    pSearch?.addEventListener('input', () => {
      const q = pSearch.value.trim().toLowerCase();
      pPop.querySelectorAll('.m-bk-p-row').forEach(r => {
        r.style.display = !q || r.dataset.pLabel.includes(q) ? '' : 'none';
      });
    });
    pPop.addEventListener('change', () => {
      const cnt = pPop.querySelectorAll('.m-bk-p-cb:checked').length;
      pLbl.textContent = cnt ? `${cnt} selected` : 'People...';
    });

    tr.querySelector('.m-bk-dup').onclick = () => {
      _appendBulkRow({
        title: tr.querySelector('.m-bk-title').value,
        start_date: tr.querySelector('.m-bk-start').value,
        end_date: tr.querySelector('.m-bk-end').value,
        location_id: tr.querySelector('.m-bk-loc').value,
        source_id: tr.querySelector('.m-bk-src').value,
        status: tr.querySelector('.m-bk-status').value,
        description: tr.querySelector('.m-bk-desc').value,
        person_ids: Array.from(tr.querySelectorAll('.m-bk-p-cb:checked')).map(c => Number(c.value)),
      });
    };
    tr.querySelector('.m-bk-del').onclick = () => {
      tr.remove();
      _renumberBulkRows();
    };

    tbody.appendChild(tr);
    _renumberBulkRows();
  }

  async function openBulkEntryModal() {
    const modal = document.getElementById('m-bulk-modal');
    const tlSel = document.getElementById('m-bulk-timeline');
    const srcSel = document.getElementById('m-bulk-default-source');
    const tbody = document.getElementById('m-bulk-tbody');
    const errEl = document.getElementById('m-bulk-error');
    if (!modal || !tbody) return;

    try {
      bulkOptions = await loadEditorOptions();
    } catch (err) {
      showToast(err.message, true);
      return;
    }

    const activeTls = window.TW.api.getSelectedTimelines();
    const defaultTl = activeTls.length ? Number(activeTls[0]) : null;
    tlSel.innerHTML = _entitySelect(bulkOptions.timelines, defaultTl, '— No Timeline —');
    srcSel.innerHTML = _entitySelect(bulkOptions.sources, null, '— None (Optional) —');

    tbody.innerHTML = '';
    errEl?.classList.add('hidden');
    for (let i = 0; i < 5; i++) _appendBulkRow();

    if (!bulkWired) {
      bulkWired = true;
      modal.addEventListener('click', () => {
        tbody.querySelectorAll('.m-bk-people-pop').forEach(el => el.classList.add('hidden'));
      });
      document.getElementById('m-bulk-add-1')?.addEventListener('click', () => _appendBulkRow());
      document.getElementById('m-bulk-add-5')?.addEventListener('click', () => {
        for (let i = 0; i < 5; i++) _appendBulkRow();
      });
      document.getElementById('m-bulk-save')?.addEventListener('click', async () => {
        const saveBtn = document.getElementById('m-bulk-save');
        errEl?.classList.add('hidden');
        const trs = Array.from(tbody.querySelectorAll('tr.m-bulk-row'));
        trs.forEach(tr => { tr.style.background = ''; });

        const rows = trs.map(tr => ({
          title: tr.querySelector('.m-bk-title').value,
          start_date: tr.querySelector('.m-bk-start').value,
          end_date: tr.querySelector('.m-bk-end').value,
          location_id: tr.querySelector('.m-bk-loc').value ? Number(tr.querySelector('.m-bk-loc').value) : null,
          person_ids: Array.from(tr.querySelectorAll('.m-bk-p-cb:checked')).map(c => Number(c.value)),
          source_id: tr.querySelector('.m-bk-src').value ? Number(tr.querySelector('.m-bk-src').value) : null,
          status: tr.querySelector('.m-bk-status').value,
          description: tr.querySelector('.m-bk-desc').value,
        }));

        saveBtn.disabled = true;
        try {
          const resp = await fetch(window.TIMEWRIT_CONFIG.urls.bulkSaveEvents, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({
              timeline_ids: tlSel.value ? [Number(tlSel.value)] : [],
              default_source_id: srcSel.value ? Number(srcSel.value) : null,
              rows,
            }),
          });
          const data = await resp.json();
          if (!resp.ok) {
            if (data.row_errors) {
              data.row_errors.forEach(re => {
                if (trs[re.row_index]) trs[re.row_index].style.background = 'var(--rose-soft)';
              });
            }
            throw new Error(data.error || 'Bulk save failed');
          }
          optionsCache = null;
          modal.classList.add('hidden');
          showToast(`Created ${data.created_count} event${data.created_count === 1 ? '' : 's'}!`);
          await window.TW.app.refresh({ preserveWindow: false });
        } catch (err) {
          if (errEl) {
            errEl.textContent = err.message;
            errEl.classList.remove('hidden');
          }
        } finally {
          saveBtn.disabled = false;
        }
      });
    }

    modal.classList.remove('hidden');
    tbody.querySelector('.m-bk-title')?.focus();
  }

  window.TW.editor = {
    openEventEditor,
    openPersonEditor,
    openLocationEditor,
    openBulkEntryModal,
    loadEditorOptions,
    showToast,
  };
})();
