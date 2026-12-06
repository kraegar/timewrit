(function () {
  'use strict';

  window.TW = window.TW || {};

  const TIER_META = {
    definite: {
      label: 'Definite',
      badgeBg: 'var(--emerald-soft)',
      badgeColor: 'var(--emerald)',
      icon: 'fa-circle-check',
    },
    probable: {
      label: 'Probable',
      badgeBg: 'var(--amber-soft)',
      badgeColor: 'var(--amber)',
      icon: 'fa-circle-exclamation',
    },
    possible: {
      label: 'Possible',
      badgeBg: 'var(--accent-soft)',
      badgeColor: 'var(--accent-text)',
      icon: 'fa-circle-question',
    },
  };

  let activeType = 'person';
  let currentData = null;

  function _els() {
    return {
      modal: document.getElementById('m-duplicates-modal'),
      body: document.getElementById('m-dup-body'),
      err: document.getElementById('m-dup-error'),
      scannedInfo: document.getElementById('m-dup-scanned-info'),
      tlSelect: document.getElementById('m-dup-timeline-select'),
      refreshBtn: document.getElementById('m-dup-refresh-btn'),
      countDef: document.getElementById('m-dup-count-definite'),
      countProb: document.getElementById('m-dup-count-probable'),
      countPoss: document.getElementById('m-dup-count-possible'),
    };
  }

  function _populateTimelines() {
    const { tlSelect } = _els();
    if (!tlSelect) return;
    const prev = tlSelect.value;
    const metas = (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.timelinesMeta) || [];
    const { escapeHtml } = window.TW.utils;
    const opts = ['<option value="">All Editable Records</option>'];
    metas.forEach((tl) => {
      opts.push(`<option value="${tl.id}">${escapeHtml(tl.name)}</option>`);
    });
    tlSelect.innerHTML = opts.join('');
    if (prev && Array.from(tlSelect.options).some(o => o.value === prev)) {
      tlSelect.value = prev;
    } else {
      const checkedTls = Array.from(document.querySelectorAll('.m-timeline-cb:checked'));
      if (checkedTls.length === 1) {
        tlSelect.value = checkedTls[0].value;
      }
    }
  }

  function _updateCounts(counts) {
    const { countDef, countProb, countPoss } = _els();
    const c = counts || {};
    if (countDef) countDef.textContent = String(c.definite || 0);
    if (countProb) countProb.textContent = String(c.probable || 0);
    if (countPoss) countPoss.textContent = String(c.possible || 0);
  }

  function _renderEntityCard(rec, etype, sideLabel) {
    const { escapeHtml } = window.TW.utils;
    const rows = [];

    if (etype === 'person') {
      if (rec.disambiguation) {
        rows.push(`<div><span style="color:var(--text-muted);">Note:</span> ${escapeHtml(rec.disambiguation)}</div>`);
      }
      const dates = [
        rec.birth_date ? `b. ${escapeHtml(rec.birth_date)}` : '',
        rec.death_date ? `d. ${escapeHtml(rec.death_date)}` : '',
      ].filter(Boolean).join(' · ');
      rows.push(`<div><span style="color:var(--text-muted);">Dates:</span> ${dates || '<em>None</em>'}</div>`);
      const aliases = (rec.aliases && rec.aliases.length)
        ? rec.aliases.map(a => `<span class="tw-chip" style="font-size:10.5px;">${escapeHtml(a)}</span>`).join(' ')
        : '<em style="color:var(--text-muted);">None</em>';
      rows.push(`<div style="display:flex;flex-wrap:wrap;align-items:center;gap:4px;"><span style="color:var(--text-muted);">Aliases:</span> ${aliases}</div>`);
    } else if (etype === 'location') {
      if (rec.parent_name) {
        rows.push(`<div><span style="color:var(--text-muted);">Parent:</span> ${escapeHtml(rec.parent_name)}</div>`);
      }
      rows.push(`<div><span style="color:var(--text-muted);">Coords:</span> ${rec.coordinates ? `<code>${escapeHtml(rec.coordinates)}</code>` : '<em style="color:var(--text-muted);">None</em>'}</div>`);
      const dates = [
        rec.established_date ? `est. ${escapeHtml(rec.established_date)}` : '',
        rec.ceased_date ? `ceased ${escapeHtml(rec.ceased_date)}` : '',
      ].filter(Boolean).join(' · ');
      if (dates) rows.push(`<div><span style="color:var(--text-muted);">Dates:</span> ${dates}</div>`);
      const aliases = (rec.aliases && rec.aliases.length)
        ? rec.aliases.map(a => `<span class="tw-chip" style="font-size:10.5px;">${escapeHtml(a)}</span>`).join(' ')
        : '<em style="color:var(--text-muted);">None</em>';
      rows.push(`<div style="display:flex;flex-wrap:wrap;align-items:center;gap:4px;"><span style="color:var(--text-muted);">Aliases:</span> ${aliases}</div>`);
    } else {
      rows.push(`<div><span style="color:var(--text-muted);">Author:</span> ${rec.author ? escapeHtml(rec.author) : '<em style="color:var(--text-muted);">None</em>'}</div>`);
      rows.push(`<div><span style="color:var(--text-muted);">Date:</span> ${rec.publication_date ? escapeHtml(rec.publication_date) : '<em style="color:var(--text-muted);">None</em>'}</div>`);
      if (rec.source_tier) {
        rows.push(`<div><span style="color:var(--text-muted);">Tier:</span> ${escapeHtml(rec.source_tier)}</div>`);
      }
    }

    return `
      <div style="padding:10px 12px;border:1px solid var(--border-subtle);border-radius:8px;background:var(--bg-surface);display:flex;flex-direction:column;gap:6px;min-width:0;">
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px;">
          <div style="font-weight:700;font-size:13.5px;color:var(--text-primary);word-break:break-word;">${escapeHtml(rec.label)}</div>
          <span class="tw-chip" style="font-size:10px;flex-shrink:0;">${sideLabel} #${rec.id}</span>
        </div>
        <div style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
          ${rows.join('')}
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:2px;">
          <span class="tw-chip" style="font-size:10.5px;"><strong>${rec.event_count || 0}</strong>&nbsp;Events</span>
          <span class="tw-chip" style="font-size:10.5px;"><strong>${rec.citation_count || 0}</strong>&nbsp;Citations</span>
        </div>
      </div>
    `;
  }

  function _renderPairCard(pair) {
    const { escapeHtml } = window.TW.utils;
    const meta = TIER_META[pair.confidence_tier] || TIER_META.possible;
    const pct = Math.round(Number(pair.score || 0) * 100);
    const reasonsHtml = (pair.reasons || [])
      .map(r => `<span class="tw-chip" style="font-size:11px;">${escapeHtml(r)}</span>`)
      .join('');

    return `
      <div class="tw-card" data-dup-pair-key="${escapeHtml(pair.pair_key)}" style="padding:12px 14px;display:flex;flex-direction:column;gap:10px;">
        <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;">
          <div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;">
            <span class="tw-chip" style="background:${meta.badgeBg};color:${meta.badgeColor};border-color:transparent;font-weight:700;">
              <i class="fa-solid ${meta.icon}" style="margin-right:4px;"></i>${meta.label} · ${pct}%
            </span>
            ${reasonsHtml}
          </div>
        </div>

        <div style="display:grid;grid-template-columns:repeat(auto-fit, minmax(250px, 1fr));gap:10px;">
          ${_renderEntityCard(pair.left, pair.entity_type, 'Left')}
          ${_renderEntityCard(pair.right, pair.entity_type, 'Right')}
        </div>

        <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:flex-end;gap:8px;padding-top:4px;border-top:1px solid var(--border-subtle);">
          <button type="button" class="tw-btn tw-btn-ghost" data-dup-action="dismiss" data-left-id="${pair.left.id}" data-right-id="${pair.right.id}" data-pair-key="${escapeHtml(pair.pair_key)}" data-tier="${pair.confidence_tier}">
            <i class="fa-solid fa-ban"></i> Not a Duplicate
          </button>
          <button type="button" class="tw-btn tw-btn-soft" data-dup-action="keep-right" data-left-id="${pair.left.id}" data-right-id="${pair.right.id}">
            <i class="fa-solid fa-arrow-right"></i> Keep Right (Merge Left)
          </button>
          <button type="button" class="tw-btn tw-btn-primary" data-dup-action="keep-left" data-left-id="${pair.left.id}" data-right-id="${pair.right.id}">
            <i class="fa-solid fa-arrow-left"></i> Keep Left (Merge Right)
          </button>
        </div>
      </div>
    `;
  }

  function _renderResults(data) {
    const { body, scannedInfo } = _els();
    if (!body) return;

    currentData = data;
    _updateCounts(data.counts);
    if (scannedInfo) {
      scannedInfo.textContent = `Scanned ${data.total_scanned || 0} editable ${data.entity_type}(s)`;
    }

    const total = (data.counts && data.counts.total) || 0;
    if (total === 0) {
      body.innerHTML = `
        <div style="padding:36px 18px;text-align:center;color:var(--text-muted);display:flex;flex-direction:column;align-items:center;gap:8px;">
          <i class="fa-solid fa-circle-check" style="font-size:28px;color:var(--emerald);"></i>
          <div style="font-weight:700;color:var(--text-primary);">No duplicate candidates found</div>
          <div style="font-size:12.5px;">All editable ${data.entity_type} records in this scope look distinct (or were dismissed in this session).</div>
        </div>
      `;
      return;
    }

    const sections = [];
    ['definite', 'probable', 'possible'].forEach((tier) => {
      const list = data[tier] || [];
      if (!list.length) return;
      const meta = TIER_META[tier];
      sections.push(`
        <section data-dup-tier-section="${tier}" style="display:flex;flex-direction:column;gap:10px;">
          <div style="display:flex;align-items:center;gap:8px;font-weight:700;font-size:13px;color:var(--text-primary);">
            <span class="tw-chip" style="background:${meta.badgeBg};color:${meta.badgeColor};border-color:transparent;">
              <i class="fa-solid ${meta.icon}" style="margin-right:4px;"></i>${meta.label}
            </span>
            <span style="color:var(--text-muted);font-weight:500;font-size:12px;">${list.length} candidate pair(s)</span>
          </div>
          ${list.map(_renderPairCard).join('')}
        </section>
      `);
    });

    body.innerHTML = sections.join('');
    _wireActionButtons();
  }

  async function _executeMerge(survivorId, absorbedId, btnEl) {
    const { err } = _els();
    if (err) err.classList.add('hidden');
    const card = btnEl.closest('[data-dup-pair-key]');
    const buttons = card ? Array.from(card.querySelectorAll('button[data-dup-action]')) : [btnEl];
    buttons.forEach(b => { b.disabled = true; });

    try {
      const execUrl = window.TIMEWRIT_CONFIG?.urls?.mergeExecute || '/api/merge/execute/';
      const resp = await fetch(execUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': window.TW.utils.getCsrfToken(),
        },
        body: JSON.stringify({
          entity_type: activeType,
          survivor_id: survivorId,
          absorbed_id: absorbedId,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Merge failed');

      window.TW.editor?.invalidateOptionsCache?.();
      window.TW.editor?.showToast?.('Duplicate records merged successfully!');
      if (window.TW.app?.refresh) {
        await window.TW.app.refresh({ preserveWindow: true });
      }
      await scan();
    } catch (e) {
      if (err) {
        err.textContent = e.message || 'Merge failed';
        err.classList.remove('hidden');
      }
      buttons.forEach(b => { b.disabled = false; });
    }
  }

  async function _dismissPair(leftId, rightId, pairKey, tier, btnEl) {
    const { err, body } = _els();
    if (err) err.classList.add('hidden');
    btnEl.disabled = true;

    try {
      const dismissUrl = window.TIMEWRIT_CONFIG?.urls?.dismissDuplicate || '/api/duplicates/dismiss/';
      const resp = await fetch(dismissUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': window.TW.utils.getCsrfToken(),
        },
        body: JSON.stringify({
          entity_type: activeType,
          left_id: leftId,
          right_id: rightId,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Could not dismiss pair');

      if (currentData && currentData[tier]) {
        currentData[tier] = currentData[tier].filter(p => p.pair_key !== pairKey);
        currentData.counts[tier] = currentData[tier].length;
        currentData.counts.total =
          (currentData.counts.definite || 0) +
          (currentData.counts.probable || 0) +
          (currentData.counts.possible || 0);
        _renderResults(currentData);
      } else {
        body?.querySelector(`[data-dup-pair-key="${CSS.escape(pairKey)}"]`)?.remove();
      }
      window.TW.editor?.showToast?.('Marked as not a duplicate for this session.');
    } catch (e) {
      if (err) {
        err.textContent = e.message || 'Dismiss failed';
        err.classList.remove('hidden');
      }
      btnEl.disabled = false;
    }
  }

  function _wireActionButtons() {
    const { body } = _els();
    if (!body) return;
    body.querySelectorAll('button[data-dup-action]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const action = btn.dataset.dupAction;
        const leftId = Number(btn.dataset.leftId);
        const rightId = Number(btn.dataset.rightId);
        if (action === 'keep-left') {
          _executeMerge(leftId, rightId, btn);
        } else if (action === 'keep-right') {
          _executeMerge(rightId, leftId, btn);
        } else if (action === 'dismiss') {
          _dismissPair(leftId, rightId, btn.dataset.pairKey, btn.dataset.tier, btn);
        }
      });
    });
  }

  async function scan() {
    const { body, err, tlSelect, refreshBtn } = _els();
    if (!body) return;
    if (err) err.classList.add('hidden');
    if (refreshBtn) refreshBtn.disabled = true;
    body.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin" style="margin-right:6px;"></i>Scanning for duplicate candidates...</div>';

    try {
      const baseUrl = window.TIMEWRIT_CONFIG?.urls?.duplicates || '/api/duplicates/';
      const params = new URLSearchParams({ type: activeType });
      if (tlSelect && tlSelect.value) {
        params.set('timeline_id', tlSelect.value);
      }
      const resp = await fetch(`${baseUrl}?${params.toString()}`);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Duplicate scan failed');
      _renderResults(data);
    } catch (e) {
      _updateCounts({});
      body.innerHTML = '';
      if (err) {
        err.textContent = e.message || 'Duplicate scan failed';
        err.classList.remove('hidden');
      }
    } finally {
      if (refreshBtn) refreshBtn.disabled = false;
    }
  }

  function close() {
    const { modal } = _els();
    modal?.classList.add('hidden');
  }

  function open(initialType) {
    const { modal } = _els();
    if (!modal) return;
    if (initialType && ['person', 'location', 'source'].includes(initialType)) {
      activeType = initialType;
    }
    document.querySelectorAll('[data-dup-type]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.dupType === activeType);
    });
    _populateTimelines();
    modal.classList.remove('hidden');
    scan();
  }

  function init() {
    const { modal, tlSelect, refreshBtn } = _els();
    if (!modal) return;

    document.getElementById('m-dup-close')?.addEventListener('click', close);
    document.getElementById('m-dup-footer-close')?.addEventListener('click', close);
    modal.addEventListener('click', (e) => {
      if (e.target === modal) close();
    });

    document.querySelectorAll('[data-dup-type]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const next = btn.dataset.dupType;
        if (!next || next === activeType) return;
        activeType = next;
        document.querySelectorAll('[data-dup-type]').forEach((b) => {
          b.classList.toggle('active', b.dataset.dupType === activeType);
        });
        scan();
      });
    });

    tlSelect?.addEventListener('change', scan);
    refreshBtn?.addEventListener('click', scan);
  }

  window.TW.duplicates = { open, close, scan };
  document.addEventListener('DOMContentLoaded', init);
})();
