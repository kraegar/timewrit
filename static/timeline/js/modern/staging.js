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
  let availableTimelines = [];
  let activeRelevanceFilter = 'all';
  let activeMatchFilter = 'all';
  let activeTypeFilter = 'all';
  let searchQuery = '';
  let cachedExtractorTemplate = null;
  let openDrawerIds = new Set();
  let dirtyRecordIds = new Set();
  let finalPassState = null;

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
      warning: document.getElementById('m-stg-warning'),
      ok: document.getElementById('m-stg-success'),
      formatPanel: document.getElementById('m-stg-format-panel'),
      formatJsonPane: document.getElementById('m-stg-format-json-pane'),
      formatPromptPane: document.getElementById('m-stg-format-prompt-pane'),
      tabJson: document.getElementById('m-stg-tab-json'),
      tabPrompt: document.getElementById('m-stg-tab-prompt'),
      promptScopeInput: document.getElementById('m-stg-prompt-scope-input'),
      promptPreview: document.getElementById('m-stg-prompt-preview'),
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
      aiKeyPopover: document.getElementById('m-stg-ai-key-popover'),
      editTitleInput: document.getElementById('m-stg-edit-title'),
      themeBadge: document.getElementById('m-stg-theme-badge'),
      editTimelineSelect: document.getElementById('m-stg-edit-timeline'),
      editSourceSelect: document.getElementById('m-stg-edit-source'),
      saveMetaBtn: document.getElementById('m-stg-save-meta-btn'),
      batchStatusEl: document.getElementById('m-stg-batch-status'),
      deleteBatchBtn: document.getElementById('m-stg-delete-batch-btn'),
      recheckMatchesBtn: document.getElementById('m-stg-recheck-matches-btn'),
      aiReconcileBtn: document.getElementById('m-stg-ai-reconcile-btn'),
      acceptAiBtn: document.getElementById('m-stg-accept-ai-btn'),
      acceptAiLabel: document.getElementById('m-stg-accept-ai-label'),
      typeFilterSelect: document.getElementById('m-stg-type-filter'),
      searchInput: document.getElementById('m-stg-search-input'),
      selectVisibleBtn: document.getElementById('m-stg-select-visible-btn'),
      deselectVisibleBtn: document.getElementById('m-stg-deselect-visible-btn'),
      countsBar: document.getElementById('m-stg-counts-bar'),
      usageBadge: document.getElementById('m-stg-usage-badge'),
      passagesList: document.getElementById('m-stg-passages-list'),
      finalPassPanel: document.getElementById('m-stg-final-pass-panel'),
      finalPassBtn: document.getElementById('m-stg-final-pass-btn'),
      finalPassLabel: document.getElementById('m-stg-final-pass-label'),
      stickySummary: document.getElementById('m-stg-sticky-summary'),
      commitBtn: document.getElementById('m-stg-commit-btn'),
      commitLabel: document.getElementById('m-stg-commit-label'),
    };
  }

  function _el(tag, attrs, text) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v === null || v === undefined) return;
        if (k === 'className') node.className = v;
        else if (k === 'style') node.setAttribute('style', v);
        else if (k.startsWith('data-')) node.setAttribute(k, String(v));
        else if (k in node) node[k] = v;
        else node.setAttribute(k, String(v));
      });
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function _showError(msg) {
    const { err, warning, ok } = _els();
    if (ok) ok.classList.add('hidden');
    if (warning) warning.classList.add('hidden');
    if (!err) return;
    if (!msg) {
      err.classList.add('hidden');
      err.textContent = '';
    } else {
      err.textContent = msg;
      err.classList.remove('hidden');
    }
  }

  function _showWarning(msg) {
    const { err, warning, ok } = _els();
    if (err) err.classList.add('hidden');
    if (ok) ok.classList.add('hidden');
    if (!warning) return;
    if (!msg) {
      warning.classList.add('hidden');
      warning.textContent = '';
    } else {
      warning.textContent = msg;
      warning.classList.remove('hidden');
    }
  }

  function _showSuccess(msg) {
    const { err, warning, ok } = _els();
    if (err) err.classList.add('hidden');
    if (warning) warning.classList.add('hidden');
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

  function _fillSelectOptions(selectEl, items, emptyLabel, currentVal) {
    if (!selectEl) return;
    selectEl.innerHTML = '';
    selectEl.appendChild(_el('option', { value: '' }, emptyLabel));
    (items || []).forEach(item => {
      selectEl.appendChild(_el('option', { value: String(item.id) }, item.name));
    });
    if (currentVal !== undefined && currentVal !== null && currentVal !== '') {
      selectEl.value = String(currentVal);
    }
  }

  async function _populateContextOptions() {
    const { tlSelect, srcSelect, draftSelect } = _els();
    try {
      const edUrl = _urls().editorOptions || '/api/editor-options/';
      const opts = await _apiFetch(edUrl, { method: 'GET' });
      availableTimelines = opts.timelines || [];
      availableSources = opts.sources || [];
      const activeTls = window.TW.api?.getSelectedTimelines?.() || [];
      const defaultTl = tlSelect?.value || (activeTls.length ? String(activeTls[0]) : '');
      _fillSelectOptions(tlSelect, availableTimelines, '— None —', defaultTl);
      _fillSelectOptions(srcSelect, availableSources, '— None —', srcSelect?.value || '');
    } catch {
      const metas = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
      availableTimelines = metas;
      _fillSelectOptions(tlSelect, metas, '— None —', tlSelect?.value || '');
    }

    try {
      const batchesUrl = (_urls().stagingBatches || '/api/staging/batches/') + '?status=draft';
      const res = await _apiFetch(batchesUrl, { method: 'GET' });
      if (draftSelect) {
        draftSelect.innerHTML = '';
        draftSelect.appendChild(_el('option', { value: '' }, '— Select a draft batch —'));
        (res.batches || []).forEach(b => {
          const pTotal = (b.counts && b.counts.passages_total) || 0;
          const app = (b.counts && b.counts.approved) || 0;
          const pend = (b.counts && b.counts.pending) || 0;
          draftSelect.appendChild(
            _el('option', { value: String(b.id) }, `${b.title} (${pTotal} passages · ${app} selected, ${pend} pending)`)
          );
        });
      }
    } catch {
      // Non-fatal
    }
  }

  function _showSetupView() {
    const { setupView, reviewView } = _els();
    if (setupView) setupView.classList.remove('hidden');
    if (reviewView) reviewView.classList.add('hidden');
    _populateContextOptions();
  }

  function _showReviewView(batch) {
    if (!currentBatch || !batch || Number(currentBatch.id) !== Number(batch.id)) {
      activeRelevanceFilter = 'all';
      activeMatchFilter = 'all';
      activeTypeFilter = 'all';
      searchQuery = '';
      openDrawerIds = new Set();
      dirtyRecordIds = new Set();
      finalPassState = null;
      lastReconcileUsage = (batch && batch.reconcile_meta && batch.reconcile_meta.last_usage) || null;
      const { typeFilterSelect, searchInput } = _els();
      if (typeFilterSelect) typeFilterSelect.value = 'all';
      if (searchInput) searchInput.value = '';
    } else if (batch && batch.reconcile_meta && batch.reconcile_meta.last_usage) {
      lastReconcileUsage = batch.reconcile_meta.last_usage;
    }
    currentBatch = batch;
    const { setupView, reviewView } = _els();
    if (setupView) setupView.classList.add('hidden');
    if (reviewView) reviewView.classList.remove('hidden');
    _renderUsageBadge();
    _renderFinalPassPanel();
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

  function _getCheckedRecords() {
    const records = (currentBatch && currentBatch.records) || [];
    const recordsById = new Map(records.map(r => [Number(r.id), r]));
    const passagesById = new Map(((currentBatch && currentBatch.passages) || []).map(p => [p.id, p]));
    return records.filter(rec => {
      if (rec.review_status !== 'approved') return false;
      let curr = rec;
      const seen = new Set([Number(rec.id)]);
      while (curr.nested_parent_id && recordsById.has(Number(curr.nested_parent_id))) {
        const pid = Number(curr.nested_parent_id);
        if (seen.has(pid)) break;
        seen.add(pid);
        const parentRec = recordsById.get(pid);
        if (parentRec.review_status !== 'approved' && parentRec.review_status !== 'committed') {
          return false;
        }
        curr = parentRec;
      }
      if (rec.passage_pk && passagesById.has(rec.passage_pk)) {
        return passagesById.get(rec.passage_pk).included !== false;
      }
      return true;
    });
  }

  function _compareIsoDates(a, b) {
    const parseParts = (raw) => {
      const s = String(raw || '').trim();
      const m = s.match(/^([+-]?\d+)(?:-(\d{1,2})(?:-(\d{1,2}))?)?$/);
      if (!m) return null;
      return [parseInt(m[1], 10), m[2] ? parseInt(m[2], 10) : 1, m[3] ? parseInt(m[3], 10) : 1];
    };
    const pa = parseParts(a);
    const pb = parseParts(b);
    if (!pa || !pb) return 0;
    for (let i = 0; i < 3; i += 1) {
      if (pa[i] !== pb[i]) return pa[i] < pb[i] ? -1 : 1;
    }
    return 0;
  }

  function _getTargetTimelineWindow() {
    if (!currentBatch || !currentBatch.timeline_id) return null;
    const tid = Number(currentBatch.timeline_id);
    const fromAvail = (availableTimelines || []).find(t => Number(t.id) === tid);
    const fromMeta = ((window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || []).find(t => Number(t.id) === tid);
    const start = (fromAvail && fromAvail.default_window_start)
      || (fromMeta && fromMeta.default_window_start)
      || currentBatch.timeline_window_start
      || '';
    const end = (fromAvail && fromAvail.default_window_end)
      || (fromMeta && fromMeta.default_window_end)
      || currentBatch.timeline_window_end
      || '';
    if (!start && !end) return null;
    return { start: String(start).trim(), end: String(end).trim() };
  }

  function _recomputeLocalCounts() {
    if (!currentBatch) return;
    const records = currentBatch.records || [];
    const passages = currentBatch.passages || [];
    const prev = currentBatch.counts || {};
    const next = {
      pending: 0,
      approved: 0,
      rejected: 0,
      committed: 0,
      inferred: 0,
      tracked_records: 0,
      text_only_records: 0,
      existing_matches: 0,
      new_matches: 0,
      passages_total: passages.length || prev.passages_total || 0,
      passages_included: passages.length ? passages.filter(p => p.included !== false).length : (prev.passages_included || 0),
      relevance: prev.relevance || { high: 0, medium: 0, low: 0 },
      total: records.length,
    };
    records.forEach(rec => {
      if (rec.review_status in next) next[rec.review_status] += 1;
      if (rec.is_inferred) next.inferred += 1;
      if (rec.track_as_record !== false) next.tracked_records += 1;
      else next.text_only_records += 1;
      if (rec.record_type === 'person' || rec.record_type === 'location' || rec.record_type === 'event') {
        if (rec.matched_entity_id) next.existing_matches += 1;
        else next.new_matches += 1;
      }
    });
    currentBatch.counts = next;
  }

  function _renderCountsBar(counts) {
    const { countsBar, commitBtn, commitLabel, stickySummary } = _els();
    const c = counts || {};
    const rel = c.relevance || {};
    const checkedRecords = _getCheckedRecords();
    const checkedCount = checkedRecords.length;

    const tlWin = _getTargetTimelineWindow();
    let outOfWindowCount = 0;
    if (tlWin) {
      checkedRecords.forEach(rec => {
        if (rec.record_type !== 'event') return;
        const sd = (rec.payload && rec.payload.start_date) ? String(rec.payload.start_date).trim() : '';
        if (!sd) return;
        if ((tlWin.start && _compareIsoDates(sd, tlWin.start) < 0) || (tlWin.end && _compareIsoDates(sd, tlWin.end) > 0)) {
          outOfWindowCount += 1;
        }
      });
    }

    if (countsBar) {
      countsBar.innerHTML = '';
      const chips = [
        { label: `${c.passages_included ?? 0}/${c.passages_total ?? 0} Passages`, bg: 'var(--bg-surface)', fg: 'var(--text-primary)' },
        { label: `High: ${rel.high || 0}`, bg: 'var(--emerald-soft)', fg: 'var(--emerald)' },
        { label: `Med: ${rel.medium || 0}`, bg: 'var(--amber-soft)', fg: 'var(--amber)' },
        { label: `Low: ${rel.low || 0}`, bg: 'var(--bg-surface)', fg: 'var(--text-muted)' },
        { label: `Tracked: ${c.tracked_records || 0}`, bg: 'var(--accent-soft)', fg: 'var(--accent-text)' },
        { label: `Text-only: ${c.text_only_records || 0}`, bg: 'var(--bg-surface)', fg: 'var(--text-secondary)' },
        { label: `Existing Matches: ${c.existing_matches || 0}`, bg: 'var(--emerald-soft)', fg: 'var(--emerald)' },
        { label: `Committed: ${c.committed || 0}`, bg: 'var(--accent-soft)', fg: 'var(--accent-text)' },
      ];
      if (outOfWindowCount > 0) {
        chips.push({
          label: `⚠ ${outOfWindowCount} event(s) outside timeline window`,
          bg: 'var(--amber-soft)',
          fg: 'var(--amber)',
        });
      }
      chips.forEach(ch => {
        const span = _el('span', {
          className: 'tw-chip',
          style: `background:${ch.bg};color:${ch.fg};border-color:var(--border-subtle);font-size:11px;font-weight:600;`,
        }, ch.label);
        countsBar.appendChild(span);
      });
    }

    if (commitLabel) commitLabel.textContent = `Commit Selected (${checkedCount})`;
    if (commitBtn) commitBtn.disabled = checkedCount === 0 || (currentBatch && currentBatch.status === 'committed');
    const { finalPassBtn } = _els();
    if (finalPassBtn) finalPassBtn.disabled = checkedCount === 0 || (currentBatch && currentBatch.status === 'committed');
    if (stickySummary) {
      const winNote = outOfWindowCount > 0 ? ` · ⚠ ${outOfWindowCount} outside timeline window` : '';
      stickySummary.textContent = `${checkedCount} derivation(s) selected for commit · Verbatim quotes preserved as Sourced Notes${winNote}`;
    }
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

  function _derivationPrimaryLabel(rec) {
    const p = rec.payload || {};
    if (rec.record_type === 'person' || rec.record_type === 'location') return p.name || '(Unnamed)';
    if (rec.record_type === 'event') return p.title || '(Untitled Event)';
    if (rec.record_type === 'relationship') return `${p.from_person || 'Person'} —[${p.relationship_type || 'associate'}]→ ${p.to_person || 'Person'}`;
    if (rec.record_type === 'dispute') {
      if (rec.nested_target_label) return rec.nested_target_label;
      const tname = (p.target_name && p.target_name !== '?') ? p.target_name : '';
      if (tname) return `${tname} · ${p.claim_label || p.field_name || 'claim'}`;
      return p.claim_label || 'Passage Dispute';
    }
    if (rec.record_type === 'sourced_note') {
      const tname = (p.target_name && p.target_name !== '?') ? p.target_name : '';
      const lbl = p.label || p.note_type || 'note';
      return tname ? `${tname} (${lbl})` : lbl;
    }
    return rec.record_type;
  }

  function _derivationDetailText(rec) {
    const p = rec.payload || {};
    const parts = [];
    if (rec.record_type === 'person') {
      if (p.disambiguation) parts.push(p.disambiguation);
      if (p.birth_date || p.death_date) parts.push(`${p.birth_date || '?'} – ${p.death_date || '?'}`);
      if (Array.isArray(p.roles) && p.roles.length) parts.push(`Roles: ${p.roles.join(', ')}`);
      if (Array.isArray(p.aliases) && p.aliases.length) {
        const alNames = p.aliases.map(a => (typeof a === 'object' ? a.name : a)).filter(Boolean);
        if (alNames.length) parts.push(`Aliases: ${alNames.join(', ')}`);
      }
      if (p.description) parts.push(p.description);
      if (p.notes) parts.push(p.notes);
    } else if (rec.record_type === 'location') {
      if (p.location_type) parts.push(`[${p.location_type}]`);
      if (p.parent_location) parts.push(`Parent: ${p.parent_location}`);
      if (p.established_date) parts.push(`Est: ${p.established_date}`);
      if (p.description) parts.push(p.description);
    } else if (rec.record_type === 'event') {
      if (p.date_text || p.start_date) {
        const dt = p.date_text || p.start_date;
        const end = p.end_date ? ` → ${p.end_date}` : '';
        parts.push(`Date: ${dt}${end}`);
      }
      if (p.location) {
        parts.push(p.end_location ? `Route: ${p.location} → ${p.end_location}` : `At: ${p.location}`);
      }
      if (Array.isArray(p.participants) && p.participants.length) {
        parts.push(`Participants: ${p.participants.map(pt => pt.role ? `${pt.name} (${pt.role})` : pt.name).join(', ')}`);
      }
      if (p.description) parts.push(p.description);
    } else if (rec.record_type === 'relationship') {
      if (p.date_text || p.start_date) parts.push(`Date: ${p.date_text || p.start_date}`);
      if (p.notes) parts.push(p.notes);
    } else if (rec.record_type === 'dispute') {
      if (p.claim_label) parts.push(p.claim_label);
      if (p.notes) parts.push(p.notes);
    } else if (rec.record_type === 'sourced_note') {
      if (p.date_context) parts.push(`Date: ${p.date_context}`);
      if (p.text) parts.push(p.text);
    }
    return parts.join(' · ');
  }

  function _matchesSearch(passage, rec, q) {
    if (!q) return true;
    const hay = [
      passage.passage_id,
      passage.citation_detail,
      passage.page_range,
      passage.quote,
      passage.passage_summary,
      rec ? rec.record_type : '',
      rec ? _derivationPrimaryLabel(rec) : '',
      rec ? _derivationDetailText(rec) : '',
    ].join(' ').toLowerCase();
    return hay.includes(q);
  }

  function _filterExtraction(passage, rec) {
    if (activeMatchFilter === 'new' && rec.matched_entity_id) return false;
    if (activeMatchFilter === 'existing_match' && !rec.matched_entity_id) return false;
    if (activeMatchFilter === 'inferred' && !rec.is_inferred) return false;
    if (activeTypeFilter !== 'all' && rec.record_type !== activeTypeFilter) return false;
    if (searchQuery && !_matchesSearch(passage, rec, searchQuery)) return false;
    return true;
  }

  function _getVisiblePassages() {
    const passages = (currentBatch && currentBatch.passages) || [];
    const q = searchQuery.trim().toLowerCase();
    return passages.filter(p => {
      if (activeRelevanceFilter !== 'all' && p.relevance !== activeRelevanceFilter) return false;
      const exts = p.extractions || [];
      if (activeMatchFilter !== 'all' || activeTypeFilter !== 'all' || q) {
        const anyExtMatches = exts.some(rec => _filterExtraction(p, rec));
        if (anyExtMatches) return true;
        if (activeMatchFilter === 'all' && activeTypeFilter === 'all' && q) {
          return _matchesSearch(p, null, q);
        }
        return false;
      }
      return true;
    });
  }

  function _normLocKey(name) {
    return String(name || '').trim().toLowerCase().replace(/[^a-z0-9\s]/g, '').replace(/\s+/g, ' ').trim();
  }

  function _findCheckedEventsUsingLocation(locName) {
    const target = _normLocKey(locName);
    if (!target) return [];
    const conflicts = [];
    _getCheckedRecords().forEach(rec => {
      if (rec.record_type !== 'event') return;
      const p = rec.payload || {};
      const locKey = _normLocKey(p.location);
      const endKey = _normLocKey(p.end_location);
      if (target === locKey || target === endKey) {
        conflicts.push(p.title || `Event #${rec.id}`);
      }
    });
    return conflicts;
  }

  function _buildMatchControls(rec, right, isCommitted, isTextOnly) {
    if (!['person', 'location', 'event'].includes(rec.record_type)) return;
    const isMatched = !isTextOnly && Boolean(rec.matched_entity_id);
    const matchBadge = _el('span', {
      className: `tw-stg-match-badge ${
        isTextOnly
          ? 'tw-stg-match-badge--muted'
          : (isMatched ? 'tw-stg-match-badge--existing' : 'tw-stg-match-badge--new')
      }`,
    }, isTextOnly
      ? 'Not tracked as record'
      : (isMatched ? `Matches: ${rec.matched_entity_label || '#' + rec.matched_entity_id}` : 'New'));
    right.appendChild(matchBadge);

    const sel = _el('select', {
      className: 'tw-select',
      style: 'font-size:11px;max-width:190px;',
      disabled: isCommitted || isTextOnly,
      title: isCommitted
        ? 'Locked (Committed)'
        : (isTextOnly ? 'Disabled while set to Text / Notes Only' : 'Override matched existing record'),
    });
    sel.appendChild(_el('option', { value: '' }, `Create New ${rec.record_type}`));
    const cands = rec.match_candidates || [];
    const candIds = new Set(cands.map(c => c.id));
    cands.forEach(c => {
      const opt = _el('option', { value: String(c.id) }, `${c.label} (${Math.round(c.score * 100)}%)`);
      if (!isTextOnly && Number(rec.matched_entity_id) === Number(c.id)) opt.selected = true;
      sel.appendChild(opt);
    });
    const allOpts = ((currentBatch.existing_options && currentBatch.existing_options[rec.record_type]) || [])
      .filter(o => !candIds.has(o.id));
    allOpts.forEach(o => {
      const opt = _el('option', { value: String(o.id) }, o.label);
      if (!isTextOnly && Number(rec.matched_entity_id) === Number(o.id)) opt.selected = true;
      sel.appendChild(opt);
    });
    sel.addEventListener('change', async () => {
      try {
        const val = sel.value ? Number(sel.value) : null;
        await _patchRecord(rec.id, { matched_entity_id: val });
        _renderBatchReview();
      } catch (err) {
        _showError(err.message);
      }
    });
    right.appendChild(sel);
  }

  const GRANULARITY_CHOICES = ['day', 'month', 'year', 'decade', 'century'];
  const PRECISION_CHOICES = ['exact', 'circa', 'before', 'after', 'decade'];
  const DISPUTE_FIELD_OPTIONS = [
    { value: 'claim', label: 'Specific Claim / Detail' },
    { value: 'start_date', label: 'Start Date' },
    { value: 'end_date', label: 'End Date' },
    { value: 'birth_date', label: 'Birth Date' },
    { value: 'death_date', label: 'Death Date' },
    { value: 'established_date', label: 'Established Date' },
    { value: 'ceased_date', label: 'Ceased Date' },
    { value: 'location', label: 'Location' },
    { value: 'end_location', label: 'End Location' },
    { value: 'name', label: 'Name' },
    { value: 'title', label: 'Title' },
    { value: 'description', label: 'Description' },
  ];
  const NOTE_TYPE_OPTIONS = [
    { value: 'fact', label: 'Statement / Fact' },
    { value: 'quote', label: 'Direct Quote' },
    { value: 'note', label: 'Analysis / Note' },
  ];
  const GENDER_OPTIONS = [
    { value: 'unknown', label: 'Unknown' },
    { value: 'male', label: 'Male' },
    { value: 'female', label: 'Female' },
    { value: 'non-binary', label: 'Non-binary' },
    { value: 'intersex', label: 'Intersex' },
    { value: 'other', label: 'Other' },
  ];
  const ALIAS_TYPE_OPTIONS = [
    { value: 'other', label: 'Other' },
    { value: 'nickname', label: 'Nickname / Epithet' },
    { value: 'birth_name', label: 'Birth / Maiden Name' },
    { value: 'title', label: 'Title / Honorific' },
    { value: 'variant', label: 'Spelling Variant' },
  ];

  function _syncRecordCopies(recId, mutator) {
    const rid = Number(recId);
    let primary = null;
    (currentBatch?.records || []).forEach(r => {
      if (Number(r.id) === rid) {
        mutator(r);
        primary = r;
      }
    });
    (currentBatch?.passages || []).forEach(p => {
      (p.extractions || []).forEach(ext => {
        if (Number(ext.id) === rid) {
          mutator(ext);
          if (!primary) primary = ext;
        }
      });
    });
    return primary;
  }

  function _mutateLocalRecord(recId, { payloadUpdates, recordUpdates, reconcileMetaUpdates } = {}) {
    const rid = Number(recId);
    const updated = _syncRecordCopies(rid, rec => {
      if (recordUpdates && typeof recordUpdates === 'object') {
        Object.entries(recordUpdates).forEach(([k, v]) => {
          rec[k] = v;
        });
      }
      if (payloadUpdates && typeof payloadUpdates === 'object') {
        rec.payload = Object.assign({}, rec.payload || {}, payloadUpdates);
      }
      if (reconcileMetaUpdates && typeof reconcileMetaUpdates === 'object') {
        rec.reconcile_meta = Object.assign({}, rec.reconcile_meta || {}, reconcileMetaUpdates);
      }
    });
    dirtyRecordIds.add(rid);
    if (updated) {
      const row = document.querySelector(`[data-rec-id="${rid}"]`);
      if (row) {
        const lblEl = row.querySelector('.m-stg-primary-label');
        if (lblEl) lblEl.textContent = _derivationPrimaryLabel(updated);
        const detEl = row.querySelector('.m-stg-detail-text');
        if (detEl) detEl.textContent = _derivationDetailText(updated);
        const chkEl = row.querySelector('.m-stg-deriv-check');
        if (chkEl && recordUpdates && 'review_status' in recordUpdates) {
          chkEl.checked = updated.review_status === 'approved' || updated.review_status === 'committed';
        }
        const nestedTitleEl = row.querySelector(':scope > .tw-stg-deriv-main .m-stg-nested-title');
        if (nestedTitleEl) {
          const up = updated.payload || {};
          const nextTitle = updated.record_type === 'dispute'
            ? (up.claim_label || '')
            : (up.label || up.note_type || '');
          nestedTitleEl.textContent = nextTitle;
          nestedTitleEl.style.display = nextTitle ? '' : 'none';
        }
        const nestedPrimEl = row.querySelector(':scope > .tw-stg-deriv-main .m-stg-nested-primary');
        if (nestedPrimEl) {
          const up = updated.payload || {};
          const nextPrim = updated.record_type === 'dispute' ? (up.alternative_value || '') : (up.text || '');
          nestedPrimEl.textContent = nextPrim;
          nestedPrimEl.style.display = nextPrim ? '' : 'none';
        }
        const nestedSecEl = row.querySelector(':scope > .tw-stg-deriv-main .m-stg-nested-secondary');
        if (nestedSecEl) {
          const up = updated.payload || {};
          const nextSec = updated.record_type === 'dispute'
            ? ((up.notes && up.notes !== up.alternative_value) ? up.notes : '')
            : (up.date_context ? `Date: ${up.date_context}` : '');
          nestedSecEl.textContent = nextSec;
          nestedSecEl.style.display = nextSec ? '' : 'none';
        }
      }
      _recomputeLocalCounts();
      _renderCountsBar(currentBatch.counts);
    }
    return updated;
  }

  async function _flushDirtyRecords() {
    if (!currentBatch || !dirtyRecordIds.size) return;
    const ids = Array.from(dirtyRecordIds);
    const errors = [];
    for (const rid of ids) {
      const rec = _findRecord(rid);
      if (!rec || rec.review_status === 'committed') {
        dirtyRecordIds.delete(rid);
        continue;
      }
      const body = {
        review_status: rec.review_status,
        track_as_record: rec.track_as_record !== false,
        payload: rec.payload || {},
        reconcile_meta: rec.reconcile_meta || {},
      };
      if ('reviewer_notes' in rec && rec.reviewer_notes !== undefined) {
        body.reviewer_notes = rec.reviewer_notes || '';
      }
      if (rec.record_type === 'relationship') {
        body.relationship_mode = rec.track_as_record !== false ? 'relationship' : 'note_only';
      }
      try {
        await _patchRecord(rid, body);
        dirtyRecordIds.delete(rid);
      } catch (err) {
        errors.push(err && err.message ? err.message : `Failed to save record #${rid}`);
      }
    }
    if (errors.length) {
      const msg = errors.join('; ');
      _showError(msg);
      throw new Error(msg);
    }
  }

  function _getLocationChoices(excludeName) {
    const seen = new Map();
    const excl = _normLocKey(excludeName || '');
    (currentBatch?.records || []).forEach(r => {
      if (r.record_type !== 'location') return;
      const nm = String((r.payload && r.payload.name) || '').trim();
      const k = _normLocKey(nm);
      if (!nm || !k || k === excl) return;
      if (!seen.has(k)) seen.set(k, nm);
    });
    ((currentBatch?.existing_options && currentBatch.existing_options.location) || []).forEach(o => {
      const nm = String(o.label || '').trim();
      const k = _normLocKey(nm);
      if (!nm || !k || k === excl) return;
      if (!seen.has(k)) seen.set(k, nm);
    });
    return Array.from(seen.values()).sort((a, b) => a.localeCompare(b));
  }

  function _getPeopleChoices() {
    const seen = new Map();
    (currentBatch?.records || []).forEach(r => {
      if (r.record_type !== 'person') return;
      const nm = String((r.payload && r.payload.name) || '').trim();
      const k = nm.toLowerCase();
      if (nm && !seen.has(k)) seen.set(k, nm);
    });
    ((currentBatch?.existing_options && currentBatch.existing_options.person) || []).forEach(o => {
      const nm = String(o.label || '').replace(/\s*\([^)]*\)\s*$/, '').trim();
      const k = nm.toLowerCase();
      if (nm && !seen.has(k)) seen.set(k, nm);
    });
    return Array.from(seen.values()).sort((a, b) => a.localeCompare(b));
  }

  function _getEventParentOptions(excludeRecId, excludeTitle) {
    const exclTitleNorm = String(excludeTitle || '').trim().toLowerCase();
    const staged = [];
    const seenStaged = new Set();
    (currentBatch?.records || []).forEach(r => {
      if (r.record_type !== 'event' || Number(r.id) === Number(excludeRecId)) return;
      const t = String((r.payload && r.payload.title) || '').trim();
      const k = t.toLowerCase();
      if (!t || k === exclTitleNorm || seenStaged.has(k)) return;
      seenStaged.add(k);
      staged.push({ value: `staged:${t}`, label: `[Batch] ${t}` });
    });
    const existing = [];
    ((currentBatch?.existing_options && currentBatch.existing_options.event) || []).forEach(o => {
      const lbl = String(o.label || '').trim();
      if (!lbl) return;
      existing.push({ value: `id:${o.id}`, label: lbl });
    });
    return staged.concat(existing);
  }

  function _syncDateSelectsFromRecord(recId, prefix, precSel, granSel) {
    const fresh = _findRecord(recId);
    const fp = (fresh && fresh.payload) || {};
    if (precSel && fp[`${prefix}_precision`]) {
      precSel.value = fp[`${prefix}_precision`];
    }
    if (granSel && fp[`${prefix}_granularity`]) {
      granSel.value = fp[`${prefix}_granularity`];
    }
  }

  function _makeDrawerField(labelText, inputEl) {
    const wrap = _el('div', { className: 'tw-stg-drawer-field' });
    wrap.appendChild(_el('label', null, labelText));
    wrap.appendChild(inputEl);
    return wrap;
  }

  function _makeSelect(options, currentVal, emptyLabel, disabled) {
    const sel = _el('select', { className: 'tw-select', style: 'font-size:12px;', disabled });
    if (emptyLabel !== null && emptyLabel !== undefined) {
      sel.appendChild(_el('option', { value: '' }, emptyLabel));
    }
    let matched = false;
    options.forEach(optVal => {
      const val = typeof optVal === 'object' ? optVal.value : optVal;
      const lbl = typeof optVal === 'object' ? optVal.label : optVal;
      const opt = _el('option', { value: val }, lbl);
      if (String(val) === String(currentVal || '')) {
        opt.selected = true;
        matched = true;
      }
      sel.appendChild(opt);
    });
    if (currentVal && !matched) {
      const custom = _el('option', { value: currentVal }, `${currentVal} (custom)`);
      custom.selected = true;
      sel.appendChild(custom);
    }
    return sel;
  }

  function _buildEventEditDrawer(rec, isCommitted, cardDescArea) {
    const p = rec.payload || {};
    const drawer = _el('div', { className: 'tw-stg-edit-drawer', 'data-drawer-for': rec.id });

    const grid = _el('div', { className: 'tw-stg-drawer-grid' });

    const titleInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', value: p.title || '', disabled: isCommitted });
    titleInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { title: titleInp.value } }));
    titleInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Title', titleInp));

    const startInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'YYYY, YYYY-MM, or YYYY-MM-DD', value: p.start_date || '', disabled: isCommitted });
    const endInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'Optional end date', value: p.end_date || '', disabled: isCommitted });

    const clearEndBtn = _el('button', {
      type: 'button',
      className: 'tw-stg-point-event-btn',
      disabled: isCommitted,
      style: p.end_date ? '' : 'display:none;',
    }, 'Clear end date (point event)');

    const syncClearEndBtn = () => {
      const hasEnd = Boolean((endInp.value || '').trim());
      clearEndBtn.style.display = hasEnd ? '' : 'none';
      const isDup = hasEnd && (endInp.value || '').trim() === (startInp.value || '').trim();
      clearEndBtn.textContent = isDup ? 'Clear duplicate end date (point event)' : 'Clear end date (point event)';
    };

    startInp.addEventListener('input', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { start_date: startInp.value.trim() || null } });
      syncClearEndBtn();
    });
    startInp.addEventListener('change', () => {
      _flushDirtyRecords()
        .then(() => _syncDateSelectsFromRecord(rec.id, 'start_date', startPrecSel, startGranSel))
        .catch(e => _showError(e.message));
    });

    endInp.addEventListener('input', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { end_date: endInp.value.trim() || null } });
      syncClearEndBtn();
    });
    endInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));

    clearEndBtn.addEventListener('click', () => {
      endInp.value = '';
      _mutateLocalRecord(rec.id, {
        payloadUpdates: {
          end_date: null,
          end_date_jdn: null,
          end_date_precision: 'exact',
          end_date_granularity: 'day',
        },
      });
      syncClearEndBtn();
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    const startGranSel = _makeSelect(GRANULARITY_CHOICES, p.start_date_granularity || 'day', null, isCommitted);
    startGranSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { start_date_granularity: startGranSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    const startPrecSel = _makeSelect(PRECISION_CHOICES, p.start_date_precision || 'exact', null, isCommitted);
    startPrecSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { start_date_precision: startPrecSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    const locSel = _makeSelect(_getLocationChoices(), p.location || '', '— No Location —', isCommitted);
    locSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { location: locSel.value || null } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    const endLocSel = _makeSelect(_getLocationChoices(), p.end_location || '', '— No End Location —', isCommitted);
    const approxRouteChk = _el('input', { type: 'checkbox', checked: Boolean(p.is_approximate_route), disabled: isCommitted });

    endLocSel.addEventListener('change', () => {
      const nextEnd = endLocSel.value || null;
      const updates = { end_location: nextEnd };
      if (nextEnd && !approxRouteChk.checked) {
        approxRouteChk.checked = true;
        updates.is_approximate_route = true;
      } else if (!nextEnd && approxRouteChk.checked) {
        approxRouteChk.checked = false;
        updates.is_approximate_route = false;
      }
      _mutateLocalRecord(rec.id, { payloadUpdates: updates });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    approxRouteChk.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { is_approximate_route: Boolean(approxRouteChk.checked) } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    const approxRouteWrap = _el('label', { style: 'display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--text-secondary);cursor:pointer;min-height:30px;' });
    approxRouteWrap.appendChild(approxRouteChk);
    approxRouteWrap.appendChild(_el('span', null, 'Approximate Route'));

    grid.appendChild(_makeDrawerField('Start Date', startInp));
    grid.appendChild(_makeDrawerField('Granularity', startGranSel));
    grid.appendChild(_makeDrawerField('Precision', startPrecSel));
    grid.appendChild(_makeDrawerField('End Date', endInp));

    const startTimeInp = _el('input', {
      type: 'time',
      className: 'tw-input',
      style: 'font-size:12px;',
      value: (p.start_time || '').slice(0, 5),
      disabled: isCommitted,
    });
    startTimeInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { start_time: startTimeInp.value || null } }));
    startTimeInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));

    const endTimeInp = _el('input', {
      type: 'time',
      className: 'tw-input',
      style: 'font-size:12px;',
      value: (p.end_time || '').slice(0, 5),
      disabled: isCommitted,
    });
    endTimeInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { end_time: endTimeInp.value || null } }));
    endTimeInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));

    const dayOrderInp = _el('input', {
      type: 'number',
      step: '1',
      className: 'tw-input',
      style: 'font-size:12px;',
      placeholder: 'Optional sequence #',
      value: p.day_order !== null && p.day_order !== undefined ? String(p.day_order) : '',
      disabled: isCommitted,
    });
    dayOrderInp.addEventListener('input', () => {
      const raw = dayOrderInp.value.trim();
      const parsed = raw === '' ? null : parseInt(raw, 10);
      _mutateLocalRecord(rec.id, { payloadUpdates: { day_order: Number.isNaN(parsed) ? null : parsed } });
    });
    dayOrderInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));

    const eraBandChk = _el('input', { type: 'checkbox', checked: Boolean(p.is_era_band), disabled: isCommitted });
    eraBandChk.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { is_era_band: Boolean(eraBandChk.checked) } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    const eraBandWrap = _el('label', { style: 'display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--text-secondary);cursor:pointer;min-height:30px;' });
    eraBandWrap.appendChild(eraBandChk);
    eraBandWrap.appendChild(_el('span', null, 'Render as shaded era band'));

    grid.appendChild(_makeDrawerField('Start Time', startTimeInp));
    grid.appendChild(_makeDrawerField('End Time', endTimeInp));
    grid.appendChild(_makeDrawerField('Day Order', dayOrderInp));
    grid.appendChild(_makeDrawerField('Timeline Band', eraBandWrap));
    grid.appendChild(_makeDrawerField('Location', locSel));
    grid.appendChild(_makeDrawerField('End Location', endLocSel));
    grid.appendChild(_makeDrawerField('Route', approxRouteWrap));

    const parentOpts = _getEventParentOptions(rec.id, p.title);
    if (parentOpts.length) {
      const curParentVal = p.parent_event_id ? `id:${p.parent_event_id}` : (p.parent_event ? `staged:${p.parent_event}` : '');
      const parentSel = _makeSelect(parentOpts, curParentVal, '— None (Top-level event) —', isCommitted);
      parentSel.addEventListener('change', () => {
        const val = parentSel.value || '';
        const updates = val.startsWith('id:')
          ? { parent_event_id: Number(val.slice(3)), parent_event: null }
          : (val.startsWith('staged:') ? { parent_event: val.slice(7), parent_event_id: null } : { parent_event: null, parent_event_id: null });
        _mutateLocalRecord(rec.id, { payloadUpdates: updates });
        _flushDirtyRecords().catch(e => _showError(e.message));
      });
      grid.appendChild(_makeDrawerField('Parent Event', parentSel));
    }
    drawer.appendChild(grid);
    drawer.appendChild(clearEndBtn);

    // Tagged People (Participants)
    const partsWrap = _el('div', { className: 'tw-stg-drawer-field' });
    partsWrap.appendChild(_el('label', null, 'Tagged People'));
    const chipsRow = _el('div', { className: 'tw-stg-drawer-chips' });
    const renderChips = () => {
      chipsRow.innerHTML = '';
      const curList = Array.isArray((_findRecord(rec.id)?.payload || {}).participants)
        ? (_findRecord(rec.id).payload.participants)
        : [];
      curList.forEach((pt, idx) => {
        const ptName = typeof pt === 'object' ? (pt && pt.name) : pt;
        const ptRole = typeof pt === 'object' ? (pt && pt.role) : '';
        if (!ptName) return;
        const chip = _el('span', { className: 'tw-stg-drawer-chip' });
        chip.appendChild(_el('span', null, ptRole ? `${ptName} (${ptRole})` : ptName));
        if (!isCommitted) {
          const rmBtn = _el('button', { type: 'button', title: 'Remove person' }, '×');
          rmBtn.addEventListener('click', () => {
            const next = curList.slice();
            next.splice(idx, 1);
            _mutateLocalRecord(rec.id, { payloadUpdates: { participants: next } });
            renderChips();
            _flushDirtyRecords().catch(e => _showError(e.message));
          });
          chip.appendChild(rmBtn);
        }
        chipsRow.appendChild(chip);
      });
    };
    renderChips();
    partsWrap.appendChild(chipsRow);
    if (!isCommitted) {
      const addRow = _el('div', { style: 'display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;' });
      const peopleSel = _makeSelect(_getPeopleChoices(), '', '— Add Person —', false);
      peopleSel.style.maxWidth = '200px';
      const roleInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:11.5px;max-width:140px;', placeholder: 'Optional role' });
      const addBtn = _el('button', { type: 'button', className: 'tw-btn tw-btn-soft', style: 'font-size:11px;padding:3px 8px;' }, '+ Tag');
      addBtn.addEventListener('click', () => {
        const pname = (peopleSel.value || '').trim();
        if (!pname) return;
        const curList = Array.isArray((_findRecord(rec.id)?.payload || {}).participants)
          ? (_findRecord(rec.id).payload.participants).slice()
          : [];
        if (!curList.some(pt => ((typeof pt === 'object' ? pt.name : pt) || '').toLowerCase() === pname.toLowerCase())) {
          curList.push({ name: pname, role: roleInp.value.trim() || null });
          _mutateLocalRecord(rec.id, { payloadUpdates: { participants: curList } });
          renderChips();
          _flushDirtyRecords().catch(e => _showError(e.message));
        }
        peopleSel.value = '';
        roleInp.value = '';
      });
      addRow.appendChild(peopleSel);
      addRow.appendChild(roleInp);
      addRow.appendChild(addBtn);
      partsWrap.appendChild(addRow);
    }
    drawer.appendChild(partsWrap);

    const descInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Event description...' });
    descInp.value = p.description || '';
    descInp.addEventListener('input', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { description: descInp.value } });
      if (cardDescArea) cardDescArea.value = descInp.value;
    });
    descInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    drawer.appendChild(_makeDrawerField('Description', descInp));

    const notesInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Sourced notes attached on commit...' });
    notesInp.value = p.notes || '';
    notesInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { notes: notesInp.value || null } }));
    notesInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    drawer.appendChild(_makeDrawerField('Sourced Notes', notesInp));

    let drawerSnippets = Array.isArray(p.quote_snippets) ? p.quote_snippets.slice() : [];
    if (!drawerSnippets.length && rec.verbatim_quote) {
      drawerSnippets = [rec.verbatim_quote];
    }
    if (drawerSnippets.length) {
      const snipField = _el('div', { className: 'tw-stg-drawer-field' });
      snipField.appendChild(_el('label', null, 'Quote Snippets (Attach to Event)'));
      const snipList = _el('div', { style: 'display:flex;flex-direction:column;gap:4px;' });
      drawerSnippets.forEach((snipText, idx) => {
        const curRec = _findRecord(rec.id) || rec;
        const curPl = curRec.payload || {};
        const curAtts = Array.isArray(curPl.quote_snippet_attachments) && curPl.quote_snippet_attachments.length === drawerSnippets.length
          ? curPl.quote_snippet_attachments
          : drawerSnippets.map(() => true);
        const rowLbl = _el('label', { style: 'display:flex;align-items:flex-start;gap:6px;font-size:11.5px;color:var(--text-secondary);cursor:pointer;padding:4px 6px;border:1px solid var(--border-subtle);border-radius:6px;background:var(--bg-subtle);' });
        const sChk = _el('input', { type: 'checkbox', checked: Boolean(curAtts[idx]), disabled: isCommitted });
        sChk.style.accentColor = 'var(--accent)';
        sChk.style.marginTop = '2px';
        sChk.addEventListener('change', async () => {
          const latest = _findRecord(rec.id) || rec;
          const lPl = latest.payload || {};
          const nextAtts = Array.isArray(lPl.quote_snippet_attachments) && lPl.quote_snippet_attachments.length === drawerSnippets.length
            ? lPl.quote_snippet_attachments.slice()
            : drawerSnippets.map(() => true);
          nextAtts[idx] = sChk.checked;
          try {
            await _patchRecord(rec.id, {
              payload: Object.assign({}, lPl, {
                quote_snippets: drawerSnippets,
                quote_snippet_attachments: nextAtts,
              }),
            });
            _renderBatchReview();
          } catch (err) {
            sChk.checked = !sChk.checked;
            _showError(err.message);
          }
        });
        rowLbl.appendChild(sChk);
        rowLbl.appendChild(_el('span', null, snipText));
        snipList.appendChild(rowLbl);
      });
      snipField.appendChild(snipList);
      drawer.appendChild(snipField);
    }

    return drawer;
  }

  function _buildPersonEditDrawer(rec, isCommitted) {
    const p = rec.payload || {};
    const drawer = _el('div', { className: 'tw-stg-edit-drawer', 'data-drawer-for': rec.id });
    const grid = _el('div', { className: 'tw-stg-drawer-grid' });

    const nameInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', value: p.name || '', disabled: isCommitted });
    nameInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { name: nameInp.value } }));
    nameInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Name', nameInp));

    const genderSel = _makeSelect(GENDER_OPTIONS, p.gender || 'unknown', null, isCommitted);
    genderSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { gender: genderSel.value || 'unknown' } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    grid.appendChild(_makeDrawerField('Gender', genderSel));

    const burialInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'Cemetery / burial site', value: p.burial_location || '', disabled: isCommitted });
    burialInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { burial_location: burialInp.value.trim() || null } }));
    burialInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Burial Location', burialInp));

    const wikiInp = _el('input', { type: 'url', className: 'tw-input', style: 'font-size:12px;', placeholder: 'https://en.wikipedia.org/wiki/...', value: p.wikipedia_url || '', disabled: isCommitted });
    wikiInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { wikipedia_url: wikiInp.value.trim() || null } }));
    wikiInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Wikipedia URL', wikiInp));

    const bDateInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'YYYY or YYYY-MM-DD', value: p.birth_date || '', disabled: isCommitted });
    const bPrecSel = _makeSelect(PRECISION_CHOICES, p.birth_date_precision || 'exact', null, isCommitted);
    const bGranSel = _makeSelect(GRANULARITY_CHOICES, p.birth_date_granularity || 'day', null, isCommitted);
    bDateInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { birth_date: bDateInp.value.trim() || null } }));
    bDateInp.addEventListener('change', () => {
      _flushDirtyRecords()
        .then(() => _syncDateSelectsFromRecord(rec.id, 'birth_date', bPrecSel, bGranSel))
        .catch(e => _showError(e.message));
    });
    bPrecSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { birth_date_precision: bPrecSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    bGranSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { birth_date_granularity: bGranSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    const dDateInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'YYYY or YYYY-MM-DD', value: p.death_date || '', disabled: isCommitted });
    const dPrecSel = _makeSelect(PRECISION_CHOICES, p.death_date_precision || 'exact', null, isCommitted);
    const dGranSel = _makeSelect(GRANULARITY_CHOICES, p.death_date_granularity || 'day', null, isCommitted);
    dDateInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { death_date: dDateInp.value.trim() || null } }));
    dDateInp.addEventListener('change', () => {
      _flushDirtyRecords()
        .then(() => _syncDateSelectsFromRecord(rec.id, 'death_date', dPrecSel, dGranSel))
        .catch(e => _showError(e.message));
    });
    dPrecSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { death_date_precision: dPrecSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    dGranSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { death_date_granularity: dGranSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    grid.appendChild(_makeDrawerField('Birth Date', bDateInp));
    grid.appendChild(_makeDrawerField('Birth Precision', bPrecSel));
    grid.appendChild(_makeDrawerField('Birth Granularity', bGranSel));
    grid.appendChild(_makeDrawerField('Death Date', dDateInp));
    grid.appendChild(_makeDrawerField('Death Precision', dPrecSel));
    grid.appendChild(_makeDrawerField('Death Granularity', dGranSel));
    drawer.appendChild(grid);

    // Aliases with alias_type support
    const aliasesWrap = _el('div', { className: 'tw-stg-drawer-field' });
    aliasesWrap.appendChild(_el('label', null, 'Aliases & Epithets'));
    const aliasChips = _el('div', { className: 'tw-stg-drawer-chips' });
    const _aliasTypeLabel = (t) => (ALIAS_TYPE_OPTIONS.find(o => o.value === t) || {}).label || t;
    const renderAliasChips = () => {
      aliasChips.innerHTML = '';
      const curList = Array.isArray((_findRecord(rec.id)?.payload || {}).aliases)
        ? (_findRecord(rec.id).payload.aliases)
        : [];
      curList.forEach((al, idx) => {
        const alName = typeof al === 'object' ? (al && (al.name || al.alias || al.value)) : al;
        const alType = typeof al === 'object' ? ((al && al.alias_type) || (al && al.is_moniker ? 'nickname' : 'other')) : 'other';
        if (!alName) return;
        const chip = _el('span', { className: 'tw-stg-drawer-chip' });
        chip.appendChild(_el('span', null, alType && alType !== 'other' ? `${alName} (${_aliasTypeLabel(alType)})` : alName));
        if (!isCommitted) {
          const rmBtn = _el('button', { type: 'button', title: 'Remove alias' }, '×');
          rmBtn.addEventListener('click', () => {
            const next = curList.slice();
            next.splice(idx, 1);
            _mutateLocalRecord(rec.id, { payloadUpdates: { aliases: next } });
            renderAliasChips();
            _flushDirtyRecords().catch(e => _showError(e.message));
          });
          chip.appendChild(rmBtn);
        }
        aliasChips.appendChild(chip);
      });
    };
    renderAliasChips();
    aliasesWrap.appendChild(aliasChips);
    if (!isCommitted) {
      const addAliasRow = _el('div', { style: 'display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;' });
      const newAliasInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:11.5px;max-width:190px;', placeholder: 'Add alias or epithet...' });
      const aliasTypeSel = _makeSelect(ALIAS_TYPE_OPTIONS, 'other', null, false);
      aliasTypeSel.style.maxWidth = '160px';
      const addAliasBtn = _el('button', { type: 'button', className: 'tw-btn tw-btn-soft', style: 'font-size:11px;padding:3px 8px;' }, '+ Alias');
      addAliasBtn.addEventListener('click', () => {
        const nm = newAliasInp.value.trim();
        if (!nm) return;
        const curList = Array.isArray((_findRecord(rec.id)?.payload || {}).aliases)
          ? (_findRecord(rec.id).payload.aliases).slice()
          : [];
        if (!curList.some(a => ((typeof a === 'object' ? (a.name || a.alias || a.value) : a) || '').toLowerCase() === nm.toLowerCase())) {
          const atype = aliasTypeSel.value || 'other';
          const entry = atype === 'nickname'
            ? { name: nm, alias_type: atype, is_moniker: true }
            : { name: nm, alias_type: atype };
          curList.push(entry);
          _mutateLocalRecord(rec.id, { payloadUpdates: { aliases: curList } });
          renderAliasChips();
          _flushDirtyRecords().catch(e => _showError(e.message));
        }
        newAliasInp.value = '';
      });
      addAliasRow.appendChild(newAliasInp);
      addAliasRow.appendChild(aliasTypeSel);
      addAliasRow.appendChild(addAliasBtn);
      aliasesWrap.appendChild(addAliasRow);
    }
    drawer.appendChild(aliasesWrap);

    const trackLbl = _el('label', { style: 'display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:var(--text-secondary);cursor:pointer;' });
    const trackChk = _el('input', { type: 'checkbox', checked: rec.track_as_record !== false, disabled: isCommitted });
    trackChk.style.accentColor = 'var(--accent)';
    trackChk.addEventListener('change', async () => {
      try {
        await _patchRecord(rec.id, { track_as_record: trackChk.checked });
        _renderBatchReview();
      } catch (err) {
        trackChk.checked = !trackChk.checked;
        _showError(err.message);
      }
    });
    trackLbl.appendChild(trackChk);
    trackLbl.appendChild(_el('span', null, 'Track as canonical Person record (uncheck for Text / Notes Only)'));
    drawer.appendChild(trackLbl);

    const descInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Biographical description...' });
    descInp.value = p.description || '';
    descInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { description: descInp.value || null } }));
    descInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    drawer.appendChild(_makeDrawerField('Description', descInp));

    const notesInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Sourced notes attached on commit...' });
    notesInp.value = p.notes || '';
    notesInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { notes: notesInp.value || null } }));
    notesInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    drawer.appendChild(_makeDrawerField('Sourced Notes', notesInp));

    let drawerSnippets = Array.isArray(p.quote_snippets) ? p.quote_snippets.slice() : [];
    if (!drawerSnippets.length && rec.verbatim_quote) {
      drawerSnippets = [rec.verbatim_quote];
    }
    if (drawerSnippets.length) {
      const snipField = _el('div', { className: 'tw-stg-drawer-field' });
      snipField.appendChild(_el('label', null, 'Quote Snippets (Attach to Event)'));
      const snipList = _el('div', { style: 'display:flex;flex-direction:column;gap:4px;' });
      drawerSnippets.forEach((snipText, idx) => {
        const curRec = _findRecord(rec.id) || rec;
        const curPl = curRec.payload || {};
        const curAtts = Array.isArray(curPl.quote_snippet_attachments) && curPl.quote_snippet_attachments.length === drawerSnippets.length
          ? curPl.quote_snippet_attachments
          : drawerSnippets.map(() => true);
        const rowLbl = _el('label', { style: 'display:flex;align-items:flex-start;gap:6px;font-size:11.5px;color:var(--text-secondary);cursor:pointer;padding:4px 6px;border:1px solid var(--border-subtle);border-radius:6px;background:var(--bg-subtle);' });
        const sChk = _el('input', { type: 'checkbox', checked: Boolean(curAtts[idx]), disabled: isCommitted });
        sChk.style.accentColor = 'var(--accent)';
        sChk.style.marginTop = '2px';
        sChk.addEventListener('change', async () => {
          const latest = _findRecord(rec.id) || rec;
          const lPl = latest.payload || {};
          const nextAtts = Array.isArray(lPl.quote_snippet_attachments) && lPl.quote_snippet_attachments.length === drawerSnippets.length
            ? lPl.quote_snippet_attachments.slice()
            : drawerSnippets.map(() => true);
          nextAtts[idx] = sChk.checked;
          try {
            await _patchRecord(rec.id, {
              payload: Object.assign({}, lPl, {
                quote_snippets: drawerSnippets,
                quote_snippet_attachments: nextAtts,
              }),
            });
            _renderBatchReview();
          } catch (err) {
            sChk.checked = !sChk.checked;
            _showError(err.message);
          }
        });
        rowLbl.appendChild(sChk);
        rowLbl.appendChild(_el('span', null, snipText));
        snipList.appendChild(rowLbl);
      });
      snipField.appendChild(snipList);
      drawer.appendChild(snipField);
    }

    return drawer;
  }

  function _buildLocationEditDrawer(rec, isCommitted) {
    const p = rec.payload || {};
    const drawer = _el('div', { className: 'tw-stg-edit-drawer', 'data-drawer-for': rec.id });
    const grid = _el('div', { className: 'tw-stg-drawer-grid' });

    const nameInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', value: p.name || '', disabled: isCommitted });
    nameInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { name: nameInp.value } }));
    nameInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Name', nameInp));

    const parentSel = _makeSelect(_getLocationChoices(p.name), p.parent_location || '', '— No Parent Location —', isCommitted);
    parentSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { parent_location: parentSel.value || null } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    grid.appendChild(_makeDrawerField('Parent Location', parentSel));

    const typeInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'e.g., city, building, region', value: p.location_type || '', disabled: isCommitted });
    typeInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { location_type: typeInp.value.trim() || null } }));
    typeInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Location Type', typeInp));

    const coordsInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'lat, lng (optional)', value: p.coordinates || '', disabled: isCommitted });
    coordsInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { coordinates: coordsInp.value.trim() || null } }));
    coordsInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Coordinates', coordsInp));

    const estDateInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'YYYY or YYYY-MM-DD', value: p.established_date || '', disabled: isCommitted });
    const estPrecSel = _makeSelect(PRECISION_CHOICES, p.established_date_precision || 'exact', null, isCommitted);
    const estGranSel = _makeSelect(GRANULARITY_CHOICES, p.established_date_granularity || 'day', null, isCommitted);
    estDateInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { established_date: estDateInp.value.trim() || null } }));
    estDateInp.addEventListener('change', () => {
      _flushDirtyRecords()
        .then(() => _syncDateSelectsFromRecord(rec.id, 'established_date', estPrecSel, estGranSel))
        .catch(e => _showError(e.message));
    });
    estPrecSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { established_date_precision: estPrecSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    estGranSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { established_date_granularity: estGranSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    const ceasedDateInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'YYYY or YYYY-MM-DD', value: p.ceased_date || '', disabled: isCommitted });
    const ceasedPrecSel = _makeSelect(PRECISION_CHOICES, p.ceased_date_precision || 'exact', null, isCommitted);
    const ceasedGranSel = _makeSelect(GRANULARITY_CHOICES, p.ceased_date_granularity || 'day', null, isCommitted);
    ceasedDateInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { ceased_date: ceasedDateInp.value.trim() || null } }));
    ceasedDateInp.addEventListener('change', () => {
      _flushDirtyRecords()
        .then(() => _syncDateSelectsFromRecord(rec.id, 'ceased_date', ceasedPrecSel, ceasedGranSel))
        .catch(e => _showError(e.message));
    });
    ceasedPrecSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { ceased_date_precision: ceasedPrecSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    ceasedGranSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { ceased_date_granularity: ceasedGranSel.value } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });

    grid.appendChild(_makeDrawerField('Established Date', estDateInp));
    grid.appendChild(_makeDrawerField('Est. Precision', estPrecSel));
    grid.appendChild(_makeDrawerField('Est. Granularity', estGranSel));
    grid.appendChild(_makeDrawerField('Ceased Date', ceasedDateInp));
    grid.appendChild(_makeDrawerField('Ceased Precision', ceasedPrecSel));
    grid.appendChild(_makeDrawerField('Ceased Granularity', ceasedGranSel));

    drawer.appendChild(grid);

    const descInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Location description...' });
    descInp.value = p.description || '';
    descInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { description: descInp.value || null } }));
    descInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    drawer.appendChild(_makeDrawerField('Description', descInp));

    const notesInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Sourced notes attached on commit...' });
    notesInp.value = p.notes || '';
    notesInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { notes: notesInp.value || null } }));
    notesInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    drawer.appendChild(_makeDrawerField('Sourced Notes', notesInp));

    let drawerSnippets = Array.isArray(p.quote_snippets) ? p.quote_snippets.slice() : [];
    if (!drawerSnippets.length && rec.verbatim_quote) {
      drawerSnippets = [rec.verbatim_quote];
    }
    if (drawerSnippets.length) {
      const snipField = _el('div', { className: 'tw-stg-drawer-field' });
      snipField.appendChild(_el('label', null, 'Quote Snippets (Attach to Event)'));
      const snipList = _el('div', { style: 'display:flex;flex-direction:column;gap:4px;' });
      drawerSnippets.forEach((snipText, idx) => {
        const curRec = _findRecord(rec.id) || rec;
        const curPl = curRec.payload || {};
        const curAtts = Array.isArray(curPl.quote_snippet_attachments) && curPl.quote_snippet_attachments.length === drawerSnippets.length
          ? curPl.quote_snippet_attachments
          : drawerSnippets.map(() => true);
        const rowLbl = _el('label', { style: 'display:flex;align-items:flex-start;gap:6px;font-size:11.5px;color:var(--text-secondary);cursor:pointer;padding:4px 6px;border:1px solid var(--border-subtle);border-radius:6px;background:var(--bg-subtle);' });
        const sChk = _el('input', { type: 'checkbox', checked: Boolean(curAtts[idx]), disabled: isCommitted });
        sChk.style.accentColor = 'var(--accent)';
        sChk.style.marginTop = '2px';
        sChk.addEventListener('change', async () => {
          const latest = _findRecord(rec.id) || rec;
          const lPl = latest.payload || {};
          const nextAtts = Array.isArray(lPl.quote_snippet_attachments) && lPl.quote_snippet_attachments.length === drawerSnippets.length
            ? lPl.quote_snippet_attachments.slice()
            : drawerSnippets.map(() => true);
          nextAtts[idx] = sChk.checked;
          try {
            await _patchRecord(rec.id, {
              payload: Object.assign({}, lPl, {
                quote_snippets: drawerSnippets,
                quote_snippet_attachments: nextAtts,
              }),
            });
            _renderBatchReview();
          } catch (err) {
            sChk.checked = !sChk.checked;
            _showError(err.message);
          }
        });
        rowLbl.appendChild(sChk);
        rowLbl.appendChild(_el('span', null, snipText));
        snipList.appendChild(rowLbl);
      });
      snipField.appendChild(snipList);
      drawer.appendChild(snipField);
    }

    return drawer;
  }

  function _buildDisputeEditDrawer(rec, isCommitted) {
    const p = rec.payload || {};
    const drawer = _el('div', { className: 'tw-stg-edit-drawer', 'data-drawer-for': rec.id });
    drawer.appendChild(_el('div', { className: 'tw-stg-drawer-hint' }, 'Disputed Fact: record a competing or alternative value/claim for a field or contested question rather than a standalone event.'));
    const grid = _el('div', { className: 'tw-stg-drawer-grid' });

    const fieldSel = _makeSelect(DISPUTE_FIELD_OPTIONS, p.field_name || 'claim', null, isCommitted);
    fieldSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { field_name: fieldSel.value || 'claim' } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    grid.appendChild(_makeDrawerField('Disputed Field', fieldSel));

    const claimLblInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'e.g. Who fired first?', value: p.claim_label || '', disabled: isCommitted });
    claimLblInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { claim_label: claimLblInp.value.trim() || null } }));
    claimLblInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Claim Label', claimLblInp));
    drawer.appendChild(grid);

    const altInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Alternative / competing claim value *' });
    altInp.value = p.alternative_value || '';
    altInp.addEventListener('input', () => {
      if (altInp.value.trim()) {
        _mutateLocalRecord(rec.id, { payloadUpdates: { alternative_value: altInp.value } });
      }
    });
    altInp.addEventListener('change', () => {
      if (!altInp.value.trim()) {
        _showWarning('Alternative value cannot be empty for a Disputed Fact.');
        altInp.value = (_findRecord(rec.id)?.payload || {}).alternative_value || '';
        return;
      }
      _mutateLocalRecord(rec.id, { payloadUpdates: { alternative_value: altInp.value.trim() } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    drawer.appendChild(_makeDrawerField('Alternative Value', altInp));

    const notesInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Historiographical context or comparison notes...' });
    notesInp.value = p.notes || '';
    notesInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { notes: notesInp.value.trim() || null } }));
    notesInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    drawer.appendChild(_makeDrawerField('Historiographical Notes', notesInp));

    return drawer;
  }

  function _buildSourcedNoteEditDrawer(rec, isCommitted) {
    const p = rec.payload || {};
    const drawer = _el('div', { className: 'tw-stg-edit-drawer', 'data-drawer-for': rec.id });
    drawer.appendChild(_el('div', { className: 'tw-stg-drawer-hint' }, 'Sourced Note: attach a verbatim quote, fact, or analysis note to a person, location, or event.'));
    const grid = _el('div', { className: 'tw-stg-drawer-grid' });

    const typeSel = _makeSelect(NOTE_TYPE_OPTIONS, p.note_type || 'fact', null, isCommitted);
    typeSel.addEventListener('change', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { note_type: typeSel.value || 'fact' } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    grid.appendChild(_makeDrawerField('Note Type', typeSel));

    const labelInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'e.g. Occupation, Eyewitness Account', value: p.label || '', disabled: isCommitted });
    labelInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { label: labelInp.value.trim() || null } }));
    labelInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Topic / Label', labelInp));

    const dateCtxInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'e.g. 1881, Oct 1881', value: p.date_context || '', disabled: isCommitted });
    dateCtxInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { payloadUpdates: { date_context: dateCtxInp.value.trim() || null } }));
    dateCtxInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    grid.appendChild(_makeDrawerField('Date Context', dateCtxInp));
    drawer.appendChild(grid);

    const textInp = _el('textarea', { className: 'tw-input', rows: 2, style: 'font-size:12px;', disabled: isCommitted, placeholder: 'Fact, quote, or analysis text *' });
    textInp.value = p.text || '';
    textInp.addEventListener('input', () => {
      if (textInp.value.trim()) {
        _mutateLocalRecord(rec.id, { payloadUpdates: { text: textInp.value } });
      }
    });
    textInp.addEventListener('change', () => {
      if (!textInp.value.trim() && !(rec.verbatim_quote || '').trim()) {
        _showWarning('Note text cannot be empty.');
        textInp.value = (_findRecord(rec.id)?.payload || {}).text || '';
        return;
      }
      _mutateLocalRecord(rec.id, { payloadUpdates: { text: textInp.value.trim() } });
      _flushDirtyRecords().catch(e => _showError(e.message));
    });
    drawer.appendChild(_makeDrawerField('Note / Quote Text', textInp));

    const revNotesInp = _el('input', { type: 'text', className: 'tw-input', style: 'font-size:12px;', placeholder: 'Optional staging review note...', value: rec.reviewer_notes || '', disabled: isCommitted });
    revNotesInp.addEventListener('input', () => _mutateLocalRecord(rec.id, { recordUpdates: { reviewer_notes: revNotesInp.value } }));
    revNotesInp.addEventListener('change', () => _flushDirtyRecords().catch(e => _showError(e.message)));
    drawer.appendChild(_makeDrawerField('Reviewer Notes (Staging)', revNotesInp));

    return drawer;
  }

  function _buildInlineEditDrawer(rec, isCommitted, cardDescArea) {
    if (rec.record_type === 'event') return _buildEventEditDrawer(rec, isCommitted, cardDescArea);
    if (rec.record_type === 'person') return _buildPersonEditDrawer(rec, isCommitted);
    if (rec.record_type === 'location') return _buildLocationEditDrawer(rec, isCommitted);
    if (rec.record_type === 'dispute') return _buildDisputeEditDrawer(rec, isCommitted);
    if (rec.record_type === 'sourced_note') return _buildSourcedNoteEditDrawer(rec, isCommitted);
    return null;
  }

  function _buildDerivationRow(rec, isBatchCommitted) {
    const isCommitted = isBatchCommitted || rec.review_status === 'committed';
    const isChecked = rec.review_status === 'approved' || rec.review_status === 'committed';
    const row = _el('div', {
      className: `tw-stg-derivation-row${rec.review_status === 'rejected' ? ' is-rejected' : ''}`,
      'data-rec-id': rec.id,
    });

    // Left: checkbox + type chip + label + detail
    const left = _el('div', { className: 'tw-stg-deriv-main' });
    const chk = _el('input', {
      type: 'checkbox',
      className: 'm-stg-deriv-check',
      checked: isChecked,
      disabled: isCommitted,
      title: isCommitted ? 'Locked (Committed)' : 'Include this derivation in commit',
    });
    chk.style.accentColor = 'var(--accent)';
    chk.addEventListener('change', async () => {
      if (!chk.checked && rec.record_type === 'location') {
        const locName = (rec.payload && rec.payload.name) || 'this location';
        const conflicts = _findCheckedEventsUsingLocation(locName);
        if (conflicts.length) {
          chk.checked = true;
          _showWarning(`Cannot remove ${locName} as a location while it is used in ${conflicts.join(', ')}.`);
          return;
        }
      }
      try {
        await _patchRecord(rec.id, { review_status: chk.checked ? 'approved' : 'rejected' });
        _renderBatchReview();
      } catch (err) {
        chk.checked = !chk.checked;
        _showError(err.message);
      }
    });
    left.appendChild(chk);

    const typeChip = _el('span', {
      className: 'tw-chip',
      style: 'text-transform:uppercase;font-size:10px;font-weight:700;flex-shrink:0;',
    }, rec.record_type.replace('_', ' '));
    left.appendChild(typeChip);

    const textCol = _el('div', { style: 'min-width:0;flex:1;' });
    const titleRow = _el('div', { style: 'display:flex;align-items:center;gap:6px;flex-wrap:wrap;' });
    titleRow.appendChild(_el('strong', { className: 'm-stg-primary-label', style: 'font-size:12.5px;color:var(--text-primary);' }, _derivationPrimaryLabel(rec)));

    if (rec.is_inferred) {
      titleRow.appendChild(_el('span', { className: 'tw-stg-inferred-badge' }, 'Inferred'));
    }
    if (rec.review_status === 'committed') {
      titleRow.appendChild(_el('span', { className: 'tw-chip', style: 'background:var(--accent-soft);color:var(--accent-text);border-color:transparent;font-size:10px;' }, 'Committed'));
    }

    textCol.appendChild(titleRow);
    const detail = _derivationDetailText(rec);
    textCol.appendChild(_el('div', {
      className: 'm-stg-detail-text',
      style: detail ? 'font-size:11.5px;color:var(--text-secondary);margin-top:2px;line-height:1.4;' : 'font-size:11.5px;color:var(--text-secondary);margin-top:2px;line-height:1.4;display:none;',
    }, detail || ''));

    // Optional AI Semantic Review note
    const rmeta = rec.reconcile_meta || {};
    if (rmeta.action) {
      const aiNote = _el('div', { className: 'tw-stg-ai-hint' });
      const labelTxt = rmeta.target_label ? `${rmeta.action.replace(/_/g, ' ')} -> ${rmeta.target_label}` : rmeta.action.replace(/_/g, ' ');
      aiNote.appendChild(_el('strong', null, `AI: ${labelTxt}`));
      if (rmeta.reason) {
        aiNote.appendChild(document.createTextNode(` — ${rmeta.reason}`));
      }
      textCol.appendChild(aiNote);
    }

    left.appendChild(textCol);
    row.appendChild(left);

    // Right: track_as_record pill + Match badge / override
    const right = _el('div', { className: 'tw-stg-deriv-controls' });

    const isTextOnly = (rec.record_type === 'person' || rec.record_type === 'location') && rec.track_as_record === false;

    if (rec.record_type === 'person' || rec.record_type === 'location') {
      const tracked = rec.track_as_record !== false;
      const trackBtn = _el('button', {
        type: 'button',
        className: `tw-stg-track-pill ${tracked ? 'is-tracked' : 'is-text-only'}`,
        disabled: isCommitted,
        title: isCommitted
          ? 'Locked (Committed)'
          : (tracked
            ? 'Tracked as a standalone entity record. Click to keep in text/notes only.'
            : 'Kept in event/note text only (no standalone record). Click to track as standalone entity.'),
      }, tracked ? 'Track as Record' : 'Text / Notes Only');
      trackBtn.addEventListener('click', async () => {
        if (tracked && rec.record_type === 'location') {
          const locName = (rec.payload && rec.payload.name) || 'this location';
          const conflicts = _findCheckedEventsUsingLocation(locName);
          if (conflicts.length) {
            _showWarning(`Cannot remove ${locName} as a location while it is used in ${conflicts.join(', ')}.`);
            return;
          }
        }
        try {
          await _patchRecord(rec.id, { track_as_record: !tracked });
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
      right.appendChild(trackBtn);
    }

    if (rec.record_type === 'relationship') {
      const isRelMode = rec.track_as_record !== false;
      const fromName = (rec.payload && rec.payload.from_person) || 'person';
      if (!isRelMode) {
        right.appendChild(_el('span', {
          className: 'tw-stg-match-badge tw-stg-match-badge--muted',
          title: `Saves a SourcedNote on ${fromName} (from_person) instead of creating a PersonRelationship edge`,
        }, `Saves SourcedNote on ${fromName}`));
      }
      const modeGroup = _el('div', { className: 'tw-stg-rel-mode-group', role: 'group', 'aria-label': 'Relationship mode' });
      const relBtn = _el('button', {
        type: 'button',
        className: `tw-stg-rel-mode-btn${isRelMode ? ' is-active' : ''}`,
        disabled: isCommitted,
        title: isCommitted ? 'Locked (Committed)' : 'Create a canonical PersonRelationship edge between both people',
      }, 'Relationship');
      const noteBtn = _el('button', {
        type: 'button',
        className: `tw-stg-rel-mode-btn${!isRelMode ? ' is-note-active' : ''}`,
        disabled: isCommitted,
        title: isCommitted ? 'Locked (Committed)' : `Save a SourcedNote on ${fromName} (from_person) instead of creating a PersonRelationship edge`,
      }, 'Note Only');
      relBtn.addEventListener('click', async () => {
        if (isRelMode || isCommitted) return;
        try {
          await _patchRecord(rec.id, { track_as_record: true });
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
      noteBtn.addEventListener('click', async () => {
        if (!isRelMode || isCommitted) return;
        try {
          await _patchRecord(rec.id, { track_as_record: false });
          _renderBatchReview();
        } catch (err) {
          _showError(err.message);
        }
      });
      modeGroup.appendChild(relBtn);
      modeGroup.appendChild(noteBtn);
      right.appendChild(modeGroup);
    }

    _buildMatchControls(rec, right, isCommitted, isTextOnly);

    let drawerHost = null;
    if (['person', 'location', 'dispute', 'sourced_note'].includes(rec.record_type)) {
      const isOpen = openDrawerIds.has(Number(rec.id));
      const editToggle = _el('button', {
        type: 'button',
        className: 'tw-stg-edit-toggle',
        'aria-expanded': isOpen ? 'true' : 'false',
        title: 'Expand or collapse full-field edit drawer',
      }, isOpen ? 'Hide Fields' : 'Edit Fields');
      drawerHost = _el('div', { style: 'width:100%;' });
      if (isOpen) {
        const dEl = _buildInlineEditDrawer(rec, isCommitted);
        if (dEl) drawerHost.appendChild(dEl);
      }
      editToggle.addEventListener('click', () => {
        const rid = Number(rec.id);
        const nowOpen = !openDrawerIds.has(rid);
        if (nowOpen) {
          openDrawerIds.add(rid);
          drawerHost.innerHTML = '';
          const dEl = _buildInlineEditDrawer(_findRecord(rid) || rec, isCommitted);
          if (dEl) drawerHost.appendChild(dEl);
        } else {
          openDrawerIds.delete(rid);
          drawerHost.innerHTML = '';
        }
        editToggle.setAttribute('aria-expanded', nowOpen ? 'true' : 'false');
        editToggle.textContent = nowOpen ? 'Hide Fields' : 'Edit Fields';
      });
      right.appendChild(editToggle);
    }

    row.appendChild(right);
    if (drawerHost) row.appendChild(drawerHost);
    return row;
  }

  function _nestedChildTargetBadgeInfo(childRec, parentRec, parentIgnored, passageExts) {
    const isDispute = childRec.record_type === 'dispute';
    if (parentIgnored) {
      return {
        text: isDispute ? 'Parent ignored — dispute disabled' : 'Parent ignored — note disabled',
        tone: 'muted',
      };
    }
    if (!parentRec) {
      return {
        text: childRec.nested_target_label || (isDispute ? 'Disputes passage item' : 'Passage note'),
        tone: isDispute ? 'dispute' : 'note',
      };
    }
    const pl = parentRec.payload || {};
    if (parentRec.record_type === 'relationship') {
      const fromP = pl.from_person || 'Person';
      const toP = pl.to_person || 'Person';
      const relType = pl.relationship_type || 'associate';
      if (parentRec.track_as_record !== false) {
        return {
          text: `${isDispute ? 'Disputes' : 'Note on'} relationship: ${fromP} —[${relType}]→ ${toP}`,
          tone: isDispute ? 'dispute' : 'note',
        };
      }
      return {
        text: isDispute ? `Disputes note on ${fromP}` : `Note on ${fromP}`,
        tone: isDispute ? 'dispute' : 'note',
      };
    }
    if (parentRec.record_type === 'sourced_note') {
      const tname = (pl.target_name && pl.target_name !== '?') ? pl.target_name : '';
      return {
        text: tname ? `Disputes note on ${tname}` : 'Disputes passage note',
        tone: 'dispute',
      };
    }
    if (parentRec.record_type === 'event') {
      const etitle = pl.title || 'Event';
      return {
        text: isDispute ? `Disputes event: ${etitle}` : `Note on event: ${etitle}`,
        tone: isDispute ? 'dispute' : 'note',
      };
    }
    if (parentRec.record_type === 'person' || parentRec.record_type === 'location') {
      const ename = pl.name || parentRec.record_type;
      if (parentRec.track_as_record !== false) {
        return {
          text: isDispute ? `Disputes ${ename}` : `Note on ${ename}`,
          tone: isDispute ? 'dispute' : 'note',
        };
      }
      const activeEv = (passageExts || []).find(
        e => e.record_type === 'event' && (e.review_status === 'approved' || e.review_status === 'committed')
      );
      if (activeEv) {
        const evTitle = (activeEv.payload && activeEv.payload.title) || 'Passage Event';
        return { text: `Attaches to passage event: ${evTitle}`, tone: 'fallback' };
      }
      return { text: 'Skipped — no tracked target in passage', tone: 'muted' };
    }
    return {
      text: childRec.nested_target_label || (isDispute ? 'Disputes passage item' : 'Passage note'),
      tone: isDispute ? 'dispute' : 'note',
    };
  }

  function _buildNestedChildRow(childRec, parentRec, isBatchCommitted, nestedByParentId, passageExts) {
    const parentIgnored = parentRec.review_status !== 'approved' && parentRec.review_status !== 'committed';
    const isCommitted = isBatchCommitted || childRec.review_status === 'committed';
    const isChecked = !parentIgnored && (childRec.review_status === 'approved' || childRec.review_status === 'committed');
    const isDispute = childRec.record_type === 'dispute';
    const p = childRec.payload || {};

    const rowCls = isDispute ? 'tw-stg-nested-dispute-row' : 'tw-stg-nested-note-row';
    const row = _el('div', {
      className: `${rowCls}${parentIgnored ? ' is-parent-ignored' : (childRec.review_status === 'rejected' ? ' is-rejected' : '')}`,
      'data-rec-id': childRec.id,
    });

    const mainRow = _el('div', { className: 'tw-stg-deriv-main', style: 'width:100%;' });
    const chk = _el('input', {
      type: 'checkbox',
      className: 'm-stg-deriv-check',
      checked: isChecked,
      disabled: isCommitted || parentIgnored,
      title: isCommitted
        ? 'Locked (Committed)'
        : (parentIgnored ? 'Enable the parent item to include this nested item' : 'Include this nested item in commit'),
    });
    chk.style.accentColor = isDispute ? 'var(--rose)' : 'var(--accent)';
    chk.addEventListener('change', async () => {
      try {
        await _patchRecord(childRec.id, { review_status: chk.checked ? 'approved' : 'rejected' });
        _renderBatchReview();
      } catch (err) {
        chk.checked = !chk.checked;
        _showError(err.message);
      }
    });
    mainRow.appendChild(chk);

    const textCol = _el('div', { style: 'min-width:0;flex:1;' });
    const topRow = _el('div', { style: 'display:flex;align-items:center;gap:6px;flex-wrap:wrap;' });
    const badgeInfo = _nestedChildTargetBadgeInfo(childRec, parentRec, parentIgnored, passageExts);
    let badgeClass = 'tw-stg-dispute-target-badge';
    if (badgeInfo.tone === 'muted') {
      badgeClass = isDispute ? 'tw-stg-dispute-target-badge is-muted' : 'tw-stg-note-target-badge is-muted';
    } else if (badgeInfo.tone === 'fallback') {
      badgeClass = 'tw-stg-note-target-badge is-fallback';
    } else if (badgeInfo.tone === 'note') {
      badgeClass = 'tw-stg-note-target-badge';
    }
    topRow.appendChild(_el('span', { className: badgeClass }, badgeInfo.text));

    const nestedTitleText = isDispute ? (p.claim_label || '') : (p.label || p.note_type || '');
    topRow.appendChild(_el('strong', {
      className: 'm-stg-nested-title',
      style: nestedTitleText ? 'font-size:12px;color:var(--text-primary);' : 'font-size:12px;color:var(--text-primary);display:none;',
    }, nestedTitleText));
    if (childRec.is_inferred) {
      topRow.appendChild(_el('span', { className: 'tw-stg-inferred-badge' }, 'Inferred'));
    }
    if (childRec.review_status === 'committed') {
      topRow.appendChild(_el('span', { className: 'tw-chip', style: 'background:var(--accent-soft);color:var(--accent-text);border-color:transparent;font-size:10px;' }, 'Committed'));
    }
    textCol.appendChild(topRow);

    if (isDispute) {
      textCol.appendChild(_el('div', {
        className: 'm-stg-nested-primary',
        style: p.alternative_value ? 'font-size:11.5px;color:var(--text-primary);margin-top:3px;line-height:1.4;' : 'font-size:11.5px;color:var(--text-primary);margin-top:3px;line-height:1.4;display:none;',
      }, p.alternative_value || ''));
      const hasNotes = Boolean(p.notes && p.notes !== p.alternative_value);
      textCol.appendChild(_el('div', {
        className: 'm-stg-nested-secondary',
        style: hasNotes ? 'font-size:11px;color:var(--text-secondary);margin-top:2px;line-height:1.35;' : 'font-size:11px;color:var(--text-secondary);margin-top:2px;line-height:1.35;display:none;',
      }, hasNotes ? p.notes : ''));
    } else {
      textCol.appendChild(_el('div', {
        className: 'm-stg-nested-secondary',
        style: p.date_context ? 'font-size:11px;color:var(--text-muted);margin-top:2px;' : 'font-size:11px;color:var(--text-muted);margin-top:2px;display:none;',
      }, p.date_context ? `Date: ${p.date_context}` : ''));
      textCol.appendChild(_el('div', {
        className: 'm-stg-nested-primary',
        style: p.text ? 'font-size:11.5px;color:var(--text-primary);margin-top:3px;line-height:1.4;' : 'font-size:11.5px;color:var(--text-primary);margin-top:3px;line-height:1.4;display:none;',
      }, p.text || ''));
    }

    mainRow.appendChild(textCol);

    const isOpen = !parentIgnored && openDrawerIds.has(Number(childRec.id));
    const nestedEditToggle = _el('button', {
      type: 'button',
      className: 'tw-stg-edit-toggle',
      style: 'margin-left:auto;flex-shrink:0;',
      disabled: parentIgnored,
      'aria-expanded': isOpen ? 'true' : 'false',
      title: parentIgnored ? 'Enable the parent item to edit this nested item' : 'Expand or collapse inline edit fields',
    }, isOpen ? 'Hide Fields' : 'Edit Fields');
    const nestedDrawerHost = _el('div', { style: 'width:100%;' });
    if (isOpen) {
      const dEl = _buildInlineEditDrawer(childRec, isCommitted);
      if (dEl) nestedDrawerHost.appendChild(dEl);
    }
    nestedEditToggle.addEventListener('click', () => {
      if (parentIgnored) return;
      const rid = Number(childRec.id);
      const nowOpen = !openDrawerIds.has(rid);
      if (nowOpen) {
        openDrawerIds.add(rid);
        nestedDrawerHost.innerHTML = '';
        const dEl = _buildInlineEditDrawer(_findRecord(rid) || childRec, isCommitted);
        if (dEl) nestedDrawerHost.appendChild(dEl);
      } else {
        openDrawerIds.delete(rid);
        nestedDrawerHost.innerHTML = '';
      }
      nestedEditToggle.setAttribute('aria-expanded', nowOpen ? 'true' : 'false');
      nestedEditToggle.textContent = nowOpen ? 'Hide Fields' : 'Edit Fields';
    });
    mainRow.appendChild(nestedEditToggle);

    row.appendChild(mainRow);
    row.appendChild(nestedDrawerHost);

    // Support 2-level nesting (e.g., dispute nested under a sourced_note that is nested under a person)
    const grandChildren = (nestedByParentId && nestedByParentId.get(Number(childRec.id))) || [];
    if (grandChildren.length) {
      const subWrap = _el('div', { style: 'padding-left:20px;display:flex;flex-direction:column;gap:5px;margin-top:2px;' });
      grandChildren.forEach(gc => {
        subWrap.appendChild(_buildNestedChildRow(gc, childRec, isBatchCommitted, nestedByParentId, passageExts));
      });
      row.appendChild(subWrap);
    }

    return row;
  }

  function _buildEventDerivationCard(rec, isBatchCommitted, nestedChildren = [], nestedByParentId = null, passageExts = []) {
    const isCommitted = isBatchCommitted || rec.review_status === 'committed';
    const isChecked = rec.review_status === 'approved' || rec.review_status === 'committed';
    const p = rec.payload || {};

    const card = _el('div', {
      className: `tw-stg-event-card${rec.review_status === 'rejected' ? ' is-rejected' : ''}`,
      'data-rec-id': rec.id,
    });

    // Event Header
    const header = _el('div', { className: 'tw-stg-event-header' });
    const left = _el('div', { className: 'tw-stg-deriv-main' });
    const chk = _el('input', {
      type: 'checkbox',
      className: 'm-stg-deriv-check',
      checked: isChecked,
      disabled: isCommitted,
      title: isCommitted ? 'Locked (Committed)' : 'Create Tracked Event',
    });
    chk.style.accentColor = 'var(--accent)';
    chk.addEventListener('change', async () => {
      try {
        await _patchRecord(rec.id, { review_status: chk.checked ? 'approved' : 'rejected' });
        _renderBatchReview();
      } catch (err) {
        chk.checked = !chk.checked;
        _showError(err.message);
      }
    });
    left.appendChild(chk);

    const titleCol = _el('div', { style: 'min-width:0;flex:1;' });
    const titleRow = _el('div', { style: 'display:flex;align-items:center;gap:6px;flex-wrap:wrap;' });
    titleRow.appendChild(_el('span', {
      className: 'tw-chip',
      style: 'text-transform:uppercase;font-size:10px;font-weight:700;background:var(--accent-soft);color:var(--accent-text);border-color:transparent;',
    }, 'Create Tracked Event'));
    titleRow.appendChild(_el('strong', { className: 'm-stg-primary-label', style: 'font-size:12.5px;color:var(--text-primary);' }, _derivationPrimaryLabel(rec)));
    if (rec.is_inferred) {
      titleRow.appendChild(_el('span', { className: 'tw-stg-inferred-badge' }, 'Inferred'));
    }
    if (rec.review_status === 'committed') {
      titleRow.appendChild(_el('span', { className: 'tw-chip', style: 'background:var(--accent-soft);color:var(--accent-text);border-color:transparent;font-size:10px;' }, 'Committed'));
    }
    titleCol.appendChild(titleRow);

    // Date, Location, Participants metadata line
    const metaParts = [];
    if (p.date_text || p.start_date) {
      const dt = p.date_text || p.start_date;
      const end = p.end_date ? ` → ${p.end_date}` : '';
      metaParts.push(`Date: ${dt}${end}`);
    }
    if (p.location) {
      metaParts.push(p.end_location ? `Route: ${p.location} → ${p.end_location}` : `At: ${p.location}`);
    }
    if (Array.isArray(p.participants) && p.participants.length) {
      metaParts.push(`Participants: ${p.participants.map(pt => pt.role ? `${pt.name} (${pt.role})` : pt.name).join(', ')}`);
    }
    titleCol.appendChild(_el('div', {
      className: 'm-stg-detail-text',
      style: metaParts.length ? 'font-size:11.5px;color:var(--text-secondary);margin-top:3px;line-height:1.4;' : 'font-size:11.5px;color:var(--text-secondary);margin-top:3px;line-height:1.4;display:none;',
    }, metaParts.join(' · ')));
    const rmeta = rec.reconcile_meta || {};
    if (rmeta.action) {
      const aiNote = _el('div', { className: 'tw-stg-ai-hint' });
      const labelTxt = rmeta.target_label ? `${rmeta.action.replace(/_/g, ' ')} -> ${rmeta.target_label}` : rmeta.action.replace(/_/g, ' ');
      aiNote.appendChild(_el('strong', null, `AI: ${labelTxt}`));
      if (rmeta.reason) aiNote.appendChild(document.createTextNode(` — ${rmeta.reason}`));
      titleCol.appendChild(aiNote);
    }

    left.appendChild(titleCol);
    header.appendChild(left);

    const right = _el('div', { className: 'tw-stg-deriv-controls' });
    _buildMatchControls(rec, right, isCommitted, false);
    const isEvDrawerOpen = openDrawerIds.has(Number(rec.id));
    const evEditToggle = _el('button', {
      type: 'button',
      className: 'tw-stg-edit-toggle',
      'aria-expanded': isEvDrawerOpen ? 'true' : 'false',
      title: 'Expand or collapse full-field event edit drawer',
    }, isEvDrawerOpen ? 'Hide Fields' : 'Edit Fields');
    right.appendChild(evEditToggle);
    header.appendChild(right);
    card.appendChild(header);

    const evDrawerHost = _el('div', { style: 'width:100%;' });
    card.appendChild(evDrawerHost);

    // Editable Event Description
    const descWrap = _el('div', { style: 'margin-top:8px;' });
    descWrap.appendChild(_el('label', {
      style: 'display:block;font-size:10.5px;font-weight:700;color:var(--text-muted);text-transform:uppercase;margin-bottom:3px;',
    }, 'Event Description'));
    const descArea = _el('textarea', {
      className: 'tw-input tw-stg-event-desc',
      rows: 2,
      disabled: isCommitted,
      placeholder: 'Concise event description...',
    });
    descArea.value = p.description || '';
    descArea.addEventListener('input', () => {
      _mutateLocalRecord(rec.id, { payloadUpdates: { description: descArea.value } });
      const drawerDesc = evDrawerHost.querySelector('textarea');
      if (drawerDesc && drawerDesc !== descArea) drawerDesc.value = descArea.value;
    });
    descArea.addEventListener('change', async () => {
      try {
        await _flushDirtyRecords();
      } catch (err) {
        _showError(err.message);
      }
    });
    descWrap.appendChild(descArea);
    card.appendChild(descWrap);

    if (isEvDrawerOpen) {
      const dEl = _buildInlineEditDrawer(rec, isCommitted, descArea);
      if (dEl) evDrawerHost.appendChild(dEl);
    }
    evEditToggle.addEventListener('click', () => {
      const rid = Number(rec.id);
      const nowOpen = !openDrawerIds.has(rid);
      if (nowOpen) {
        openDrawerIds.add(rid);
        evDrawerHost.innerHTML = '';
        const dEl = _buildInlineEditDrawer(_findRecord(rid) || rec, isCommitted, descArea);
        if (dEl) evDrawerHost.appendChild(dEl);
      } else {
        openDrawerIds.delete(rid);
        evDrawerHost.innerHTML = '';
      }
      evEditToggle.setAttribute('aria-expanded', nowOpen ? 'true' : 'false');
      evEditToggle.textContent = nowOpen ? 'Hide Fields' : 'Edit Fields';
    });

    // Nested Quote Snippets
    let snippets = Array.isArray(p.quote_snippets) ? p.quote_snippets.slice() : [];
    if (!snippets.length && rec.verbatim_quote) {
      snippets = [rec.verbatim_quote];
    }
    if (snippets.length) {
      const atts = Array.isArray(p.quote_snippet_attachments) && p.quote_snippet_attachments.length === snippets.length
        ? p.quote_snippet_attachments.slice()
        : snippets.map(() => true);

      const snipWrap = _el('div', { className: 'tw-stg-snippets-list' });
      snipWrap.appendChild(_el('div', {
        style: 'font-size:10.5px;font-weight:700;color:var(--text-muted);text-transform:uppercase;',
      }, 'Event Quote Snippets'));

      snippets.forEach((snipText, idx) => {
        const isSnipChecked = isChecked && Boolean(atts[idx]);
        const snipRow = _el('div', {
          className: `tw-stg-snippet-row${isSnipChecked ? '' : ' is-unattached'}`,
        });
        snipRow.appendChild(_el('span', { className: 'tw-stg-snippet-badge' }, `Event Text ${idx + 1}`));
        snipRow.appendChild(_el('span', { className: 'tw-stg-snippet-text' }, snipText));

        const attachLbl = _el('label', { className: 'tw-stg-snippet-attach-lbl' });
        const attachChk = _el('input', {
          type: 'checkbox',
          checked: isSnipChecked,
          disabled: isCommitted || !isChecked,
          title: !isChecked ? 'Enable the parent event to attach snippets' : 'Attach this snippet as a quote note on the event',
        });
        attachChk.style.accentColor = 'var(--accent)';
        attachChk.addEventListener('change', async () => {
          const nextAtts = atts.slice();
          nextAtts[idx] = attachChk.checked;
          try {
            const nextPayload = Object.assign({}, rec.payload || {}, {
              quote_snippets: snippets,
              quote_snippet_attachments: nextAtts,
            });
            await _patchRecord(rec.id, { payload: nextPayload });
            _renderBatchReview();
          } catch (err) {
            attachChk.checked = !attachChk.checked;
            _showError(err.message);
          }
        });
        attachLbl.appendChild(attachChk);
        attachLbl.appendChild(_el('span', null, 'Attach to event'));
        snipRow.appendChild(attachLbl);
        snipWrap.appendChild(snipRow);
      });

      card.appendChild(snipWrap);
    }

    if (nestedChildren && nestedChildren.length) {
      const nestedWrap = _el('div', { className: 'tw-stg-nested-disputes', style: 'margin-top:8px;padding-left:12px;' });
      nestedWrap.appendChild(_el('div', {
        style: 'font-size:10.5px;font-weight:700;color:var(--text-muted);text-transform:uppercase;',
      }, 'Event Notes & Disputes'));
      nestedChildren.forEach(childRec => {
        nestedWrap.appendChild(_buildNestedChildRow(childRec, rec, isBatchCommitted, nestedByParentId, passageExts));
      });
      card.appendChild(nestedWrap);
    }

    return card;
  }

  function _buildPassageCard(passage, isBatchCommitted) {
    const card = _el('div', {
      className: `tw-stg-passage-card${passage.included ? '' : ' tw-stg-passage-skipped'}`,
      'data-passage-id': passage.id,
    });

    // Passage Header
    const header = _el('div', { className: 'tw-stg-passage-header' });
    const metaGroup = _el('div', { style: 'display:flex;align-items:center;gap:6px;flex-wrap:wrap;' });
    metaGroup.appendChild(_el('span', { className: 'tw-chip', style: 'font-weight:700;' }, passage.passage_id || 'Passage'));

    const relClass = `tw-stg-rel-badge tw-stg-rel-badge--${passage.relevance || 'medium'}`;
    metaGroup.appendChild(_el('span', { className: relClass }, `${(passage.relevance || 'medium').toUpperCase()} relevance`));

    if (passage.page_range) {
      metaGroup.appendChild(_el('span', { className: 'tw-chip', style: 'font-size:11px;' }, passage.page_range));
    }
    if (passage.citation_detail) {
      metaGroup.appendChild(_el('span', { style: 'font-size:11.5px;color:var(--text-secondary);font-weight:600;' }, passage.citation_detail));
    }
    (passage.source_images || []).forEach(img => {
      metaGroup.appendChild(_el('span', { className: 'tw-chip', style: 'font-size:10.5px;background:var(--bg-subtle);' }, img));
    });
    header.appendChild(metaGroup);

    // Master Passage Toggle
    const toggleBtn = _el('button', {
      type: 'button',
      className: `tw-btn ${passage.included ? 'tw-btn-soft' : ''}`,
      style: passage.included ? 'color:var(--emerald);font-size:11.5px;padding:4px 10px;' : 'color:var(--rose);font-size:11.5px;padding:4px 10px;',
      disabled: isBatchCommitted,
    }, passage.included ? 'Include Passage' : 'Skipped Passage');
    toggleBtn.addEventListener('click', async () => {
      try {
        await _patchPassage(passage.id, { included: !passage.included });
      } catch (err) {
        _showError(err.message);
      }
    });
    header.appendChild(toggleBtn);
    card.appendChild(header);

    // Quote & Summary
    if (passage.quote) {
      card.appendChild(_el('blockquote', { className: 'tw-stg-passage-quote' }, passage.quote));
    }
    if (passage.passage_summary) {
      card.appendChild(_el('div', { className: 'tw-stg-passage-summary' }, passage.passage_summary));
    }

    // Derived Records List grouped into: People & Locations, Events, Relationships/Notes/Disputes
    const exts = (passage.extractions || []).filter(rec => _filterExtraction(passage, rec));
    const derivWrap = _el('div', { className: 'tw-stg-derivations-list' });
    if (exts.length === 0) {
      derivWrap.appendChild(_el('div', { style: 'font-size:11.5px;color:var(--text-muted);font-style:italic;padding:4px 0;' }, 'No derivations match active filters for this passage.'));
    } else {
      const allById = new Map(exts.map(r => [Number(r.id), r]));
      const nestedByParentId = new Map();
      const nestedChildIds = new Set();
      exts.forEach(rec => {
        if ((rec.record_type === 'dispute' || rec.record_type === 'sourced_note') && rec.nested_parent_id && allById.has(Number(rec.nested_parent_id))) {
          const pid = Number(rec.nested_parent_id);
          if (!nestedByParentId.has(pid)) nestedByParentId.set(pid, []);
          nestedByParentId.get(pid).push(rec);
          nestedChildIds.add(Number(rec.id));
        }
      });

      const entityExts = exts.filter(r => r.record_type === 'person' || r.record_type === 'location');
      const eventExts = exts.filter(r => r.record_type === 'event');
      const otherExts = exts.filter(r => !['person', 'location', 'event'].includes(r.record_type) && !nestedChildIds.has(Number(r.id)));

      if (entityExts.length) {
        derivWrap.appendChild(_el('div', { className: 'tw-stg-section-label' }, 'People & Locations'));
        entityExts.forEach(rec => {
          const children = nestedByParentId.get(Number(rec.id));
          if (children && children.length) {
            const cardWrap = _el('div', { className: 'tw-stg-rel-card' });
            cardWrap.appendChild(_buildDerivationRow(rec, isBatchCommitted));
            const nestedWrap = _el('div', { className: 'tw-stg-nested-disputes' });
            children.forEach(childRec => nestedWrap.appendChild(_buildNestedChildRow(childRec, rec, isBatchCommitted, nestedByParentId, exts)));
            cardWrap.appendChild(nestedWrap);
            derivWrap.appendChild(cardWrap);
          } else {
            derivWrap.appendChild(_buildDerivationRow(rec, isBatchCommitted));
          }
        });
      }
      if (eventExts.length) {
        derivWrap.appendChild(_el('div', { className: 'tw-stg-section-label' }, 'Events & Quote Snippets'));
        eventExts.forEach(rec => {
          const children = nestedByParentId.get(Number(rec.id)) || [];
          derivWrap.appendChild(_buildEventDerivationCard(rec, isBatchCommitted, children, nestedByParentId, exts));
        });
      }
      if (otherExts.length) {
        derivWrap.appendChild(_el('div', { className: 'tw-stg-section-label' }, 'Relationships, Notes & Disputes'));
        otherExts.forEach(rec => {
          const children = nestedByParentId.get(Number(rec.id));
          if (children && children.length) {
            const cardWrap = _el('div', { className: 'tw-stg-rel-card' });
            cardWrap.appendChild(_buildDerivationRow(rec, isBatchCommitted));
            const nestedWrap = _el('div', { className: 'tw-stg-nested-disputes' });
            children.forEach(childRec => nestedWrap.appendChild(_buildNestedChildRow(childRec, rec, isBatchCommitted, nestedByParentId, exts)));
            cardWrap.appendChild(nestedWrap);
            derivWrap.appendChild(cardWrap);
          } else {
            derivWrap.appendChild(_buildDerivationRow(rec, isBatchCommitted));
          }
        });
      }
    }
    card.appendChild(derivWrap);
    return card;
  }

  function _getVisibleUncommittedRecordIds() {
    const ids = [];
    _getVisiblePassages().forEach(p => {
      (p.extractions || []).forEach(rec => {
        if (rec.review_status !== 'committed' && _filterExtraction(p, rec)) {
          ids.push(Number(rec.id));
        }
      });
    });
    return ids;
  }

  function _renderBatchReview() {
    if (!currentBatch) return;
    const {
      editTitleInput,
      themeBadge,
      editTimelineSelect,
      editSourceSelect,
      saveMetaBtn,
      batchStatusEl,
      deleteBatchBtn,
      recheckMatchesBtn,
      aiReconcileBtn,
      acceptAiBtn,
      acceptAiLabel,
      selectVisibleBtn,
      deselectVisibleBtn,
      passagesList,
    } = _els();
    const records = currentBatch.records || [];
    const isBatchCommitted = currentBatch.status === 'committed';
    const hasCommittedRecords = records.some(r => r.review_status === 'committed');

    if (editTitleInput) {
      editTitleInput.value = currentBatch.title || '';
      editTitleInput.disabled = isBatchCommitted;
    }
    if (themeBadge) {
      if (currentBatch.theme) {
        themeBadge.textContent = `Theme: ${currentBatch.theme}`;
        themeBadge.classList.remove('hidden');
      } else {
        themeBadge.classList.add('hidden');
      }
    }
    if (editTimelineSelect) {
      const tlOpts = availableTimelines.length
        ? availableTimelines
        : (currentBatch.timeline_id ? [{ id: currentBatch.timeline_id, name: currentBatch.timeline_name || `Timeline #${currentBatch.timeline_id}` }] : []);
      _fillSelectOptions(editTimelineSelect, tlOpts, '— No Timeline —', currentBatch.timeline_id || '');
      editTimelineSelect.disabled = isBatchCommitted;
    }
    if (editSourceSelect) {
      const sourceOpts = availableSources.length
        ? availableSources
        : (currentBatch.source_id ? [{ id: currentBatch.source_id, name: currentBatch.source_title || `Source #${currentBatch.source_id}` }] : []);
      const autoSrcTitle = !currentBatch.source_id && currentBatch.source_meta && currentBatch.source_meta.title
        ? `Auto-create: ${currentBatch.source_meta.title}`
        : '— No Source —';
      _fillSelectOptions(editSourceSelect, sourceOpts, autoSrcTitle, currentBatch.source_id || '');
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

    document.querySelectorAll('[data-stg-rel]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.stgRel === activeRelevanceFilter);
    });
    document.querySelectorAll('[data-stg-match]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.stgMatch === activeMatchFilter);
    });

    const visibleUncommittedIds = _getVisibleUncommittedRecordIds();
    if (selectVisibleBtn) selectVisibleBtn.disabled = isBatchCommitted || visibleUncommittedIds.length === 0;
    if (deselectVisibleBtn) deselectVisibleBtn.disabled = isBatchCommitted || visibleUncommittedIds.length === 0;

    _renderCountsBar(currentBatch.counts);

    if (passagesList) {
      const prevScrollTop = passagesList.scrollTop;
      passagesList.innerHTML = '';
      const visiblePassages = _getVisiblePassages();
      if (!visiblePassages.length) {
        passagesList.appendChild(
          _el('div', { style: 'padding:28px;text-align:center;color:var(--text-muted);font-size:13px;' }, 'No passages match the active filter.')
        );
      } else {
        visiblePassages.forEach(p => {
          passagesList.appendChild(_buildPassageCard(p, isBatchCommitted));
        });
      }
      passagesList.scrollTop = prevScrollTop;
    }
  }

  function _findRecord(recId) {
    if (!currentBatch || !currentBatch.records) return null;
    return currentBatch.records.find(r => Number(r.id) === Number(recId)) || null;
  }

  async function _patchPassage(passageId, body) {
    _showError('');
    const base = _urls().stagingPassagesBase || '/api/staging/passages/';
    const res = await _apiFetch(`${base}${passageId}/`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
    if (res.batch) {
      _showReviewView(res.batch);
    }
  }

  async function _patchRecord(recId, body) {
    _showError('');
    const url = (_urls().stagingRecordsBase || '/api/staging/records/') + `${recId}/`;
    const res = await _apiFetch(url, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
    const _mergePatchedRecord = (targetRec, updated) => {
      const prevCandidates = targetRec.match_candidates;
      const prevLabel = targetRec.matched_entity_label;
      const prevMatchedId = targetRec.matched_entity_id;
      Object.assign(targetRec, updated);
      if ((!Array.isArray(updated.match_candidates) || !updated.match_candidates.length) && Array.isArray(prevCandidates) && prevCandidates.length) {
        targetRec.match_candidates = prevCandidates;
      }
      if (updated.matched_entity_id && !updated.matched_entity_label && Number(updated.matched_entity_id) === Number(prevMatchedId) && prevLabel) {
        targetRec.matched_entity_label = prevLabel;
      }
    };

    if (Array.isArray(res.records)) {
      const byId = new Map(res.records.map(r => [Number(r.id), r]));
      (currentBatch.records || []).forEach(r => {
        const updated = byId.get(Number(r.id));
        if (updated) _mergePatchedRecord(r, updated);
      });
      (currentBatch.passages || []).forEach(p => {
        (p.extractions || []).forEach(ext => {
          const updated = byId.get(Number(ext.id));
          if (updated) _mergePatchedRecord(ext, updated);
        });
      });
    } else {
      const localRec = _findRecord(recId);
      if (localRec && res.record) {
        _mergePatchedRecord(localRec, res.record);
        (currentBatch.passages || []).forEach(p => {
          const pExt = (p.extractions || []).find(e => Number(e.id) === Number(recId));
          if (pExt) _mergePatchedRecord(pExt, res.record);
        });
      }
    }
    if (Array.isArray(res.passages)) {
      const pById = new Map(res.passages.map(p => [Number(p.id), p]));
      (currentBatch.passages || []).forEach(p => {
        const updP = pById.get(Number(p.id));
        if (updP) {
          if ('included' in updP) p.included = Boolean(updP.included);
          if ('relevance' in updP && updP.relevance) p.relevance = updP.relevance;
        }
      });
    }
    if (res.counts) {
      currentBatch.counts = res.counts;
      _renderCountsBar(res.counts);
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
    const { editTitleInput, editTimelineSelect, editSourceSelect } = _els();
    const title = (editTitleInput?.value || '').trim();
    if (!title) {
      _showError('Batch title cannot be empty.');
      return;
    }
    const timelineId = editTimelineSelect?.value ? Number(editTimelineSelect.value) : null;
    const sourceId = editSourceSelect?.value ? Number(editSourceSelect.value) : null;
    _showError('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${currentBatch.id}/update/`, {
        method: 'POST',
        body: JSON.stringify({ title, timeline_id: timelineId, source_id: sourceId }),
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
      _showSetupView();
      _showSuccess(`Deleted draft batch "${deletedTitle}".`);
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _recheckMatches() {
    if (!currentBatch) return;
    _showError('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${currentBatch.id}/records/bulk-action/`, {
        method: 'POST',
        body: JSON.stringify({ action: 'recheck_matches' }),
      });
      _showReviewView(res.batch);
      _showSuccess(`Re-checked matches: updated ${res.updated_count || 0} staged record(s).`);
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _aiReconcileBatch() {
    if (!currentBatch) return;
    const { aiReconcileBtn, modelSelect } = _els();
    _showError('');
    _showSuccess('');
    _persistApiKey();
    const origText = aiReconcileBtn ? aiReconcileBtn.textContent : 'Run AI Semantic Review';
    if (aiReconcileBtn) {
      aiReconcileBtn.disabled = true;
      aiReconcileBtn.textContent = 'Running AI Review...';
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
        `AI Semantic Review evaluated ${s.reconciled_count || 0} record(s): ` +
        `${s.link_existing || 0} link(s), ${s.enrich_existing_event || 0} event merge(s), ` +
        `${s.upgrade_relationship || 0} rel upgrade(s), ${s.skip_duplicate || 0} duplicate(s), ${s.create_new || 0} new${costPart}.`
      );
    } catch (err) {
      _showError(err.message);
    } finally {
      if (aiReconcileBtn) {
        aiReconcileBtn.textContent = origText;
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

      _showReviewView(latestBatch);
      _showSuccess(
        `Applied AI suggestions: selected ${approvedCount} link/merge/upgrade record(s) and skipped ${rejectedCount} duplicate(s).`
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

  function _normEntityName(name) {
    return String(name || '').trim().toLowerCase().replace(/\s+/g, ' ');
  }

  function _findDependentUncheckedRecords(checked) {
    const allRecords = (currentBatch && currentBatch.records) || [];
    const checkedIds = new Set(checked.map(r => Number(r.id)));
    const coveredLocs = new Set();
    const coveredPeople = new Set();

    allRecords.forEach(r => {
      if (!checkedIds.has(Number(r.id)) && r.review_status !== 'committed') return;
      const nm = _normEntityName((r.payload || {}).name);
      if (!nm) return;
      if (r.record_type === 'location') coveredLocs.add(nm);
      if (r.record_type === 'person') coveredPeople.add(nm);
    });

    const uncheckedLocsByName = new Map();
    const uncheckedPeopleByName = new Map();
    allRecords.forEach(r => {
      if (checkedIds.has(Number(r.id))) return;
      if (r.review_status === 'committed') return;
      if (r.track_as_record === false) return;
      const nm = _normEntityName((r.payload || {}).name);
      if (!nm) return;
      if (r.record_type === 'location' && !uncheckedLocsByName.has(nm)) {
        uncheckedLocsByName.set(nm, r);
      } else if (r.record_type === 'person' && !uncheckedPeopleByName.has(nm)) {
        uncheckedPeopleByName.set(nm, r);
      }
    });

    const depMap = new Map();
    const queueLocNames = [];

    checked.forEach(rec => {
      const p = rec.payload || {};
      if (rec.record_type === 'event') {
        [p.location, p.end_location].forEach(locName => {
          const nm = _normEntityName(locName);
          if (nm && !coveredLocs.has(nm) && uncheckedLocsByName.has(nm)) {
            const dep = uncheckedLocsByName.get(nm);
            if (!depMap.has(Number(dep.id))) {
              depMap.set(Number(dep.id), dep);
              queueLocNames.push(dep);
            }
          }
        });
        (p.participants || []).forEach(pt => {
          const rawName = typeof pt === 'object' ? (pt && pt.name) : pt;
          const nm = _normEntityName(rawName);
          if (nm && !coveredPeople.has(nm) && uncheckedPeopleByName.has(nm)) {
            const dep = uncheckedPeopleByName.get(nm);
            depMap.set(Number(dep.id), dep);
          }
        });
      } else if (rec.record_type === 'location' && rec.track_as_record !== false) {
        queueLocNames.push(rec);
      } else if (rec.record_type === 'relationship') {
        const isNoteOnly = rec.relationship_mode === 'note_only' || rec.track_as_record === false;
        const peopleToCheck = isNoteOnly ? [p.from_person] : [p.from_person, p.to_person];
        peopleToCheck.forEach(pName => {
          const nm = _normEntityName(pName);
          if (nm && !coveredPeople.has(nm) && uncheckedPeopleByName.has(nm)) {
            const dep = uncheckedPeopleByName.get(nm);
            depMap.set(Number(dep.id), dep);
          }
        });
      }
    });

    // Transitively include unchecked parent_location records for dependent locations
    while (queueLocNames.length > 0) {
      const locRec = queueLocNames.shift();
      const parentName = _normEntityName((locRec.payload || {}).parent_location);
      if (parentName && !coveredLocs.has(parentName) && uncheckedLocsByName.has(parentName)) {
        const parentDep = uncheckedLocsByName.get(parentName);
        if (!depMap.has(Number(parentDep.id))) {
          depMap.set(Number(parentDep.id), parentDep);
          queueLocNames.push(parentDep);
        }
      }
    }

    return Array.from(depMap.values());
  }

  async function _bulkSelectVisible(action) {
    if (!currentBatch) return;
    const ids = _getVisibleUncommittedRecordIds();
    if (!ids.length) return;
    _showError('');
    _showSuccess('');
    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${currentBatch.id}/records/bulk-action/`, {
        method: 'POST',
        body: JSON.stringify({ action, record_ids: ids }),
      });
      _showReviewView(res.batch);
      const verb = action === 'approve' ? 'Selected' : 'Deselected';
      _showSuccess(`${verb} ${res.updated_count ?? ids.length} visible derivation(s).`);
    } catch (err) {
      _showError(err.message);
    }
  }

  function _applyFinalPassPatch(finding) {
    if (!finding || !finding.patch || !currentBatch) return false;
    const p = finding.patch;
    const rid = Number(p.record_id || finding.record_id);
    const rec = _findRecord(rid);
    if (!rec || rec.review_status === 'committed') return false;

    const recUpdates = Object.assign({}, p.record_updates || {});
    if ('relationship_mode' in recUpdates) {
      recUpdates.track_as_record = recUpdates.relationship_mode !== 'note_only';
    }
    const payloadUpdates = Object.assign({}, p.payload_updates || {});
    let reconcileMetaUpdates = null;
    if (p.dispute && p.dispute.alternative_value) {
      const existingDisputes = Array.isArray((rec.reconcile_meta || {}).staged_disputes)
        ? rec.reconcile_meta.staged_disputes.slice()
        : [];
      existingDisputes.push(p.dispute);
      reconcileMetaUpdates = { staged_disputes: existingDisputes };
    }

    _mutateLocalRecord(rid, {
      payloadUpdates: Object.keys(payloadUpdates).length ? payloadUpdates : null,
      recordUpdates: Object.keys(recUpdates).length ? recUpdates : null,
      reconcileMetaUpdates,
    });

    if (finalPassState && finalPassState.appliedIds) {
      finalPassState.appliedIds.add(finding.id);
    }
    _recomputeLocalCounts();
    _renderCountsBar(currentBatch.counts);
    return true;
  }

  function _renderFinalPassPanel() {
    const { finalPassPanel } = _els();
    if (!finalPassPanel) return;
    if (!finalPassState) {
      finalPassPanel.classList.add('hidden');
      finalPassPanel.innerHTML = '';
      return;
    }
    finalPassPanel.classList.remove('hidden');
    finalPassPanel.innerHTML = '';

    const findings = finalPassState.findings || [];
    const appliedIds = finalPassState.appliedIds || new Set();
    const safeFixable = findings.filter(f => f.safe_auto_fix && f.patch && !appliedIds.has(f.id));

    const header = _el('div', { className: 'tw-stg-fp-header' });
    const titleWrap = _el('div', { style: 'display:flex;align-items:center;gap:8px;flex-wrap:wrap;' });
    titleWrap.appendChild(_el('strong', { style: 'font-size:12.5px;color:var(--text-primary);' }, `Final Pass Review (${findings.length} finding${findings.length === 1 ? '' : 's'})`));
    if (finalPassState.llm_executed) {
      titleWrap.appendChild(_el('span', { className: 'tw-stg-fp-badge tw-stg-fp-badge--ai' }, 'Python + AI Reviewed'));
    } else {
      titleWrap.appendChild(_el('span', { className: 'tw-stg-fp-badge tw-stg-fp-badge--info' }, 'Deterministic Python Only'));
    }
    header.appendChild(titleWrap);

    const actions = _el('div', { style: 'display:flex;align-items:center;gap:6px;flex-wrap:wrap;' });
    if (safeFixable.length > 0) {
      const applyAllBtn = _el('button', {
        type: 'button',
        className: 'tw-btn tw-btn-primary',
        style: 'font-size:11.5px;padding:4px 10px;',
      }, `Apply All Safe Fixes (${safeFixable.length})`);
      applyAllBtn.addEventListener('click', () => {
        safeFixable.forEach(f => _applyFinalPassPatch(f));
        _recomputeLocalCounts();
        _renderBatchReview();
        _renderFinalPassPanel();
        _showSuccess(`Applied ${safeFixable.length} safe fix(es) in memory. Click Commit Selected when ready.`);
      });
      actions.appendChild(applyAllBtn);
    }
    const dismissBtn = _el('button', {
      type: 'button',
      className: 'tw-btn tw-btn-ghost',
      style: 'font-size:11.5px;padding:3px 8px;',
    }, 'Dismiss');
    dismissBtn.addEventListener('click', () => {
      finalPassState = null;
      _renderFinalPassPanel();
    });
    actions.appendChild(dismissBtn);
    header.appendChild(actions);
    finalPassPanel.appendChild(header);

    if (finalPassState.fallback_reason) {
      finalPassPanel.appendChild(_el('div', { className: 'tw-stg-fp-fallback' }, finalPassState.fallback_reason));
    }

    if (!findings.length) {
      finalPassPanel.appendChild(
        _el('div', { style: 'font-size:12px;color:var(--emerald);font-weight:600;' }, 'No pre-commit issues found on checked derivations.')
      );
      return;
    }

    const list = _el('div', { className: 'tw-stg-fp-list' });
    findings.forEach(f => {
      const isApplied = appliedIds.has(f.id);
      const item = _el('div', { className: `tw-stg-fp-item${isApplied ? ' is-applied' : ''}` });

      const left = _el('div', { style: 'min-width:0;flex:1;display:flex;flex-direction:column;gap:3px;' });
      const top = _el('div', { style: 'display:flex;align-items:center;gap:6px;flex-wrap:wrap;' });
      const sevCls = f.severity === 'error' ? 'tw-stg-fp-badge--error' : (f.severity === 'info' ? 'tw-stg-fp-badge--info' : 'tw-stg-fp-badge--warning');
      top.appendChild(_el('span', { className: `tw-stg-fp-badge ${sevCls}` }, f.severity || 'warning'));
      top.appendChild(_el('span', { className: 'tw-stg-fp-badge', style: 'background:var(--bg-subtle);color:var(--text-secondary);' }, f.stage === 'ai' ? 'AI' : 'Python'));
      top.appendChild(_el('strong', { style: 'font-size:12px;color:var(--text-primary);' }, `${f.record_label || '#' + f.record_id}: ${f.title}`));
      left.appendChild(top);
      left.appendChild(_el('div', { style: 'font-size:11.5px;color:var(--text-secondary);line-height:1.4;' }, f.message || ''));
      item.appendChild(left);

      if (f.patch) {
        const fixBtn = _el('button', {
          type: 'button',
          className: 'tw-btn tw-btn-soft',
          style: 'font-size:11px;padding:4px 9px;flex-shrink:0;',
          disabled: isApplied,
        }, isApplied ? 'Applied' : (f.fix_label || 'Apply Fix'));
        fixBtn.addEventListener('click', () => {
          if (_applyFinalPassPatch(f)) {
            _renderBatchReview();
            _renderFinalPassPanel();
          }
        });
        item.appendChild(fixBtn);
      }
      list.appendChild(item);
    });
    finalPassPanel.appendChild(list);
  }

  async function _runFinalPassReview() {
    if (!currentBatch) return;
    const { finalPassBtn, finalPassLabel, modelSelect } = _els();
    _showError('');
    _showSuccess('');
    _persistApiKey();
    if (finalPassBtn) finalPassBtn.disabled = true;
    if (finalPassLabel) finalPassLabel.textContent = 'Running Final Pass...';

    try {
      await _flushDirtyRecords();
      const valUrl = _urls().stagingValidateSelection || '/timeline/staging/validate-selection/';
      const fpUrl = _urls().stagingFinalPassReview || '/timeline/staging/final-pass-review/';

      const stageA = await _apiFetch(valUrl, {
        method: 'POST',
        body: JSON.stringify({
          batch_id: currentBatch.id,
          records: currentBatch.records || [],
          passages: currentBatch.passages || [],
        }),
      });

      const stageB = await _apiFetch(fpUrl, {
        method: 'POST',
        body: JSON.stringify({
          batch_id: currentBatch.id,
          records: stageA.repaired_records || currentBatch.records || [],
          passages: currentBatch.passages || [],
          api_key: _getSavedApiKey(),
          model: modelSelect?.value || DEFAULT_GEMINI_MODEL,
        }),
      });

      if (stageB.usage) {
        lastReconcileUsage = stageB.usage;
        _renderUsageBadge();
      }

      const pyFindings = stageA.findings || [];
      const aiFindings = stageB.ai_findings || [];
      finalPassState = {
        llm_executed: Boolean(stageB.llm_executed),
        fallback_reason: stageB.fallback_reason || null,
        python_findings: pyFindings,
        ai_findings: aiFindings,
        findings: pyFindings.concat(aiFindings),
        appliedIds: new Set(),
      };
      _renderFinalPassPanel();
    } catch (err) {
      _showError(err.message);
    } finally {
      if (finalPassLabel) finalPassLabel.textContent = 'Final Pass Review';
      if (finalPassBtn) {
        finalPassBtn.disabled = _getCheckedRecords().length === 0 || (currentBatch && currentBatch.status === 'committed');
      }
    }
  }

  async function _commitSelected() {
    if (!currentBatch) return;
    const checked = _getCheckedRecords();
    if (!checked.length) return;
    _showError('');

    try {
      await _flushDirtyRecords();
    } catch (err) {
      _showError(err.message);
      return;
    }

    let commitIds = checked.map(r => Number(r.id));
    const dependentRecords = _findDependentUncheckedRecords(checked);
    if (dependentRecords.length > 0) {
      const depLines = dependentRecords
        .slice(0, 12)
        .map(r => `• [${r.record_type}] ${(r.payload && r.payload.name) || '#' + r.id}`)
        .join('\n');
      const extraNote = dependentRecords.length > 12 ? `\n...and ${dependentRecords.length - 12} more.` : '';
      const includeDeps = window.confirm(
        `Selected events/relationships reference ${dependentRecords.length} unchecked place(s)/person(s) in this batch:\n\n` +
        `${depLines}${extraNote}\n\n` +
        'Include these dependent records automatically so their hierarchy, notes, and citations are preserved?'
      );
      if (!includeDeps) return;
      const merged = new Set(commitIds);
      dependentRecords.forEach(r => merged.add(Number(r.id)));
      commitIds = Array.from(merged);
    }

    try {
      const base = _urls().stagingBatches || '/api/staging/batches/';
      const res = await _apiFetch(`${base}${currentBatch.id}/commit/`, {
        method: 'POST',
        body: JSON.stringify({ record_ids: commitIds }),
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

  async function _fetchSchemaIfNeeded() {
    if (cachedExtractorTemplate !== null) return cachedExtractorTemplate;
    const schemaUrl = _urls().stagingSchema || '/api/staging/schema/';
    const res = await _apiFetch(schemaUrl, { method: 'GET' });
    cachedExtractorTemplate = String(res.extractor_prompt_template || '');
    return cachedExtractorTemplate;
  }

  function _getDefaultPromptScope() {
    const { promptScopeInput, titleInput, tlSelect } = _els();
    const typed = (promptScopeInput?.value || '').trim();
    if (typed) return typed;
    const titleVal = (titleInput?.value || '').trim();
    if (titleVal) return titleVal;
    if (tlSelect && tlSelect.value) {
      const opt = tlSelect.options[tlSelect.selectedIndex];
      if (opt && opt.textContent) return opt.textContent.trim();
    }
    return '';
  }

  function _buildTailoredPrompt() {
    if (!cachedExtractorTemplate) return '';
    const scope = _getDefaultPromptScope();
    const scopeBlock = scope ? `\n**Research Scope / Focus:** ${scope}\n` : '';
    return cachedExtractorTemplate.replace('{{TOPIC_SCOPE}}', scopeBlock);
  }

  async function _renderPromptPreview() {
    const { promptPreview, promptScopeInput } = _els();
    if (!promptPreview) return;
    if (promptScopeInput && !promptScopeInput.value.trim()) {
      const inferred = _getDefaultPromptScope();
      if (inferred) promptScopeInput.placeholder = inferred;
    }
    try {
      await _fetchSchemaIfNeeded();
      promptPreview.textContent = _buildTailoredPrompt() || 'Extractor prompt template unavailable.';
    } catch (err) {
      promptPreview.textContent = `Could not load extractor prompt: ${err.message}`;
    }
  }

  function _setFormatTab(tab) {
    const { formatJsonPane, formatPromptPane, tabJson, tabPrompt } = _els();
    const isPrompt = tab === 'prompt';
    if (formatJsonPane) formatJsonPane.classList.toggle('hidden', isPrompt);
    if (formatPromptPane) formatPromptPane.classList.toggle('hidden', !isPrompt);
    if (tabJson) tabJson.classList.toggle('active', !isPrompt);
    if (tabPrompt) tabPrompt.classList.toggle('active', isPrompt);
    if (isPrompt) {
      _renderPromptPreview();
    }
  }

  async function _copyTextToClipboard(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
  }

  async function _copyExtractorPrompt() {
    _showError('');
    try {
      await _fetchSchemaIfNeeded();
      const text = _buildTailoredPrompt();
      if (!text) {
        _showError('Extractor prompt template is empty.');
        return;
      }
      await _copyTextToClipboard(text);
      _showSuccess('Copied TimeWrit Extractor Prompt to clipboard.');
    } catch (err) {
      _showError(`Failed to copy prompt: ${err.message}`);
    }
  }

  async function _downloadExtractorSkill() {
    _showError('');
    try {
      await _fetchSchemaIfNeeded();
      const text = _buildTailoredPrompt();
      if (!text) {
        _showError('Extractor prompt template is empty.');
        return;
      }
      const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'timewrit-passage-extractor.md';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      _showSuccess('Downloaded timewrit-passage-extractor.md skill file.');
    } catch (err) {
      _showError(`Failed to download skill: ${err.message}`);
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
    document.getElementById('m-stg-format-toggle-btn')?.addEventListener('click', () => {
      const panel = _els().formatPanel;
      if (!panel) return;
      const willShow = panel.classList.contains('hidden');
      panel.classList.toggle('hidden');
      if (willShow && _els().tabPrompt?.classList.contains('active')) {
        _renderPromptPreview();
      }
    });
    document.getElementById('m-stg-format-close-btn')?.addEventListener('click', () => {
      _els().formatPanel?.classList.add('hidden');
    });
    document.getElementById('m-stg-copy-prompt-btn')?.addEventListener('click', _copyExtractorPrompt);
    document.getElementById('m-stg-tab-json')?.addEventListener('click', () => _setFormatTab('json'));
    document.getElementById('m-stg-tab-prompt')?.addEventListener('click', () => _setFormatTab('prompt'));
    document.getElementById('m-stg-prompt-scope-input')?.addEventListener('input', () => {
      const { promptPreview } = _els();
      if (promptPreview && cachedExtractorTemplate) {
        promptPreview.textContent = _buildTailoredPrompt();
      }
    });
    document.getElementById('m-stg-copy-prompt-panel-btn')?.addEventListener('click', _copyExtractorPrompt);
    document.getElementById('m-stg-download-skill-btn')?.addEventListener('click', _downloadExtractorSkill);
    document.getElementById('m-stg-select-visible-btn')?.addEventListener('click', () => _bulkSelectVisible('approve'));
    document.getElementById('m-stg-deselect-visible-btn')?.addEventListener('click', () => _bulkSelectVisible('reject'));
    document.getElementById('m-stg-ai-settings-btn')?.addEventListener('click', () => {
      _els().aiKeyPopover?.classList.toggle('hidden');
    });
    document.getElementById('m-stg-gemini-model')?.addEventListener('change', (e) => {
      if (e.target.value) localStorage.setItem(MODEL_STORAGE, e.target.value);
    });
    document.getElementById('m-stg-stage-json-btn')?.addEventListener('click', _stageJson);
    document.getElementById('m-stg-resume-btn')?.addEventListener('click', _resumeBatch);
    document.getElementById('m-stg-clear-key-btn')?.addEventListener('click', _clearSavedApiKey);
    document.getElementById('m-stg-back-btn')?.addEventListener('click', () => {
      _showError('');
      _showSuccess('');
      _showSetupView();
    });
    document.getElementById('m-stg-save-meta-btn')?.addEventListener('click', _saveBatchMetadata);
    document.getElementById('m-stg-edit-source')?.addEventListener('change', _saveBatchMetadata);
    document.getElementById('m-stg-edit-timeline')?.addEventListener('change', _saveBatchMetadata);
    document.getElementById('m-stg-edit-title')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        _saveBatchMetadata();
      }
    });
    document.getElementById('m-stg-delete-batch-btn')?.addEventListener('click', _deleteCurrentBatch);
    document.getElementById('m-stg-recheck-matches-btn')?.addEventListener('click', _recheckMatches);
    document.getElementById('m-stg-ai-reconcile-btn')?.addEventListener('click', _aiReconcileBatch);
    document.getElementById('m-stg-accept-ai-btn')?.addEventListener('click', _acceptAiSuggestions);
    document.querySelectorAll('[data-stg-rel]').forEach(btn => {
      btn.addEventListener('click', () => {
        activeRelevanceFilter = btn.dataset.stgRel || 'all';
        _renderBatchReview();
      });
    });
    document.querySelectorAll('[data-stg-match]').forEach(btn => {
      btn.addEventListener('click', () => {
        activeMatchFilter = btn.dataset.stgMatch || 'all';
        _renderBatchReview();
      });
    });
    document.getElementById('m-stg-type-filter')?.addEventListener('change', (e) => {
      activeTypeFilter = e.target.value || 'all';
      _renderBatchReview();
    });
    document.getElementById('m-stg-search-input')?.addEventListener('input', (e) => {
      searchQuery = e.target.value || '';
      _renderBatchReview();
    });
    document.getElementById('m-stg-final-pass-btn')?.addEventListener('click', _runFinalPassReview);
    document.getElementById('m-stg-commit-btn')?.addEventListener('click', _commitSelected);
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
