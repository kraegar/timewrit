(function () {
  'use strict';

  window.TW = window.TW || {};

  const SESSION_KEY_STORAGE = 'tw_gemini_api_key_session';
  const LOCAL_KEY_STORAGE = 'tw_gemini_api_key_local';

  let currentBatch = null;
  let cachedSchemaPrompt = null;

  function _urls() {
    return (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.urls) || {};
  }

  function _csrf() {
    return (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.csrfToken) || '';
  }

  function _els() {
    return {
      modal: document.getElementById('m-staging-modal'),
      err: document.getElementById('m-stg-error'),
      ok: document.getElementById('m-stg-success'),
      setupView: document.getElementById('m-stg-setup-view'),
      reviewView: document.getElementById('m-stg-review-view'),
      draftSelect: document.getElementById('m-stg-draft-select'),
      titleInput: document.getElementById('m-stg-title'),
      tlSelect: document.getElementById('m-stg-timeline'),
      srcSelect: document.getElementById('m-stg-source'),
      jsonInput: document.getElementById('m-stg-json-input'),
      fileInput: document.getElementById('m-stg-file-input'),
      apiKeyInput: document.getElementById('m-stg-api-key'),
      modelSelect: document.getElementById('m-stg-gemini-model'),
      rememberLocal: document.getElementById('m-stg-remember-local'),
      sourceTextInput: document.getElementById('m-stg-source-text'),
      batchTitleEl: document.getElementById('m-stg-batch-title'),
      countsBar: document.getElementById('m-stg-counts-bar'),
      recordsList: document.getElementById('m-stg-records-list'),
      commitBtn: document.getElementById('m-stg-commit-btn'),
      commitLabel: document.getElementById('m-stg-commit-label'),
    };
  }

  function _showError(msg) {
    const { err, ok } = _els();
    if (ok) ok.classList.add('hidden');
    if (!err) return;
    if (!msg) {
      err.classList.add('hidden');
      err.textContent = '';
    } else {
      err.textContent = msg;
      err.classList.remove('hidden');
    }
  }

  function _showSuccess(msg) {
    const { err, ok } = _els();
    if (err) err.classList.add('hidden');
    if (!ok) return;
    if (!msg) {
      ok.classList.add('hidden');
      ok.textContent = '';
    } else {
      ok.textContent = msg;
      ok.classList.remove('hidden');
    }
  }

  async function _apiFetch(url, options = {}) {
    const headers = Object.assign(
      { 'Content-Type': 'application/json', 'X-CSRFToken': _csrf() },
      options.headers || {}
    );
    const resp = await fetch(url, Object.assign({}, options, { headers }));
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status})`);
    }
    return data;
  }

  function _loadSavedApiKey() {
    const { apiKeyInput, rememberLocal } = _els();
    if (!apiKeyInput) return;
    const localKey = localStorage.getItem(LOCAL_KEY_STORAGE) || '';
    const sessionKey = sessionStorage.getItem(SESSION_KEY_STORAGE) || '';
    if (localKey) {
      apiKeyInput.value = localKey;
      if (rememberLocal) rememberLocal.checked = true;
    } else if (sessionKey) {
      apiKeyInput.value = sessionKey;
      if (rememberLocal) rememberLocal.checked = false;
    }
  }

  function _persistApiKey() {
    const { apiKeyInput, rememberLocal } = _els();
    if (!apiKeyInput) return '';
    const val = apiKeyInput.value.trim();
    if (!val) return '';
    if (rememberLocal && rememberLocal.checked) {
      localStorage.setItem(LOCAL_KEY_STORAGE, val);
      sessionStorage.removeItem(SESSION_KEY_STORAGE);
    } else {
      sessionStorage.setItem(SESSION_KEY_STORAGE, val);
      localStorage.removeItem(LOCAL_KEY_STORAGE);
    }
    return val;
  }

  function _clearSavedApiKey() {
    const { apiKeyInput, rememberLocal } = _els();
    localStorage.removeItem(LOCAL_KEY_STORAGE);
    sessionStorage.removeItem(SESSION_KEY_STORAGE);
    if (apiKeyInput) apiKeyInput.value = '';
    if (rememberLocal) rememberLocal.checked = false;
    _showSuccess('Saved Gemini API key cleared from browser storage.');
  }

  async function _populateContextOptions() {
    const { tlSelect, srcSelect, draftSelect } = _els();
    const { escapeHtml } = window.TW.utils;
    try {
      const edUrl = _urls().editorOptions || '/api/editor-options/';
      const opts = await _apiFetch(edUrl, { method: 'GET' });
      if (tlSelect) {
        const prev = tlSelect.value;
        tlSelect.innerHTML = '<option value="">— None —</option>' +
          (opts.timelines || []).map(t => `<option value="${t.id}">${escapeHtml(t.name)}</option>`).join('');
        if (prev) tlSelect.value = prev;
      }
      if (srcSelect) {
        const prev = srcSelect.value;
        srcSelect.innerHTML = '<option value="">— None —</option>' +
          (opts.sources || []).map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');
        if (prev) srcSelect.value = prev;
      }
    } catch {
      // Fallback to timelinesMeta if editorOptions fails
      const metas = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
      if (tlSelect) {
        tlSelect.innerHTML = '<option value="">— None —</option>' +
          metas.map(t => `<option value="${t.id}">${escapeHtml(t.name)}</option>`).join('');
      }
    }

    try {
      const batchesUrl = (_urls().stagingBatches || '/api/staging/batches/') + '?status=draft';
      const res = await _apiFetch(batchesUrl, { method: 'GET' });
      if (draftSelect) {
        draftSelect.innerHTML = '<option value="">— Select a draft batch —</option>' +
          (res.batches || []).map(b =>
            `<option value="${b.id}">${escapeHtml(b.title)} (${b.counts.pending} pending, ${b.counts.approved} approved)</option>`
          ).join('');
      }
    } catch {
      // Non-fatal
    }
  }

  function _switchTab(tab) {
    document.querySelectorAll('[data-stg-tab]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.stgTab === tab);
    });
    const jsonPanel = document.getElementById('m-stg-panel-json');
    const geminiPanel = document.getElementById('m-stg-panel-gemini');
    if (jsonPanel) jsonPanel.classList.toggle('hidden', tab !== 'json');
    if (geminiPanel) geminiPanel.classList.toggle('hidden', tab !== 'gemini');
  }

  function _showSetupView() {
    const { setupView, reviewView } = _els();
    if (setupView) setupView.classList.remove('hidden');
    if (reviewView) reviewView.classList.add('hidden');
    _populateContextOptions();
  }

  function _showReviewView(batch) {
    currentBatch = batch;
    const { setupView, reviewView } = _els();
    if (setupView) setupView.classList.add('hidden');
    if (reviewView) reviewView.classList.remove('hidden');
    _renderBatchReview();
  }

  function _renderCountsBar(counts) {
    const { countsBar, commitBtn, commitLabel } = _els();
    const c = counts || {};
    if (countsBar) {
      countsBar.innerHTML = `
        <span class="tw-chip" style="background:var(--amber-soft);color:var(--amber);border-color:transparent;"><strong>${c.pending || 0}</strong>&nbsp;Pending</span>
        <span class="tw-chip" style="background:var(--emerald-soft);color:var(--emerald);border-color:transparent;"><strong>${c.approved || 0}</strong>&nbsp;Approved</span>
        <span class="tw-chip" style="background:var(--rose-soft);color:var(--rose);border-color:transparent;"><strong>${c.rejected || 0}</strong>&nbsp;Rejected</span>
        <span class="tw-chip" style="background:var(--accent-soft);color:var(--accent-text);border-color:transparent;"><strong>${c.committed || 0}</strong>&nbsp;Committed</span>
      `;
    }
    const appCount = c.approved || 0;
    if (commitLabel) commitLabel.textContent = `Commit Approved Records (${appCount})`;
    if (commitBtn) commitBtn.disabled = appCount === 0;
  }

  function _fieldSpecForType(rtype) {
    if (rtype === 'person') {
      return [
        { key: 'name', label: 'Name', required: true },
        { key: 'disambiguation', label: 'Disambiguation' },
        { key: 'birth_date', label: 'Birth Date' },
        { key: 'death_date', label: 'Death Date' },
        { key: 'description', label: 'Description', multiline: true },
      ];
    }
    if (rtype === 'location') {
      return [
        { key: 'name', label: 'Name', required: true },
        { key: 'coordinates', label: 'Coordinates (lat,lng)' },
        { key: 'established_date', label: 'Established Date' },
        { key: 'description', label: 'Description', multiline: true },
      ];
    }
    if (rtype === 'event') {
      return [
        { key: 'title', label: 'Title', required: true },
        { key: 'start_date', label: 'Start Date' },
        { key: 'end_date', label: 'End Date' },
        { key: 'location', label: 'Location' },
        { key: 'description', label: 'Description', multiline: true },
      ];
    }
    if (rtype === 'sourced_note') {
      return [
        { key: 'target_type', label: 'Target Type (person|location|event)' },
        { key: 'target_name', label: 'Target Name' },
        { key: 'label', label: 'Topic Label' },
        { key: 'text', label: 'Note / Fact Text', multiline: true, required: true },
      ];
    }
    if (rtype === 'relationship') {
      return [
        { key: 'from_person', label: 'From Person', required: true },
        { key: 'relationship_type', label: 'Relationship Type' },
        { key: 'to_person', label: 'To Person', required: true },
        { key: 'start_date', label: 'Start Date' },
        { key: 'notes', label: 'Notes', multiline: true },
      ];
    }
    return [
      { key: 'target_type', label: 'Target Type (person|location|event)' },
      { key: 'target_name', label: 'Target Name' },
      { key: 'field_name', label: 'Disputed Field' },
      { key: 'alternative_value', label: 'Alternative Value', required: true },
      { key: 'notes', label: 'Notes', multiline: true },
    ];
  }

  function _renderMatchSelector(rec) {
    if (!['person', 'location', 'event'].includes(rec.record_type)) return '';
    const { escapeHtml } = window.TW.utils;
    const cands = rec.match_candidates || [];
    const candIds = new Set(cands.map(c => c.id));
    const allOpts = ((currentBatch.existing_options && currentBatch.existing_options[rec.record_type]) || [])
      .filter(o => !candIds.has(o.id));
    const disabled = rec.review_status === 'committed' ? 'disabled' : '';

    const candHtml = cands.length
      ? `<optgroup label="Suggested Matches">` + cands.map(c => {
          const sel = Number(rec.matched_entity_id) === Number(c.id) ? 'selected' : '';
          return `<option value="${c.id}" ${sel}>Link to Existing: ${escapeHtml(c.label)} (${Math.round(c.score * 100)}%)</option>`;
        }).join('') + `</optgroup>`
      : '';

    const allHtml = allOpts.length
      ? `<optgroup label="All Existing">` + allOpts.map(o => {
          const sel = Number(rec.matched_entity_id) === Number(o.id) ? 'selected' : '';
          return `<option value="${o.id}" ${sel}>Link to Existing: ${escapeHtml(o.label)}</option>`;
        }).join('') + `</optgroup>`
      : '';

    return `
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <span style="font-size:11.5px;font-weight:600;color:var(--text-secondary);">Resolution:</span>
        <select class="tw-select m-stg-match-select" data-rec-id="${rec.id}" style="min-width:240px;max-width:420px;" ${disabled}>
          <option value="" ${!rec.matched_entity_id ? 'selected' : ''}>Create New ${escapeHtml(rec.record_type)}</option>
          ${candHtml}
          ${allHtml}
        </select>
      </div>
    `;
  }

  function _renderRecordCard(rec) {
    const { escapeHtml } = window.TW.utils;
    const isCommitted = rec.review_status === 'committed';
    const statusColors = {
      pending: 'background:var(--amber-soft);color:var(--amber);',
      approved: 'background:var(--emerald-soft);color:var(--emerald);',
      rejected: 'background:var(--rose-soft);color:var(--rose);',
      committed: 'background:var(--accent-soft);color:var(--accent-text);',
    };
    const inferredPill = rec.is_inferred
      ? `<span class="tw-chip" style="background:var(--amber-soft);color:var(--amber);border-color:var(--amber);font-weight:700;"><i class="fa-solid fa-triangle-exclamation" style="margin-right:4px;"></i>Inferred</span>`
      : '';

    const fieldsHtml = _fieldSpecForType(rec.record_type).map(spec => {
      const val = rec.payload && rec.payload[spec.key] != null ? String(rec.payload[spec.key]) : '';
      const disabled = isCommitted ? 'disabled' : '';
      if (spec.multiline) {
        return `
          <div style="grid-column:1 / -1;">
            <label style="display:block;font-size:11px;font-weight:600;color:var(--text-muted);margin-bottom:3px;">${escapeHtml(spec.label)}</label>
            <textarea class="tw-input m-stg-field" data-rec-id="${rec.id}" data-field-key="${spec.key}" rows="2" style="width:100%;font-size:12px;" ${disabled}>${escapeHtml(val)}</textarea>
          </div>
        `;
      }
      return `
        <div>
          <label style="display:block;font-size:11px;font-weight:600;color:var(--text-muted);margin-bottom:3px;">${escapeHtml(spec.label)}</label>
          <input type="text" class="tw-input m-stg-field" data-rec-id="${rec.id}" data-field-key="${spec.key}" value="${escapeHtml(val)}" style="width:100%;font-size:12px;" ${disabled}>
        </div>
      `;
    }).join('');

    const quoteHtml = (rec.verbatim_quote || rec.citation_detail)
      ? `
        <details style="border:1px solid var(--border-subtle);border-radius:6px;padding:6px 10px;background:var(--bg-subtle);">
          <summary style="cursor:pointer;font-size:11.5px;font-weight:600;color:var(--text-secondary);">
            <i class="fa-solid fa-quote-left" style="color:var(--accent);margin-right:5px;"></i>
            Source Passage ${rec.citation_detail ? `(${escapeHtml(rec.citation_detail)})` : ''}
          </summary>
          <blockquote style="margin:6px 0 0;padding-left:10px;border-left:2px solid var(--accent);font-size:12px;color:var(--text-primary);white-space:pre-wrap;">${escapeHtml(rec.verbatim_quote || 'No quote provided.')}</blockquote>
        </details>
      `
      : '';

    const actionsHtml = isCommitted
      ? `<span style="font-size:11.5px;color:var(--accent-text);font-weight:600;"><i class="fa-solid fa-check-circle"></i> Committed</span>`
      : `
        <button type="button" class="tw-btn tw-btn-soft m-stg-approve-btn" data-rec-id="${rec.id}" style="color:var(--emerald);">
          <i class="fa-solid fa-check"></i><span>Approve</span>
        </button>
        <button type="button" class="tw-btn tw-btn-soft m-stg-reject-btn" data-rec-id="${rec.id}" style="color:var(--rose);">
          <i class="fa-solid fa-xmark"></i><span>Reject</span>
        </button>
      `;

    return `
      <div class="tw-card" data-stg-card="${rec.id}" style="padding:12px 14px;display:flex;flex-direction:column;gap:10px;border:1px solid var(--border-subtle);">
        <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span class="tw-chip" style="text-transform:uppercase;font-size:10.5px;font-weight:700;">${escapeHtml(rec.record_type.replace('_', ' '))}</span>
            <span class="tw-chip m-stg-status-pill" style="border-color:transparent;font-weight:600;${statusColors[rec.review_status] || ''}">${escapeHtml(rec.review_status)}</span>
            ${inferredPill}
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            ${actionsHtml}
          </div>
        </div>

        ${_renderMatchSelector(rec)}

        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;">
          ${fieldsHtml}
        </div>

        <div>
          <label style="display:block;font-size:11px;font-weight:600;color:var(--text-muted);margin-bottom:3px;">Reviewer Notes</label>
          <input type="text" class="tw-input m-stg-notes" data-rec-id="${rec.id}" value="${escapeHtml(rec.reviewer_notes || '')}" placeholder="Optional fact-check note..." style="width:100%;font-size:12px;" ${isCommitted ? 'disabled' : ''}>
        </div>

        ${quoteHtml}
      </div>
    `;
  }

  function _renderBatchReview() {
    if (!currentBatch) return;
    const { batchTitleEl, recordsList } = _els();
    if (batchTitleEl) batchTitleEl.textContent = currentBatch.title;
    _renderCountsBar(currentBatch.counts);
    if (recordsList) {
      recordsList.innerHTML = (currentBatch.records || []).map(_renderRecordCard).join('');
      _bindReviewEvents();
    }
  }

  function _findRecord(recId) {
    if (!currentBatch || !currentBatch.records) return null;
    return currentBatch.records.find(r => Number(r.id) === Number(recId)) || null;
  }

  async function _patchRecord(recId, body) {
    _showError('');
    const url = (_urls().stagingRecordsBase || '/api/staging/records/') + `${recId}/`;
    const res = await _apiFetch(url, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
    const localRec = _findRecord(recId);
    if (localRec && res.record) {
      Object.assign(localRec, res.record);
    }
    if (res.counts) {
      currentBatch.counts = res.counts;
      _renderCountsBar(res.counts);
    }
  }

  function _bindReviewEvents() {
    const { recordsList } = _els();
    if (!recordsList) return;

    recordsList.querySelectorAll('.m-stg-approve-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        try {
          await _patchRecord(btn.dataset.recId, { review_status: 'approved' });
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-reject-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        try {
          await _patchRecord(btn.dataset.recId, { review_status: 'rejected' });
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-match-select').forEach(sel => {
      sel.addEventListener('change', async () => {
        try {
          const val = sel.value ? Number(sel.value) : null;
          await _patchRecord(sel.dataset.recId, { matched_entity_id: val });
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-field').forEach(inp => {
      inp.addEventListener('change', async () => {
        const rec = _findRecord(inp.dataset.recId);
        if (!rec) return;
        const nextPayload = Object.assign({}, rec.payload || {});
        const val = inp.value.trim();
        nextPayload[inp.dataset.fieldKey] = val === '' ? null : val;
        try {
          await _patchRecord(rec.id, { payload: nextPayload });
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-notes').forEach(inp => {
      inp.addEventListener('change', async () => {
        try {
          await _patchRecord(inp.dataset.recId, { reviewer_notes: inp.value });
        } catch (err) {
          _showError(err.message);
        }
      });
    });
  }

  async function _copyPromptAndSchema() {
    _showError('');
    try {
      if (!cachedSchemaPrompt) {
        const schemaUrl = _urls().stagingSchema || '/api/staging/schema/';
        const data = await _apiFetch(schemaUrl, { method: 'GET' });
        cachedSchemaPrompt = data.prompt;
      }
      await navigator.clipboard.writeText(cachedSchemaPrompt);
      _showSuccess('LLM Extraction Prompt & Schema copied to clipboard!');
    } catch (err) {
      _showError(err.message || 'Could not copy prompt.');
    }
  }

  async function _stageJson() {
    const { jsonInput, titleInput, tlSelect, srcSelect } = _els();
    _showError('');
    _showSuccess('');
    const rawText = (jsonInput?.value || '').trim();
    if (!rawText) {
      _showError('Please paste or upload extracted JSON first.');
      return;
    }
    let parsed;
    try {
      parsed = JSON.parse(rawText);
    } catch (err) {
      _showError(`Invalid JSON: ${err.message}`);
      return;
    }
    try {
      const batchesUrl = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(batchesUrl, {
        method: 'POST',
        body: JSON.stringify({
          title: titleInput?.value?.trim() || null,
          timeline_id: tlSelect?.value || null,
          source_id: srcSelect?.value || null,
          raw_json: parsed,
        }),
      });
      _showReviewView(res.batch);
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _extractWithGemini() {
    const { sourceTextInput, apiKeyInput, modelSelect, titleInput, tlSelect, srcSelect } = _els();
    _showError('');
    _showSuccess('');
    const sourceText = (sourceTextInput?.value || '').trim();
    const apiKey = _persistApiKey() || (apiKeyInput?.value || '').trim();
    if (!apiKey) {
      _showError('Please enter your Google AI Studio API key.');
      return;
    }
    if (!sourceText) {
      _showError('Please paste a source passage to extract.');
      return;
    }
    const btn = document.getElementById('m-stg-extract-btn');
    if (btn) btn.disabled = true;
    try {
      const extractUrl = _urls().stagingExtract || '/api/staging/extract/';
      const res = await _apiFetch(extractUrl, {
        method: 'POST',
        body: JSON.stringify({
          source_text: sourceText,
          api_key: apiKey,
          model: modelSelect?.value || 'gemini-2.5-flash',
          title: titleInput?.value?.trim() || null,
          timeline_id: tlSelect?.value || null,
          source_id: srcSelect?.value || null,
        }),
      });
      _showReviewView(res.batch);
    } catch (err) {
      _showError(err.message);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function _resumeBatch() {
    const { draftSelect } = _els();
    const bid = draftSelect?.value;
    if (!bid) return;
    _showError('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${bid}/`, { method: 'GET' });
      _showReviewView(res.batch);
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _approveAllNonInferred() {
    if (!currentBatch) return;
    _showError('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${currentBatch.id}/bulk-review/`, {
        method: 'POST',
        body: JSON.stringify({ action: 'approve_non_inferred' }),
      });
      _showReviewView(res.batch);
      _showSuccess(`Approved ${res.updated_count || 0} non-inferred record(s).`);
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _commitApproved() {
    if (!currentBatch) return;
    _showError('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${currentBatch.id}/commit/`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      _showReviewView(res.batch);
      const s = res.summary || {};
      _showSuccess(
        `Committed ${s.committed_count || 0} record(s) (${s.created || 0} created, ${s.enriched || 0} linked, ${s.sourced_notes_attached || 0} quote note(s) attached).`
      );
      if (window.TW.app && typeof window.TW.app.refresh === 'function') {
        window.TW.app.refresh();
      }
    } catch (err) {
      _showError(err.message);
    }
  }

  function open() {
    const { modal } = _els();
    if (!modal) return;
    _showError('');
    _showSuccess('');
    _loadSavedApiKey();
    _showSetupView();
    modal.classList.remove('hidden');
  }

  function close() {
    const { modal } = _els();
    if (modal) modal.classList.add('hidden');
  }

  function _init() {
    document.getElementById('m-stg-close')?.addEventListener('click', close);
    document.getElementById('m-stg-footer-close')?.addEventListener('click', close);
    document.querySelectorAll('[data-stg-tab]').forEach(btn => {
      btn.addEventListener('click', () => _switchTab(btn.dataset.stgTab));
    });
    document.getElementById('m-stg-copy-prompt-btn')?.addEventListener('click', _copyPromptAndSchema);
    document.getElementById('m-stg-stage-json-btn')?.addEventListener('click', _stageJson);
    document.getElementById('m-stg-extract-btn')?.addEventListener('click', _extractWithGemini);
    document.getElementById('m-stg-resume-btn')?.addEventListener('click', _resumeBatch);
    document.getElementById('m-stg-clear-key-btn')?.addEventListener('click', _clearSavedApiKey);
    document.getElementById('m-stg-back-btn')?.addEventListener('click', () => {
      _showError('');
      _showSuccess('');
      _showSetupView();
    });
    document.getElementById('m-stg-approve-non-inferred-btn')?.addEventListener('click', _approveAllNonInferred);
    document.getElementById('m-stg-commit-btn')?.addEventListener('click', _commitApproved);
    document.getElementById('m-stg-file-input')?.addEventListener('change', (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        const { jsonInput } = _els();
        if (jsonInput) jsonInput.value = String(reader.result || '');
      };
      reader.readAsText(file);
    });
  }

  document.addEventListener('DOMContentLoaded', _init);
  window.TW.staging = { open, close };
})();
