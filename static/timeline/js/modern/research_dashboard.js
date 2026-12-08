(function () {
  'use strict';

  window.TW = window.TW || {};

  const SESSION_KEY_STORAGE = 'tw_gemini_api_key_session';
  const LOCAL_KEY_STORAGE = 'tw_gemini_api_key_local';
  const MODEL_STORAGE = 'tw_gemini_model';
  const DEFAULT_GEMINI_MODEL = 'gemini-3.5-flash-lite';

  let dashboardData = null;
  let activeScope = 'timeline'; // 'timeline' | 'workspace'
  let activeDetCategory = 'all';
  let detExpanded = true;
  let aiFindings = [];
  let aiReviewSummary = '';
  let lastAiUsage = null;
  let lockedTarget = null;

  function _urls() {
    return (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.urls) || {};
  }

  function _csrf() {
    return (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.csrfToken) || '';
  }

  function _els() {
    return {
      view: document.getElementById('m-view-research'),
      err: document.getElementById('m-rd-error'),
      scopeBadge: document.getElementById('m-rd-scope-badge'),
      windowBadge: document.getElementById('m-rd-window-badge'),
      kpiQuestions: document.getElementById('m-rd-kpi-questions'),
      kpiDisputes: document.getElementById('m-rd-kpi-disputes'),
      kpiNotes: document.getElementById('m-rd-kpi-notes'),
      kpiAnomalies: document.getElementById('m-rd-kpi-anomalies'),
      detList: document.getElementById('m-rd-det-list'),
      detToggleBtn: document.getElementById('m-rd-det-toggle-btn'),
      apiKeyInput: document.getElementById('m-rd-api-key'),
      modelSelect: document.getElementById('m-rd-model'),
      rememberLocal: document.getElementById('m-rd-remember-local'),
      keyStatus: document.getElementById('m-rd-key-status'),
      instructionsInput: document.getElementById('m-rd-instructions'),
      runAiBtn: document.getElementById('m-rd-run-ai-btn'),
      aiUsage: document.getElementById('m-rd-ai-usage'),
      aiBanner: document.getElementById('m-rd-ai-banner'),
      aiResults: document.getElementById('m-rd-ai-results'),
      statusSelect: document.getElementById('m-rd-filter-status'),
      categorySelect: document.getElementById('m-rd-filter-category'),
      entityTypeSelect: document.getElementById('m-rd-filter-entity-type'),
      searchInput: document.getElementById('m-rd-search'),
      queueList: document.getElementById('m-rd-queue-list'),
      logModal: document.getElementById('m-rd-log-modal'),
      logForm: document.getElementById('m-rd-log-form'),
      logError: document.getElementById('m-rd-log-error'),
      logKind: document.getElementById('m-rd-log-kind'),
      logLocked: document.getElementById('m-rd-log-target-locked'),
      logLockedLabel: document.getElementById('m-rd-log-target-label'),
      logPicker: document.getElementById('m-rd-log-target-picker'),
      logEntityType: document.getElementById('m-rd-log-entity-type'),
      logEntityId: document.getElementById('m-rd-log-entity-id'),
      logRqFields: document.getElementById('m-rd-log-rq-fields'),
      logNoteFields: document.getElementById('m-rd-log-note-fields'),
      logDisputeFields: document.getElementById('m-rd-log-dispute-fields'),
      summaryModal: document.getElementById('m-rd-summary-modal'),
      summaryPre: document.getElementById('m-rd-summary-pre'),
      summaryIncludePrivate: document.getElementById('m-rd-summary-include-private'),
    };
  }

  async function _apiFetch(url, options = {}) {
    const headers = Object.assign(
      { 'Content-Type': 'application/json', 'X-CSRFToken': _csrf() },
      options.headers || {}
    );
    const resp = await fetch(url, Object.assign({}, options, { headers }));
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error(data.error || `Request failed (${resp.status})`);
      err.data = data;
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  function _showError(msg) {
    const { err } = _els();
    if (!err) return;
    if (!msg) {
      err.classList.add('hidden');
      err.textContent = '';
    } else {
      err.textContent = msg;
      err.classList.remove('hidden');
    }
  }

  function _showAiBanner(msg, kind = 'info') {
    const { aiBanner } = _els();
    if (!aiBanner) return;
    if (!msg) {
      aiBanner.classList.add('hidden');
      aiBanner.textContent = '';
      aiBanner.classList.remove('tw-rd-alert-error', 'tw-rd-alert-info', 'tw-rd-alert-success');
      return;
    }
    aiBanner.classList.remove('hidden', 'tw-rd-alert-error', 'tw-rd-alert-info', 'tw-rd-alert-success');
    aiBanner.classList.add(
      kind === 'error' ? 'tw-rd-alert-error' : (kind === 'success' ? 'tw-rd-alert-success' : 'tw-rd-alert-info')
    );
    aiBanner.textContent = msg;
  }

  function _loadSavedKeyAndModel() {
    const { apiKeyInput, rememberLocal, modelSelect, keyStatus } = _els();
    const localKey = localStorage.getItem(LOCAL_KEY_STORAGE) || '';
    const sessionKey = sessionStorage.getItem(SESSION_KEY_STORAGE) || '';
    const activeKey = localKey || sessionKey;
    if (apiKeyInput) apiKeyInput.value = activeKey;
    if (rememberLocal) rememberLocal.checked = Boolean(localKey);
    if (keyStatus) {
      keyStatus.textContent = activeKey ? '(Key ready in browser)' : '(No key set)';
    }
    if (modelSelect) {
      let saved = (localStorage.getItem(MODEL_STORAGE) || '').trim();
      if (/^gemini-2\.5-/i.test(saved)) saved = DEFAULT_GEMINI_MODEL;
      const hasOption = Array.from(modelSelect.options || []).some(opt => opt.value === saved);
      modelSelect.value = hasOption ? saved : DEFAULT_GEMINI_MODEL;
    }
  }

  function _persistApiKey() {
    const { apiKeyInput, rememberLocal, keyStatus } = _els();
    const val = (apiKeyInput?.value || '').trim();
    if (!val) {
      const existing = (localStorage.getItem(LOCAL_KEY_STORAGE) || sessionStorage.getItem(SESSION_KEY_STORAGE) || '').trim();
      if (keyStatus) keyStatus.textContent = existing ? '(Key ready in browser)' : '(No key set)';
      return existing;
    }
    if (rememberLocal && rememberLocal.checked) {
      localStorage.setItem(LOCAL_KEY_STORAGE, val);
      sessionStorage.removeItem(SESSION_KEY_STORAGE);
    } else {
      sessionStorage.setItem(SESSION_KEY_STORAGE, val);
      localStorage.removeItem(LOCAL_KEY_STORAGE);
    }
    if (keyStatus) keyStatus.textContent = '(Key ready in browser)';
    return val;
  }

  function _clearSavedApiKey() {
    const { apiKeyInput, rememberLocal, keyStatus } = _els();
    localStorage.removeItem(LOCAL_KEY_STORAGE);
    sessionStorage.removeItem(SESSION_KEY_STORAGE);
    if (apiKeyInput) apiKeyInput.value = '';
    if (rememberLocal) rememberLocal.checked = false;
    if (keyStatus) keyStatus.textContent = '(No key set)';
    _showAiBanner('Saved Gemini API key cleared from browser storage.', 'info');
  }

  function _buildScopeQueryParams(extra = {}) {
    const params = new URLSearchParams();
    const selectedTls = window.TW.api?.getSelectedTimelines?.() || [];
    if (activeScope !== 'workspace' && selectedTls.length) {
      selectedTls.forEach(id => params.append('timeline', String(id)));
      params.set('include_children', window.TW.state?.includeChildren === false ? 'false' : 'true');
      params.set('scope', 'timeline');
    } else {
      params.set('scope', 'workspace');
    }
    Object.entries(extra).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v) !== '') {
        params.set(k, String(v));
      }
    });
    return params;
  }

  function _jumpToEntity(entityType, entityId, mode = 'inspect', opts = {}) {
    const id = Number(entityId);
    if (!id) return;
    if (mode === 'edit' && window.TW.editor) {
      if (entityType === 'event') { window.TW.editor.openEventEditor(id); return; }
      if (entityType === 'person') { window.TW.editor.openPersonEditor(id); return; }
      if (entityType === 'location') { window.TW.editor.openLocationEditor(id); return; }
      if (entityType === 'timeline') { window.TW.editor.openTimelineModal?.(id); return; }
    }
    if (window.TW.inspector) {
      if (entityType === 'event') window.TW.inspector.openEvent(id, opts);
      else if (entityType === 'person') window.TW.inspector.openPerson(id, opts);
      else if (entityType === 'location') window.TW.inspector.openLocation(id, opts);
      else if (entityType === 'timeline') window.TW.inspector.openTimelineOverview?.();
      else if (entityType === 'source') window.location.href = `/sources/${id}/`;
      else if (entityType === 'story') window.TW.views?.openStoryTour?.(id);
    }
  }

  function _severityBadge(sev) {
    if (sev === 'error') return '<span class="tw-rd-sev tw-rd-sev-error">Error</span>';
    if (sev === 'warning') return '<span class="tw-rd-sev tw-rd-sev-warning">Warning</span>';
    return '<span class="tw-rd-sev tw-rd-sev-info">Info</span>';
  }

  function _renderScopeHeader() {
    const { scopeBadge, windowBadge, kpiQuestions, kpiDisputes, kpiNotes, kpiAnomalies } = _els();
    if (!dashboardData) return;
    const info = dashboardData.scope_info || {};
    const counts = dashboardData.summary_counts || {};

    if (scopeBadge) {
      const c = info.counts || {};
      scopeBadge.textContent = `${info.label || 'Workspace'} · ${c.events || 0} events · ${c.people || 0} people · ${c.locations || 0} places`;
    }
    if (windowBadge) {
      if (info.window_start_iso && info.window_end_iso) {
        windowBadge.textContent = `Window: ${info.window_start_iso} to ${info.window_end_iso}`;
        windowBadge.classList.remove('hidden');
      } else {
        windowBadge.classList.add('hidden');
      }
    }
    if (kpiQuestions) kpiQuestions.textContent = String(counts.open_questions || 0);
    if (kpiDisputes) kpiDisputes.textContent = String(counts.unresolved_disputes || 0);
    if (kpiNotes) kpiNotes.textContent = String((counts.researcher_notes || 0) + (counts.flagged_entities || 0));
    if (kpiAnomalies) kpiAnomalies.textContent = String((counts.deterministic_errors || 0) + (counts.deterministic_warnings || 0));
  }

  function _renderDeterministicList() {
    const { detList, detToggleBtn } = _els();
    if (!detList || !dashboardData) return;
    const { escapeHtml } = window.TW.utils;
    const all = dashboardData.deterministic_findings || [];
    const filtered = activeDetCategory === 'all'
      ? all
      : all.filter(f => f.category === activeDetCategory);

    document.querySelectorAll('[data-rd-det-cat]').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.rdDetCat === activeDetCategory);
    });

    if (detToggleBtn) {
      const labelSpan = detToggleBtn.querySelector('span');
      if (labelSpan) labelSpan.textContent = detExpanded ? `Hide Checks (${filtered.length})` : `Show Checks (${filtered.length})`;
      const icon = detToggleBtn.querySelector('i');
      if (icon) icon.className = detExpanded ? 'fa-solid fa-chevron-up' : 'fa-solid fa-chevron-down';
    }

    detList.classList.toggle('hidden', !detExpanded);
    if (!detExpanded) return;

    if (!filtered.length) {
      detList.innerHTML = `<div class="tw-rd-empty">No deterministic issues found in this category.</div>`;
      return;
    }

    detList.innerHTML = filtered.slice(0, 60).map(f => `
      <div class="tw-rd-finding-card">
        <div class="tw-rd-finding-top">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0;">
            ${_severityBadge(f.severity)}
            <span class="tw-chip" style="font-size:10.5px;">${escapeHtml(f.entity_type)}: ${escapeHtml(f.entity_label)}</span>
            <strong style="font-size:13px;color:var(--text-primary);">${escapeHtml(f.title)}</strong>
          </div>
          <div class="tw-rd-actions">
            <button type="button" class="tw-btn tw-btn-ghost" data-rd-jump="inspect" data-entity-type="${escapeHtml(f.entity_type)}" data-entity-id="${f.entity_id}" style="padding:3px 8px;font-size:11px;">
              <i class="fa-regular fa-eye"></i> Inspect
            </button>
            ${f.can_edit && ['event', 'person', 'location', 'timeline'].includes(f.entity_type) ? `
              <button type="button" class="tw-btn tw-btn-ghost" data-rd-jump="edit" data-entity-type="${escapeHtml(f.entity_type)}" data-entity-id="${f.entity_id}" style="padding:3px 8px;font-size:11px;">
                <i class="fa-solid fa-pen"></i> Edit
              </button>` : ''}
            ${f.can_edit ? `
              <button type="button" class="tw-btn tw-btn-soft" data-rd-log-det="${escapeHtml(f.id)}" style="padding:3px 8px;font-size:11px;">
                <i class="fa-solid fa-plus"></i> Log Finding…
              </button>` : ''}
          </div>
        </div>
        <div style="font-size:12.5px;color:var(--text-secondary);line-height:1.45;">${escapeHtml(f.detail)}</div>
      </div>
    `).join('');
  }

  function _renderAiResults() {
    const { aiResults, aiUsage } = _els();
    if (!aiResults) return;
    const { escapeHtml } = window.TW.utils;

    if (aiUsage) {
      if (lastAiUsage) {
        const inTok = Number(lastAiUsage.input_tokens || 0).toLocaleString();
        const outTok = Number(lastAiUsage.output_tokens || 0).toLocaleString();
        const usd = Number(lastAiUsage.estimated_cost_usd || 0);
        const costStr = usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(3)}`;
        aiUsage.textContent = `${inTok} in / ${outTok} out · ~${costStr}`;
        aiUsage.classList.remove('hidden');
      } else {
        aiUsage.classList.add('hidden');
      }
    }

    if (!aiReviewSummary && !aiFindings.length) {
      aiResults.classList.add('hidden');
      aiResults.innerHTML = '';
      return;
    }

    aiResults.classList.remove('hidden');
    const summaryHtml = aiReviewSummary
      ? `<div class="tw-rd-ai-summary"><strong>AI Historian Summary:</strong> ${escapeHtml(aiReviewSummary)}</div>`
      : '';

    const cardsHtml = aiFindings.length
      ? aiFindings.map(f => `
          <div class="tw-rd-finding-card tw-rd-ai-card" data-ai-finding-id="${escapeHtml(f.id)}">
            <div class="tw-rd-finding-top">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0;">
                ${_severityBadge(f.severity)}
                <span class="tw-chip" style="font-size:10.5px;background:var(--purple-soft);color:var(--purple);border-color:transparent;">AI Review</span>
                <span class="tw-chip" style="font-size:10.5px;">${escapeHtml(f.entity_type)}: ${escapeHtml(f.entity_label)}</span>
                <strong style="font-size:13px;color:var(--text-primary);">${escapeHtml(f.title)}</strong>
              </div>
              <div class="tw-rd-actions">
                <button type="button" class="tw-btn tw-btn-ghost" data-rd-jump="inspect" data-entity-type="${escapeHtml(f.entity_type)}" data-entity-id="${f.entity_id}" style="padding:3px 8px;font-size:11px;">
                  <i class="fa-regular fa-eye"></i> Inspect
                </button>
                <button type="button" class="tw-btn tw-btn-soft" data-rd-log-ai="${escapeHtml(f.id)}" data-log-kind="research_question" style="padding:3px 8px;font-size:11px;">
                  Log Follow-Up…
                </button>
                <button type="button" class="tw-btn tw-btn-soft" data-rd-log-ai="${escapeHtml(f.id)}" data-log-kind="researcher_note" style="padding:3px 8px;font-size:11px;">
                  Log Note…
                </button>
                ${['event', 'person', 'location'].includes(f.entity_type) ? `
                  <button type="button" class="tw-btn tw-btn-soft" data-rd-log-ai="${escapeHtml(f.id)}" data-log-kind="disputed_fact" style="padding:3px 8px;font-size:11px;color:var(--rose);">
                    Log Dispute…
                  </button>` : ''}
                <button type="button" class="tw-btn tw-btn-ghost" data-rd-dismiss-ai="${escapeHtml(f.id)}" style="padding:3px 6px;font-size:11px;" title="Dismiss from review list">&times;</button>
              </div>
            </div>
            <div style="font-size:12.5px;color:var(--text-secondary);line-height:1.45;">${escapeHtml(f.detail)}</div>
          </div>
        `).join('')
      : `<div class="tw-rd-empty">AI Historian review completed with no additional issues flagged for these instructions.</div>`;

    aiResults.innerHTML = summaryHtml + cardsHtml;
  }

  function _collectUnifiedQueueItems() {
    if (!dashboardData) return [];
    const items = [];

    (dashboardData.research_questions || []).forEach(q => {
      items.push({
        category: 'question',
        entity_type: q.entity_type,
        entity_id: q.entity_id,
        entity_label: q.entity_label,
        status: q.status,
        priority: q.priority,
        title: q.question,
        detail: q.answer ? `Answer: ${q.answer}` : '',
        raw: q,
      });
    });

    (dashboardData.disputed_facts || []).forEach(d => {
      items.push({
        category: 'dispute',
        entity_type: d.entity_type,
        entity_id: d.entity_id,
        entity_label: d.entity_label,
        status: d.is_resolved ? 'resolved' : 'open',
        title: `${d.field_label}: ${d.alternative_value}`,
        detail: [d.notes, d.source_title ? `Source: ${d.source_title}` : ''].filter(Boolean).join(' · '),
        raw: d,
      });
    });

    (dashboardData.researcher_notes || []).forEach(n => {
      items.push({
        category: 'note',
        entity_type: n.entity_type,
        entity_id: n.entity_id,
        entity_label: n.entity_label,
        status: 'open',
        title: n.label || (n.is_private ? 'Private Researcher Note' : 'Analytical Note'),
        detail: n.text,
        raw: n,
      });
    });

    (dashboardData.flagged_entities || []).forEach(f => {
      items.push({
        category: 'flagged',
        entity_type: f.entity_type,
        entity_id: f.entity_id,
        entity_label: f.entity_label,
        status: 'flagged',
        title: `Flagged for Follow-Up: ${f.entity_label}`,
        detail: 'Marked with needs_research=True.',
        raw: f,
      });
    });

    (dashboardData.deterministic_findings || []).forEach(a => {
      if (a.severity === 'info') return;
      items.push({
        category: 'anomaly',
        entity_type: a.entity_type,
        entity_id: a.entity_id,
        entity_label: a.entity_label,
        status: 'open',
        title: a.title,
        detail: a.detail,
        raw: a,
      });
    });

    return items;
  }

  function _renderQueue() {
    const { queueList, statusSelect, categorySelect, entityTypeSelect, searchInput } = _els();
    if (!queueList || !dashboardData) return;
    const { escapeHtml } = window.TW.utils;

    const statusFilter = statusSelect?.value || 'actionable';
    const catFilter = categorySelect?.value || 'all';
    const etypeFilter = entityTypeSelect?.value || 'all';
    const query = (searchInput?.value || '').trim().toLowerCase();

    const filtered = _collectUnifiedQueueItems().filter(item => {
      if (catFilter !== 'all' && item.category !== catFilter) return false;
      if (etypeFilter !== 'all') {
        if (etypeFilter === 'other') {
          if (['event', 'person', 'location'].includes(item.entity_type)) return false;
        } else if (item.entity_type !== etypeFilter) {
          return false;
        }
      }
      if (statusFilter === 'actionable') {
        if (item.status === 'answered' || item.status === 'resolved') return false;
      } else if (statusFilter === 'open') {
        if (item.status !== 'open' && item.status !== 'flagged') return false;
      } else if (statusFilter === 'deferred') {
        if (item.status !== 'deferred') return false;
      } else if (statusFilter === 'resolved') {
        if (item.status !== 'answered' && item.status !== 'resolved') return false;
      }
      if (query) {
        const hay = `${item.title} ${item.detail} ${item.entity_label}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });

    if (!filtered.length) {
      queueList.innerHTML = `<div class="tw-rd-empty">No research notes or follow-up items match the current filters.</div>`;
      return;
    }

    const catBadge = (item) => {
      if (item.category === 'question') {
        const p = item.raw.priority || 'medium';
        return `<span class="tw-chip" style="font-size:10px;background:var(--purple-soft);color:var(--purple);border-color:transparent;">Question · ${escapeHtml(p)}</span>`;
      }
      if (item.category === 'dispute') {
        return `<span class="tw-chip" style="font-size:10px;background:var(--rose-soft);color:var(--rose);border-color:transparent;">Disputed Fact</span>`;
      }
      if (item.category === 'note') {
        const priv = item.raw.is_private ? 'Private Note' : 'Researcher Note';
        return `<span class="tw-chip" style="font-size:10px;background:var(--emerald-soft);color:var(--emerald);border-color:transparent;">${priv}</span>`;
      }
      if (item.category === 'flagged') {
        return `<span class="tw-chip" style="font-size:10px;background:var(--amber-soft);color:var(--amber);border-color:transparent;">Needs Research</span>`;
      }
      return `<span class="tw-chip" style="font-size:10px;background:var(--amber-soft);color:var(--amber);border-color:transparent;">Anomaly</span>`;
    };

    queueList.innerHTML = filtered.map(item => {
      const r = item.raw;
      let actionHtml = `
        <button type="button" class="tw-btn tw-btn-ghost" data-rd-jump="inspect" data-entity-type="${escapeHtml(item.entity_type)}" data-entity-id="${item.entity_id}" style="padding:3px 8px;font-size:11px;">
          <i class="fa-regular fa-eye"></i> Inspect
        </button>
      `;
      if (r.can_edit && ['event', 'person', 'location', 'timeline'].includes(item.entity_type)) {
        actionHtml += `
          <button type="button" class="tw-btn tw-btn-ghost" data-rd-jump="edit" data-entity-type="${escapeHtml(item.entity_type)}" data-entity-id="${item.entity_id}" style="padding:3px 8px;font-size:11px;">
            <i class="fa-solid fa-pen"></i> Edit
          </button>`;
      }
      if (item.category === 'question' && r.can_edit) {
        if (r.status !== 'answered') {
          actionHtml += `<button type="button" class="tw-btn tw-btn-soft" data-rd-rq-status="${r.id}" data-next-status="answered" style="padding:3px 8px;font-size:11px;color:var(--emerald);">Resolve</button>`;
        } else {
          actionHtml += `<button type="button" class="tw-btn tw-btn-soft" data-rd-rq-status="${r.id}" data-next-status="open" style="padding:3px 8px;font-size:11px;">Reopen</button>`;
        }
        if (r.status === 'open') {
          actionHtml += `<button type="button" class="tw-btn tw-btn-ghost" data-rd-rq-status="${r.id}" data-next-status="deferred" style="padding:3px 8px;font-size:11px;">Defer</button>`;
        }
        actionHtml += `<button type="button" class="tw-btn tw-btn-ghost" data-rd-rq-delete="${r.id}" style="padding:3px 7px;font-size:11px;color:var(--rose);" title="Delete question">&times;</button>`;
      } else if (item.category === 'dispute' && r.can_edit) {
        actionHtml += `<button type="button" class="tw-btn tw-btn-soft" data-rd-df-toggle="${r.id}" style="padding:3px 8px;font-size:11px;">${r.is_resolved ? 'Reopen' : 'Resolve'}</button>`;
      } else if (item.category === 'flagged' && r.can_edit) {
        actionHtml += `<button type="button" class="tw-btn tw-btn-soft" data-rd-clear-flag="${escapeHtml(r.model_type)}" data-entity-id="${r.entity_id}" style="padding:3px 8px;font-size:11px;color:var(--emerald);">Clear Flag</button>`;
      } else if (item.category === 'anomaly' && r.can_edit) {
        actionHtml += `<button type="button" class="tw-btn tw-btn-soft" data-rd-log-det="${escapeHtml(r.id)}" style="padding:3px 8px;font-size:11px;">Log Follow-Up…</button>`;
      }

      const resolvedCls = (item.status === 'answered' || item.status === 'resolved') ? ' tw-rd-item-resolved' : '';
      return `
        <div class="tw-rd-queue-card${resolvedCls}">
          <div class="tw-rd-finding-top">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0;">
              ${catBadge(item)}
              <span class="tw-chip" style="font-size:10.5px;">${escapeHtml(item.entity_type)}: ${escapeHtml(item.entity_label)}</span>
              ${item.status === 'deferred' ? '<span class="tw-chip" style="font-size:10px;">Deferred</span>' : ''}
              ${(item.status === 'answered' || item.status === 'resolved') ? '<span class="tw-chip" style="font-size:10px;color:var(--emerald);">Resolved</span>' : ''}
            </div>
            <div class="tw-rd-actions">${actionHtml}</div>
          </div>
          <div style="font-size:13.5px;font-weight:600;color:var(--text-primary);">${escapeHtml(item.title)}</div>
          ${item.detail ? `<div style="font-size:12.5px;color:var(--text-secondary);line-height:1.45;white-space:pre-wrap;">${escapeHtml(item.detail)}</div>` : ''}
        </div>
      `;
    }).join('');
  }

  function _renderAll() {
    _renderScopeHeader();
    _renderDeterministicList();
    _renderAiResults();
    _renderQueue();
  }

  async function load() {
    const { view } = _els();
    if (!view) return;
    _showError('');
    try {
      const url = (_urls().researchDashboard || '/api/research-dashboard/') + '?' + _buildScopeQueryParams().toString();
      dashboardData = await _apiFetch(url, { method: 'GET' });
      _renderAll();
    } catch (err) {
      _showError(err.message);
    }
  }

  async function _runAiReview() {
    const { instructionsInput, modelSelect, runAiBtn } = _els();
    _showError('');
    _showAiBanner('');
    const apiKey = _persistApiKey();
    const model = modelSelect?.value || DEFAULT_GEMINI_MODEL;
    const instructions = (instructionsInput?.value || '').trim();
    const selectedTls = window.TW.api?.getSelectedTimelines?.() || [];

    const origHtml = runAiBtn ? runAiBtn.innerHTML : '';
    if (runAiBtn) {
      runAiBtn.disabled = true;
      runAiBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i><span>Reviewing...</span>';
    }

    try {
      const url = _urls().researchDashboardAiReview || '/api/research-dashboard/ai-review/';
      const res = await _apiFetch(url, {
        method: 'POST',
        body: JSON.stringify({
          timeline_ids: activeScope === 'workspace' ? [] : selectedTls,
          include_children: window.TW.state?.includeChildren !== false,
          scope: activeScope,
          instructions,
          api_key: apiKey,
          model,
        }),
      });
      if (dashboardData && Array.isArray(res.deterministic_findings)) {
        dashboardData.deterministic_findings = res.deterministic_findings;
        dashboardData.deterministic_summary = res.deterministic_summary || dashboardData.deterministic_summary;
      }
      aiFindings = res.ai_findings || [];
      aiReviewSummary = res.review_summary || '';
      lastAiUsage = res.usage || null;
      const modeNote = res.used_default_instructions
        ? 'Completed standard scoped AI Historian review.'
        : 'Completed custom-instruction AI Historian review.';
      _showAiBanner(`${modeNote} Review findings below and confirm any items you want to log.`, 'success');
      _renderAll();
    } catch (err) {
      if (err.data && Array.isArray(err.data.deterministic_findings) && dashboardData) {
        dashboardData.deterministic_findings = err.data.deterministic_findings;
        dashboardData.deterministic_summary = err.data.deterministic_summary || dashboardData.deterministic_summary;
        _renderDeterministicList();
      }
      _showAiBanner(err.message, 'error');
    } finally {
      if (runAiBtn) {
        runAiBtn.disabled = false;
        runAiBtn.innerHTML = origHtml;
      }
    }
  }

  function _syncLogKindFields() {
    const { logKind, logRqFields, logNoteFields, logDisputeFields } = _els();
    const kind = logKind?.value || 'research_question';
    logRqFields?.classList.toggle('hidden', kind !== 'research_question');
    logNoteFields?.classList.toggle('hidden', kind !== 'researcher_note');
    logDisputeFields?.classList.toggle('hidden', kind !== 'disputed_fact');
  }

  function _populateTargetEntityOptions(selectedType = 'event', selectedId = null) {
    const { logEntityType, logEntityId } = _els();
    const { escapeHtml } = window.TW.utils;
    if (!logEntityType || !logEntityId) return;
    const etype = logEntityType.value || selectedType;
    const ents = (dashboardData && dashboardData.scope_entities) || {};
    const list = etype === 'event' ? (ents.events || [])
      : etype === 'person' ? (ents.people || [])
      : etype === 'location' ? (ents.locations || [])
      : (ents.timelines || []);
    logEntityId.innerHTML = list.length
      ? list.map(o => `<option value="${o.id}" ${Number(o.id) === Number(selectedId) ? 'selected' : ''}>${escapeHtml(o.label)}</option>`).join('')
      : '<option value="">No editable records in scope</option>';
  }

  function openLogModal(prefill = {}) {
    const {
      logModal, logError, logKind, logLocked, logLockedLabel, logPicker,
      logEntityType, logRqFields, logNoteFields, logDisputeFields,
    } = _els();
    if (!logModal) return;
    if (logError) {
      logError.classList.add('hidden');
      logError.textContent = '';
    }

    const kind = prefill.record_kind || 'research_question';
    if (logKind) logKind.value = kind;

    if (prefill.entity_type && prefill.entity_id) {
      lockedTarget = {
        entity_type: prefill.entity_type,
        entity_id: Number(prefill.entity_id),
        entity_label: prefill.entity_label || `${prefill.entity_type} #${prefill.entity_id}`,
      };
      logLocked?.classList.remove('hidden');
      logPicker?.classList.add('hidden');
      if (logLockedLabel) logLockedLabel.textContent = `${lockedTarget.entity_type}: ${lockedTarget.entity_label}`;
    } else {
      lockedTarget = null;
      logLocked?.classList.add('hidden');
      logPicker?.classList.remove('hidden');
      if (logEntityType) logEntityType.value = 'event';
      _populateTargetEntityOptions('event', null);
    }

    const prioEl = document.getElementById('m-rd-log-priority');
    const qEl = document.getElementById('m-rd-log-question');
    const nLblEl = document.getElementById('m-rd-log-note-label');
    const nTxtEl = document.getElementById('m-rd-log-note-text');
    const nPrivEl = document.getElementById('m-rd-log-note-private');
    const dfFieldEl = document.getElementById('m-rd-log-dispute-field');
    const dfValEl = document.getElementById('m-rd-log-dispute-value');
    const dfNotesEl = document.getElementById('m-rd-log-dispute-notes');

    if (prioEl) prioEl.value = prefill.priority || 'medium';
    if (qEl) qEl.value = prefill.question || '';
    if (nLblEl) nLblEl.value = prefill.note_label || 'Researcher Note';
    if (nTxtEl) nTxtEl.value = prefill.note_text || prefill.question || '';
    if (nPrivEl) nPrivEl.checked = prefill.is_private !== false;
    if (dfFieldEl) dfFieldEl.value = prefill.dispute_field || 'claim';
    if (dfValEl) dfValEl.value = prefill.dispute_value || '';
    if (dfNotesEl) dfNotesEl.value = prefill.dispute_notes || '';

    _syncLogKindFields();
    logModal.classList.remove('hidden');
    if (kind === 'research_question') qEl?.focus();
    else if (kind === 'researcher_note') nTxtEl?.focus();
    else dfValEl?.focus();
  }

  async function _submitLogModal(e) {
    e.preventDefault();
    const { logModal, logError, logKind, logEntityType, logEntityId } = _els();
    if (logError) {
      logError.classList.add('hidden');
      logError.textContent = '';
    }
    const kind = logKind?.value || 'research_question';
    const targetType = lockedTarget ? lockedTarget.entity_type : (logEntityType?.value || '');
    const targetId = lockedTarget ? lockedTarget.entity_id : Number(logEntityId?.value || 0);
    if (!targetType || !targetId) {
      if (logError) {
        logError.textContent = 'Please select a target record.';
        logError.classList.remove('hidden');
      }
      return;
    }

    const body = {
      confirmed: true,
      record_kind: kind,
      entity_type: targetType,
      entity_id: targetId,
    };
    if (kind === 'research_question') {
      body.priority = document.getElementById('m-rd-log-priority')?.value || 'medium';
      body.question = (document.getElementById('m-rd-log-question')?.value || '').trim();
    } else if (kind === 'researcher_note') {
      body.label = (document.getElementById('m-rd-log-note-label')?.value || '').trim();
      body.text = (document.getElementById('m-rd-log-note-text')?.value || '').trim();
      body.is_private = Boolean(document.getElementById('m-rd-log-note-private')?.checked);
    } else {
      body.field_name = document.getElementById('m-rd-log-dispute-field')?.value || 'claim';
      body.alternative_value = (document.getElementById('m-rd-log-dispute-value')?.value || '').trim();
      body.notes = (document.getElementById('m-rd-log-dispute-notes')?.value || '').trim();
    }

    const submitBtn = document.getElementById('m-rd-log-submit');
    if (submitBtn) submitBtn.disabled = true;
    try {
      const url = _urls().researchDashboardLogFinding || '/api/research-dashboard/log-finding/';
      await _apiFetch(url, { method: 'POST', body: JSON.stringify(body) });
      logModal?.classList.add('hidden');
      window.TW.editor?.showToast?.('Research item logged.');
      await load();
    } catch (err) {
      if (logError) {
        logError.textContent = err.message;
        logError.classList.remove('hidden');
      }
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  }

  async function _openSummaryModal() {
    const { summaryModal, summaryPre, summaryIncludePrivate, statusSelect, categorySelect, searchInput } = _els();
    if (!summaryModal || !summaryPre) return;
    summaryPre.textContent = 'Generating summary...';
    summaryModal.classList.remove('hidden');
    try {
      const params = _buildScopeQueryParams({
        status: statusSelect?.value || '',
        category: categorySelect?.value || '',
        q: (searchInput?.value || '').trim(),
        include_private: summaryIncludePrivate?.checked === false ? 'false' : 'true',
      });
      const url = (_urls().researchDashboardSummary || '/api/research-dashboard/summary/') + '?' + params.toString();
      const res = await _apiFetch(url, { method: 'GET' });
      summaryPre.textContent = res.summary_markdown || '';
    } catch (err) {
      summaryPre.textContent = err.message;
    }
  }

  async function _updateQuestionStatus(rqId, nextStatus) {
    const rq = (dashboardData?.research_questions || []).find(q => Number(q.id) === Number(rqId));
    if (!rq) return;
    try {
      await _apiFetch(_urls().saveResearchQuestion || '/api/research-questions/save/', {
        method: 'POST',
        body: JSON.stringify({
          id: rq.id,
          entity_type: rq.model_type,
          entity_id: rq.entity_id,
          question: rq.question,
          answer: rq.answer || '',
          priority: rq.priority || 'medium',
          status: nextStatus,
        }),
      });
      window.TW.editor?.showToast?.(`Question marked ${nextStatus}.`);
      await load();
    } catch (err) {
      window.TW.editor?.showToast?.(err.message, true);
    }
  }

  async function _deleteQuestion(rqId) {
    if (!window.confirm('Delete this research question?')) return;
    try {
      await _apiFetch(`/api/research-questions/${rqId}/delete/`, { method: 'POST', body: '{}' });
      window.TW.editor?.showToast?.('Research question deleted.');
      await load();
    } catch (err) {
      window.TW.editor?.showToast?.(err.message, true);
    }
  }

  async function _toggleDisputeResolved(factId) {
    try {
      await _apiFetch(`/api/disputed-facts/${factId}/toggle-resolved/`, { method: 'POST', body: '{}' });
      window.TW.editor?.showToast?.('Dispute status updated.');
      await load();
    } catch (err) {
      window.TW.editor?.showToast?.(err.message, true);
    }
  }

  async function _clearNeedsResearchFlag(modelType, entityId) {
    try {
      await _apiFetch(_urls().researchDashboardToggleNeedsResearch || '/api/research-dashboard/toggle-needs-research/', {
        method: 'POST',
        body: JSON.stringify({ entity_type: modelType, entity_id: Number(entityId), needs_research: false }),
      });
      window.TW.editor?.showToast?.('Cleared Needs Research flag.');
      await load();
    } catch (err) {
      window.TW.editor?.showToast?.(err.message, true);
    }
  }

  function closeModals() {
    document.getElementById('m-rd-log-modal')?.classList.add('hidden');
    document.getElementById('m-rd-summary-modal')?.classList.add('hidden');
  }

  function _init() {
    const {
      view, modelSelect, detToggleBtn, statusSelect, categorySelect,
      entityTypeSelect, searchInput, logForm, logKind, logEntityType, summaryIncludePrivate,
    } = _els();
    if (!view) return;

    _loadSavedKeyAndModel();

    document.querySelectorAll('[data-rd-scope]').forEach(btn => {
      btn.addEventListener('click', () => {
        activeScope = btn.dataset.rdScope === 'workspace' ? 'workspace' : 'timeline';
        document.querySelectorAll('[data-rd-scope]').forEach(b => b.classList.toggle('active', b === btn));
        load();
      });
    });

    document.getElementById('m-rd-refresh-btn')?.addEventListener('click', () => load());
    document.getElementById('m-rd-new-followup-btn')?.addEventListener('click', () => openLogModal({ record_kind: 'research_question' }));
    document.getElementById('m-rd-summary-btn')?.addEventListener('click', _openSummaryModal);
    document.getElementById('m-rd-clear-key-btn')?.addEventListener('click', _clearSavedApiKey);
    document.getElementById('m-rd-clear-instr-btn')?.addEventListener('click', () => {
      const inp = document.getElementById('m-rd-instructions');
      if (inp) {
        inp.value = '';
        inp.focus();
      }
    });
    modelSelect?.addEventListener('change', (e) => {
      if (e.target.value) localStorage.setItem(MODEL_STORAGE, e.target.value);
    });

    document.querySelectorAll('[data-rd-preset]').forEach(btn => {
      btn.addEventListener('click', () => {
        const inp = document.getElementById('m-rd-instructions');
        if (inp) {
          inp.value = btn.dataset.rdPreset || '';
          inp.focus();
        }
      });
    });

    document.querySelectorAll('[data-rd-det-cat]').forEach(btn => {
      btn.addEventListener('click', () => {
        activeDetCategory = btn.dataset.rdDetCat || 'all';
        _renderDeterministicList();
      });
    });

    detToggleBtn?.addEventListener('click', () => {
      detExpanded = !detExpanded;
      _renderDeterministicList();
    });

    document.getElementById('m-rd-run-ai-btn')?.addEventListener('click', _runAiReview);

    [statusSelect, categorySelect, entityTypeSelect].forEach(el => {
      el?.addEventListener('change', _renderQueue);
    });
    searchInput?.addEventListener('input', _renderQueue);

    view.addEventListener('click', (e) => {
      const jumpBtn = e.target.closest('[data-rd-jump]');
      if (jumpBtn) {
        _jumpToEntity(jumpBtn.dataset.entityType, jumpBtn.dataset.entityId, jumpBtn.dataset.rdJump);
        return;
      }
      const detLogBtn = e.target.closest('[data-rd-log-det]');
      if (detLogBtn) {
        const f = (dashboardData?.deterministic_findings || []).find(x => x.id === detLogBtn.dataset.rdLogDet);
        if (f) {
          openLogModal({
            record_kind: 'research_question',
            entity_type: f.entity_type,
            entity_id: f.entity_id,
            entity_label: f.entity_label,
            question: f.suggested_question || f.detail,
            note_label: f.suggested_note_label || 'Data Hygiene',
            note_text: f.suggested_note_text || f.detail,
            dispute_field: f.suggested_dispute_field || 'claim',
            priority: f.severity === 'error' ? 'high' : 'medium',
          });
        }
        return;
      }
      const aiLogBtn = e.target.closest('[data-rd-log-ai]');
      if (aiLogBtn) {
        const f = aiFindings.find(x => x.id === aiLogBtn.dataset.rdLogAi);
        if (f) {
          openLogModal({
            record_kind: aiLogBtn.dataset.logKind || f.suggested_record_kind || 'research_question',
            entity_type: f.entity_type,
            entity_id: f.entity_id,
            entity_label: f.entity_label,
            priority: f.suggested_priority || 'medium',
            question: f.suggested_question || f.detail,
            note_label: f.suggested_note_label || 'AI Review',
            note_text: f.suggested_note_text || f.detail,
            dispute_field: f.suggested_dispute_field || 'claim',
            dispute_value: f.suggested_dispute_value || '',
            dispute_notes: f.detail,
          });
        }
        return;
      }
      const dismissBtn = e.target.closest('[data-rd-dismiss-ai]');
      if (dismissBtn) {
        aiFindings = aiFindings.filter(x => x.id !== dismissBtn.dataset.rdDismissAi);
        _renderAiResults();
        return;
      }
      const rqStatusBtn = e.target.closest('[data-rd-rq-status]');
      if (rqStatusBtn) {
        _updateQuestionStatus(rqStatusBtn.dataset.rdRqStatus, rqStatusBtn.dataset.nextStatus);
        return;
      }
      const rqDelBtn = e.target.closest('[data-rd-rq-delete]');
      if (rqDelBtn) {
        _deleteQuestion(rqDelBtn.dataset.rdRqDelete);
        return;
      }
      const dfBtn = e.target.closest('[data-rd-df-toggle]');
      if (dfBtn) {
        _toggleDisputeResolved(dfBtn.dataset.rdDfToggle);
        return;
      }
      const flagBtn = e.target.closest('[data-rd-clear-flag]');
      if (flagBtn) {
        _clearNeedsResearchFlag(flagBtn.dataset.rdClearFlag, flagBtn.dataset.entityId);
      }
    });

    logKind?.addEventListener('change', _syncLogKindFields);
    logEntityType?.addEventListener('change', () => _populateTargetEntityOptions(logEntityType.value, null));
    logForm?.addEventListener('submit', _submitLogModal);
    summaryIncludePrivate?.addEventListener('change', _openSummaryModal);

    document.getElementById('m-rd-summary-copy-btn')?.addEventListener('click', async () => {
      const txt = document.getElementById('m-rd-summary-pre')?.textContent || '';
      try {
        await navigator.clipboard.writeText(txt);
        window.TW.editor?.showToast?.('Summary copied to clipboard!');
      } catch {
        window.prompt('Copy summary:', txt);
      }
    });
    document.getElementById('m-rd-summary-download-btn')?.addEventListener('click', () => {
      const txt = document.getElementById('m-rd-summary-pre')?.textContent || '';
      const blob = new Blob([txt], { type: 'text/markdown;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'timewrit-research-summary.md';
      a.click();
      URL.revokeObjectURL(a.href);
    });
  }

  document.addEventListener('DOMContentLoaded', _init);
  window.TW.researchDashboard = { load, open: load, closeModals, openLogModal };
})();
