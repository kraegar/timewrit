(function () {
  'use strict';

  window.TW = window.TW || {};

  const MONTHS = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
  ];

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function renderMarkdown(text) {
    if (!text) return '';
    const html = typeof marked !== 'undefined'
      ? marked.parse(String(text), { breaks: true, gfm: true })
      : escapeHtml(text).replace(/\n/g, '<br>');
    return typeof DOMPurify !== 'undefined' ? DOMPurify.sanitize(html) : html;
  }

  function formatDate(isoStr, precision = 'exact', granularity = 'day') {
    if (!isoStr) return '';
    const parts = String(isoStr).split('T')[0].split('-');
    if (parts.length < 3) return isoStr;
    const year = parseInt(parts[0], 10);
    const month = parseInt(parts[1], 10);
    const day = parseInt(parts[2], 10);

    if (precision === 'decade') {
      return `${Math.floor(year / 10) * 10}s`;
    }

    let base;
    if (granularity === 'year') {
      base = `${year}`;
    } else if (granularity === 'month') {
      base = `${MONTHS[month - 1] || ''} ${year}`.trim();
    } else {
      base = `${MONTHS[month - 1] || ''} ${day}, ${year}`.trim();
    }

    if (precision === 'circa') return `c. ${base}`;
    if (precision === 'before') return `bef. ${base}`;
    if (precision === 'after') return `aft. ${base}`;
    return base;
  }

  function renderStatusBadge(status) {
    const map = {
      verified: ['Verified', 'tw-status-verified', 'fa-circle-check'],
      unverified: ['Unverified', 'tw-status-unverified', 'fa-circle-question'],
      estimate: ['Estimate', 'tw-status-estimate', 'fa-compass'],
      disputed: ['Disputed', 'tw-status-disputed', 'fa-triangle-exclamation'],
    };
    const [label, cls, icon] = map[status] || map.unverified;
    return `<span class="tw-status-pill ${cls}"><i class="fa-solid ${icon}"></i>${label}</span>`;
  }

  function computeAgeAtDate(birthIso, eventIso) {
    if (!birthIso || !eventIso) return null;
    const bParts = String(birthIso).split('T')[0].split('-').map(n => parseInt(n, 10));
    const eParts = String(eventIso).split('T')[0].split('-').map(n => parseInt(n, 10));
    if (bParts.length < 3 || eParts.length < 3) return null;
    if (bParts.some(Number.isNaN) || eParts.some(Number.isNaN)) return null;
    let age = eParts[0] - bParts[0];
    if (eParts[1] < bParts[1] || (eParts[1] === bParts[1] && eParts[2] < bParts[2])) {
      age -= 1;
    }
    return age >= 0 ? age : null;
  }

  function renderSourceTierBadge(tier, label) {
    if (!tier || tier === 'unspecified') return '';
    const styles = {
      primary:      ['Primary',      '#047857', 'rgba(16,185,129,.14)', 'rgba(16,185,129,.35)', 'Primary / Eyewitness — created close to the event. Indicates proximity, not automatic truth; eyewitnesses can still err or conflict.'],
      contemporary: ['Contemporary', '#1d4ed8', 'rgba(37,99,235,.12)',  'rgba(37,99,235,.32)',  'Contemporary Press — published around the time of the event. Indicates proximity, not automatic truth; period reporting may reflect bias or rumor.'],
      memoir:       ['Memoir',       '#b45309', 'rgba(217,119,6,.13)',  'rgba(217,119,6,.34)',  'Late Memoir / Retrospective — recorded years later. Indicates source type, not automatic truth; memory can fade or be colored by hindsight.'],
      secondary:    ['Secondary',    '#475569', 'rgba(100,116,139,.13)','rgba(100,116,139,.32)','Secondary Book / Study — later historical analysis. Indicates source type, not automatic truth; well-researched secondary studies can be highly reliable.'],
      folklore:     ['Folklore',     '#be123c', 'rgba(225,29,72,.12)',  'rgba(225,29,72,.32)',  'Folklore / Legend — oral tradition or popular myth. Useful cultural evidence, though rarely verifiable as literal fact.'],
    };
    const [fallbackLabel, fg, bg, border, tip] = styles[tier] || styles.secondary;
    const text = label || fallbackLabel;
    return `<span title="${escapeHtml(tip)}" style="cursor:help;display:inline-flex;align-items:center;padding:1px 6px;border-radius:999px;font-size:10px;font-weight:700;letter-spacing:.02em;color:${fg};background:${bg};border:1px solid ${border};vertical-align:middle;">${escapeHtml(text)}</span>`;
  }

  function renderDisputedFacts(disputedMap, fieldName, canEdit = null) {
    if (!disputedMap || !disputedMap[fieldName] || !disputedMap[fieldName].length) return '';
    const hasEdit = canEdit !== null
      ? Boolean(canEdit)
      : Boolean(window.TIMEWRIT_CONFIG && (window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff));
    return disputedMap[fieldName].map(d => {
      const srcObj = d.source && typeof d.source === 'object' ? d.source : null;
      const srcTitle = srcObj && srcObj.title ? escapeHtml(srcObj.title) : 'Attributed Account';
      const tierBadge = srcObj ? renderSourceTierBadge(srcObj.source_tier, srcObj.source_tier_label) : '';
      const srcLink = srcObj && srcObj.url
        ? ` <a href="${escapeHtml(srcObj.url)}" target="_blank" rel="noopener" style="color:var(--accent-text);" title="Open source"><i class="fa-solid fa-arrow-up-right-from-square" style="font-size:10px;"></i></a>`
        : '';
      const actionsHtml = (hasEdit && d.id)
        ? `<div style="display:inline-flex;align-items:center;gap:2px;flex-shrink:0;">
             <button type="button" data-edit-disputed-fact="${d.id}" data-df-field="${escapeHtml(d.field_name || fieldName)}" data-df-source="${d.source_id || (srcObj && srcObj.id) || ''}" data-df-val="${escapeHtml(d.alternative_value || '')}" data-df-notes="${escapeHtml(d.notes || '')}" title="Edit competing account" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:2px 4px;font-size:11px;"><i class="fa-solid fa-pen"></i></button>
             <button type="button" data-toggle-resolve-dispute="${d.id}" title="Mark dispute resolved" style="border:none;background:transparent;color:var(--emerald);cursor:pointer;padding:2px 4px;font-size:11.5px;"><i class="fa-solid fa-check"></i></button>
             <button type="button" data-delete-disputed-fact="${d.id}" title="Remove competing account" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;">&times;</button>
           </div>`
        : '';
      const notes = d.notes ? `<div style="margin-top:4px;font-size:11.5px;color:var(--text-secondary);font-style:italic;">${escapeHtml(d.notes)}</div>` : '';
      return `
        <div class="tw-dispute-box" style="margin-top:8px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px;">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:11.5px;">
              <i class="fa-solid fa-scale-unbalanced" style="color:var(--rose);"></i>
              <strong>${srcTitle}</strong>${srcLink}
              ${tierBadge}
            </div>
            ${actionsHtml}
          </div>
          <div style="font-size:12.5px;line-height:1.5;">${escapeHtml(d.alternative_value)}</div>
          ${notes}
        </div>`;
    }).join('');
  }

  function renderSourcesList(sourceRefs) {
    const seen = new Set();
    const items = [];
    (sourceRefs || []).forEach(ref => {
      const id = typeof ref === 'object' && ref ? ref.id : ref;
      if (!id || seen.has(id)) return;
      seen.add(id);
      const src = window.TW.state.sourcesById[id] || (typeof ref === 'object' ? ref : null);
      if (!src) return;
      const meta = [src.author, src.publication_date].filter(Boolean).join(', ');
      const tierBadge = renderSourceTierBadge(src.source_tier, src.source_tier_label);
      const link = src.url
        ? ` <a href="${escapeHtml(src.url)}" target="_blank" rel="noopener" style="color:var(--accent-text);" title="External link"><i class="fa-solid fa-arrow-up-right-from-square" style="font-size:10px;"></i></a>`
        : '';
      const titleHtml = src.id
        ? `<a href="/sources/${src.id}/" style="color:var(--text-primary);font-weight:700;" title="Cross-examine this source">${escapeHtml(src.title)}</a>`
        : `<strong>${escapeHtml(src.title)}</strong>`;
      items.push(`<li style="margin-bottom:5px;">${titleHtml}${meta ? ` (${escapeHtml(meta)})` : ''} ${tierBadge}${link}</li>`);
    });
    if (!items.length) return '';
    return `
      <div>
        <div class="tw-section-label">Citations &amp; Sources</div>
        <ol style="margin:0;padding-left:18px;font-size:12.5px;color:var(--text-secondary);">${items.join('')}</ol>
      </div>`;
  }

  function getCsrfToken() {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    if (match) return decodeURIComponent(match[1]);
    return (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.csrfToken) || '';
  }

  window.TW.utils = {
    escapeHtml,
    renderMarkdown,
    formatDate,
    computeAgeAtDate,
    renderStatusBadge,
    renderSourceTierBadge,
    renderDisputedFacts,
    renderSourcesList,
    getCsrfToken,
  };
})();
