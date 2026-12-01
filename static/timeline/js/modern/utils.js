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

  function renderDisputedFacts(disputedMap, fieldName) {
    if (!disputedMap || !disputedMap[fieldName] || !disputedMap[fieldName].length) return '';
    return disputedMap[fieldName].map(d => {
      const src = d.source && d.source.title ? ` — <em>${escapeHtml(d.source.title)}</em>` : '';
      const notes = d.notes ? `<div style="margin-top:3px;opacity:.85;">${escapeHtml(d.notes)}</div>` : '';
      return `
        <div class="tw-dispute-box">
          <strong><i class="fa-solid fa-scale-unbalanced" style="color:var(--rose);margin-right:4px;"></i>Disputed:</strong>
          ${escapeHtml(d.alternative_value)}${src}${notes}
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
      const link = src.url
        ? ` <a href="${escapeHtml(src.url)}" target="_blank" rel="noopener" style="color:var(--accent-text);"><i class="fa-solid fa-arrow-up-right-from-square" style="font-size:10px;"></i></a>`
        : '';
      items.push(`<li style="margin-bottom:4px;"><strong>${escapeHtml(src.title)}</strong>${meta ? ` (${escapeHtml(meta)})` : ''}${link}</li>`);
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
    renderStatusBadge,
    renderDisputedFacts,
    renderSourcesList,
    getCsrfToken,
  };
})();
