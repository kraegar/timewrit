(function () {
  'use strict';

  window.TW = window.TW || {};

  let lastValidatedPayload = null;

  function _urls() {
    return (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.urls) || {};
  }

  function _csrf() {
    return (window.TIMEWRIT_CONFIG && window.TIMEWRIT_CONFIG.csrfToken) || '';
  }

  function _els() {
    return {
      modal: document.getElementById('m-json-import-modal'),
      err: document.getElementById('m-ji-error'),
      ok: document.getElementById('m-ji-success'),
      fileInput: document.getElementById('m-ji-file-input'),
      jsonInput: document.getElementById('m-ji-json-input'),
      previewWrap: document.getElementById('m-ji-preview-wrap'),
      summaryBody: document.getElementById('m-ji-summary-body'),
      warnings: document.getElementById('m-ji-warnings'),
      previewBtn: document.getElementById('m-ji-preview-btn'),
      commitBtn: document.getElementById('m-ji-commit-btn'),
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

  function _resetPreview() {
    const { previewWrap, summaryBody, warnings, commitBtn } = _els();
    lastValidatedPayload = null;
    if (previewWrap) previewWrap.classList.add('hidden');
    if (summaryBody) summaryBody.innerHTML = '';
    if (warnings) {
      warnings.classList.add('hidden');
      warnings.textContent = '';
    }
    if (commitBtn) commitBtn.disabled = true;
  }

  function _renderSummary(summary, warningsList) {
    const { previewWrap, summaryBody, warnings, commitBtn } = _els();
    if (!summaryBody || !previewWrap) return;
    summaryBody.innerHTML = '';

    const entries = Object.entries(summary || {}).filter(
      ([, c]) => (c.created || 0) + (c.updated || 0) + (c.skipped || 0) > 0
    );

    if (entries.length === 0) {
      const tr = document.createElement('tr');
      tr.innerHTML = '<td colspan="4" style="padding:8px;color:var(--text-muted);font-style:italic;">No records detected in bundle.</td>';
      summaryBody.appendChild(tr);
    } else {
      entries.forEach(([key, counts]) => {
        const tr = document.createElement('tr');
        tr.style.borderBottom = '1px solid var(--border-subtle)';
        const label = key.replace(/_/g, ' ').replace(/\b\w/g, ch => ch.toUpperCase());
        tr.innerHTML = `
          <td style="padding:5px 8px;font-weight:600;">${label}</td>
          <td style="padding:5px 8px;text-align:right;color:var(--emerald);">${counts.created || 0}</td>
          <td style="padding:5px 8px;text-align:right;color:var(--accent-text);">${counts.updated || 0}</td>
          <td style="padding:5px 8px;text-align:right;color:var(--text-muted);">${counts.skipped || 0}</td>
        `;
        summaryBody.appendChild(tr);
      });
    }

    if (warnings && Array.isArray(warningsList) && warningsList.length > 0) {
      warnings.textContent = warningsList.join('\n');
      warnings.classList.remove('hidden');
    } else if (warnings) {
      warnings.classList.add('hidden');
    }

    previewWrap.classList.remove('hidden');
    if (commitBtn) commitBtn.disabled = false;
  }

  async function _runImport(mode) {
    const { jsonInput, previewBtn, commitBtn } = _els();
    const url = _urls().importFullJson;
    if (!url) return;

    let parsed;
    try {
      parsed = JSON.parse((jsonInput?.value || '').trim());
    } catch (e) {
      _showError(`Invalid JSON: ${e.message}`);
      return;
    }

    _showError('');
    _showSuccess('');
    if (previewBtn) previewBtn.disabled = true;
    if (commitBtn) commitBtn.disabled = true;

    try {
      const resp = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': _csrf(),
        },
        body: JSON.stringify({ mode, bundle: parsed }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        const errText = (data.errors && data.errors.length) ? data.errors.join('\n') : (data.error || 'Import validation failed.');
        _showError(errText);
        if (mode === 'dry_run') _resetPreview();
        return;
      }

      _renderSummary(data.summary, data.warnings);
      if (mode === 'dry_run') {
        lastValidatedPayload = parsed;
      } else {
        _showSuccess('JSON bundle committed successfully!');
        if (window.TW.editor?.showToast) {
          window.TW.editor.showToast('Full JSON import committed.');
        }
        if (window.TW.api?.reloadWorkspace) {
          window.TW.api.reloadWorkspace();
        } else {
          setTimeout(() => window.location.reload(), 600);
        }
      }
    } catch (e) {
      _showError(`Network error: ${e.message}`);
    } finally {
      if (previewBtn) previewBtn.disabled = false;
      if (commitBtn) commitBtn.disabled = !lastValidatedPayload;
    }
  }

  function open() {
    const { modal } = _els();
    if (!modal) return;
    _showError('');
    _showSuccess('');
    _resetPreview();
    modal.classList.remove('hidden');
  }

  function close() {
    const { modal } = _els();
    if (modal) modal.classList.add('hidden');
  }

  function init() {
    const { modal, fileInput, jsonInput, previewBtn, commitBtn } = _els();
    if (!modal) return;

    document.getElementById('m-ji-close')?.addEventListener('click', close);
    document.getElementById('m-ji-cancel')?.addEventListener('click', close);
    modal.addEventListener('click', (e) => {
      if (e.target === modal) close();
    });

    fileInput?.addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const text = await file.text();
        if (jsonInput) jsonInput.value = text;
        _resetPreview();
        _showError('');
      } catch (err) {
        _showError(`Failed to read file: ${err.message}`);
      }
    });

    jsonInput?.addEventListener('input', () => {
      _resetPreview();
    });

    previewBtn?.addEventListener('click', () => _runImport('dry_run'));
    commitBtn?.addEventListener('click', () => _runImport('commit'));
  }

  document.addEventListener('DOMContentLoaded', init);

  window.TW.jsonImport = { open, close };
})();
