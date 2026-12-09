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

  function _entitySelect(list, selectedId, blankLabel = '— None —', addNewLabel = null) {
    const { escapeHtml } = window.TW.utils;
    const opts = [`<option value="">${escapeHtml(blankLabel)}</option>`];
    if (addNewLabel && window.TIMEWRIT_CONFIG && (window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff)) {
      opts.push(`<option value="__new__">${escapeHtml(addNewLabel)}</option>`);
      opts.push('<option value="" disabled>────────────</option>');
    }
    (list || []).forEach(item => {
      opts.push(`<option value="${item.id}" ${Number(item.id) === Number(selectedId) ? 'selected' : ''}>${escapeHtml(item.name)}</option>`);
    });
    return opts.join('');
  }

  function _multiChecklist(name, list, selectedIds, searchable = false, qcKind = null, pinSelected = false) {
    const { escapeHtml } = window.TW.utils;
    const selSet = new Set((selectedIds || []).map(Number));
    const rawList = list || [];
    const orderedList = pinSelected
      ? [
          ...rawList.filter(item => selSet.has(Number(item.id))),
          ...rawList.filter(item => !selSet.has(Number(item.id))),
        ]
      : rawList;
    const searchHtml = searchable
      ? `<input type="text" class="tw-input m-checklist-search" data-target="${name}" placeholder="Filter..." style="padding:4px 8px;font-size:11.5px;margin-bottom:6px;">`
      : '';
    const rows = orderedList.map(item => `
      <label class="tw-check-row m-cl-row" data-cl-group="${name}" data-cl-label="${escapeHtml(item.name.toLowerCase())}" style="padding:3px 6px;font-size:12px;">
        <input type="checkbox" name="${name}" value="${item.id}" ${selSet.has(Number(item.id)) ? 'checked' : ''}>
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(item.name)}</span>
      </label>`).join('');
    const qcAttrs = qcKind ? ` data-qc-checklist="${escapeHtml(qcKind)}" data-qc-input-name="${escapeHtml(name)}"` : '';
    return `${searchHtml}<div class="tw-filter-scroll"${qcAttrs} style="max-height:130px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:6px;padding:4px;">${rows || '<span class="m-cl-empty" style="font-size:11.5px;color:var(--text-muted);padding:4px;">None available</span>'}</div>`;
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
    container.querySelectorAll('.m-src-pinpoint').forEach(inp => {
      inp.addEventListener('input', () => {
        if (inp.value.trim()) {
          const cb = inp.closest('.m-cl-row')?.querySelector('input[type="checkbox"]');
          if (cb) cb.checked = true;
        }
      });
    });
  }

  function _imageAttributionHtml(data = {}, opts = {}) {
    const { escapeHtml, LICENSE_PRESETS } = window.TW.utils;
    const prefix = opts.prefix || 'm-img';
    const datalistId = `${prefix}-lic-list`;
    const names = opts.names || {
      sourceUrl: 'image_source_url',
      attribution: 'image_attribution',
      license: 'image_license',
    };
    const cls = opts.classPrefix || '';
    const urlCls = cls ? ` ${cls}-source-url` : '';
    const attrCls = cls ? ` ${cls}-attribution` : '';
    const licCls = cls ? ` ${cls}-license` : '';
    const statusCls = cls ? ` ${cls}-wm-status` : '';

    return `
      <div class="tw-img-attr-fields" style="display:flex;flex-direction:column;gap:6px;margin-top:8px;padding:8px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:6px;">
        <div style="font-size:10.5px;font-weight:700;color:var(--text-muted);text-transform:uppercase;letter-spacing:.03em;">Image Attribution &amp; License (TASL)</div>
        <div class="tw-form-field" style="margin:0;">
          <input type="url" name="${escapeHtml(names.sourceUrl)}" id="${prefix}-source-url" class="tw-input${urlCls}" value="${escapeHtml(data.sourceUrl || '')}" placeholder="Source URL (paste Wikimedia Commons File:... URL to auto-fill)" style="padding:5px 8px;font-size:11.5px;">
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <input type="text" name="${escapeHtml(names.attribution)}" id="${prefix}-attribution" class="tw-input${attrCls}" value="${escapeHtml(data.attribution || '')}" placeholder="Attribution / Credit (e.g. Photo by Jane Smith, via Wikimedia Commons)" style="flex:2;min-width:160px;padding:5px 8px;font-size:11.5px;">
          <input type="text" name="${escapeHtml(names.license)}" id="${prefix}-license" list="${datalistId}" class="tw-input${licCls}" value="${escapeHtml(data.license || '')}" placeholder="License (e.g. CC BY-SA 4.0)" style="flex:1;min-width:120px;padding:5px 8px;font-size:11.5px;">
          <datalist id="${datalistId}">
            ${(LICENSE_PRESETS || []).map(l => `<option value="${escapeHtml(l)}">`).join('')}
          </datalist>
        </div>
        <div id="${prefix}-wm-status" class="${statusCls.trim()}" style="font-size:10.5px;color:var(--text-muted);display:none;"></div>
      </div>`;
  }

  function _imageFieldHtml(currentUrl, attrOpts = null) {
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
        ${attrOpts ? _imageAttributionHtml(attrOpts, { prefix: 'm-img' }) : ''}
      </div>`;
  }

  function _wireImagePreview(container) {
    const input = container.querySelector('#m-img-input');
    const preview = container.querySelector('#m-img-preview');
    const placeholder = container.querySelector('#m-img-placeholder');
    const clearCb = container.querySelector('#m-img-clear');

    window.TW.utils.wireWikimediaAutofill(
      container.querySelector('#m-img-source-url'),
      container.querySelector('#m-img-attribution'),
      container.querySelector('#m-img-license'),
      container.querySelector('#m-img-wm-status'),
    );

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

  function _sourcesFieldHtml(sourcesList, citationsList = []) {
    const { escapeHtml } = window.TW.utils;
    const descCits = (citationsList || []).filter(c => c && (c.field_name === 'description' || !c.field_name));
    const selSet = new Set(descCits.map(c => Number(c.source_id)).filter(Boolean));
    const detailBySrc = new Map();
    descCits.forEach(c => {
      if (c.source_id && c.citation_detail) {
        detailBySrc.set(Number(c.source_id), c.citation_detail);
      }
    });
    const rows = (sourcesList || []).map(item => {
      const pinVal = detailBySrc.get(Number(item.id)) || '';
      return `
        <div class="tw-check-row m-cl-row" data-cl-group="description_source_ids" data-cl-label="${escapeHtml(item.name.toLowerCase())}" style="padding:3px 6px;font-size:12px;justify-content:space-between;gap:6px;">
          <label style="display:flex;align-items:center;gap:6px;flex:1;min-width:0;cursor:pointer;">
            <input type="checkbox" name="description_source_ids" value="${item.id}" ${selSet.has(Number(item.id)) ? 'checked' : ''}>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(item.name)}</span>
          </label>
          <input type="text" class="tw-input m-src-pinpoint" data-source-id="${item.id}" value="${escapeHtml(pinVal)}" placeholder="p. ___" title="Optional page / pinpoint locator" style="width:76px;flex-shrink:0;padding:2px 6px;font-size:11px;">
        </div>`;
    }).join('');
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
        <input type="text" class="tw-input m-checklist-search" data-target="description_source_ids" placeholder="Filter..." style="padding:4px 8px;font-size:11.5px;margin-bottom:6px;">
        <div class="tw-filter-scroll" data-qc-checklist="source" data-qc-input-name="description_source_ids" style="max-height:145px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:6px;padding:4px;">${rows || '<span class="m-cl-empty" style="font-size:11.5px;color:var(--text-muted);padding:4px;">None available</span>'}</div>
      </div>`;
  }

  function _collectCitationsPayload(form) {
    const out = [];
    const seenKeys = new Set();
    form.querySelectorAll('input[name="description_source_ids"]:checked').forEach(cb => {
      const sid = Number(cb.value);
      if (!sid) return;
      const row = cb.closest('.m-cl-row');
      const detail = row?.querySelector('.m-src-pinpoint')?.value.trim() || '';
      const key = `description:${sid}`;
      if (!seenKeys.has(key)) {
        seenKeys.add(key);
        out.push({
          field_name: 'description',
          source_id: sid,
          citation_detail: detail,
        });
      }
    });
    form.querySelectorAll('select[data-citation-field]').forEach(sel => {
      const fieldName = sel.dataset.citationField;
      const sid = sel.value ? Number(sel.value) : null;
      if (!fieldName || !sid) return;
      const key = `${fieldName}:${sid}`;
      if (!seenKeys.has(key)) {
        seenKeys.add(key);
        out.push({
          field_name: fieldName,
          source_id: sid,
          citation_detail: sel.dataset.citationDetail || '',
        });
      }
    });
    return out;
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
        _syncCreatedEntityAcrossUI('source', { id: src.id, name: src.name });

        // Ensure checked in the triggering checklist
        const listEl = box.parentElement.querySelector('.tw-filter-scroll');
        const cb = listEl?.querySelector(`input[value="${src.id}"]`);
        if (cb) cb.checked = true;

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

  const _SN_EDITOR_SUGGESTIONS = {
    person: ['Occupation', 'Appearance', 'Personality', 'Residence', 'Military Service', 'Education', 'Legal / Politics', 'Quote'],
    location: ['Architecture', 'Ownership', 'Condition', 'Layout', 'Signage', 'Use / Function', 'Geography', 'Quote'],
    event: ['Eyewitness Account', 'Casualties', 'Weather', 'Weaponry', 'Aftermath', 'Discrepancy', 'Timeline Detail', 'Quote'],
  };

  function _buildSourcedNoteRowHtml(note, sourcesList, datalistId) {
    const { escapeHtml } = window.TW.utils;
    const n = note || {};
    const typeVal = n.note_type || 'fact';
    const prov = (n.passage_provenance && typeof n.passage_provenance === 'object')
      ? n.passage_provenance
      : ((n.passage_meta && typeof n.passage_meta === 'object') ? n.passage_meta : {});
    const fullQuote = prov.full_quote || '';
    const pageRange = prov.page_range || '';
    const passageId = prov.passage_id || '';
    const batchId = prov.batch_id ? Number(prov.batch_id) : '';
    const hasFullMeta = Boolean(fullQuote || pageRange || passageId);
    return `
      <div class="tw-sn-editor-row" data-sn-id="${n.id ? Number(n.id) : ''}" data-sn-batch-id="${batchId || ''}">
        <div class="tw-sn-editor-top">
          <select class="tw-select m-sn-type" style="width:100%;font-size:11.5px;padding:4px 6px;">
            <option value="fact" ${typeVal === 'fact' ? 'selected' : ''}>Fact / Claim</option>
            <option value="quote" ${typeVal === 'quote' ? 'selected' : ''}>Direct Quote</option>
            <option value="note" ${typeVal === 'note' ? 'selected' : ''}>Analysis</option>
          </select>
          <input type="text" class="tw-input m-sn-label" list="${escapeHtml(datalistId)}" value="${escapeHtml(n.label || '')}" placeholder="Topic (e.g. Occupation)" style="padding:4px 8px;font-size:12px;">
          <input type="text" class="tw-input m-sn-period" value="${escapeHtml(n.date_context || '')}" placeholder="Period / Year" style="padding:4px 8px;font-size:12px;">
          <div class="tw-sn-order-btns">
            <button type="button" class="tw-btn tw-btn-ghost m-sn-up" title="Move up" style="padding:2px 6px;font-size:11px;">&uarr;</button>
            <button type="button" class="tw-btn tw-btn-ghost m-sn-down" title="Move down" style="padding:2px 6px;font-size:11px;">&darr;</button>
            <button type="button" class="tw-btn tw-btn-ghost m-sn-remove" title="Remove row" style="padding:2px 6px;font-size:12px;color:var(--rose);">&times;</button>
          </div>
        </div>
        <textarea rows="2" class="tw-textarea m-sn-text" placeholder="State one fact or paste an excerpt (Markdown supported)..." style="font-size:12.5px;">${escapeHtml(n.text || '')}</textarea>
        <div class="tw-sn-editor-cite">
          <select data-qc-kind="source" class="tw-select m-sn-source" style="width:100%;font-size:12px;padding:4px 6px;">
            ${_entitySelect(sourcesList, n.source_id || (n.source && n.source.id), '— Optional Source —', '+ Add New Source…')}
          </select>
          <input type="text" class="tw-input m-sn-detail" value="${escapeHtml(n.citation_detail || '')}" placeholder="Page / pinpoint (e.g. p. 42, col. 3)" style="padding:4px 8px;font-size:12px;">
          <label class="tw-check-row" style="padding:0;font-size:11.5px;white-space:nowrap;flex-shrink:0;" title="Hide this note from public/unauthenticated views and exports">
            <input type="checkbox" class="m-sn-private" ${n.is_private ? 'checked' : ''}> Private
          </label>
        </div>
        <input type="text" class="tw-input m-sn-dispute-group" value="${escapeHtml(n.dispute_group || '')}" placeholder="Competing accounts group (optional — give 2+ quotes the same tag, e.g. who-fired-first, to compare side-by-side)" style="padding:4px 8px;font-size:11.5px;">
        <details class="tw-sn-fulltext-details" ${hasFullMeta ? 'open' : ''}>
          <summary>
            <span><i class="fa-solid fa-book-open" style="font-size:9.5px;margin-right:4px;color:var(--accent);"></i>Full Source Passage &amp; Metadata</span>
            ${fullQuote ? '<span class="tw-chip" style="font-size:9.5px;padding:1px 6px;">Full text</span>' : ''}
          </summary>
          <div class="tw-sn-fulltext-body">
            <textarea rows="3" class="tw-textarea m-sn-full-quote" placeholder="Optional full source passage / extended verbatim quote..." style="font-size:12px;">${escapeHtml(fullQuote)}</textarea>
            <div class="tw-form-row">
              <input type="text" class="tw-input m-sn-page-range" value="${escapeHtml(pageRange)}" placeholder="Page range (e.g. pp. 34–35)" style="padding:4px 8px;font-size:11.5px;">
              <input type="text" class="tw-input m-sn-passage-id" value="${escapeHtml(passageId)}" placeholder="Passage ID (e.g. P1)" style="padding:4px 8px;font-size:11.5px;">
            </div>
          </div>
        </details>
      </div>`;
  }

  function _sourcedNotesEditorHtml(notes, sourcesList, entityKind = 'person') {
    const { escapeHtml } = window.TW.utils;
    const suggestions = _SN_EDITOR_SUGGESTIONS[entityKind] || _SN_EDITOR_SUGGESTIONS.event;
    const datalistId = `m-sn-ed-datalist-${entityKind}`;
    const rowsHtml = (notes || []).map(n => _buildSourcedNoteRowHtml(n, sourcesList, datalistId)).join('');
    return `
      <div class="tw-form-field">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <label>Sourced Facts &amp; Quotes</label>
          <button type="button" class="tw-btn tw-btn-ghost m-sn-add-row" style="padding:2px 8px;font-size:11px;color:var(--accent-text);">
            <i class="fa-solid fa-plus"></i> Add Sourced Entry
          </button>
        </div>
        <datalist id="${escapeHtml(datalistId)}">
          ${suggestions.map(s => `<option value="${escapeHtml(s)}">`).join('')}
        </datalist>
        <div class="tw-sn-editor-list" data-sn-kind="${escapeHtml(entityKind)}">
          ${rowsHtml}
        </div>
        <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">
          Break descriptions into individual cited statements or verbatim quotes. Give 2+ competing primary-source quotes the same group tag to compare them side-by-side.
        </div>
      </div>`;
  }

  function _wireSourcedNotesEditor(container, sourcesList, entityKind = 'person') {
    const listEl = container.querySelector('.tw-sn-editor-list');
    const addBtn = container.querySelector('.m-sn-add-row');
    if (!listEl || !addBtn) return;
    const datalistId = `m-sn-ed-datalist-${entityKind}`;

    const bindRow = (row) => {
      row.querySelector('.m-sn-remove')?.addEventListener('click', () => row.remove());
      row.querySelector('.m-sn-up')?.addEventListener('click', () => {
        const prev = row.previousElementSibling;
        if (prev) listEl.insertBefore(row, prev);
      });
      row.querySelector('.m-sn-down')?.addEventListener('click', () => {
        const next = row.nextElementSibling;
        if (next) listEl.insertBefore(next, row);
      });
      const sel = row.querySelector('select.m-sn-source');
      if (sel) wireQuickCreateSelect(sel, 'source');
    };

    listEl.querySelectorAll('.tw-sn-editor-row').forEach(bindRow);

    addBtn.addEventListener('click', () => {
      const activeSources = (optionsCache && optionsCache.sources) || sourcesList || [];
      const wrap = document.createElement('div');
      wrap.innerHTML = _buildSourcedNoteRowHtml({}, activeSources, datalistId);
      const row = wrap.firstElementChild;
      if (!row) return;
      listEl.appendChild(row);
      bindRow(row);
      row.querySelector('.m-sn-text')?.focus();
    });
  }

  function _collectSourcedNotesPayload(form) {
    const listEl = form.querySelector('.tw-sn-editor-list');
    if (!listEl) return [];
    const items = [];
    listEl.querySelectorAll('.tw-sn-editor-row').forEach(row => {
      const text = (row.querySelector('.m-sn-text')?.value || '').trim();
      if (!text) return;
      const rawId = row.dataset.snId;
      const rawBatchId = row.dataset.snBatchId;
      const srcVal = row.querySelector('.m-sn-source')?.value || '';
      const fullQuote = (row.querySelector('.m-sn-full-quote')?.value || '').trim();
      const pageRange = (row.querySelector('.m-sn-page-range')?.value || '').trim();
      const passageId = (row.querySelector('.m-sn-passage-id')?.value || '').trim();
      items.push({
        id: rawId && /^\d+$/.test(rawId) ? Number(rawId) : null,
        note_type: row.querySelector('.m-sn-type')?.value || 'fact',
        label: row.querySelector('.m-sn-label')?.value || '',
        date_context: row.querySelector('.m-sn-period')?.value || '',
        text,
        source_id: srcVal ? Number(srcVal) : null,
        citation_detail: row.querySelector('.m-sn-detail')?.value || '',
        dispute_group: row.querySelector('.m-sn-dispute-group')?.value || '',
        is_private: Boolean(row.querySelector('.m-sn-private')?.checked),
        full_quote: fullQuote,
        page_range: pageRange,
        passage_id: passageId,
        batch_id: rawBatchId && /^\d+$/.test(rawBatchId) ? Number(rawBatchId) : null,
      });
    });
    return items;
  }

  function _tagsFieldHtml(tagsList, selectedIds) {
    return `
      <div class="tw-form-field">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <label>Tags</label>
          <div style="display:inline-flex;gap:6px;align-items:center;">
            <button type="button" class="tw-btn tw-btn-ghost" data-merge-tags="1" style="padding:2px 6px;font-size:11px;color:var(--text-secondary);" title="Merge duplicate tags">Merge…</button>
            <button type="button" class="tw-btn tw-btn-ghost" data-qc-add-checklist="tag" data-qc-target="tag_ids" style="padding:2px 6px;font-size:11px;color:var(--accent-text);">+ New Tag</button>
          </div>
        </div>
        ${_multiChecklist('tag_ids', tagsList, selectedIds, true, 'tag')}
      </div>`;
  }

  function _fieldCitationsHtml(fields, citationsList, sourcesList) {
    const { escapeHtml } = window.TW.utils;
    const citByField = new Map();
    (citationsList || []).forEach(c => {
      if (c && c.field_name && c.source_id && !citByField.has(c.field_name)) {
        citByField.set(c.field_name, c);
      }
    });
    const enriched = (fields || []).map(f => {
      const existing = citByField.get(f.field);
      return {
        ...f,
        value: existing ? existing.source_id : null,
        detail: existing ? (existing.citation_detail || '') : '',
      };
    });
    const linkedCount = enriched.filter(f => Boolean(f.value)).length;
    return `
      <details class="tw-sb-media-details" ${linkedCount > 0 ? 'open' : ''}>
        <summary><i class="fa-solid fa-book-bookmark" style="margin-right:5px;color:var(--purple);"></i>Field Citations (${linkedCount} linked)</summary>
        <div class="tw-field-cite-grid">
          ${enriched.map(f => `
            <div class="tw-form-field">
              <label>${escapeHtml(f.label)}</label>
              <select data-citation-field="${escapeHtml(f.field)}" data-citation-detail="${escapeHtml(f.detail)}" data-qc-kind="source" class="tw-select" style="width:100%;font-size:12px;">
                ${_entitySelect(sourcesList, f.value, '— None —', '+ Add New Source…')}
              </select>
            </div>`).join('')}
        </div>
      </details>`;
  }

  function _normDateVal(raw) {
    const s = String(raw || '').trim();
    if (!s) return null;
    const parsed = window.TW.utils?.parseUserDateInput?.(s);
    return parsed ? parsed.iso : s;
  }

  function _buildLocationAliasRowHtml(alias) {
    const { escapeHtml } = window.TW.utils;
    const a = alias || {};
    return `
      <div class="tw-alias-editor-row" data-alias-id="${a.id ? Number(a.id) : ''}">
        <input type="text" class="tw-input m-alias-name" value="${escapeHtml(a.name || '')}" placeholder="Historical name *" style="padding:4px 8px;font-size:12px;">
        <input type="text" data-hist-date="1" class="tw-input m-alias-from" value="${escapeHtml(a.valid_from || '')}" placeholder="From (YYYY-MM-DD / BCE)" title="Valid from (inclusive)" aria-label="Valid from" style="padding:4px 6px;font-size:11.5px;">
        <input type="text" data-hist-date="1" class="tw-input m-alias-to" value="${escapeHtml(a.valid_to || '')}" placeholder="To (YYYY-MM-DD / BCE)" title="Valid to (inclusive)" aria-label="Valid to" style="padding:4px 6px;font-size:11.5px;">
        <button type="button" class="tw-btn tw-btn-ghost m-alias-remove" title="Remove alias" style="padding:3px 7px;font-size:12px;color:var(--rose);">&times;</button>
      </div>`;
  }

  function _locationAliasesEditorHtml(aliases) {
    const rowsHtml = (aliases || []).map(a => _buildLocationAliasRowHtml(a)).join('');
    return `
      <div class="tw-form-field">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <label>Historical Names &amp; Aliases</label>
          <button type="button" class="tw-btn tw-btn-ghost m-alias-add-row" style="padding:2px 8px;font-size:11px;color:var(--accent-text);">
            <i class="fa-solid fa-plus"></i> Add Historical Name
          </button>
        </div>
        <div class="tw-sn-editor-list m-alias-editor-list">
          ${rowsHtml}
        </div>
      </div>`;
  }

  function _wireLocationAliasesEditor(container) {
    const listEl = container.querySelector('.m-alias-editor-list');
    const addBtn = container.querySelector('.m-alias-add-row');
    if (!listEl || !addBtn) return;
    const bindRow = (row) => {
      row.querySelector('.m-alias-remove')?.addEventListener('click', () => row.remove());
    };
    listEl.querySelectorAll('.tw-alias-editor-row').forEach(bindRow);
    addBtn.addEventListener('click', () => {
      const wrap = document.createElement('div');
      wrap.innerHTML = _buildLocationAliasRowHtml({});
      const row = wrap.firstElementChild;
      if (!row) return;
      listEl.appendChild(row);
      bindRow(row);
      window.TW.utils.wireHistoricalDateInputs(row);
      row.querySelector('.m-alias-name')?.focus();
    });
  }

  function _collectLocationAliasesPayload(form) {
    const listEl = form.querySelector('.m-alias-editor-list');
    if (!listEl) return [];
    const items = [];
    listEl.querySelectorAll('.tw-alias-editor-row').forEach(row => {
      const name = (row.querySelector('.m-alias-name')?.value || '').trim();
      if (!name) return;
      const rawId = row.dataset.aliasId;
      items.push({
        id: rawId && /^\d+$/.test(rawId) ? Number(rawId) : null,
        name,
        valid_from: _normDateVal(row.querySelector('.m-alias-from')?.value),
        valid_to: _normDateVal(row.querySelector('.m-alias-to')?.value),
      });
    });
    return items;
  }

  const PERSON_ALIAS_TYPES = [
    ['birth_name', 'Birth / Maiden Name'],
    ['nickname', 'Nickname / Epithet'],
    ['title', 'Title / Honorific'],
    ['variant', 'Spelling Variant'],
    ['other', 'Other'],
  ];

  function _buildPersonAliasRowHtml(alias) {
    const { escapeHtml } = window.TW.utils;
    const a = alias || {};
    const typeVal = a.alias_type || 'other';
    return `
      <div class="tw-alias-editor-row m-palias-editor-row" data-alias-id="${a.id ? Number(a.id) : ''}" style="grid-template-columns:1.3fr 1fr .9fr .9fr auto;">
        <input type="text" class="tw-input m-palias-name" value="${escapeHtml(a.name || '')}" placeholder="Alias / maiden name / title *" style="padding:4px 8px;font-size:12px;">
        <select class="tw-select m-palias-type" style="width:100%;padding:4px 6px;font-size:11.5px;">
          ${_selectOpts(PERSON_ALIAS_TYPES, typeVal)}
        </select>
        <input type="text" data-hist-date="1" class="tw-input m-palias-from" value="${escapeHtml(a.valid_from || '')}" placeholder="From (YYYY-MM-DD / BCE)" title="Valid from (inclusive)" aria-label="Valid from" style="padding:4px 6px;font-size:11.5px;">
        <input type="text" data-hist-date="1" class="tw-input m-palias-to" value="${escapeHtml(a.valid_to || '')}" placeholder="To (YYYY-MM-DD / BCE)" title="Valid to (inclusive)" aria-label="Valid to" style="padding:4px 6px;font-size:11.5px;">
        <button type="button" class="tw-btn tw-btn-ghost m-palias-remove" title="Remove alias" style="padding:3px 7px;font-size:12px;color:var(--rose);">&times;</button>
      </div>`;
  }

  function _personAliasesEditorHtml(aliases) {
    const rowsHtml = (aliases || []).map(a => _buildPersonAliasRowHtml(a)).join('');
    return `
      <div class="tw-form-field">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <label>Historical Names &amp; Aliases</label>
          <button type="button" class="tw-btn tw-btn-ghost m-palias-add-row" style="padding:2px 8px;font-size:11px;color:var(--accent-text);">
            <i class="fa-solid fa-plus"></i> Add Alias
          </button>
        </div>
        <div class="tw-sn-editor-list m-palias-editor-list">
          ${rowsHtml}
        </div>
      </div>`;
  }

  function _wirePersonAliasesEditor(container) {
    const listEl = container.querySelector('.m-palias-editor-list');
    const addBtn = container.querySelector('.m-palias-add-row');
    if (!listEl || !addBtn) return;
    const bindRow = (row) => {
      row.querySelector('.m-palias-remove')?.addEventListener('click', () => row.remove());
    };
    listEl.querySelectorAll('.m-palias-editor-row').forEach(bindRow);
    addBtn.addEventListener('click', () => {
      const wrap = document.createElement('div');
      wrap.innerHTML = _buildPersonAliasRowHtml({});
      const row = wrap.firstElementChild;
      if (!row) return;
      listEl.appendChild(row);
      bindRow(row);
      window.TW.utils.wireHistoricalDateInputs(row);
      row.querySelector('.m-palias-name')?.focus();
    });
  }

  function _collectPersonAliasesPayload(form) {
    const listEl = form.querySelector('.m-palias-editor-list');
    if (!listEl) return [];
    const items = [];
    listEl.querySelectorAll('.m-palias-editor-row').forEach(row => {
      const name = (row.querySelector('.m-palias-name')?.value || '').trim();
      if (!name) return;
      const rawId = row.dataset.aliasId;
      items.push({
        id: rawId && /^\d+$/.test(rawId) ? Number(rawId) : null,
        name,
        alias_type: row.querySelector('.m-palias-type')?.value || 'other',
        valid_from: _normDateVal(row.querySelector('.m-palias-from')?.value),
        valid_to: _normDateVal(row.querySelector('.m-palias-to')?.value),
      });
    });
    return items;
  }

  function _attachmentsEditorHtml(attachments, existingAttachments) {
    const { escapeHtml } = window.TW.utils;
    const rowsHtml = (attachments || []).map(a => `
      <div class="m-att-item" data-att-id="${a.id}" style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 9px;border:1px solid var(--border-subtle);border-radius:7px;background:var(--bg-subtle);font-size:12px;">
        <a href="${escapeHtml(a.url || '#')}" target="_blank" rel="noopener" style="font-weight:600;color:var(--text-primary);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
          <i class="fa-solid fa-paperclip" style="color:var(--accent);margin-right:5px;"></i>${escapeHtml(a.title)}
        </a>
        <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
          <span class="tw-chip" style="font-size:10px;">${escapeHtml(a.type || 'file')}</span>
          <button type="button" data-unlink-att="${a.id}" title="Unlink attachment" style="border:none;background:transparent;color:var(--rose);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;">&times;</button>
        </div>
      </div>`).join('');

    const existingOpts = ['<option value="">Link existing file...</option>'].concat(
      (existingAttachments || []).map(a => `<option value="${a.id}">${escapeHtml(a.title)} (${escapeHtml(a.type)})</option>`)
    ).join('');

    return `
      <div class="tw-form-field">
        <label>Files &amp; Attachments (PDFs, Audio, Video, Docs)</label>
        <div class="m-att-list" style="display:flex;flex-direction:column;gap:5px;margin-bottom:6px;">
          ${rowsHtml}
        </div>
        <div style="display:flex;flex-direction:column;gap:6px;padding:8px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:6px;">
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            <input type="file" class="m-att-file" style="font-size:11.5px;flex:1;min-width:140px;">
            <input type="text" class="tw-input m-att-title" placeholder="Title (optional)" style="padding:4px 8px;font-size:11.5px;width:140px;">
            <select class="tw-select m-att-type" style="font-size:11.5px;">
              <option value="">Auto</option>
              <option value="document">Doc</option>
              <option value="audio">Audio</option>
              <option value="video">Video</option>
              <option value="other">Other</option>
            </select>
            <button type="button" class="tw-btn tw-btn-soft m-att-upload-btn" style="padding:4px 9px;font-size:11.5px;"><i class="fa-solid fa-upload"></i> Upload</button>
          </div>
          ${_imageAttributionHtml({}, { prefix: 'm-att', classPrefix: 'm-att', names: { sourceUrl: '_att_source_url', attribution: '_att_attribution', license: '_att_license' } })}
          ${(existingAttachments && existingAttachments.length) ? `
          <div style="display:flex;gap:6px;align-items:center;padding-top:6px;border-top:1px solid var(--border-subtle);">
            <select class="tw-select m-att-existing-sel" style="flex:1;font-size:11.5px;">${existingOpts}</select>
            <button type="button" class="tw-btn m-att-link-btn" style="padding:4px 9px;font-size:11.5px;">Link</button>
          </div>` : ''}
        </div>
      </div>`;
  }

  function _wireAttachmentsEditor(container, entityType, entityId) {
    const listEl = container.querySelector('.m-att-list');
    const fileInp = container.querySelector('.m-att-file');
    const titleInp = container.querySelector('.m-att-title');
    const typeSel = container.querySelector('.m-att-type');
    const uploadBtn = container.querySelector('.m-att-upload-btn');
    const existingSel = container.querySelector('.m-att-existing-sel');
    const linkBtn = container.querySelector('.m-att-link-btn');
    const attUrlInp = container.querySelector('.m-att-source-url');
    const attAttrInp = container.querySelector('.m-att-attribution');
    const attLicInp = container.querySelector('.m-att-license');
    const attStatusEl = container.querySelector('.m-att-wm-status');
    window.TW.utils.wireWikimediaAutofill(attUrlInp, attAttrInp, attLicInp, attStatusEl);
    if (!listEl) return;
    const { escapeHtml } = window.TW.utils;

    const bindUnlink = (btn) => {
      btn.onclick = async () => {
        const attId = Number(btn.dataset.unlinkAtt);
        if (!window.confirm('Unlink this attachment from the record?')) return;
        try {
          const r = await fetch(`/api/attachments/${attId}/unlink/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({ entity_type: entityType, entity_id: entityId, delete_if_unused: true }),
          });
          const d = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(d.error || 'Could not unlink attachment');
          btn.closest('.m-att-item')?.remove();
          optionsCache = null;
          showToast('Attachment removed.');
          window.TW.app?.refresh?.({ preserveWindow: true });
        } catch (err) {
          showToast(err.message, true);
        }
      };
    };
    listEl.querySelectorAll('[data-unlink-att]').forEach(bindUnlink);

    const appendRow = (a) => {
      if (listEl.querySelector(`.m-att-item[data-att-id="${a.id}"]`)) return;
      const div = document.createElement('div');
      div.className = 'm-att-item';
      div.dataset.attId = String(a.id);
      div.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 9px;border:1px solid var(--border-subtle);border-radius:7px;background:var(--bg-subtle);font-size:12px;';
      div.innerHTML = `
        <a href="${escapeHtml(a.url || '#')}" target="_blank" rel="noopener" style="font-weight:600;color:var(--text-primary);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
          <i class="fa-solid fa-paperclip" style="color:var(--accent);margin-right:5px;"></i>${escapeHtml(a.title)}
        </a>
        <div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
          <span class="tw-chip" style="font-size:10px;">${escapeHtml(a.type || 'file')}</span>
          <button type="button" data-unlink-att="${a.id}" title="Unlink attachment" style="border:none;background:transparent;color:var(--rose);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;">&times;</button>
        </div>`;
      listEl.appendChild(div);
      bindUnlink(div.querySelector('[data-unlink-att]'));
    };

    if (uploadBtn && fileInp) {
      uploadBtn.onclick = async () => {
        const file = fileInp.files && fileInp.files[0];
        if (!file) { showToast('Choose a file first.', true); return; }
        uploadBtn.disabled = true;
        try {
          const fd = new FormData();
          fd.append('entity_type', entityType);
          fd.append('entity_id', String(entityId));
          fd.append('file', file);
          fd.append('title', titleInp ? titleInp.value.trim() : '');
          fd.append('file_type', typeSel ? typeSel.value : '');
          fd.append('image_source_url', attUrlInp ? attUrlInp.value.trim() : '');
          fd.append('image_attribution', attAttrInp ? attAttrInp.value.trim() : '');
          fd.append('image_license', attLicInp ? attLicInp.value.trim() : '');
          const r = await fetch(window.TIMEWRIT_CONFIG.urls.saveAttachment, {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: fd,
          });
          const data = await r.json();
          if (!r.ok) throw new Error(data.error || 'Upload failed');
          appendRow(data.attachment);
          fileInp.value = '';
          if (titleInp) titleInp.value = '';
          if (attUrlInp) attUrlInp.value = '';
          if (attAttrInp) attAttrInp.value = '';
          if (attLicInp) attLicInp.value = '';
          if (attStatusEl) attStatusEl.style.display = 'none';
          optionsCache = null;
          showToast('Attachment uploaded!');
          window.TW.app?.refresh?.({ preserveWindow: true });
        } catch (err) {
          showToast(err.message, true);
        } finally {
          uploadBtn.disabled = false;
        }
      };
    }

    if (linkBtn && existingSel) {
      linkBtn.onclick = async () => {
        const attId = existingSel.value;
        if (!attId) { showToast('Choose an attachment first.', true); return; }
        linkBtn.disabled = true;
        try {
          const r = await fetch(window.TIMEWRIT_CONFIG.urls.saveAttachment, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({ entity_type: entityType, entity_id: entityId, attachment_id: Number(attId) }),
          });
          const data = await r.json();
          if (!r.ok) throw new Error(data.error || 'Could not link attachment');
          appendRow(data.attachment);
          existingSel.value = '';
          showToast('Attachment linked!');
          window.TW.app?.refresh?.({ preserveWindow: true });
        } catch (err) {
          showToast(err.message, true);
        } finally {
          linkBtn.disabled = false;
        }
      };
    }
  }

  function _openEditorShell(eyebrow, title, adminUrl, formHtml, mergeTarget = null) {
    const drawer = document.getElementById('m-inspector');
    const backdrop = document.getElementById('m-inspector-backdrop');
    document.getElementById('m-inspector-eyebrow').textContent = eyebrow;
    document.getElementById('m-inspector-title').textContent = title;
    document.getElementById('m-inspector-edit-btn')?.classList.add('hidden');
    const mergeBtn = document.getElementById('m-inspector-merge-btn');
    if (mergeBtn) {
      if (mergeTarget && mergeTarget.id && (mergeTarget.type === 'person' || mergeTarget.type === 'location' || mergeTarget.type === 'event')) {
        mergeBtn.classList.remove('hidden');
        mergeBtn.onclick = () => openMergeModal(mergeTarget.type, mergeTarget.id);
      } else {
        mergeBtn.classList.add('hidden');
        mergeBtn.onclick = null;
      }
    }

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
    body.classList.add('is-editing');
    body.scrollTop = 0;
    body.innerHTML = formHtml;
    _wireChecklistFilters(body);
    _wireImagePreview(body);
    _wireQuickSourceAdd(body);
    body.querySelectorAll('select[data-qc-kind]').forEach(sel => {
      wireQuickCreateSelect(sel, sel.dataset.qcKind);
    });
    body.querySelectorAll('[data-merge-tags]').forEach(btn => {
      btn.addEventListener('click', () => openMergeModal('tag', null));
    });
    body.querySelectorAll('[data-qc-add-checklist]').forEach(btn => {
      btn.addEventListener('click', () => {
        const kind = btn.dataset.qcAddChecklist;
        const targetName = btn.dataset.qcTarget;
        const box = body.querySelector(`[data-qc-checklist="${kind}"][data-qc-input-name="${targetName}"]`);
        const searchInp = body.querySelector(`.m-checklist-search[data-target="${targetName}"]`);
        openQuickCreateModal(kind, {
          initialName: searchInp ? searchInp.value.trim() : '',
          onCreated: (item) => {
            const cb = box?.querySelector(`input[value="${item.id}"]`);
            if (cb) cb.checked = true;
            if (searchInp && searchInp.value) {
              searchInp.value = '';
              searchInp.dispatchEvent(new Event('input'));
            }
          },
        });
      });
    });

    backdrop.classList.remove('hidden');
    drawer.classList.add('open');
    return body;
  }

  function _wireDeleteEntity(body, apiSegment, label) {
    const delBtn = body.querySelector('#m-edit-delete');
    if (!delBtn) return;
    delBtn.onclick = async () => {
      if (!window.confirm(`Delete this ${label}? This action cannot be undone.`)) return;
      delBtn.disabled = true;
      try {
        const resp = await fetch(`/api/${apiSegment}/delete/`, {
          method: 'POST',
          headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
        });
        const res = await resp.json();
        if (!resp.ok) throw new Error(res.error || `Could not delete ${label.toLowerCase()}`);
        optionsCache = null;
        showToast(`${label} deleted.`);
        window.TW.inspector.closeDrawer();
        await window.TW.app.refresh({ preserveWindow: true });
      } catch (err) {
        showToast(err.message, true);
        delBtn.disabled = false;
      }
    };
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
        is_approximate_route: true,
        is_private: false,
        needs_research: false,
        link: '',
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
            <select name="parent_id" data-qc-kind="event" class="tw-select" style="width:100%;">${_entitySelect(parentEventChoices, ev.parent_id, '— Top-Level Event —', '+ Add New Event…')}</select>
          </div>

          <div class="tw-form-field" style="display:flex;gap:14px;flex-direction:row;align-items:center;">
            <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private" ${ev.is_private ? 'checked' : ''}> Private</label>
            <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="needs_research" ${ev.needs_research ? 'checked' : ''}> Needs Research</label>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Start Date *</label>
              <input type="text" data-hist-date="1" name="start_date" class="tw-input" value="${escapeHtml(ev.start_date || '')}" placeholder="YYYY-MM-DD or 44 BCE" required>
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
              <input type="text" data-hist-date="1" name="end_date" class="tw-input" value="${escapeHtml(ev.end_date || '')}" placeholder="YYYY-MM-DD or 44 BCE">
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

          <div style="display:grid;grid-template-columns:1fr 1fr 90px auto;gap:8px;align-items:end;padding:6px 8px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:6px;">
            <div class="tw-form-field">
              <label style="font-size:10.5px;">Start Time (Optional)</label>
              <input type="time" name="start_time" class="tw-input" value="${escapeHtml(ev.start_time ? String(ev.start_time).slice(0, 5) : '')}" style="padding:4px 6px;font-size:12px;">
            </div>
            <div class="tw-form-field">
              <label style="font-size:10.5px;">End Time (Optional)</label>
              <input type="time" name="end_time" class="tw-input" value="${escapeHtml(ev.end_time ? String(ev.end_time).slice(0, 5) : '')}" style="padding:4px 6px;font-size:12px;">
            </div>
            <div class="tw-form-field">
              <label style="font-size:10.5px;">Day Order</label>
              <input type="number" name="day_order" class="tw-input" value="${ev.day_order !== null && ev.day_order !== undefined ? escapeHtml(ev.day_order) : ''}" placeholder="#" style="padding:4px 6px;font-size:12px;">
            </div>
            <label class="tw-check-row" style="padding:0 0 6px 4px;font-size:12px;white-space:nowrap;" title="Render duration event as a shaded background era band">
              <input type="checkbox" name="is_era_band" ${ev.is_era_band ? 'checked' : ''}> Era Band
            </label>
          </div>

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Location</label>
              <select name="location_id" data-qc-kind="location" class="tw-select" style="width:100%;">${_entitySelect(opts.locations, ev.location_id, '— None —', '+ Add New Location…')}</select>
            </div>
            <div class="tw-form-field">
              <label>Destination (Journey)</label>
              <select name="end_location_id" data-qc-kind="location" class="tw-select" style="width:100%;">${_entitySelect(opts.locations, ev.end_location_id, '— None —', '+ Add New Location…')}</select>
              <label id="m-ev-approx-route-wrap" class="tw-check-row ${ev.end_location_id ? '' : 'hidden'}" style="padding:4px 0 0;font-size:11.5px;" title="Uncheck if the exact travel route is known to render a solid directional arrow on the map">
                <input type="checkbox" name="is_approximate_route" ${ev.is_approximate_route !== false ? 'checked' : ''}> Approximate route (dashed arc)
              </label>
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
            <div style="display:flex;flex-direction:column;gap:6px;padding:8px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:6px;">
              <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
                <input type="file" id="m-gal-file" accept="image/*" style="font-size:11.5px;flex:1;min-width:140px;">
                <input type="text" id="m-gal-caption" class="tw-input" placeholder="Caption (optional)" style="padding:4px 8px;font-size:11.5px;width:150px;">
                <button type="button" id="m-gal-upload-btn" class="tw-btn tw-btn-soft" style="padding:4px 9px;font-size:11.5px;"><i class="fa-solid fa-plus"></i> Add Photo</button>
              </div>
              ${_imageAttributionHtml({}, { prefix: 'm-gal', names: { sourceUrl: '_gal_source_url', attribution: '_gal_attribution', license: '_gal_license' } })}
            </div>
          </div>
          ${_attachmentsEditorHtml(ev.attachments, opts.attachments)}
          ` : ''}

          <div class="tw-form-field">
            <label>Overview / Summary (Markdown, optional)</label>
            <textarea name="description" rows="4" class="tw-textarea">${escapeHtml(ev.description || '')}</textarea>
          </div>

          ${_sourcedNotesEditorHtml(ev.sourced_notes, opts.sources, 'event')}

          ${_fieldCitationsHtml([
            { field: 'start_date', label: 'Start Date Source' },
            { field: 'end_date', label: 'End Date Source' },
            { field: 'location', label: 'Location Source' },
            { field: 'end_location', label: 'Destination Source' },
          ], ev.citations, opts.sources)}

          <div class="tw-form-row">
            <div class="tw-form-field">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <label>Timelines</label>
                <button type="button" class="tw-btn tw-btn-ghost" data-qc-add-checklist="timeline" data-qc-target="timeline_ids" style="padding:2px 6px;font-size:11px;color:var(--accent-text);">+ New Timeline</button>
              </div>
              ${_multiChecklist('timeline_ids', opts.timelines, ev.timeline_ids, false, 'timeline')}
            </div>
            <div class="tw-form-field">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <label>People Involved</label>
                <button type="button" class="tw-btn tw-btn-ghost" data-qc-add-checklist="person" data-qc-target="person_ids" style="padding:2px 6px;font-size:11px;color:var(--accent-text);">+ New Person</button>
              </div>
              ${_multiChecklist('person_ids', opts.people, ev.person_ids, true, 'person', true)}
              <div id="m-ev-participants-roles" style="display:flex;flex-direction:column;gap:4px;margin-top:6px;"></div>
            </div>
          </div>

          ${_tagsFieldHtml(opts.tags, ev.tag_ids)}

          ${_sourcesFieldHtml(opts.sources, ev.citations)}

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

          <div id="m-edit-error" style="color:var(--rose);font-size:12px;display:none;"></div>

          <div class="tw-edit-footer">
            <div style="display:flex;gap:8px;align-items:center;">
              <a href="${adminUrl}" target="_blank" class="tw-btn tw-btn-ghost" style="font-size:11.5px;">
                <i class="fa-solid fa-arrow-up-right-from-square"></i> Full Admin
              </a>
              ${!isNew && ev.can_delete ? `<button type="button" id="m-edit-delete" class="tw-btn tw-btn-danger" style="font-size:11.5px;"><i class="fa-solid fa-trash"></i> Delete</button>` : ''}
            </div>
            <div style="display:flex;gap:8px;">
              <button type="button" id="m-edit-cancel" class="tw-btn">Cancel</button>
              <button type="submit" id="m-edit-save" class="tw-btn tw-btn-primary"><i class="fa-solid fa-check"></i> Save Event</button>
            </div>
          </div>
        </form>`;

      const body = _openEditorShell(
        isNew ? 'Create Event' : 'Editing Event',
        isNew ? 'New Historical Event' : (ev.event_title || ev.content),
        adminUrl,
        html,
        !isNew ? { type: 'event', id: eventId } : null
      );
      window.TW.utils.wireHistoricalDateInputs(body);
      _wireSourcedNotesEditor(body, opts.sources, 'event');
      if (!isNew) _wireAttachmentsEditor(body, 'timelineevent', eventId);

      // Dynamic EventParticipant roles + optional source per checked person
      const rolesBox = body.querySelector('#m-ev-participants-roles');
      const roleState = new Map();
      (ev.participants || []).forEach(pt => {
        if (pt && pt.person_id) {
          roleState.set(Number(pt.person_id), { role: pt.role || '', source_id: pt.source_id || '' });
        }
      });
      const _syncParticipantRolesUi = () => {
        if (!rolesBox) return;
        rolesBox.querySelectorAll('.m-ep-row').forEach(r => {
          const pid = Number(r.dataset.personId);
          roleState.set(pid, {
            role: r.querySelector('.m-ep-role')?.value || '',
            source_id: r.querySelector('.m-ep-source')?.value || '',
          });
        });
        const checked = Array.from(body.querySelectorAll('input[name="person_ids"]:checked'));
        if (!checked.length) {
          rolesBox.innerHTML = '';
          return;
        }
        rolesBox.innerHTML = checked.map(cb => {
          const pid = Number(cb.value);
          const pName = cb.closest('.m-cl-row')?.querySelector('span')?.textContent || `Person #${pid}`;
          const st = roleState.get(pid) || { role: '', source_id: '' };
          return `
            <div class="m-ep-row" data-person-id="${pid}" style="display:grid;grid-template-columns:110px 1fr 125px;gap:4px;align-items:center;">
              <span style="font-size:11px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${escapeHtml(pName)}">${escapeHtml(pName)}</span>
              <input type="text" class="tw-input m-ep-role" value="${escapeHtml(st.role)}" placeholder="Role (e.g. Sheriff, Witness)" style="padding:3px 6px;font-size:11px;">
              <select class="tw-select m-ep-source" style="width:100%;padding:3px 4px;font-size:11px;">${_entitySelect(opts.sources, st.source_id, '— Source —', null)}</select>
            </div>`;
        }).join('');
      };
      _syncParticipantRolesUi();
      body.querySelector('[data-qc-checklist="person"]')?.addEventListener('change', (e) => {
        if (e.target && e.target.name === 'person_ids') _syncParticipantRolesUi();
      });
      body.querySelector('select[name="end_location_id"]')?.addEventListener('change', (e) => {
        const wrap = body.querySelector('#m-ev-approx-route-wrap');
        if (wrap) wrap.classList.toggle('hidden', !e.target.value);
      });
      body.querySelector('#m-edit-cancel').onclick = () => isNew ? window.TW.inspector.closeDrawer() : window.TW.inspector.openEvent(eventId);
      if (!isNew && ev.can_delete) _wireDeleteEntity(body, `events/${eventId}`, 'Event');

      // Wire Inline Event Gallery upload / delete
      if (!isNew) {
        const galList = body.querySelector('#m-ev-gallery-list');
        const galBtn = body.querySelector('#m-gal-upload-btn');
        const galFile = body.querySelector('#m-gal-file');
        const galCap = body.querySelector('#m-gal-caption');
        const galUrl = body.querySelector('#m-gal-source-url');
        const galAttr = body.querySelector('#m-gal-attribution');
        const galLic = body.querySelector('#m-gal-license');
        const galStatus = body.querySelector('#m-gal-wm-status');
        window.TW.utils.wireWikimediaAutofill(galUrl, galAttr, galLic, galStatus);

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
              fd.append('image_source_url', galUrl ? galUrl.value.trim() : '');
              fd.append('image_attribution', galAttr ? galAttr.value.trim() : '');
              fd.append('image_license', galLic ? galLic.value.trim() : '');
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
              if (galUrl) galUrl.value = '';
              if (galAttr) galAttr.value = '';
              if (galLic) galLic.value = '';
              if (galStatus) galStatus.style.display = 'none';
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
          is_private: form.is_private.checked,
          needs_research: form.needs_research.checked,
          start_date: _normDateVal(form.start_date.value),
          start_date_precision: form.start_date_precision.value,
          start_date_granularity: form.start_date_granularity.value,
          end_date: _normDateVal(form.end_date.value),
          end_date_precision: form.end_date_precision.value,
          end_date_granularity: form.end_date_granularity.value,
          start_time: form.start_time ? form.start_time.value : '',
          end_time: form.end_time ? form.end_time.value : '',
          day_order: form.day_order && form.day_order.value !== '' ? Number(form.day_order.value) : null,
          is_era_band: Boolean(form.is_era_band && form.is_era_band.checked),
          location_id: form.location_id.value ? Number(form.location_id.value) : null,
          end_location_id: form.end_location_id.value ? Number(form.end_location_id.value) : null,
          is_approximate_route: form.is_approximate_route ? Boolean(form.is_approximate_route.checked) : true,
          description: form.description.value,
          sourced_notes: _collectSourcedNotesPayload(form),
          link: form.link.value,
          wikipedia_url: form.wikipedia_url.value,
          timeline_ids: Array.from(form.querySelectorAll('input[name="timeline_ids"]:checked')).map(c => Number(c.value)),
          person_ids: Array.from(form.querySelectorAll('input[name="person_ids"]:checked')).map(c => Number(c.value)),
          participants: Array.from(form.querySelectorAll('#m-ev-participants-roles .m-ep-row')).map(r => ({
            person_id: Number(r.dataset.personId),
            role: r.querySelector('.m-ep-role')?.value.trim() || '',
            source_id: r.querySelector('.m-ep-source')?.value ? Number(r.querySelector('.m-ep-source').value) : null,
          })),
          tag_ids: Array.from(form.querySelectorAll('input[name="tag_ids"]:checked')).map(c => Number(c.value)),
          citations: _collectCitationsPayload(form),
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
      `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading editor...</div>`,
      isNew ? null : { type: 'person', id: personId });

    try {
      const [opts, p] = await Promise.all([
        loadEditorOptions(),
        isNew ? Promise.resolve({}) : window.TW.api.fetchPersonDetail(personId),
      ]);

      const { escapeHtml } = window.TW.utils;
      const selectedTimelineIds = isNew
        ? (window.TW.api?.getSelectedTimelines?.() || []).map(Number)
        : (p.timeline_ids || []).map(Number);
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

          <div class="tw-form-row">
            <div class="tw-form-field">
              <label>Gender</label>
              <select name="gender" class="tw-select" style="width:100%;">${_selectOpts(GENDERS, p.gender || 'unknown')}</select>
            </div>
            <div class="tw-form-field" style="justify-content:flex-end;gap:12px;flex-direction:row;align-items:center;padding-top:16px;">
              <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private" ${p.is_private ? 'checked' : ''}> Private</label>
              <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="needs_research" ${p.needs_research ? 'checked' : ''}> Research</label>
            </div>
          </div>

          <div id="m-person-gender-custom-wrap" class="tw-form-field ${(p.gender === 'other') ? '' : 'hidden'}">
            <label>Custom Gender Identity</label>
            <input type="text" name="gender_custom" class="tw-input" value="${escapeHtml(p.gender_custom || '')}" placeholder="Specific gender identity">
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Birth Date</label>
              <input type="text" data-hist-date="1" name="birth_date" class="tw-input" value="${escapeHtml(p.birth_date || '')}" placeholder="YYYY-MM-DD or 44 BCE">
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
            <select name="birth_location_id" data-qc-kind="location" class="tw-select" style="width:100%;">${_entitySelect(opts.locations, p.birth_location_id, '— None —', '+ Add New Location…')}</select>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Death Date</label>
              <input type="text" data-hist-date="1" name="death_date" class="tw-input" value="${escapeHtml(p.death_date || '')}" placeholder="YYYY-MM-DD or 44 BCE">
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
              <select name="death_location_id" data-qc-kind="location" class="tw-select" style="width:100%;">${_entitySelect(opts.locations, p.death_location_id, '— None —', '+ Add New Location…')}</select>
            </div>
            <div class="tw-form-field">
              <label>Burial Site</label>
              <input type="text" name="burial_location" class="tw-input" value="${escapeHtml(p.burial_location || '')}">
            </div>
          </div>

          ${_imageFieldHtml(p.image, {
            attribution: p.image_attribution || '',
            sourceUrl: p.image_source_url || '',
            license: p.image_license || '',
          })}

          ${_personAliasesEditorHtml(p.aliases)}

          ${!isNew ? _attachmentsEditorHtml(p.attachments, opts.attachments) : ''}

          <div class="tw-form-field">
            <label>Biography Overview (Markdown, optional)</label>
            <textarea name="description" rows="3" class="tw-textarea">${escapeHtml(p.description || '')}</textarea>
          </div>

          ${_sourcedNotesEditorHtml(p.sourced_notes, opts.sources, 'person')}

          ${_fieldCitationsHtml([
            { field: 'birth_date', label: 'Birth Date Source' },
            { field: 'birth_location', label: 'Birth Location Source' },
            { field: 'death_date', label: 'Death Date Source' },
            { field: 'death_location', label: 'Death Location Source' },
            { field: 'burial_location', label: 'Burial Site Source' },
          ], p.citations, opts.sources)}

          ${_tagsFieldHtml(opts.tags, p.tag_ids)}

          <div class="tw-form-field">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <label>Timelines (Optional)</label>
              <button type="button" class="tw-btn tw-btn-ghost" data-qc-add-checklist="timeline" data-qc-target="timeline_ids" style="padding:2px 6px;font-size:11px;color:var(--accent-text);">+ New Timeline</button>
            </div>
            ${_multiChecklist('timeline_ids', opts.timelines, selectedTimelineIds, false, 'timeline')}
            <div style="font-size:11px;color:var(--text-muted);margin-top:4px;">Assigning a timeline keeps this person visible in that timeline's People directory even before linking events.</div>
          </div>

          ${_sourcesFieldHtml(opts.sources, p.citations)}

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

          <div id="m-edit-error" style="color:var(--rose);font-size:12px;display:none;"></div>

          <div class="tw-edit-footer">
            <div style="display:flex;gap:8px;align-items:center;">
              <a href="${adminUrl}" target="_blank" class="tw-btn tw-btn-ghost" style="font-size:11.5px;">
                <i class="fa-solid fa-arrow-up-right-from-square"></i> Full Admin
              </a>
              ${!isNew && p.can_delete ? `<button type="button" id="m-edit-delete" class="tw-btn tw-btn-danger" style="font-size:11.5px;"><i class="fa-solid fa-trash"></i> Delete</button>` : ''}
            </div>
            <div style="display:flex;gap:8px;">
              <button type="button" id="m-edit-cancel" class="tw-btn">Cancel</button>
              <button type="submit" id="m-edit-save" class="tw-btn tw-btn-primary"><i class="fa-solid fa-check"></i> Save Person</button>
            </div>
          </div>
        </form>`;

      const body = _openEditorShell(isNew ? 'Create Person' : 'Editing Person', isNew ? 'New Historical Person' : p.name, adminUrl, html);
      window.TW.utils.wireHistoricalDateInputs(body);
      _wirePersonAliasesEditor(body);
      _wireSourcedNotesEditor(body, opts.sources, 'person');
      if (!isNew) _wireAttachmentsEditor(body, 'person', personId);
      if (!isNew && p.can_delete) _wireDeleteEntity(body, `people/${personId}`, 'Person');
      const genderSel = body.querySelector('select[name="gender"]');
      const genderCustomWrap = body.querySelector('#m-person-gender-custom-wrap');
      if (genderSel && genderCustomWrap) {
        genderSel.addEventListener('change', () => {
          genderCustomWrap.classList.toggle('hidden', genderSel.value !== 'other');
        });
      }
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
          gender_custom: form.gender.value === 'other' && form.gender_custom ? form.gender_custom.value : '',
          is_private: form.is_private.checked,
          needs_research: form.needs_research.checked,
          birth_date: _normDateVal(form.birth_date.value),
          birth_date_precision: form.birth_date_precision.value,
          birth_date_granularity: form.birth_date_granularity.value,
          birth_location_id: form.birth_location_id.value ? Number(form.birth_location_id.value) : null,
          death_date: _normDateVal(form.death_date.value),
          death_date_precision: form.death_date_precision.value,
          death_date_granularity: form.death_date_granularity.value,
          death_location_id: form.death_location_id.value ? Number(form.death_location_id.value) : null,
          burial_location: form.burial_location.value,
          description: form.description.value,
          aliases: _collectPersonAliasesPayload(form),
          sourced_notes: _collectSourcedNotesPayload(form),
          link: form.link.value,
          wikipedia_url: form.wikipedia_url.value,
          image_attribution: form.image_attribution ? form.image_attribution.value : '',
          image_source_url: form.image_source_url ? form.image_source_url.value : '',
          image_license: form.image_license ? form.image_license.value : '',
          tag_ids: Array.from(form.querySelectorAll('input[name="tag_ids"]:checked')).map(c => Number(c.value)),
          timeline_ids: Array.from(form.querySelectorAll('input[name="timeline_ids"]:checked')).map(c => Number(c.value)),
          citations: _collectCitationsPayload(form),
        };

        try {
          const resp = await _postMultipartSave(window.TIMEWRIT_CONFIG.urls.savePerson, payload, form);
          const res = await resp.json();
          if (!resp.ok) throw new Error(res.error || 'Save failed');
          optionsCache = null;
          if (res.linked_event_count === 0) {
            showToast(
              payload.timeline_ids.length
                ? 'Person saved to selected timeline(s) — no linked events yet. Link them to an event to appear on the timeline.'
                : 'Person saved — not linked to any timeline or event yet.'
            );
          } else {
            showToast(isNew ? 'Person created!' : 'Person saved!');
          }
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
      `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading editor...</div>`,
      isNew ? null : { type: 'location', id: locationId });

    try {
      const [opts, loc] = await Promise.all([
        loadEditorOptions(),
        isNew ? Promise.resolve({}) : window.TW.api.fetchLocationDetail(locationId),
      ]);

      const { escapeHtml } = window.TW.utils;
      const selectedTimelineIds = isNew
        ? (window.TW.api?.getSelectedTimelines?.() || []).map(Number)
        : (loc.timeline_ids || []).map(Number);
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
              <select name="parent_id" data-qc-kind="location" class="tw-select" style="width:100%;">${_entitySelect(parentChoices, loc.parent_id, '— None —', '+ Add New Location…')}</select>
            </div>
          </div>

          <div class="tw-form-field">
            <label>Coordinates (lat, lng)</label>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
              <input type="text" name="coordinates" class="tw-input" style="flex:1;min-width:140px;" value="${escapeHtml(loc.coordinates || '')}" placeholder="e.g. 31.7126, -110.0676">
              <button type="button" id="m-loc-lookup-coords-btn" class="tw-btn tw-btn-soft" style="padding:6px 10px;font-size:11.5px;white-space:nowrap;" title="Search OpenStreetMap Nominatim by location name and parent city">
                <i class="fa-solid fa-magnifying-glass-location"></i> Lookup Coordinates
              </button>
              <button type="button" id="m-loc-pick-map-btn" class="tw-btn tw-btn-soft" style="padding:6px 10px;font-size:11.5px;white-space:nowrap;" title="Click a building or point on the Map (including aligned Historical Map Overlays) to capture coordinates">
                <i class="fa-solid fa-crosshairs"></i> Pick on Map
              </button>
            </div>
            <div id="m-loc-coord-lookup-results" class="hidden" style="margin-top:6px;padding:8px;border:1px solid var(--border-subtle);border-radius:8px;background:var(--bg-subtle);display:flex;flex-direction:column;gap:6px;"></div>
          </div>

          <div style="display:flex;gap:16px;align-items:center;">
            <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private" ${loc.is_private ? 'checked' : ''}> Private</label>
            <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="needs_research" ${loc.needs_research ? 'checked' : ''}> Needs Research</label>
          </div>

          <div class="tw-form-row-3">
            <div class="tw-form-field">
              <label>Established</label>
              <input type="text" data-hist-date="1" name="established_date" class="tw-input" value="${escapeHtml(loc.established_date || '')}" placeholder="YYYY-MM-DD or 44 BCE">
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
              <input type="text" data-hist-date="1" name="ceased_date" class="tw-input" value="${escapeHtml(loc.ceased_date || '')}" placeholder="YYYY-MM-DD or 44 BCE">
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

          ${_imageFieldHtml(loc.image, {
            attribution: loc.image_attribution || '',
            sourceUrl: loc.image_source_url || '',
            license: loc.image_license || '',
          })}

          ${!isNew ? _attachmentsEditorHtml(loc.attachments, opts.attachments) : ''}

          <div class="tw-form-field">
            <label>Description Overview (Markdown, optional)</label>
            <textarea name="description" rows="3" class="tw-textarea">${escapeHtml(loc.description || '')}</textarea>
          </div>

          ${_sourcedNotesEditorHtml(loc.sourced_notes, opts.sources, 'location')}

          ${_locationAliasesEditorHtml(loc.aliases)}

          ${_fieldCitationsHtml([
            { field: 'coordinates', label: 'Coordinates Source' },
            { field: 'established_date', label: 'Established Date Source' },
            { field: 'ceased_date', label: 'Ceased Date Source' },
          ], loc.citations, opts.sources)}

          ${_tagsFieldHtml(opts.tags, loc.tag_ids)}

          <div class="tw-form-field">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <label>Timelines (Optional)</label>
              <button type="button" class="tw-btn tw-btn-ghost" data-qc-add-checklist="timeline" data-qc-target="timeline_ids" style="padding:2px 6px;font-size:11px;color:var(--accent-text);">+ New Timeline</button>
            </div>
            ${_multiChecklist('timeline_ids', opts.timelines, selectedTimelineIds, false, 'timeline')}
            <div style="font-size:11px;color:var(--text-muted);margin-top:4px;">Assigning a timeline keeps this location visible in that timeline's Places directory even before linking events.</div>
          </div>

          ${_sourcesFieldHtml(opts.sources, loc.citations)}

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

          <div id="m-edit-error" style="color:var(--rose);font-size:12px;display:none;"></div>

          <div class="tw-edit-footer">
            <div style="display:flex;gap:8px;align-items:center;">
              <a href="${adminUrl}" target="_blank" class="tw-btn tw-btn-ghost" style="font-size:11.5px;">
                <i class="fa-solid fa-arrow-up-right-from-square"></i> Full Admin
              </a>
              ${!isNew && loc.can_delete ? `<button type="button" id="m-edit-delete" class="tw-btn tw-btn-danger" style="font-size:11.5px;"><i class="fa-solid fa-trash"></i> Delete</button>` : ''}
            </div>
            <div style="display:flex;gap:8px;">
              <button type="button" id="m-edit-cancel" class="tw-btn">Cancel</button>
              <button type="submit" id="m-edit-save" class="tw-btn tw-btn-primary"><i class="fa-solid fa-check"></i> Save Location</button>
            </div>
          </div>
        </form>`;

      const body = _openEditorShell(isNew ? 'Create Location' : 'Editing Location', isNew ? 'New Historical Location' : loc.name, adminUrl, html);
      window.TW.utils.wireHistoricalDateInputs(body);
      _wireSourcedNotesEditor(body, opts.sources, 'location');
      _wireLocationAliasesEditor(body);
      if (!isNew) _wireAttachmentsEditor(body, 'location', locationId);
      if (!isNew && loc.can_delete) _wireDeleteEntity(body, `locations/${locationId}`, 'Location');
      body.querySelector('#m-loc-lookup-coords-btn')?.addEventListener('click', async () => {
        const form = body.querySelector('#m-inline-edit-form');
        const nameVal = (form?.name?.value || '').trim();
        const parentIdVal = form?.parent_id?.value || '';
        const coordInp = body.querySelector('input[name="coordinates"]');
        const resultsBox = body.querySelector('#m-loc-coord-lookup-results');
        const lookupBtn = body.querySelector('#m-loc-lookup-coords-btn');
        if (!nameVal) {
          showToast('Enter a location name first.', true);
          return;
        }
        if (lookupBtn) lookupBtn.disabled = true;
        if (resultsBox) {
          resultsBox.classList.remove('hidden');
          resultsBox.innerHTML = `<div style="font-size:12px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Looking up coordinates via OpenStreetMap...</div>`;
        }
        try {
          const baseUrl = window.TIMEWRIT_CONFIG?.urls?.lookupLocationCoordinates || '/api/locations/lookup-coordinates/';
          const params = new URLSearchParams({ name: nameVal });
          if (parentIdVal) params.set('parent_id', parentIdVal);
          const resp = await fetch(`${baseUrl}?${params.toString()}`);
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Coordinate lookup failed');
          const matches = data.results || [];
          if (!matches.length) {
            resultsBox.innerHTML = `
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:12px;color:var(--text-muted);">
                <span>No OpenStreetMap matches for <strong>${escapeHtml(data.query || nameVal)}</strong>.</span>
                <button type="button" class="tw-btn m-loc-lookup-close" style="padding:2px 7px;font-size:11px;">Close</button>
              </div>`;
          } else {
            resultsBox.innerHTML = `
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                <span style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;">Matches for "${escapeHtml(data.query || nameVal)}"</span>
                <button type="button" class="tw-btn m-loc-lookup-close" style="padding:2px 7px;font-size:11px;">Close</button>
              </div>
              ${matches.map(m => `
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 8px;border-radius:6px;border:1px solid var(--border-subtle);background:var(--bg-surface);font-size:12px;">
                  <div style="min-width:0;flex:1;">
                    <div style="color:var(--text-primary);font-weight:600;line-height:1.3;">${escapeHtml(m.display_name)}</div>
                    <div style="font-family:var(--font-mono);font-size:11px;color:var(--emerald);margin-top:2px;">${escapeHtml(m.coordinates)}</div>
                  </div>
                  <button type="button" class="tw-btn tw-btn-primary m-loc-apply-coord" data-coord="${escapeHtml(m.coordinates)}" style="padding:4px 9px;font-size:11px;white-space:nowrap;">Apply</button>
                </div>`).join('')}`;
            resultsBox.querySelectorAll('.m-loc-apply-coord').forEach(btn => {
              btn.addEventListener('click', () => {
                if (coordInp) {
                  coordInp.value = btn.dataset.coord || '';
                  coordInp.focus();
                }
                resultsBox.classList.add('hidden');
                showToast('Coordinates applied!');
              });
            });
          }
          resultsBox.querySelector('.m-loc-lookup-close')?.addEventListener('click', () => {
            resultsBox.classList.add('hidden');
          });
        } catch (err) {
          if (resultsBox) {
            resultsBox.innerHTML = `<div style="font-size:12px;color:var(--rose);">${escapeHtml(err.message)}</div>`;
          }
        } finally {
          if (lookupBtn) lookupBtn.disabled = false;
        }
      });
      body.querySelector('#m-loc-pick-map-btn')?.addEventListener('click', () => {
        const coordInp = body.querySelector('input[name="coordinates"]');
        window.TW.mapOverlays?.startCoordPicker({
          initialCoords: coordInp ? coordInp.value : '',
          onPick: (coordStr) => {
            if (coordInp) {
              coordInp.value = coordStr;
              coordInp.focus();
            }
            showToast('Coordinates captured from map!');
          },
        });
      });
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
          is_private: form.is_private.checked,
          needs_research: form.needs_research.checked,
          established_date: _normDateVal(form.established_date.value),
          established_date_precision: form.established_date_precision.value,
          established_date_granularity: form.established_date_granularity.value,
          ceased_date: _normDateVal(form.ceased_date.value),
          ceased_date_precision: form.ceased_date_precision.value,
          ceased_date_granularity: form.ceased_date_granularity.value,
          description: form.description.value,
          sourced_notes: _collectSourcedNotesPayload(form),
          aliases: _collectLocationAliasesPayload(form),
          link: form.link.value,
          wikipedia_url: form.wikipedia_url.value,
          image_attribution: form.image_attribution ? form.image_attribution.value : '',
          image_source_url: form.image_source_url ? form.image_source_url.value : '',
          image_license: form.image_license ? form.image_license.value : '',
          tag_ids: Array.from(form.querySelectorAll('input[name="tag_ids"]:checked')).map(c => Number(c.value)),
          timeline_ids: Array.from(form.querySelectorAll('input[name="timeline_ids"]:checked')).map(c => Number(c.value)),
          citations: _collectCitationsPayload(form),
        };

        try {
          const resp = await _postMultipartSave(window.TIMEWRIT_CONFIG.urls.saveLocation, payload, form);
          const res = await resp.json();
          if (!resp.ok) throw new Error(res.error || 'Save failed');
          optionsCache = null;
          if (res.linked_event_count === 0) {
            showToast(
              payload.timeline_ids.length
                ? 'Location saved to selected timeline(s) — no linked events yet. Link it to an event to appear on the timeline.'
                : 'Location saved — not linked to any timeline or event yet.'
            );
          } else {
            showToast(isNew ? 'Location created!' : 'Location saved!');
          }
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
  // Shared Quick-Create Mini-Modal (Source / Location / Person / Timeline)
  // -------------------------------------------------------------------------
  let qcWired = false;
  let qcCallbacks = null;
  let qcActiveKind = null;

  const QC_META = {
    event:    { label: 'Event',    cacheKey: 'events',    icon: 'fa-calendar-plus', color: 'var(--accent)' },
    source:   { label: 'Source',   cacheKey: 'sources',   icon: 'fa-book-medical',  color: 'var(--purple)' },
    location: { label: 'Location', cacheKey: 'locations', icon: 'fa-location-dot',  color: 'var(--amber)' },
    person:   { label: 'Person',   cacheKey: 'people',    icon: 'fa-user-plus',     color: 'var(--emerald)' },
    timeline: { label: 'Timeline', cacheKey: 'timelines', icon: 'fa-layer-group',   color: 'var(--accent)' },
    tag:      { label: 'Tag',      cacheKey: 'tags',      icon: 'fa-tag',           color: 'var(--accent)' },
  };

  function closeQuickCreateModal(triggerCancel = true) {
    const modal = document.getElementById('m-quick-create-modal');
    if (modal) modal.classList.add('hidden');
    const cancelCb = triggerCancel && qcCallbacks ? qcCallbacks.onCancel : null;
    qcCallbacks = null;
    qcActiveKind = null;
    if (cancelCb) cancelCb();
  }

  function _syncCreatedEntityAcrossUI(kind, item) {
    const meta = QC_META[kind];
    if (!meta || !item || !item.id) return;
    const { escapeHtml } = window.TW.utils;
    const entry = { id: item.id, name: item.name };

    // 1. Update in-memory caches
    [optionsCache, bulkOptions].forEach(cacheObj => {
      if (cacheObj && Array.isArray(cacheObj[meta.cacheKey])) {
        if (!cacheObj[meta.cacheKey].some(x => Number(x.id) === Number(entry.id))) {
          cacheObj[meta.cacheKey].unshift(entry);
        }
      }
    });

    // 2. Inject into every matching <select data-qc-kind="..."> in DOM
    document.querySelectorAll(`select[data-qc-kind="${kind}"]`).forEach(sel => {
      if (Array.from(sel.options).some(o => String(o.value) === String(entry.id))) return;
      const opt = document.createElement('option');
      opt.value = String(entry.id);
      opt.textContent = entry.name;
      const divider = Array.from(sel.options).find(o => o.disabled);
      if (divider && divider.nextSibling) {
        sel.insertBefore(opt, divider.nextSibling);
      } else if (divider) {
        sel.appendChild(opt);
      } else if (sel.options.length > 1) {
        sel.insertBefore(opt, sel.options[1]);
      } else {
        sel.appendChild(opt);
      }
    });

    // 3. Inject into every matching checklist [data-qc-checklist="..."] in DOM
    document.querySelectorAll(`[data-qc-checklist="${kind}"]`).forEach(box => {
      if (box.querySelector(`input[value="${entry.id}"]`)) return;
      box.querySelector('.m-cl-empty')?.remove();
      const inputName = box.dataset.qcInputName;
      const inputClass = box.dataset.qcInputClass;
      const lbl = document.createElement('label');
      if (inputName) {
        lbl.className = 'tw-check-row m-cl-row';
        lbl.dataset.clGroup = inputName;
        lbl.dataset.clLabel = entry.name.toLowerCase();
        lbl.style.cssText = 'padding:3px 6px;font-size:12px;';
        lbl.innerHTML = `<input type="checkbox" name="${escapeHtml(inputName)}" value="${entry.id}"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(entry.name)}</span>`;
      } else {
        lbl.className = 'tw-check-row m-bk-p-row';
        lbl.dataset.pLabel = entry.name.toLowerCase();
        lbl.style.cssText = 'padding:2px 4px;font-size:11.5px;';
        lbl.innerHTML = `<input type="checkbox" class="${escapeHtml(inputClass || 'm-bk-p-cb')}" value="${entry.id}"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(entry.name)}</span>`;
      }
      box.prepend(lbl);
    });

    // 4. For newly created Timelines, update toolbar picker + timelinesMeta live
    if (kind === 'timeline' && item.raw) {
      const rawTl = item.raw;
      const rawName = rawTl.raw_name || rawTl.name;
      const tlMetaList = window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta;
      if (Array.isArray(tlMetaList) && !tlMetaList.some(t => Number(t.id) === Number(rawTl.id))) {
        tlMetaList.push({
          id: rawTl.id,
          name: rawName,
          parent_id: rawTl.parent_id || null,
          parent_name: rawTl.parent_name || null,
          description: rawTl.description || '',
          map_basemap: rawTl.map_basemap || 'default',
          calendar_config: rawTl.calendar_config || {},
          default_window_start: rawTl.default_window_start || '',
          default_window_end: rawTl.default_window_end || '',
          is_private: Boolean(rawTl.is_private),
          needs_research: Boolean(rawTl.needs_research),
          sourced_notes: rawTl.sourced_notes || [],
          owner: rawTl.owner || '',
          role: rawTl.role || 'owner',
          can_edit: true,
          can_manage: Boolean(rawTl.can_manage !== false),
          collaborator_count: Number(rawTl.collaborator_count || 0),
        });
      }
      const tlList = document.getElementById('m-timelines-list');
      if (tlList && !tlList.querySelector(`[data-tl-row="${rawTl.id}"]`)) {
        const emptyMsg = tlList.querySelector('div');
        if (emptyMsg && !emptyMsg.dataset.tlRow) emptyMsg.remove();
        const row = document.createElement('label');
        row.className = 'tw-check-row';
        row.dataset.tlRow = String(rawTl.id);
        row.innerHTML = `
          <input type="checkbox" class="m-timeline-cb" value="${rawTl.id}" data-name="${escapeHtml(rawName)}" data-is-default="False">
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
            <strong style="color:var(--accent-text);font-size:11px;">[${escapeHtml(rawTl.owner || 'Public')}]</strong>
            <span class="m-tl-label-name">${escapeHtml(rawName)}</span>
          </span>`;
        tlList.appendChild(row);
      }
    }

    // 5. For newly created Tags, also update Story Builder tag chips if present
    if (kind === 'tag') {
      const sbTags = document.getElementById('m-sb-tags');
      if (sbTags && !sbTags.querySelector(`input[value="${entry.id}"]`)) {
        let wrap = sbTags.querySelector('div');
        if (!wrap) {
          sbTags.innerHTML = '<div style="display:flex;flex-wrap:wrap;gap:6px;"></div>';
          wrap = sbTags.querySelector('div');
        }
        const lbl = document.createElement('label');
        lbl.className = 'tw-chip';
        lbl.style.cursor = 'pointer';
        lbl.innerHTML = `<input type="checkbox" name="sb-tag" value="${entry.id}"><span>${escapeHtml(entry.name)}</span>`;
        wrap?.appendChild(lbl);
      }
    }
  }

  async function openQuickCreateModal(kind, opts = {}) {
    const meta = QC_META[kind];
    const modal = document.getElementById('m-quick-create-modal');
    const titleEl = document.getElementById('m-qc-title');
    const fieldsEl = document.getElementById('m-qc-fields');
    const form = document.getElementById('m-qc-form');
    const errEl = document.getElementById('m-qc-error');
    const submitBtn = document.getElementById('m-qc-submit');
    if (!meta || !modal || !fieldsEl || !form) return;

    if ((kind === 'location' || kind === 'source') && !optionsCache && !bulkOptions) {
      await loadEditorOptions().catch(() => null);
    }

    const { escapeHtml } = window.TW.utils;
    const initialName = opts.initialName || '';
    qcCallbacks = { onCreated: opts.onCreated || null, onCancel: opts.onCancel || null };
    qcActiveKind = kind;

    titleEl.innerHTML = `<i class="fa-solid ${meta.icon}" style="color:${meta.color};margin-right:8px;"></i>New ${meta.label}`;
    errEl?.classList.add('hidden');
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = `<i class="fa-solid fa-plus"></i> Create ${meta.label}`;
    }

    if (kind === 'source') {
      const srcs = (optionsCache && optionsCache.sources) || (bulkOptions && bulkOptions.sources) || [];
      fieldsEl.innerHTML = `
        <div class="tw-form-field">
          <label>Source Title *</label>
          <input type="text" name="title" class="tw-input" value="${escapeHtml(initialName)}" placeholder="e.g. Tombstone Epitaph, Oct 27, 1881" required>
        </div>
        <div class="tw-form-field">
          <label>Parent Source (Optional — Book, Archive, or Newspaper)</label>
          <select name="parent_id" class="tw-select" style="width:100%;">${_entitySelect(srcs, null, '— Top-Level Source —', null)}</select>
        </div>
        <div class="tw-form-row">
          <div class="tw-form-field">
            <label>Author</label>
            <input type="text" name="author" class="tw-input" placeholder="Optional">
          </div>
          <div class="tw-form-field">
            <label>Publication Date</label>
            <input type="text" name="publication_date" class="tw-input" placeholder="e.g. 1881">
          </div>
        </div>
        <div class="tw-form-field">
          <label>Source Reliability Tier</label>
          <select name="source_tier" class="tw-select" style="width:100%;">
            <option value="unspecified">Unspecified</option>
            <option value="primary">Primary Record (Official / Eyewitness)</option>
            <option value="contemporary">Contemporary Press / Letter</option>
            <option value="memoir">Later Memoir / Recollection</option>
            <option value="secondary">Secondary History / Biography</option>
            <option value="folklore">Folklore / Unverified Legend</option>
          </select>
        </div>
        <div class="tw-form-field">
          <label>URL</label>
          <input type="url" name="url" class="tw-input" placeholder="https://... (optional)">
        </div>
        <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private"> Private (Hidden from public visitors)</label>`;
    } else if (kind === 'location') {
      const locs = (optionsCache && optionsCache.locations) || (bulkOptions && bulkOptions.locations) || [];
      fieldsEl.innerHTML = `
        <div class="tw-form-field">
          <label>Location Name *</label>
          <input type="text" name="name" class="tw-input" value="${escapeHtml(initialName)}" placeholder="e.g. Tombstone" required>
        </div>
        <div class="tw-form-field">
          <label>Parent Region</label>
          <select name="parent_id" class="tw-select" style="width:100%;">${_entitySelect(locs, null, '— None —', null)}</select>
        </div>
        <div class="tw-form-field">
          <label>Coordinates (lat, lng)</label>
          <input type="text" name="coordinates" class="tw-input" placeholder="e.g. 31.7126, -110.0676 (optional)">
        </div>`;
    } else if (kind === 'person') {
      fieldsEl.innerHTML = `
        <div class="tw-form-field">
          <label>Full Name *</label>
          <input type="text" name="name" class="tw-input" value="${escapeHtml(initialName)}" placeholder="e.g. John Behan" required>
        </div>
        <div class="tw-form-row">
          <div class="tw-form-field">
            <label>Birth Date</label>
            <input type="text" data-hist-date="1" name="birth_date" class="tw-input" placeholder="YYYY-MM-DD or 44 BCE">
          </div>
          <div class="tw-form-field">
            <label>Death Date</label>
            <input type="text" data-hist-date="1" name="death_date" class="tw-input" placeholder="YYYY-MM-DD or 44 BCE">
          </div>
        </div>`;
    } else if (kind === 'timeline') {
      const tls = (optionsCache && optionsCache.timelines)
        || (bulkOptions && bulkOptions.timelines)
        || (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta)
        || [];
      fieldsEl.innerHTML = `
        <div class="tw-form-field">
          <label>Timeline Name *</label>
          <input type="text" name="name" class="tw-input" value="${escapeHtml(initialName)}" placeholder="e.g. Lincoln County War" required>
        </div>
        <div class="tw-form-field">
          <label>Parent Timeline (Optional — Nest Under)</label>
          <select name="parent_id" class="tw-select" style="width:100%;">${_entitySelect(tls, null, '— Top-Level Timeline —', null)}</select>
        </div>
        <div class="tw-form-field">
          <label>Map Basemap / Canvas</label>
          <select name="map_basemap" class="tw-select" style="width:100%;">
            <option value="default" selected>Earth — Classic Street (Default)</option>
            <option value="terrain">Earth — Historical Terrain</option>
            <option value="satellite">Earth — Satellite</option>
            <option value="minimal">Earth — Minimal Atlas</option>
            <option value="parchment">Canvas — Parchment (No Earth Tiles)</option>
            <option value="ocean">Canvas — Ocean Blue (No Earth Tiles)</option>
            <option value="dark_canvas">Canvas — Dark Slate (No Earth Tiles)</option>
            <option value="blank">Canvas — Clean Blank (No Earth Tiles)</option>
          </select>
        </div>
        <div class="tw-form-row">
          <div class="tw-form-field">
            <label>Default View Start (Optional)</label>
            <input type="text" data-hist-date="1" name="default_window_start" class="tw-input" placeholder="e.g. 1880-01-01 (blank = Auto-Fit)">
          </div>
          <div class="tw-form-field">
            <label>Default View End (Optional)</label>
            <input type="text" data-hist-date="1" name="default_window_end" class="tw-input" placeholder="e.g. 1881-12-31">
          </div>
        </div>
        <div style="display:flex;gap:16px;align-items:center;">
          <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private"> Private</label>
          <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="needs_research"> Needs Research</label>
        </div>
        <div class="tw-form-field">
          <label>Description</label>
          <textarea name="description" rows="2" class="tw-textarea" placeholder="Optional scope or research summary"></textarea>
        </div>`;
    } else if (kind === 'tag') {
      fieldsEl.innerHTML = `
        <div class="tw-form-row">
          <div class="tw-form-field">
            <label>Tag Name *</label>
            <input type="text" name="name" class="tw-input" value="${escapeHtml(initialName)}" placeholder="e.g. Gunfight, Banking, Law Enforcement" required>
          </div>
          <div class="tw-form-field">
            <label>Color</label>
            <input type="color" name="color" value="#3B82F6" style="width:100%;height:36px;padding:3px;border-radius:var(--radius-sm);border:1px solid var(--border-strong);background:var(--bg-surface);cursor:pointer;">
          </div>
        </div>`;
    } else if (kind === 'event') {
      const tls = (optionsCache && optionsCache.timelines)
        || (bulkOptions && bulkOptions.timelines)
        || ((window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || []).filter(t => t.can_edit !== false);
      const locs = (optionsCache && optionsCache.locations) || (bulkOptions && bulkOptions.locations) || [];
      const activeTls = (window.TW.api?.getSelectedTimelines?.() || []).map(Number);
      const editableSet = new Set(tls.map(t => Number(t.id)));
      const defaultTlId = activeTls.find(id => editableSet.has(id)) || (tls[0] ? tls[0].id : null);
      fieldsEl.innerHTML = `
        <div class="tw-form-field">
          <label>Event Title *</label>
          <input type="text" name="title" class="tw-input" value="${escapeHtml(initialName)}" placeholder="e.g. Gunfight at the O.K. Corral" required>
        </div>
        <div class="tw-form-row">
          <div class="tw-form-field">
            <label>Start Date *</label>
            <input type="text" data-hist-date="1" name="start_date" class="tw-input" placeholder="YYYY-MM-DD or 44 BCE" required>
          </div>
          <div class="tw-form-field">
            <label>Location</label>
            <select name="location_id" class="tw-select" style="width:100%;">${_entitySelect(locs, null, '— None —', null)}</select>
          </div>
        </div>
        <div class="tw-form-field">
          <label>Primary Timeline *</label>
          <select name="timeline_id" class="tw-select" style="width:100%;" required>${_entitySelect(tls, defaultTlId, '— Select Timeline * —', null)}</select>
        </div>`;
    }

    window.TW.utils.wireHistoricalDateInputs(fieldsEl);

    if (!qcWired) {
      qcWired = true;
      document.getElementById('m-qc-close')?.addEventListener('click', () => closeQuickCreateModal(true));
      document.getElementById('m-qc-cancel')?.addEventListener('click', () => closeQuickCreateModal(true));
      modal.addEventListener('click', (e) => {
        if (e.target === modal) closeQuickCreateModal(true);
      });

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const k = qcActiveKind;
        const m = QC_META[k];
        if (!k || !m) return;
        if (errEl) errEl.classList.add('hidden');
        if (submitBtn) submitBtn.disabled = true;

        try {
          let url = '';
          let bodyPayload = {};
          if (k === 'source') {
            url = window.TIMEWRIT_CONFIG.urls.saveSource;
            bodyPayload = {
              title: form.title.value.trim(),
              parent_id: form.parent_id && form.parent_id.value ? Number(form.parent_id.value) : null,
              author: form.author.value.trim(),
              publication_date: form.publication_date.value.trim(),
              source_tier: form.source_tier.value,
              url: form.url.value.trim(),
              is_private: Boolean(form.is_private && form.is_private.checked),
            };
          } else if (k === 'location') {
            url = window.TIMEWRIT_CONFIG.urls.saveLocation;
            const activeTls = (window.TW.api?.getSelectedTimelines?.() || []).map(Number);
            bodyPayload = {
              name: form.name.value.trim(),
              parent_id: form.parent_id.value ? Number(form.parent_id.value) : null,
              coordinates: form.coordinates.value.trim(),
              timeline_ids: activeTls,
            };
          } else if (k === 'person') {
            url = window.TIMEWRIT_CONFIG.urls.savePerson;
            const activeTls = (window.TW.api?.getSelectedTimelines?.() || []).map(Number);
            bodyPayload = {
              name: form.name.value.trim(),
              birth_date: _normDateVal(form.birth_date.value),
              death_date: _normDateVal(form.death_date.value),
              timeline_ids: activeTls,
            };
          } else if (k === 'timeline') {
            url = window.TIMEWRIT_CONFIG.urls.createTimeline;
            bodyPayload = {
              name: form.name.value.trim(),
              parent_id: form.parent_id && form.parent_id.value ? Number(form.parent_id.value) : null,
              map_basemap: form.map_basemap ? form.map_basemap.value : 'default',
              default_window_start: (form.default_window_start?.value || '').trim(),
              default_window_end: (form.default_window_end?.value || '').trim(),
              is_private: Boolean(form.is_private && form.is_private.checked),
              needs_research: Boolean(form.needs_research && form.needs_research.checked),
              description: form.description.value,
            };
          } else if (k === 'tag') {
            url = window.TIMEWRIT_CONFIG.urls.saveTag;
            bodyPayload = {
              name: form.name.value.trim(),
              color: form.color ? form.color.value : '#3B82F6',
            };
          } else if (k === 'event') {
            url = window.TIMEWRIT_CONFIG.urls.saveEvent;
            const tlVal = form.timeline_id && form.timeline_id.value ? Number(form.timeline_id.value) : null;
            bodyPayload = {
              title: form.title.value.trim(),
              start_date: _normDateVal(form.start_date.value),
              timeline_ids: tlVal ? [tlVal] : [],
              location_id: form.location_id && form.location_id.value ? Number(form.location_id.value) : null,
            };
          }

          const resp = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify(bodyPayload),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || `Could not create ${m.label.toLowerCase()}`);

          let createdItem;
          if (k === 'source') {
            createdItem = { id: data.source.id, name: data.source.name };
          } else if (k === 'timeline') {
            createdItem = { id: data.timeline.id, name: data.timeline.name, raw: data.timeline };
          } else if (k === 'tag') {
            createdItem = { id: data.tag.id, name: data.tag.name, color: data.tag.color };
          } else {
            createdItem = { id: data.id, name: data.name || bodyPayload.name };
          }

          const cb = qcCallbacks ? qcCallbacks.onCreated : null;
          _syncCreatedEntityAcrossUI(k, createdItem);
          closeQuickCreateModal(false);
          if (cb) cb(createdItem);
          if (k === 'event') window.TW.app?.refresh?.({ preserveWindow: true });
          showToast(`Created ${m.label}: ${createdItem.name}`);
        } catch (err) {
          if (errEl) {
            errEl.textContent = err.message;
            errEl.classList.remove('hidden');
          }
          if (submitBtn) submitBtn.disabled = false;
        }
      });
    }

    modal.classList.remove('hidden');
    fieldsEl.querySelector('input, textarea')?.focus();
  }

  function wireQuickCreateSelect(selectEl, kind) {
    if (!selectEl || selectEl.dataset.qcWired === '1') return;
    selectEl.dataset.qcWired = '1';
    selectEl.dataset.qcKind = kind;
    selectEl.dataset.prevValue = selectEl.value !== '__new__' ? (selectEl.value || '') : '';

    selectEl.addEventListener('focus', () => {
      if (selectEl.value !== '__new__') {
        selectEl.dataset.prevValue = selectEl.value || '';
      }
    });

    selectEl.addEventListener('change', () => {
      if (selectEl.value === '__new__') {
        openQuickCreateModal(kind, {
          onCreated: (item) => {
            selectEl.value = String(item.id);
            selectEl.dataset.prevValue = String(item.id);
          },
          onCancel: () => {
            selectEl.value = selectEl.dataset.prevValue || '';
          },
        });
      } else {
        selectEl.dataset.prevValue = selectEl.value || '';
      }
    });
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
      <td style="padding:4px;"><input type="text" data-hist-date="1" class="tw-input m-bk-start" value="${escapeHtml(seed.start_date || '')}" placeholder="YYYY-MM-DD / BCE" style="padding:5px 6px;font-size:11.5px;"></td>
      <td style="padding:4px;"><input type="text" data-hist-date="1" class="tw-input m-bk-end" value="${escapeHtml(seed.end_date || '')}" placeholder="Optional" style="padding:5px 6px;font-size:11.5px;"></td>
      <td style="padding:4px;"><select class="tw-select m-bk-loc" data-qc-kind="location" style="width:100%;font-size:11.5px;">${_entitySelect(bulkOptions.locations, seed.location_id, '— Location —', '+ Add New Location…')}</select></td>
      <td style="padding:4px;position:relative;">
        <button type="button" class="tw-btn m-bk-people-btn" style="width:100%;justify-content:space-between;padding:5px 7px;font-size:11.5px;">
          <span class="m-bk-people-lbl">${selectedPeople.size ? `${selectedPeople.size} selected` : 'People...'}</span>
          <i class="fa-solid fa-chevron-down" style="font-size:9px;opacity:.6;"></i>
        </button>
        <div class="m-bk-people-pop hidden" style="position:absolute;top:100%;left:4px;z-index:40;width:220px;background:var(--bg-surface);border:1px solid var(--border-default);border-radius:8px;box-shadow:var(--shadow-lg);padding:6px;">
          <input type="text" class="tw-input m-bk-people-search" placeholder="Filter people..." style="padding:4px 7px;font-size:11px;margin-bottom:4px;">
          <div data-qc-checklist="person" data-qc-input-class="m-bk-p-cb" style="max-height:150px;overflow-y:auto;display:flex;flex-direction:column;gap:2px;">
            ${(bulkOptions.people || []).map(p => `
              <label class="tw-check-row m-bk-p-row" data-p-label="${escapeHtml(p.name.toLowerCase())}" style="padding:2px 4px;font-size:11.5px;">
                <input type="checkbox" class="m-bk-p-cb" value="${p.id}" ${selectedPeople.has(Number(p.id)) ? 'checked' : ''}>
                <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(p.name)}</span>
              </label>`).join('') || '<span class="m-cl-empty" style="font-size:11px;color:var(--text-muted);padding:4px;">No people</span>'}
          </div>
          <button type="button" class="tw-btn tw-btn-ghost m-bk-add-person" style="width:100%;margin-top:4px;padding:4px 6px;font-size:11px;color:var(--accent-text);justify-content:flex-start;border-top:1px solid var(--border-subtle);border-radius:0;">
            <i class="fa-solid fa-plus"></i> New Person…
          </button>
        </div>
      </td>
      <td style="padding:4px;"><select class="tw-select m-bk-src" data-qc-kind="source" style="width:100%;font-size:11.5px;">${_entitySelect(bulkOptions.sources, seed.source_id, '— Default —', '+ Add New Source…')}</select></td>
      <td style="padding:4px;"><input type="text" class="tw-input m-bk-desc" value="${escapeHtml(seed.description || '')}" placeholder="Short account..." style="padding:5px 7px;font-size:12px;"></td>
      <td style="padding:4px;white-space:nowrap;text-align:right;">
        <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-bk-dup" title="Duplicate row" style="width:24px;height:24px;"><i class="fa-regular fa-copy" style="font-size:11px;"></i></button>
        <button type="button" class="tw-btn tw-btn-ghost tw-btn-icon m-bk-del" title="Remove row" style="width:24px;height:24px;color:var(--rose);"><i class="fa-solid fa-trash" style="font-size:10px;"></i></button>
      </td>`;

    wireQuickCreateSelect(tr.querySelector('.m-bk-loc'), 'location');
    wireQuickCreateSelect(tr.querySelector('.m-bk-src'), 'source');

    const pBtn = tr.querySelector('.m-bk-people-btn');
    const pPop = tr.querySelector('.m-bk-people-pop');
    const pLbl = tr.querySelector('.m-bk-people-lbl');
    const pSearch = tr.querySelector('.m-bk-people-search');
    const addPersonBtn = tr.querySelector('.m-bk-add-person');

    function updatePeopleLabel() {
      const cnt = pPop.querySelectorAll('.m-bk-p-cb:checked').length;
      pLbl.textContent = cnt ? `${cnt} selected` : 'People...';
    }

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
    pPop.addEventListener('change', updatePeopleLabel);

    addPersonBtn?.addEventListener('click', (e) => {
      e.stopPropagation();
      openQuickCreateModal('person', {
        initialName: pSearch ? pSearch.value.trim() : '',
        onCreated: (item) => {
          const cb = pPop.querySelector(`.m-bk-p-cb[value="${item.id}"]`);
          if (cb) cb.checked = true;
          if (pSearch) {
            pSearch.value = '';
            pPop.querySelectorAll('.m-bk-p-row').forEach(r => { r.style.display = ''; });
          }
          updatePeopleLabel();
        },
      });
    });

    tr.querySelector('.m-bk-dup').onclick = () => {
      _appendBulkRow({
        title: tr.querySelector('.m-bk-title').value,
        start_date: tr.querySelector('.m-bk-start').value,
        end_date: tr.querySelector('.m-bk-end').value,
        location_id: tr.querySelector('.m-bk-loc').value,
        source_id: tr.querySelector('.m-bk-src').value,
        description: tr.querySelector('.m-bk-desc').value,
        person_ids: Array.from(tr.querySelectorAll('.m-bk-p-cb:checked')).map(c => Number(c.value)),
      });
    };
    tr.querySelector('.m-bk-del').onclick = () => {
      tr.remove();
      _renumberBulkRows();
    };

    tbody.appendChild(tr);
    window.TW.utils.wireHistoricalDateInputs(tr);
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
    tlSel.innerHTML = _entitySelect(bulkOptions.timelines, defaultTl, '— No Timeline —', '+ Add New Timeline…');
    srcSel.innerHTML = _entitySelect(bulkOptions.sources, null, '— None (Optional) —', '+ Add New Source…');
    tlSel.dataset.qcKind = 'timeline';
    srcSel.dataset.qcKind = 'source';
    tlSel.dataset.prevValue = tlSel.value || '';
    srcSel.dataset.prevValue = srcSel.value || '';
    wireQuickCreateSelect(tlSel, 'timeline');
    wireQuickCreateSelect(srcSel, 'source');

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
          start_date: _normDateVal(tr.querySelector('.m-bk-start').value) || '',
          end_date: _normDateVal(tr.querySelector('.m-bk-end').value) || '',
          location_id: tr.querySelector('.m-bk-loc').value ? Number(tr.querySelector('.m-bk-loc').value) : null,
          person_ids: Array.from(tr.querySelectorAll('.m-bk-p-cb:checked')).map(c => Number(c.value)),
          source_id: tr.querySelector('.m-bk-src').value ? Number(tr.querySelector('.m-bk-src').value) : null,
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

  // -------------------------------------------------------------------------
  // 6. Inline Entity Merge Modal (Person, Location, Source, Tag)
  // -------------------------------------------------------------------------
  async function openMergeModal(entityType, initialSurvivorId = null, opts = {}) {
    const etype = String(entityType || '').toLowerCase();
    const keyMap = { person: 'people', location: 'locations', event: 'events', source: 'sources', tag: 'tags' };
    const labelMap = { person: 'Person', location: 'Location', event: 'Event', source: 'Source', tag: 'Tag' };
    const optKey = keyMap[etype];
    if (!optKey) return;

    const modal = document.getElementById('m-merge-modal');
    if (!modal) return;
    const { escapeHtml } = window.TW.utils;
    const titleEl = document.getElementById('m-merge-modal-title');
    const errEl = document.getElementById('m-merge-error');
    const survSel = document.getElementById('m-merge-survivor-select');
    const absSel = document.getElementById('m-merge-absorbed-select');
    const searchInp = document.getElementById('m-merge-search');
    const swapBtn = document.getElementById('m-merge-swap-btn');
    const previewBox = document.getElementById('m-merge-preview-box');
    const confirmBtn = document.getElementById('m-merge-confirm-btn');

    titleEl.innerHTML = `<i class="fa-solid fa-code-merge" style="color:var(--accent);margin-right:8px;"></i>Merge Duplicate ${escapeHtml(labelMap[etype])}`;
    errEl.classList.add('hidden');
    errEl.textContent = '';
    confirmBtn.disabled = true;
    searchInp.value = '';
    previewBox.innerHTML = '<div style="color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading records...</div>';
    modal.classList.remove('hidden');

    let items = [];
    try {
      const editorOpts = await loadEditorOptions(true);
      items = editorOpts[optKey] || [];
      if (etype === 'event' && initialSurvivorId) {
        const survEv = items.find(it => Number(it.id) === Number(initialSurvivorId));
        const survTls = new Set((survEv && Array.isArray(survEv.timeline_ids)) ? survEv.timeline_ids.map(Number) : []);
        if (survTls.size > 0) {
          items = items.filter(it => {
            if (Number(it.id) === Number(initialSurvivorId)) return true;
            const tls = Array.isArray(it.timeline_ids) ? it.timeline_ids : [];
            return tls.some(tid => survTls.has(Number(tid)));
          });
        }
      }
    } catch (err) {
      errEl.textContent = err.message || 'Could not load records';
      errEl.classList.remove('hidden');
      return;
    }

    if (items.length < 2) {
      previewBox.innerHTML = `<div style="color:var(--text-muted);">At least two ${escapeHtml(labelMap[etype].toLowerCase())}s are required to merge.</div>`;
      survSel.innerHTML = items.map(it => `<option value="${it.id}">${escapeHtml(it.name)}</option>`).join('');
      absSel.innerHTML = '<option value="">— None available —</option>';
      return;
    }

    function _populate(filterText = '', forcedSurv = null, forcedAbs = null) {
      const q = filterText.trim().toLowerCase();
      const curSurv = forcedSurv != null ? String(forcedSurv) : (survSel.value || (initialSurvivorId ? String(initialSurvivorId) : String(items[0].id)));
      const curAbs = forcedAbs != null ? String(forcedAbs) : (absSel.value || '');
      survSel.innerHTML = items.map(it => `<option value="${it.id}" ${String(it.id) === curSurv ? 'selected' : ''}>${escapeHtml(it.name)}</option>`).join('');

      const absOpts = ['<option value="">— Select duplicate to absorb —</option>'];
      items.forEach(it => {
        if (String(it.id) === String(survSel.value)) return;
        if (q && !it.name.toLowerCase().includes(q)) return;
        absOpts.push(`<option value="${it.id}" ${String(it.id) === curAbs ? 'selected' : ''}>${escapeHtml(it.name)}</option>`);
      });
      absSel.innerHTML = absOpts.join('');
    }

    function _renderPreviewHtml(preview) {
      const s = preview.summary || {};
      const badges = [
        ['Aliases', s.aliases],
        ['Participants', s.participants],
        ['Events', s.events],
        ['Relationships', s.relationships],
        ['Citations', s.citations],
        ['Sourced Notes', s.notes],
        ['Disputes', s.disputes],
        ['Research Qs', s.research_questions],
        ['People', s.people],
        ['Locations', s.locations],
        ['Sources', s.sources],
        ['Stories', s.stories],
        ['Images', s.images],
        ['Timelines', s.timelines],
        ['Tags', s.tags],
        ['Child Items', s.children],
        ['Map Overlays', s.map_overlays],
        ['Map Markup', s.map_annotations],
        ['Attachments', s.attachments],
      ].filter(([, val]) => Number(val) > 0);

      const badgesHtml = badges.length
        ? `<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;">
            ${badges.map(([label, val]) => `<span class="tw-chip"><strong>${val}</strong>&nbsp;${escapeHtml(label)}</span>`).join('')}
          </div>`
        : `<div style="margin-top:6px;font-size:12px;color:var(--text-muted);">No linked records to transfer (scalar fields/tags will still be merged).</div>`;

      const fillHtml = (preview.fields_to_fill && preview.fields_to_fill.length)
        ? `<div style="margin-top:8px;font-size:12px;color:var(--text-secondary);"><strong>Blank fields to fill:</strong> ${preview.fields_to_fill.map(f => `<code>${escapeHtml(f)}</code>`).join(', ')}</div>`
        : '';

      const warnHtml = (preview.warnings && preview.warnings.length)
        ? `<div style="margin-top:8px;padding:7px 9px;border-radius:6px;background:var(--amber-soft);color:var(--amber);font-size:11.5px;">
            ${preview.warnings.map(w => `<div><i class="fa-solid fa-triangle-exclamation" style="margin-right:5px;"></i>${escapeHtml(w)}</div>`).join('')}
          </div>`
        : '';

      return `
        <div style="font-weight:700;color:var(--text-primary);">
          Merge <span style="color:var(--rose);">${escapeHtml(preview.absorbed.label)}</span>
          <i class="fa-solid fa-arrow-right" style="margin:0 6px;color:var(--text-muted);"></i>
          <span style="color:var(--emerald);">${escapeHtml(preview.survivor.label)}</span>
        </div>
        ${badgesHtml}
        ${fillHtml}
        ${warnHtml}
      `;
    }

    async function _refreshPreview() {
      errEl.classList.add('hidden');
      const sid = Number(survSel.value);
      const aid = Number(absSel.value);
      confirmBtn.disabled = true;
      if (!sid || !aid || sid === aid) {
        previewBox.innerHTML = '<div style="color:var(--text-muted);font-style:italic;">Select a duplicate record to preview the merge impact.</div>';
        return;
      }
      previewBox.innerHTML = '<div style="color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Calculating impact...</div>';
      try {
        const previewUrl = window.TIMEWRIT_CONFIG?.urls?.mergePreview || '/api/merge/preview/';
        const resp = await fetch(previewUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          body: JSON.stringify({ entity_type: etype, survivor_id: sid, absorbed_id: aid }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Preview failed');
        previewBox.innerHTML = _renderPreviewHtml(data.preview);
        confirmBtn.disabled = false;
      } catch (err) {
        errEl.textContent = err.message;
        errEl.classList.remove('hidden');
        previewBox.innerHTML = '';
      }
    }

    _populate('', initialSurvivorId ? String(initialSurvivorId) : String(items[0].id), '');
    _refreshPreview();

    searchInp.oninput = () => _populate(searchInp.value);
    survSel.onchange = () => { _populate(searchInp.value); _refreshPreview(); };
    absSel.onchange = _refreshPreview;

    swapBtn.onclick = () => {
      const s = survSel.value;
      const a = absSel.value;
      if (!a) return;
      _populate(searchInp.value, a, s);
      _refreshPreview();
    };

    const closeFn = () => modal.classList.add('hidden');
    document.getElementById('m-merge-close').onclick = closeFn;
    document.getElementById('m-merge-cancel').onclick = closeFn;

    confirmBtn.onclick = async () => {
      const sid = Number(survSel.value);
      const aid = Number(absSel.value);
      if (!sid || !aid || sid === aid) return;
      confirmBtn.disabled = true;
      errEl.classList.add('hidden');
      try {
        const execUrl = window.TIMEWRIT_CONFIG?.urls?.mergeExecute || '/api/merge/execute/';
        const resp = await fetch(execUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          body: JSON.stringify({ entity_type: etype, survivor_id: sid, absorbed_id: aid }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Merge failed');
        optionsCache = null;
        closeFn();
        showToast(`${labelMap[etype]} merged successfully!`);
        if (window.TW.app?.refresh) {
          await window.TW.app.refresh({ preserveWindow: true });
        }
        if (etype === 'person' && window.TW.inspector?.openPerson) {
          await window.TW.inspector.openPerson(data.survivor_id);
        } else if (etype === 'location' && window.TW.inspector?.openLocation) {
          await window.TW.inspector.openLocation(data.survivor_id);
        } else if (etype === 'event' && window.TW.inspector?.openEvent) {
          await window.TW.inspector.openEvent(data.survivor_id);
        }
        if (typeof opts.onMerged === 'function') opts.onMerged(data);
      } catch (err) {
        errEl.textContent = err.message;
        errEl.classList.remove('hidden');
        confirmBtn.disabled = false;
      }
    };
  }

  async function openTimelineModal(timelineId = null) {
    const modal = document.getElementById('m-timeline-modal');
    const form = document.getElementById('m-timeline-modal-form');
    if (!modal || !form) return;

    const { escapeHtml, getCsrfToken, wireHistoricalDateInputs } = window.TW.utils;
    const titleEl = document.getElementById('m-tl-modal-title');
    const parentSelect = document.getElementById('m-tl-parent-select');
    const privateWrap = document.getElementById('m-tl-private-wrap');
    const collabSection = document.getElementById('m-tl-collab-section');
    const collabListEl = document.getElementById('m-tl-collab-list');
    const collabAddRow = document.getElementById('m-tl-collab-add-row');
    const collabUserInp = document.getElementById('m-tl-collab-user');
    const collabRoleSel = document.getElementById('m-tl-collab-role');
    const collabAddBtn = document.getElementById('m-tl-collab-add-btn');
    const errEl = document.getElementById('m-tl-modal-error');
    const saveBtn = document.getElementById('m-tl-modal-save');

    const metas = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    const existing = timelineId ? metas.find(t => Number(t.id) === Number(timelineId)) : null;
    const isEdit = Boolean(existing);

    if (titleEl) {
      titleEl.innerHTML = isEdit
        ? '<i class="fa-solid fa-gear" style="color:var(--accent);margin-right:8px;"></i>Timeline Settings'
        : '<i class="fa-solid fa-layer-group" style="color:var(--accent);margin-right:8px;"></i>New Timeline';
    }
    if (saveBtn) {
      saveBtn.textContent = isEdit ? 'Save Changes' : 'Create Timeline';
      saveBtn.disabled = false;
    }
    if (errEl) {
      errEl.textContent = '';
      errEl.classList.add('hidden');
    }

    // Build excluded IDs (self + descendants) to prevent cycles in parent dropdown
    const excludedIds = new Set();
    if (isEdit) {
      const queue = [Number(existing.id)];
      while (queue.length) {
        const curr = queue.shift();
        if (excludedIds.has(curr)) continue;
        excludedIds.add(curr);
        metas.forEach(t => {
          if (Number(t.parent_id) === curr) queue.push(Number(t.id));
        });
      }
    }

    // Build indented parent options
    if (parentSelect) {
      const byId = new Map(metas.map(t => [Number(t.id), t]));
      const childrenMap = new Map();
      const roots = [];
      metas.forEach(t => {
        const pid = t.parent_id ? Number(t.parent_id) : null;
        if (pid && byId.has(pid) && pid !== Number(t.id)) {
          if (!childrenMap.has(pid)) childrenMap.set(pid, []);
          childrenMap.get(pid).push(t);
        } else {
          roots.push(t);
        }
      });
      const sortByName = (a, b) => String(a.name || '').localeCompare(String(b.name || ''));
      roots.sort(sortByName);
      childrenMap.forEach(arr => arr.sort(sortByName));

      const opts = ['<option value="">None — Top-level</option>'];
      const seen = new Set();
      function walkOpt(node, depth) {
        const nid = Number(node.id);
        if (seen.has(nid)) return;
        seen.add(nid);
        if (!excludedIds.has(nid)) {
          const prefix = depth > 0 ? `${'  '.repeat(depth)}└─ ` : '';
          opts.push(`<option value="${nid}">${escapeHtml(prefix + node.name)}</option>`);
        }
        (childrenMap.get(nid) || []).forEach(ch => walkOpt(ch, depth + 1));
      }
      roots.forEach(r => walkOpt(r, 0));
      parentSelect.innerHTML = opts.join('');
      parentSelect.value = existing && existing.parent_id ? String(existing.parent_id) : '';
    }

    form.timeline_id.value = existing ? String(existing.id) : '';
    form.name.value = existing ? (existing.name || '') : '';
    form.description.value = existing ? (existing.description || '') : '';
    form.default_window_start.value = existing ? (existing.default_window_start || '') : '';
    form.default_window_end.value = existing ? (existing.default_window_end || '') : '';
    form.is_private.checked = existing ? Boolean(existing.is_private) : false;

    const canManage = !isEdit || Boolean(existing.can_manage);
    if (privateWrap) privateWrap.classList.toggle('hidden', !canManage);
    if (collabSection) collabSection.classList.toggle('hidden', !canManage);
    if (collabAddRow) collabAddRow.classList.toggle('hidden', !canManage);

    let collabDraft = [];
    function renderCollabDraft() {
      if (!collabListEl) return;
      if (!collabDraft.length) {
        collabListEl.innerHTML = '<div style="font-size:11.5px;color:var(--text-muted);font-style:italic;">No collaborators added yet.</div>';
        return;
      }
      collabListEl.innerHTML = collabDraft.map((c, idx) => `
        <div class="tw-tl-collab-row" data-collab-idx="${idx}">
          <span style="font-weight:600;color:var(--text-primary);">${escapeHtml(c.username)}</span>
          <div style="display:flex;align-items:center;gap:6px;">
            <select class="tw-select m-tl-collab-role-sel" data-collab-idx="${idx}" style="font-size:11.5px;padding:2px 6px;">
              <option value="editor" ${c.role === 'editor' ? 'selected' : ''}>Editor</option>
              <option value="viewer" ${c.role === 'viewer' ? 'selected' : ''}>Viewer</option>
            </select>
            <button type="button" class="tw-btn tw-btn-ghost m-tl-collab-del" data-collab-idx="${idx}" title="Remove collaborator" style="padding:2px 6px;color:var(--rose);">&times;</button>
          </div>
        </div>`).join('');

      collabListEl.querySelectorAll('.m-tl-collab-role-sel').forEach(sel => {
        sel.onchange = () => {
          const i = Number(sel.dataset.collabIdx);
          if (collabDraft[i]) collabDraft[i].role = sel.value;
        };
      });
      collabListEl.querySelectorAll('.m-tl-collab-del').forEach(btn => {
        btn.onclick = () => {
          const i = Number(btn.dataset.collabIdx);
          collabDraft.splice(i, 1);
          renderCollabDraft();
        };
      });
    }

    renderCollabDraft();
    if (isEdit && canManage) {
      try {
        const resp = await fetch(`/api/timelines/${existing.id}/collaborators/`);
        if (resp.ok) {
          const data = await resp.json();
          collabDraft = (data.collaborators || []).map(c => ({ username: c.username, role: c.role || 'editor' }));
          renderCollabDraft();
        }
      } catch {
        // Non-fatal
      }
    }

    if (collabAddBtn && collabUserInp && collabRoleSel) {
      collabAddBtn.onclick = () => {
        const uname = (collabUserInp.value || '').trim();
        if (!uname) return;
        const role = collabRoleSel.value || 'editor';
        const existingIdx = collabDraft.findIndex(c => c.username.toLowerCase() === uname.toLowerCase());
        if (existingIdx >= 0) {
          collabDraft[existingIdx].role = role;
        } else {
          collabDraft.push({ username: uname, role });
        }
        collabUserInp.value = '';
        renderCollabDraft();
      };
    }

    const closeModal = () => modal.classList.add('hidden');
    document.getElementById('m-tl-modal-close').onclick = closeModal;
    document.getElementById('m-tl-modal-cancel').onclick = closeModal;
    modal.onclick = (e) => { if (e.target === modal) closeModal(); };

    wireHistoricalDateInputs(form);
    modal.classList.remove('hidden');
    form.name.focus();

    form.onsubmit = async (e) => {
      e.preventDefault();
      if (errEl) errEl.classList.add('hidden');
      if (saveBtn) saveBtn.disabled = true;

      const payload = {
        name: (form.name.value || '').trim(),
        parent_id: form.parent_id.value ? Number(form.parent_id.value) : null,
        description: form.description.value || '',
        default_window_start: (form.default_window_start.value || '').trim(),
        default_window_end: (form.default_window_end.value || '').trim(),
      };
      if (canManage) {
        payload.is_private = Boolean(form.is_private.checked);
        payload.collaborators = collabDraft.map(c => ({ username: c.username, role: c.role }));
      }

      const url = isEdit
        ? `${window.TIMEWRIT_CONFIG.urls.updateTimelineBase || '/api/timelines/'}${existing.id}/update/`
        : (window.TIMEWRIT_CONFIG.urls.createTimeline || '/api/timelines/create/');

      try {
        const resp = await fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
          body: JSON.stringify(payload),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Could not save timeline');

        const saved = data.timeline;
        optionsCache = null;

        if (!isEdit) {
          const newMeta = {
            id: saved.id,
            name: saved.raw_name || saved.name,
            parent_id: saved.parent_id || null,
            parent_name: saved.parent_name || null,
            description: saved.description || '',
            map_basemap: saved.map_basemap || 'default',
            calendar_config: saved.calendar_config || {},
            default_window_start: saved.default_window_start || '',
            default_window_end: saved.default_window_end || '',
            owner: saved.owner || 'You',
            is_default: false,
            is_private: Boolean(saved.is_private),
            needs_research: Boolean(saved.needs_research),
            sourced_notes: saved.sourced_notes || [],
            collaborator_count: Number(saved.collaborator_count || 0),
            role: 'owner',
            can_edit: true,
            can_manage: true,
          };
          if (Array.isArray(window.TIMEWRIT_CONFIG?.timelinesMeta)) {
            window.TIMEWRIT_CONFIG.timelinesMeta.push(newMeta);
          }
          window.TW.app?.renderTimelineSwitcher?.(false);
          document.querySelectorAll('.m-timeline-cb').forEach(cb => {
            cb.checked = Number(cb.value) === Number(saved.id);
          });
          window.TW.app?.saveAnonTimelineCookie?.();
          closeModal();
          showToast(`Timeline "${newMeta.name}" created!`);
          await window.TW.app?.refresh?.({ fit: true });
        } else {
          Object.assign(existing, {
            name: saved.name,
            parent_id: saved.parent_id || null,
            parent_name: saved.parent_name || null,
            description: saved.description || '',
            default_window_start: saved.default_window_start || '',
            default_window_end: saved.default_window_end || '',
            is_private: Boolean(saved.is_private),
            collaborator_count: Number(saved.collaborator_count || 0),
          });
          window.TW.app?.renderTimelineSwitcher?.(true);
          closeModal();
          showToast(`Timeline "${saved.name}" updated!`);
          await window.TW.app?.refresh?.({ preserveWindow: true });
        }
      } catch (err) {
        if (errEl) {
          errEl.textContent = err.message;
          errEl.classList.remove('hidden');
        }
        if (saveBtn) saveBtn.disabled = false;
      }
    };
  }

  window.TW.editor = {
    openEventEditor,
    openPersonEditor,
    openLocationEditor,
    openTimelineModal,
    openBulkEntryModal,
    openMergeModal,
    openQuickCreateModal,
    closeQuickCreateModal,
    wireQuickCreateSelect,
    buildEntityOptionsHtml: _entitySelect,
    getCachedOptions: () => optionsCache,
    invalidateOptionsCache: () => { optionsCache = null; },
    loadEditorOptions,
    showToast,
  };
})();
