(function () {
  'use strict';

  window.TW = window.TW || {};

  const STORAGE_KEY = 'tw_guide_tab';
  const VALID_TABS = new Set(['research', 'writing', 'reference']);

  function setTab(tabName) {
    const next = VALID_TABS.has(tabName) ? tabName : 'research';
    document.querySelectorAll('[data-guide-tab]').forEach(btn => {
      const isActive = btn.dataset.guideTab === next;
      btn.classList.toggle('active', isActive);
      btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
    });
    document.querySelectorAll('[data-guide-panel]').forEach(panel => {
      panel.classList.toggle('hidden', panel.dataset.guidePanel !== next);
    });
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch { /* ignore storage errors */ }
  }

  function open(tabName) {
    const modal = document.getElementById('m-guide-modal');
    if (!modal) return;
    let targetTab = tabName;
    if (!targetTab) {
      try {
        targetTab = localStorage.getItem(STORAGE_KEY) || 'research';
      } catch {
        targetTab = 'research';
      }
    }
    setTab(targetTab);
    modal.classList.remove('hidden');
  }

  function close() {
    document.getElementById('m-guide-modal')?.classList.add('hidden');
  }

  function init() {
    const modal = document.getElementById('m-guide-modal');
    if (!modal) return;

    document.getElementById('m-guide-btn')?.addEventListener('click', () => open());
    document.getElementById('m-guide-close')?.addEventListener('click', close);
    document.getElementById('m-guide-footer-close')?.addEventListener('click', close);

    modal.addEventListener('click', (e) => {
      if (e.target === modal) close();
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !modal.classList.contains('hidden')) {
        close();
        e.stopImmediatePropagation();
      }
    });

    document.querySelectorAll('[data-guide-tab]').forEach(btn => {
      btn.addEventListener('click', () => setTab(btn.dataset.guideTab));
    });
  }

  document.addEventListener('DOMContentLoaded', init);

  window.TW.guide = { open, close, setTab };
})();
