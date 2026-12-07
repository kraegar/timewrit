(function () {
  'use strict';

  window.TW = window.TW || {};

  const SESSION_KEY_STORAGE = 'tw_gemini_api_key_session';
  const LOCAL_KEY_STORAGE = 'tw_gemini_api_key_local';
  const MODEL_STORAGE = 'tw_gemini_model';
  const DEFAULT_GEMINI_MODEL = 'gemini-3.5-flash-lite';

  let currentBatch = null;
  let lastReconcileUsage = null;
  let availableSources = [];
  let activeFilter = 'all';
  let activeTypeFilter = 'all';
  let selectedRecordIds = new Set();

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
      editTitleInput: document.getElementById('m-stg-edit-title'),
      editSourceSelect: document.getElementById('m-stg-edit-source'),
      saveMetaBtn: document.getElementById('m-stg-save-meta-btn'),
      batchStatusEl: document.getElementById('m-stg-batch-status'),
      deleteBatchBtn: document.getElementById('m-stg-delete-batch-btn'),
      recheckMatchesBtn: document.getElementById('m-stg-recheck-matches-btn'),
      aiReconcileBtn: document.getElementById('m-stg-ai-reconcile-btn'),
      acceptAiBtn: document.getElementById('m-stg-accept-ai-btn'),
      acceptAiLabel: document.getElementById('m-stg-accept-ai-label'),
      guidePanel: document.getElementById('m-stg-guide-panel'),
      approveNonInferredBtn: document.getElementById('m-stg-approve-non-inferred-btn'),
      typeFilterSelect: document.getElementById('m-stg-type-filter'),
      selectAllCheckbox: document.getElementById('m-stg-select-all'),
      selectedCountEl: document.getElementById('m-stg-selected-count'),
      bulkApproveBtn: document.getElementById('m-stg-bulk-approve-btn'),
      bulkRejectBtn: document.getElementById('m-stg-bulk-reject-btn'),
      bulkRestoreBtn: document.getElementById('m-stg-bulk-restore-btn'),
      countsBar: document.getElementById('m-stg-counts-bar'),
      usageBadge: document.getElementById('m-stg-usage-badge'),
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

  function _getSavedApiKey() {
    const { apiKeyInput } = _els();
    const typed = (apiKeyInput?.value || '').trim();
    if (typed) return typed;
    return (localStorage.getItem(LOCAL_KEY_STORAGE) || sessionStorage.getItem(SESSION_KEY_STORAGE) || '').trim();
  }

  function _loadSavedModel() {
    const { modelSelect } = _els();
    if (!modelSelect) return;
    let saved = (localStorage.getItem(MODEL_STORAGE) || '').trim();
    if (/^gemini-2\.5-/i.test(saved)) {
      saved = DEFAULT_GEMINI_MODEL;
      localStorage.setItem(MODEL_STORAGE, saved);
    }
    const hasOption = Array.from(modelSelect.options || []).some(opt => opt.value === saved);
    modelSelect.value = hasOption ? saved : DEFAULT_GEMINI_MODEL;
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
        if (prev) {
          tlSelect.value = prev;
        } else {
          const activeTls = window.TW.api?.getSelectedTimelines?.() || [];
          if (activeTls.length) tlSelect.value = String(activeTls[0]);
        }
      }
      if (srcSelect) {
        availableSources = opts.sources || [];
        const prev = srcSelect.value;
        srcSelect.innerHTML = '<option value="">— None —</option>' +
          availableSources.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');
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
    if (!currentBatch || !batch || Number(currentBatch.id) !== Number(batch.id)) {
      selectedRecordIds.clear();
      activeFilter = 'all';
      activeTypeFilter = 'all';
      lastReconcileUsage = null;
      const { typeFilterSelect } = _els();
      if (typeFilterSelect) typeFilterSelect.value = 'all';
    }
    currentBatch = batch;
    const { setupView, reviewView } = _els();
    if (setupView) setupView.classList.add('hidden');
    if (reviewView) reviewView.classList.remove('hidden');
    _renderUsageBadge();
    _renderBatchReview();
  }

  function _formatUsdCost(usd) {
    const num = Number(usd || 0);
    if (num <= 0) return '$0.000';
    if (num < 0.01) return `$${num.toFixed(4)}`;
    return `$${num.toFixed(3)}`;
  }

  function _renderUsageBadge() {
    const { usageBadge } = _els();
    if (!usageBadge) return;
    if (!lastReconcileUsage) {
      usageBadge.classList.add('hidden');
      usageBadge.textContent = '';
      return;
    }
    const u = lastReconcileUsage;
    const inTok = Number(u.input_tokens || 0).toLocaleString();
    const outTok = Number(u.output_tokens || 0).toLocaleString();
    const thinkPart = u.thinking_tokens > 0 ? ` (+${Number(u.thinking_tokens).toLocaleString()} think)` : '';
    const costStr = _formatUsdCost(u.estimated_cost_usd);
    usageBadge.textContent = `${inTok} in / ${outTok} out${thinkPart} · ~${costStr}`;
    usageBadge.classList.remove('hidden');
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
        { key: 'parent_location', label: 'Parent Location' },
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

  function _getPendingAiSuggestionBuckets(records) {
    const approveIds = [];
    const rejectIds = [];
    (records || []).forEach(rec => {
      if (rec.review_status !== 'pending') return;
      const action = rec.reconcile_meta && rec.reconcile_meta.action;
      if (!action) return;
      if (action === 'link_existing' || action === 'enrich_existing_event' || action === 'upgrade_relationship') {
        approveIds.push(Number(rec.id));
      } else if (action === 'skip_duplicate') {
        rejectIds.push(Number(rec.id));
      }
    });
    return {
      approveIds,
      rejectIds,
      total: approveIds.length + rejectIds.length,
    };
  }

  function _renderReconcileBanner(rec) {
    const meta = rec.reconcile_meta;
    if (!meta || !meta.action) return '';
    const { escapeHtml } = window.TW.utils;
    const isCommitted = rec.review_status === 'committed';
    const disabled = isCommitted ? 'disabled' : '';
    const action = meta.action;
    const targetLabel = meta.target_label || (meta.target_id ? `#${meta.target_id}` : '');
    const confStr = meta.confidence != null ? ` (${Math.round(Number(meta.confidence) * 100)}%)` : '';

    let badgeClass = 'tw-stg-reconcile-badge--new';
    let badgeText = 'New Entity';
    if (action === 'link_existing') {
      badgeClass = 'tw-stg-reconcile-badge--link';
      badgeText = `Link -> ${targetLabel}`;
    } else if (action === 'enrich_existing_event') {
      badgeClass = 'tw-stg-reconcile-badge--enrich';
      badgeText = meta.enrich_as === 'dispute'
        ? `Merge as Dispute -> ${targetLabel}`
        : `Merge as Note -> ${targetLabel}`;
    } else if (action === 'upgrade_relationship') {
      badgeClass = 'tw-stg-reconcile-badge--upgrade';
      const newRel = meta.upgraded_relationship_type ? ` (${meta.upgraded_relationship_type})` : '';
      badgeText = `Upgrade Rel${newRel} -> ${targetLabel}`;
    } else if (action === 'skip_duplicate') {
      badgeClass = 'tw-stg-reconcile-badge--skip';
      const typeLabel = rec.record_type === 'relationship' ? 'Relationship' : rec.record_type.replace('_', ' ');
      badgeText = `Duplicate ${typeLabel}`;
    } else if (action === 'create_new' && meta.suggested_name) {
      badgeText = `New (Suggest: ${meta.suggested_name})`;
    }

    const suggestedName = String(meta.suggested_name || '').trim();
    const nameKey = rec.record_type === 'event' ? 'title' : 'name';
    const currentName = String((rec.payload && rec.payload[nameKey]) || '').trim();
    const hasUnappliedSuggestedName = Boolean(suggestedName && suggestedName !== currentName);

    let controlsHtml = '';
    if (!isCommitted) {
      if (action === 'enrich_existing_event') {
        const modeVal = meta.enrich_as === 'dispute' ? 'enrich_dispute' : 'enrich_note';
        controlsHtml += `
          <select class="tw-select m-stg-reconcile-mode" data-rec-id="${rec.id}" style="font-size:11.5px;">
            <option value="enrich_note" ${modeVal === 'enrich_note' ? 'selected' : ''}>Merge as Note</option>
            <option value="enrich_dispute" ${modeVal === 'enrich_dispute' ? 'selected' : ''}>Merge as Dispute</option>
            <option value="link_existing">Link &amp; Enrich Event</option>
            <option value="create_new">Create New</option>
          </select>
        `;
        if (rec.review_status === 'pending') {
          controlsHtml += `
            <button type="button" class="tw-btn tw-btn-soft m-stg-approve-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;color:var(--emerald);" ${disabled}>
              <i class="fa-solid fa-check"></i><span>Merge &amp; Approve</span>
            </button>
          `;
        }
      } else if (action === 'link_existing') {
        controlsHtml += `
          <button type="button" class="tw-btn tw-btn-soft m-stg-reconcile-new-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;">
            Create New
          </button>
        `;
        if (rec.review_status === 'pending') {
          controlsHtml += `
            <button type="button" class="tw-btn tw-btn-soft m-stg-approve-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;color:var(--emerald);" ${disabled}>
              <i class="fa-solid fa-check"></i><span>Apply Link &amp; Approve</span>
            </button>
          `;
        }
      } else if (action === 'upgrade_relationship') {
        controlsHtml += `
          <button type="button" class="tw-btn tw-btn-soft m-stg-reconcile-new-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;">
            Create New
          </button>
        `;
        if (rec.review_status === 'pending') {
          controlsHtml += `
            <button type="button" class="tw-btn tw-btn-soft m-stg-approve-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;color:var(--emerald);" ${disabled}>
              <i class="fa-solid fa-check"></i><span>Upgrade &amp; Approve</span>
            </button>
          `;
        }
      } else if (action === 'skip_duplicate') {
        if (rec.review_status !== 'rejected') {
          controlsHtml += `
            <button type="button" class="tw-btn tw-btn-soft m-stg-reject-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;color:var(--rose);">
              <i class="fa-solid fa-xmark"></i><span>Reject Duplicate</span>
            </button>
          `;
        }
        controlsHtml += `
          <button type="button" class="tw-btn tw-btn-soft m-stg-reconcile-new-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;">
            Keep as New
          </button>
        `;
      } else if (action === 'create_new' && hasUnappliedSuggestedName) {
        if (rec.review_status === 'pending') {
          controlsHtml += `
            <button type="button" class="tw-btn tw-btn-soft m-stg-apply-name-approve-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;color:var(--emerald);" title="Apply &quot;${escapeHtml(suggestedName)}&quot; and approve">
              <i class="fa-solid fa-check"></i><span>Use Suggested Name &amp; Approve</span>
            </button>
          `;
        } else {
          controlsHtml += `
            <button type="button" class="tw-btn tw-btn-soft m-stg-apply-name-btn" data-rec-id="${rec.id}" style="font-size:11px;padding:3px 8px;">
              Use "${escapeHtml(suggestedName)}"
            </button>
          `;
        }
      }
    }

    const enrichChips = [];
    if (meta.enrich_fields && typeof meta.enrich_fields === 'object') {
      Object.entries(meta.enrich_fields).forEach(([k, v]) => {
        if (v != null && String(v).trim() !== '') {
          enrichChips.push(`<span class="tw-stg-enrich-chip"><strong>+${escapeHtml(k)}:</strong> ${escapeHtml(String(v).slice(0, 60))}</span>`);
        }
      });
    }
    if (Array.isArray(meta.add_aliases) && meta.add_aliases.length) {
      enrichChips.push(`<span class="tw-stg-enrich-chip"><strong>+Aliases:</strong> ${escapeHtml(meta.add_aliases.join(', '))}</span>`);
    }
    if (meta.parent_location_id && meta.parent_location_label) {
      enrichChips.push(`<span class="tw-stg-enrich-chip"><strong>Parent:</strong> ${escapeHtml(meta.parent_location_label)}</span>`);
    }
    if (action === 'upgrade_relationship' && meta.upgraded_relationship_type) {
      enrichChips.push(`<span class="tw-stg-enrich-chip"><strong>Type -></strong> ${escapeHtml(meta.upgraded_relationship_type)}</span>`);
    }

    const enrichChecked = meta.apply_enrichment !== false;
    const enrichStripHtml = enrichChips.length
      ? `
        <div class="tw-stg-enrich-strip">
          <div class="tw-stg-enrich-chips">${enrichChips.join('')}</div>
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:11px;font-weight:600;color:var(--text-secondary);cursor:pointer;">
            <input type="checkbox" class="m-stg-toggle-enrich" data-rec-id="${rec.id}" style="accent-color:var(--accent);" ${enrichChecked ? 'checked' : ''} ${disabled}>
            <span>Apply enrichment on commit</span>
          </label>
        </div>
      `
      : '';

    return `
      <div class="tw-stg-reconcile-bar">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex:1;min-width:200px;">
          <span class="tw-stg-reconcile-badge ${badgeClass}">
            <i class="fa-solid fa-wand-magic-sparkles"></i>
            <span>${escapeHtml(badgeText)}${escapeHtml(confStr)}</span>
          </span>
          ${meta.reason ? `<span class="tw-stg-reconcile-reason">${escapeHtml(meta.reason)}</span>` : ''}
        </div>
        ${controlsHtml ? `<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">${controlsHtml}</div>` : ''}
        ${enrichStripHtml}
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
      : rec.review_status === 'rejected'
        ? `
          <button type="button" class="tw-btn tw-btn-soft m-stg-approve-btn" data-rec-id="${rec.id}" style="color:var(--emerald);">
            <i class="fa-solid fa-check"></i><span>Approve</span>
          </button>
          <button type="button" class="tw-btn tw-btn-soft m-stg-restore-btn" data-rec-id="${rec.id}">
            <i class="fa-solid fa-rotate-left"></i><span>Restore</span>
          </button>
        `
        : `
          <button type="button" class="tw-btn tw-btn-soft m-stg-approve-btn" data-rec-id="${rec.id}" style="color:var(--emerald);">
            <i class="fa-solid fa-check"></i><span>Approve</span>
          </button>
          <button type="button" class="tw-btn tw-btn-soft m-stg-reject-btn" data-rec-id="${rec.id}" style="color:var(--rose);">
            <i class="fa-solid fa-xmark"></i><span>Reject</span>
          </button>
        `;

    const isSelected = selectedRecordIds.has(Number(rec.id));
    const rejectedClass = rec.review_status === 'rejected' ? ' tw-stg-card-rejected' : '';

    return `
      <div class="tw-card${rejectedClass}" data-stg-card="${rec.id}" style="padding:12px 14px;display:flex;flex-direction:column;gap:10px;border:1px solid var(--border-subtle);">
        <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <input type="checkbox" class="m-stg-row-check" data-rec-id="${rec.id}" style="accent-color:var(--accent);cursor:pointer;" ${isSelected ? 'checked' : ''} ${isCommitted ? 'disabled' : ''}>
            <span class="tw-chip" style="text-transform:uppercase;font-size:10.5px;font-weight:700;">${escapeHtml(rec.record_type.replace('_', ' '))}</span>
            <span class="tw-chip m-stg-status-pill" style="border-color:transparent;font-weight:600;${statusColors[rec.review_status] || ''}">${escapeHtml(rec.review_status)}</span>
            ${inferredPill}
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            ${actionsHtml}
          </div>
        </div>

        ${_renderReconcileBanner(rec)}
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

  function _getVisibleRecords() {
    const records = (currentBatch && currentBatch.records) || [];
    return records.filter(rec => {
      if (activeFilter === 'inferred' && !rec.is_inferred) return false;
      if (activeFilter === 'unmatched' && rec.matched_entity_id) return false;
      if (activeFilter === 'rejected' && rec.review_status !== 'rejected') return false;
      if (activeTypeFilter !== 'all' && rec.record_type !== activeTypeFilter) return false;
      return true;
    });
  }

  function _updateSelectionControls(visibleRecords) {
    const { selectAllCheckbox, selectedCountEl, bulkApproveBtn, bulkRejectBtn, bulkRestoreBtn } = _els();
    const isBatchCommitted = currentBatch && currentBatch.status === 'committed';
    const selectableVisible = (visibleRecords || []).filter(r => r.review_status !== 'committed');
    const selectedCount = selectedRecordIds.size;

    if (selectedCountEl) selectedCountEl.textContent = `${selectedCount} selected`;
    if (selectAllCheckbox) {
      selectAllCheckbox.disabled = isBatchCommitted || selectableVisible.length === 0;
      selectAllCheckbox.checked = selectableVisible.length > 0 && selectableVisible.every(r => selectedRecordIds.has(Number(r.id)));
    }
    const disableBulk = isBatchCommitted || selectedCount === 0;
    if (bulkApproveBtn) bulkApproveBtn.disabled = disableBulk;
    if (bulkRejectBtn) bulkRejectBtn.disabled = disableBulk;
    if (bulkRestoreBtn) bulkRestoreBtn.disabled = disableBulk;
  }

  function _renderBatchReview() {
    if (!currentBatch) return;
    const {
      editTitleInput,
      editSourceSelect,
      saveMetaBtn,
      batchStatusEl,
      deleteBatchBtn,
      recheckMatchesBtn,
      aiReconcileBtn,
      acceptAiBtn,
      acceptAiLabel,
      approveNonInferredBtn,
      recordsList,
    } = _els();
    const { escapeHtml } = window.TW.utils;
    const records = currentBatch.records || [];
    const isBatchCommitted = currentBatch.status === 'committed';
    const hasCommittedRecords = records.some(r => r.review_status === 'committed');

    if (editTitleInput) {
      editTitleInput.value = currentBatch.title || '';
      editTitleInput.disabled = isBatchCommitted;
    }
    if (editSourceSelect) {
      const sourceOpts = availableSources.length
        ? availableSources
        : (currentBatch.source_id ? [{ id: currentBatch.source_id, name: currentBatch.source_title || `Source #${currentBatch.source_id}` }] : []);
      editSourceSelect.innerHTML = '<option value="">— No Source —</option>' +
        sourceOpts.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join('');
      editSourceSelect.value = currentBatch.source_id ? String(currentBatch.source_id) : '';
      editSourceSelect.disabled = isBatchCommitted;
    }
    if (saveMetaBtn) saveMetaBtn.classList.toggle('hidden', isBatchCommitted);
    if (batchStatusEl) {
      batchStatusEl.textContent = currentBatch.status || 'draft';
      batchStatusEl.style.background = isBatchCommitted ? 'var(--accent-soft)' : 'var(--bg-surface)';
      batchStatusEl.style.color = isBatchCommitted ? 'var(--accent-text)' : 'var(--text-secondary)';
    }
    if (deleteBatchBtn) {
      const hideDelete = isBatchCommitted || hasCommittedRecords;
      deleteBatchBtn.classList.toggle('hidden', hideDelete);
      deleteBatchBtn.disabled = hideDelete;
    }
    if (recheckMatchesBtn) recheckMatchesBtn.disabled = isBatchCommitted;
    if (aiReconcileBtn) aiReconcileBtn.disabled = isBatchCommitted;
    if (acceptAiBtn) {
      const aiBuckets = _getPendingAiSuggestionBuckets(records);
      const showAcceptAi = !isBatchCommitted && aiBuckets.total > 0;
      acceptAiBtn.classList.toggle('hidden', !showAcceptAi);
      acceptAiBtn.disabled = !showAcceptAi;
      if (acceptAiLabel) {
        acceptAiLabel.textContent = aiBuckets.total > 0
          ? `Accept AI Suggestions (${aiBuckets.total})`
          : 'Accept AI Suggestions';
      }
    }
    if (approveNonInferredBtn) approveNonInferredBtn.disabled = isBatchCommitted;

    document.querySelectorAll('[data-stg-filter]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.stgFilter === activeFilter);
    });

    const validRecordIds = new Set(records.filter(r => r.review_status !== 'committed').map(r => Number(r.id)));
    Array.from(selectedRecordIds).forEach(id => {
      if (!validRecordIds.has(id)) selectedRecordIds.delete(id);
    });

    _renderCountsBar(currentBatch.counts);
    const visibleRecords = _getVisibleRecords();
    _updateSelectionControls(visibleRecords);

    if (recordsList) {
      recordsList.innerHTML = visibleRecords.length
        ? visibleRecords.map(_renderRecordCard).join('')
        : '<div style="padding:24px;text-align:center;color:var(--text-muted);font-size:13px;">No staged records match the active filter.</div>';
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

    recordsList.querySelectorAll('.m-stg-row-check').forEach(chk => {
      chk.addEventListener('change', () => {
        const rid = Number(chk.dataset.recId);
        if (chk.checked) {
          selectedRecordIds.add(rid);
        } else {
          selectedRecordIds.delete(rid);
        }
        _updateSelectionControls(_getVisibleRecords());
      });
    });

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

    recordsList.querySelectorAll('.m-stg-restore-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        try {
          await _patchRecord(btn.dataset.recId, { review_status: 'pending' });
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
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-reconcile-mode').forEach(sel => {
      sel.addEventListener('change', async () => {
        const rec = _findRecord(sel.dataset.recId);
        if (!rec) return;
        const mode = sel.value;
        try {
          if (mode === 'create_new') {
            await _patchRecord(rec.id, {
              matched_entity_id: null,
              reconcile_meta: { action: 'create_new', target_id: null, target_label: null, enrich_as: null },
            });
          } else if (mode === 'link_existing') {
            await _patchRecord(rec.id, {
              reconcile_meta: { action: 'link_existing', enrich_as: null },
            });
          } else if (mode === 'enrich_dispute') {
            await _patchRecord(rec.id, {
              reconcile_meta: { action: 'enrich_existing_event', enrich_as: 'dispute' },
            });
          } else {
            await _patchRecord(rec.id, {
              reconcile_meta: { action: 'enrich_existing_event', enrich_as: 'sourced_note' },
            });
          }
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-reconcile-new-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        try {
          await _patchRecord(btn.dataset.recId, {
            matched_entity_id: null,
            reconcile_meta: { action: 'create_new', target_id: null, target_label: null, enrich_as: null },
          });
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-toggle-enrich').forEach(chk => {
      chk.addEventListener('change', async () => {
        try {
          await _patchRecord(chk.dataset.recId, {
            reconcile_meta: { apply_enrichment: chk.checked },
          });
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-apply-name-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const rec = _findRecord(btn.dataset.recId);
        const suggested = rec?.reconcile_meta?.suggested_name;
        if (!rec || !suggested) return;
        const key = rec.record_type === 'event' ? 'title' : 'name';
        const nextPayload = Object.assign({}, rec.payload || {}, { [key]: suggested });
        try {
          await _patchRecord(rec.id, { payload: nextPayload });
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
    });

    recordsList.querySelectorAll('.m-stg-apply-name-approve-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const rec = _findRecord(btn.dataset.recId);
        const suggested = rec?.reconcile_meta?.suggested_name;
        if (!rec || !suggested) return;
        const key = rec.record_type === 'event' ? 'title' : 'name';
        const nextPayload = Object.assign({}, rec.payload || {}, { [key]: suggested });
        try {
          await _patchRecord(rec.id, { payload: nextPayload, review_status: 'approved' });
          _renderBatchReview();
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
          model: modelSelect?.value || DEFAULT_GEMINI_MODEL,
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

  async function _saveBatchMetadata() {
    if (!currentBatch) return;
    const { editTitleInput, editSourceSelect } = _els();
    const title = (editTitleInput?.value || '').trim();
    if (!title) {
      _showError('Batch title cannot be empty.');
      return;
    }
    const sourceId = editSourceSelect?.value ? Number(editSourceSelect.value) : null;
    _showError('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${currentBatch.id}/update/`, {
        method: 'POST',
        body: JSON.stringify({ title, source_id: sourceId }),
      });
      _showReviewView(res.batch);
      _showSuccess('Batch metadata updated.');
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _deleteCurrentBatch() {
    if (!currentBatch) return;
    const total = (currentBatch.counts && currentBatch.counts.total) || (currentBatch.records || []).length;
    const ok = window.confirm(
      `Delete draft batch "${currentBatch.title}" (${total} staged record(s))?\n\n` +
      'This deletes only the uncommitted staging batch and its staged rows. Canonical committed records and audit history are unaffected.'
    );
    if (!ok) return;
    _showError('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      await _apiFetch(`${base}${currentBatch.id}/delete/`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      const deletedTitle = currentBatch.title;
      currentBatch = null;
      selectedRecordIds.clear();
      _showSetupView();
      _showSuccess(`Deleted draft batch "${deletedTitle}".`);
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _runBulkAction(action) {
    if (!currentBatch) return;
    if (action !== 'recheck_matches' && selectedRecordIds.size === 0) return;
    _showError('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const payload = { action };
      if (selectedRecordIds.size > 0) {
        payload.record_ids = Array.from(selectedRecordIds);
      }
      const res = await _apiFetch(`${base}${currentBatch.id}/records/bulk-action/`, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      if (action !== 'recheck_matches') {
        selectedRecordIds.clear();
      }
      _showReviewView(res.batch);
      if (action === 'recheck_matches') {
        _showSuccess(`Re-checked matches: updated ${res.updated_count || 0} staged record(s).`);
      } else {
        _showSuccess(`Updated ${res.updated_count || 0} selected record(s) (${action}).`);
      }
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _aiReconcileBatch() {
    if (!currentBatch) return;
    const { aiReconcileBtn, modelSelect } = _els();
    _showError('');
    _showSuccess('');
    const origHtml = aiReconcileBtn ? aiReconcileBtn.innerHTML : '';
    if (aiReconcileBtn) {
      aiReconcileBtn.disabled = true;
      aiReconcileBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin" style="color:var(--accent);"></i><span>Reconciling...</span>';
    }
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${currentBatch.id}/reconcile/`, {
        method: 'POST',
        body: JSON.stringify({
          api_key: _getSavedApiKey(),
          model: modelSelect?.value || DEFAULT_GEMINI_MODEL,
        }),
      });
      lastReconcileUsage = res.usage || (res.summary && res.summary.usage) || null;
      _showReviewView(res.batch);
      const s = res.summary || {};
      const costPart = lastReconcileUsage ? ` (~${_formatUsdCost(lastReconcileUsage.estimated_cost_usd)})` : '';
      _showSuccess(
        `AI Reconcile evaluated ${s.reconciled_count || 0} record(s): ` +
        `${s.link_existing || 0} link(s), ${s.enrich_existing_event || 0} event merge(s), ` +
        `${s.upgrade_relationship || 0} rel upgrade(s), ${s.skip_duplicate || 0} duplicate(s), ${s.create_new || 0} new${costPart}.`
      );
    } catch (err) {
      _showError(err.message);
    } finally {
      if (aiReconcileBtn) {
        aiReconcileBtn.innerHTML = origHtml;
        aiReconcileBtn.disabled = Boolean(currentBatch && currentBatch.status === 'committed');
      }
    }
  }

  async function _acceptAiSuggestions() {
    if (!currentBatch) return;
    const { acceptAiBtn } = _els();
    const { approveIds, rejectIds, total } = _getPendingAiSuggestionBuckets(currentBatch.records);
    if (total === 0) return;
    _showError('');
    _showSuccess('');
    if (acceptAiBtn) acceptAiBtn.disabled = true;
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      let latestBatch = currentBatch;
      let approvedCount = 0;
      let rejectedCount = 0;

      if (approveIds.length > 0) {
        const res = await _apiFetch(`${base}${currentBatch.id}/records/bulk-action/`, {
          method: 'POST',
          body: JSON.stringify({ action: 'approve', record_ids: approveIds }),
        });
        if (res.batch) latestBatch = res.batch;
        approvedCount = res.updated_count || approveIds.length;
      }

      if (rejectIds.length > 0) {
        const res = await _apiFetch(`${base}${currentBatch.id}/records/bulk-action/`, {
          method: 'POST',
          body: JSON.stringify({ action: 'reject', record_ids: rejectIds }),
        });
        if (res.batch) latestBatch = res.batch;
        rejectedCount = res.updated_count || rejectIds.length;
      }

      approveIds.forEach(id => selectedRecordIds.delete(id));
      rejectIds.forEach(id => selectedRecordIds.delete(id));
      _showReviewView(latestBatch);
      _showSuccess(
        `Applied AI suggestions: approved ${approvedCount} link/merge/upgrade record(s) and rejected ${rejectedCount} duplicate(s).`
      );
    } catch (err) {
      _showError(err.message);
    } finally {
      if (acceptAiBtn) {
        const remaining = _getPendingAiSuggestionBuckets(currentBatch && currentBatch.records).total;
        acceptAiBtn.disabled = Boolean((currentBatch && currentBatch.status === 'committed') || remaining === 0);
      }
    }
  }

  function _toggleGuidePanel(forceState) {
    const { guidePanel } = _els();
    if (!guidePanel) return;
    if (typeof forceState === 'boolean') {
      guidePanel.classList.toggle('hidden', !forceState);
    } else {
      guidePanel.classList.toggle('hidden');
    }
  }

  async function _copyGuidePrompt(preId, label) {
    _showError('');
    const pre = document.getElementById(preId);
    const text = pre ? pre.textContent.trim() : '';
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      _showSuccess(`${label} copied to clipboard!`);
    } catch (err) {
      _showError(err.message || `Could not copy ${label}.`);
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
      const skippedPart = s.skipped_count
        ? `, ${s.skipped_count} skipped (${s.rejected_count || 0} rejected, ${s.pending_count || 0} pending)`
        : '';
      _showSuccess(
        `Committed ${s.committed_count || 0} record(s) (${s.created || 0} created, ${s.enriched || 0} linked, ${s.sourced_notes_attached || 0} quote note(s) attached${skippedPart}).`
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
    _loadSavedModel();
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
    document.getElementById('m-stg-gemini-model')?.addEventListener('change', (e) => {
      if (e.target.value) localStorage.setItem(MODEL_STORAGE, e.target.value);
    });
    document.getElementById('m-stg-stage-json-btn')?.addEventListener('click', _stageJson);
    document.getElementById('m-stg-extract-btn')?.addEventListener('click', _extractWithGemini);
    document.getElementById('m-stg-resume-btn')?.addEventListener('click', _resumeBatch);
    document.getElementById('m-stg-clear-key-btn')?.addEventListener('click', _clearSavedApiKey);
    document.getElementById('m-stg-back-btn')?.addEventListener('click', () => {
      _showError('');
      _showSuccess('');
      _showSetupView();
    });
    document.getElementById('m-stg-save-meta-btn')?.addEventListener('click', _saveBatchMetadata);
    document.getElementById('m-stg-edit-source')?.addEventListener('change', _saveBatchMetadata);
    document.getElementById('m-stg-edit-title')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        _saveBatchMetadata();
      }
    });
    document.getElementById('m-stg-delete-batch-btn')?.addEventListener('click', _deleteCurrentBatch);
    document.getElementById('m-stg-recheck-matches-btn')?.addEventListener('click', () => _runBulkAction('recheck_matches'));
    document.getElementById('m-stg-ai-reconcile-btn')?.addEventListener('click', _aiReconcileBatch);
    document.getElementById('m-stg-accept-ai-btn')?.addEventListener('click', _acceptAiSuggestions);
    document.getElementById('m-stg-guide-toggle-btn')?.addEventListener('click', () => _toggleGuidePanel());
    document.getElementById('m-stg-guide-close-btn')?.addEventListener('click', () => _toggleGuidePanel(false));
    document.getElementById('m-stg-copy-photo-prompt-btn')?.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      _copyGuidePrompt('m-stg-photo-prompt-text', 'Photo Extractor Prompt');
    });
    document.getElementById('m-stg-copy-reviewer-prompt-btn')?.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      _copyGuidePrompt('m-stg-reviewer-prompt-text', 'JSON Reviewer Prompt');
    });
    document.getElementById('m-stg-bulk-approve-btn')?.addEventListener('click', () => _runBulkAction('approve'));
    document.getElementById('m-stg-bulk-reject-btn')?.addEventListener('click', () => _runBulkAction('reject'));
    document.getElementById('m-stg-bulk-restore-btn')?.addEventListener('click', () => _runBulkAction('restore'));
    document.querySelectorAll('[data-stg-filter]').forEach(btn => {
      btn.addEventListener('click', () => {
        activeFilter = btn.dataset.stgFilter || 'all';
        _renderBatchReview();
      });
    });
    document.getElementById('m-stg-type-filter')?.addEventListener('change', (e) => {
      activeTypeFilter = e.target.value || 'all';
      _renderBatchReview();
    });
    document.getElementById('m-stg-select-all')?.addEventListener('change', (e) => {
      const visible = _getVisibleRecords().filter(r => r.review_status !== 'committed');
      if (e.target.checked) {
        visible.forEach(r => selectedRecordIds.add(Number(r.id)));
      } else {
        visible.forEach(r => selectedRecordIds.delete(Number(r.id)));
      }
      _renderBatchReview();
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
