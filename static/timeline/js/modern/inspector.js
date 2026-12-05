(function () {
  'use strict';

  window.TW = window.TW || {};

  function _openDrawer(eyebrow, title, adminUrl, bodyHtml, editTarget = null) {
    const drawer = document.getElementById('m-inspector');
    const backdrop = document.getElementById('m-inspector-backdrop');
    const eyebrowEl = document.getElementById('m-inspector-eyebrow');
    const titleEl = document.getElementById('m-inspector-title');
    const bodyEl = document.getElementById('m-inspector-body');
    const adminLink = document.getElementById('m-inspector-admin-link');
    const editBtn = document.getElementById('m-inspector-edit-btn');

    eyebrowEl.textContent = eyebrow;
    titleEl.textContent = title;
    bodyEl.innerHTML = bodyHtml;

    if (editBtn) {
      const allowEdit = editTarget && (
        typeof editTarget.canEdit === 'boolean'
          ? editTarget.canEdit
          : Boolean(window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff)
      );
      if (allowEdit) {
        editBtn.classList.remove('hidden');
        editBtn.onclick = () => {
          if (editTarget.type === 'event') window.TW.editor.openEventEditor(editTarget.id);
          else if (editTarget.type === 'person') window.TW.editor.openPersonEditor(editTarget.id);
          else if (editTarget.type === 'location') window.TW.editor.openLocationEditor(editTarget.id);
        };
      } else {
        editBtn.classList.add('hidden');
        editBtn.onclick = null;
      }
    }

    if (adminLink) {
      if (window.TIMEWRIT_CONFIG.isStaff && adminUrl) {
        adminLink.href = adminUrl;
        adminLink.classList.remove('hidden');
      } else {
        adminLink.classList.add('hidden');
      }
    }

    backdrop.classList.remove('hidden');
    drawer.classList.add('open');

    if (editTarget && window.TW.app && window.TW.app.setOpenUrlParam) {
      window.TW.app.setOpenUrlParam(`${editTarget.type}:${editTarget.id}`);
    }
  }

  function closeDrawer() {
    document.getElementById('m-inspector')?.classList.remove('open');
    document.getElementById('m-inspector-backdrop')?.classList.add('hidden');
    if (window.TW.app && window.TW.app.setOpenUrlParam) {
      window.TW.app.setOpenUrlParam(null);
    }
  }

  function openLightbox(src) {
    const lb = document.getElementById('m-lightbox');
    const img = document.getElementById('m-lightbox-img');
    if (lb && img) {
      img.src = src;
      lb.classList.remove('hidden');
    }
  }

  function _renderTagsAndAttachments(tags, attachments) {
    const { escapeHtml } = window.TW.utils;
    let html = '';
    if (tags && tags.length) {
      html += `
        <div>
          <div class="tw-section-label">Tags</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${tags.map(t => `<span class="tw-chip" style="border-left:3px solid ${escapeHtml(t.color || '#3b82f6')};">${escapeHtml(t.name)}</span>`).join('')}
          </div>
        </div>`;
    }
    if (attachments && attachments.length) {
      html += `
        <div>
          <div class="tw-section-label">Attachments</div>
          <div style="display:flex;flex-direction:column;gap:6px;">
            ${attachments.map(a => `
              <a href="${escapeHtml(a.url || '#')}" target="_blank" rel="noopener" class="tw-card" style="padding:8px 12px;display:flex;align-items:center;gap:10px;font-size:12.5px;">
                <i class="fa-solid fa-paperclip" style="color:var(--accent);"></i>
                <span style="font-weight:600;flex:1;">${escapeHtml(a.title)}</span>
                <span class="tw-chip" style="font-size:10px;">${escapeHtml(a.type || 'file')}</span>
              </a>`).join('')}
          </div>
        </div>`;
    }
    return html;
  }

  function _renderResearchQuestions(entityType, entityId, questions, canEdit = false) {
    const list = questions || [];
    if (!list.length && !canEdit) return '';
    const { escapeHtml, renderMarkdown } = window.TW.utils;
    const priorityStyles = {
      high: 'color:var(--rose);background:var(--rose-soft);',
      medium: 'color:var(--amber);background:var(--amber-soft);',
      low: 'color:var(--text-muted);background:var(--bg-surface);',
    };
    const cardsHtml = list.length ? `
      <div style="display:flex;flex-direction:column;gap:8px;">
        ${list.map(q => {
          const isAnswered = q.status === 'answered';
          const pStyle = priorityStyles[q.priority] || priorityStyles.medium;
          return `
            <div style="background:${isAnswered ? 'var(--bg-subtle)' : 'var(--purple-soft)'};border:1px solid ${isAnswered ? 'var(--border-subtle)' : 'rgba(124,58,237,.25)'};border-radius:8px;padding:9px 11px;font-size:12.5px;">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px;">
                <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;">
                  <span class="tw-chip" style="font-size:10px;font-weight:700;${pStyle}">${escapeHtml(q.priority_label || q.priority || 'Medium')}</span>
                  <span class="tw-chip" style="font-size:10px;${isAnswered ? 'color:var(--emerald);' : ''}">${escapeHtml(q.status_label || q.status || 'Open')}</span>
                </div>
                ${canEdit && q.id ? `
                  <div style="display:inline-flex;align-items:center;gap:3px;flex-shrink:0;">
                    <button type="button" data-edit-rq="${q.id}" data-rq-question="${escapeHtml(q.question)}" data-rq-answer="${escapeHtml(q.answer || '')}" data-rq-status="${escapeHtml(q.status || 'open')}" data-rq-priority="${escapeHtml(q.priority || 'medium')}" title="Edit / Answer question" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:2px 4px;font-size:11px;"><i class="fa-solid fa-pen"></i></button>
                    <button type="button" data-delete-rq="${q.id}" title="Delete research question" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;">&times;</button>
                  </div>` : ''}
              </div>
              <div class="tw-prose" style="font-size:12.5px;">${renderMarkdown(q.question)}</div>
              ${q.answer ? `<div style="margin-top:6px;padding-top:6px;border-top:1px solid rgba(124,58,237,.2);font-size:12px;color:var(--text-secondary);"><strong>Answer:</strong> ${renderMarkdown(q.answer)}</div>` : ''}
            </div>`;
        }).join('')}
      </div>` : `<div style="font-size:12px;color:var(--text-muted);font-style:italic;">No research questions logged yet.</div>`;

    const formHtml = canEdit ? `
      <form id="m-add-rq-form" class="hidden" style="margin-top:8px;padding:10px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:8px;display:flex;flex-direction:column;gap:7px;">
        <input type="hidden" name="rq_id" value="">
        <div id="m-rq-form-heading" style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;">Add Research Question</div>
        <div class="tw-form-row">
          <select name="priority" class="tw-select" style="width:100%;font-size:12px;">
            <option value="high">High Priority</option>
            <option value="medium" selected>Medium Priority</option>
            <option value="low">Low Priority</option>
          </select>
          <select name="status" class="tw-select" style="width:100%;font-size:12px;">
            <option value="open" selected>Open</option>
            <option value="answered">Answered / Resolved</option>
            <option value="deferred">Deferred</option>
          </select>
        </div>
        <textarea name="question" rows="2" class="tw-textarea" placeholder="What needs to be verified or investigated? *" required style="font-size:12.5px;"></textarea>
        <textarea name="answer" rows="2" class="tw-textarea" placeholder="Findings / answer (optional)" style="font-size:12px;"></textarea>
        <div style="display:flex;justify-content:flex-end;gap:6px;">
          <button type="button" id="m-add-rq-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Cancel</button>
          <button type="submit" id="m-add-rq-submit" class="tw-btn tw-btn-primary" style="padding:4px 10px;font-size:11.5px;">Save Question</button>
        </div>
      </form>` : '';

    return `
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;">
          <div class="tw-section-label" style="margin:0;">Research Questions${list.length ? ` (${list.length})` : ''}</div>
          ${canEdit ? `<button type="button" class="tw-btn tw-btn-ghost" id="m-toggle-add-rq" style="padding:2px 8px;font-size:11px;color:var(--purple);"><i class="fa-solid fa-plus"></i> Add Question</button>` : ''}
        </div>
        ${cardsHtml}
        ${formHtml}
      </div>`;
  }

  function _wireResearchQuestionsWidget(entityType, entityId, onChanged) {
    const toggleBtn = document.getElementById('m-toggle-add-rq');
    const form = document.getElementById('m-add-rq-form');
    const heading = document.getElementById('m-rq-form-heading');
    const submitBtn = document.getElementById('m-add-rq-submit');
    if (toggleBtn && form) {
      toggleBtn.onclick = () => {
        if (!form.classList.contains('hidden') && !form.rq_id.value) {
          form.classList.add('hidden');
          return;
        }
        form.rq_id.value = '';
        form.priority.value = 'medium';
        form.status.value = 'open';
        form.question.value = '';
        form.answer.value = '';
        if (heading) heading.textContent = 'Add Research Question';
        if (submitBtn) submitBtn.textContent = 'Save Question';
        form.classList.remove('hidden');
        form.question.focus();
      };
      document.getElementById('m-add-rq-cancel')?.addEventListener('click', () => form.classList.add('hidden'));
      form.onsubmit = async (e) => {
        e.preventDefault();
        submitBtn.disabled = true;
        try {
          const resp = await fetch(window.TIMEWRIT_CONFIG.urls.saveResearchQuestion, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({
              id: form.rq_id.value ? Number(form.rq_id.value) : null,
              entity_type: entityType,
              entity_id: entityId,
              priority: form.priority.value,
              status: form.status.value,
              question: form.question.value,
              answer: form.answer.value,
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Could not save question');
          window.TW.editor?.showToast(form.rq_id.value ? 'Question updated!' : 'Question added!');
          if (onChanged) await onChanged();
        } catch (err) {
          window.TW.editor?.showToast(err.message, true);
          submitBtn.disabled = false;
        }
      };

      document.querySelectorAll('[data-edit-rq]').forEach(btn => {
        btn.onclick = (e) => {
          e.stopPropagation();
          form.rq_id.value = btn.dataset.editRq;
          form.question.value = btn.dataset.rqQuestion || '';
          form.answer.value = btn.dataset.rqAnswer || '';
          form.status.value = btn.dataset.rqStatus || 'open';
          form.priority.value = btn.dataset.rqPriority || 'medium';
          if (heading) heading.textContent = 'Edit / Answer Research Question';
          if (submitBtn) submitBtn.textContent = 'Update Question';
          form.classList.remove('hidden');
          form.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
          form.answer.focus();
        };
      });
    }

    document.querySelectorAll('[data-delete-rq]').forEach(delBtn => {
      delBtn.onclick = async (e) => {
        e.stopPropagation();
        const rqId = Number(delBtn.dataset.deleteRq);
        if (!window.confirm('Delete this research question?')) return;
        try {
          const resp = await fetch(`/api/research-questions/${rqId}/delete/`, {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          });
          if (!resp.ok) throw new Error('Could not delete research question');
          window.TW.editor?.showToast('Research question removed.');
          if (onChanged) await onChanged();
        } catch (err) {
          window.TW.editor?.showToast(err.message, true);
        }
      };
    });
  }

  function _renderResolvedDisputesSection(resolvedList, canEdit = false) {
    if (!canEdit || !resolvedList || !resolvedList.length) return '';
    const { escapeHtml } = window.TW.utils;
    return `
      <details style="margin-top:8px;border:1px solid var(--border-subtle);border-radius:8px;padding:6px 10px;background:var(--bg-subtle);">
        <summary style="cursor:pointer;font-size:11px;font-weight:700;color:var(--text-muted);">
          Resolved Competing Accounts (${resolvedList.length})
        </summary>
        <div style="display:flex;flex-direction:column;gap:6px;margin-top:8px;">
          ${resolvedList.map(d => `
            <div style="padding:7px 9px;border-radius:6px;border:1px solid var(--border-subtle);background:var(--bg-surface);font-size:12px;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:3px;">
                <span style="font-weight:700;color:var(--text-secondary);">${escapeHtml(d.field_label || d.field_name)}${d.source ? ` · ${escapeHtml(d.source.title)}` : ''}</span>
                <div style="display:inline-flex;gap:4px;">
                  <button type="button" data-toggle-resolve-dispute="${d.id}" title="Reopen dispute" class="tw-btn tw-btn-ghost" style="padding:1px 6px;font-size:10.5px;color:var(--accent-text);">Reopen</button>
                  <button type="button" data-delete-disputed-fact="${d.id}" title="Delete" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 4px;font-size:13px;">&times;</button>
                </div>
              </div>
              <div style="color:var(--text-secondary);">${escapeHtml(d.alternative_value)}</div>
            </div>`).join('')}
        </div>
      </details>`;
  }

  function _renderCommentsSection(entityType, entityId, comments) {
    const { escapeHtml, renderMarkdown } = window.TW.utils;
    const listHtml = (comments && comments.length)
      ? comments.map(c => `
          <div class="tw-card" style="padding:10px 12px;margin-bottom:8px;">
            <div style="display:flex;justify-content:space-between;font-size:11.5px;margin-bottom:4px;">
              <strong>${escapeHtml(c.author_name)}</strong>
              <span style="color:var(--text-muted);">${new Date(c.created_at).toLocaleDateString()}</span>
            </div>
            <div class="tw-prose" style="font-size:12.5px;">${renderMarkdown(c.body)}</div>
          </div>`).join('')
      : `<p style="margin:0 0 8px;font-size:12px;color:var(--text-muted);font-style:italic;">No public notes or corrections yet.</p>`;

    return `
      <div style="border-top:1px solid var(--border-subtle);padding-top:14px;">
        <div class="tw-section-label">Public Notes &amp; Corrections</div>
        ${listHtml}
        <details style="margin-top:8px;">
          <summary style="cursor:pointer;font-size:12px;font-weight:600;color:var(--accent-text);">+ Submit a note or correction</summary>
          <form class="m-comment-form" data-entity-type="${escapeHtml(entityType)}" data-entity-id="${entityId}" style="margin-top:10px;display:flex;flex-direction:column;gap:8px;">
            <input type="text" name="website" tabindex="-1" autocomplete="off" style="display:none;">
            <input type="text" name="author_name" class="tw-input" placeholder="Your name *" required>
            <input type="email" name="email" class="tw-input" placeholder="Email (optional, for researcher reply)">
            <textarea name="body" rows="3" class="tw-textarea" placeholder="Share a source, correction, or historical note *" required></textarea>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
              <span class="m-comment-status" style="font-size:12px;"></span>
              <button type="submit" class="tw-btn tw-btn-primary">Submit for Review</button>
            </div>
          </form>
        </details>
      </div>`;
  }

  function _renderAddDisputeWidget(fieldOptions, canEdit = false, notes = []) {
    if (!canEdit) return '';
    const { escapeHtml } = window.TW.utils;
    const noteOpts = ['<option value="">— Optional: Link to a specific Sourced Note/Quote —</option>']
      .concat((notes || []).filter(n => n && n.id).map(n => {
        const snippet = (n.text || '').trim().slice(0, 65);
        const prefix = n.label ? `[${n.label}] ` : '';
        return `<option value="${n.id}">${escapeHtml(prefix + snippet)}${(n.text || '').length > 65 ? '…' : ''}</option>`;
      })).join('');
    return `
      <div style="margin-top:8px;">
        <button type="button" class="tw-btn tw-btn-ghost" id="m-toggle-add-dispute" style="padding:3px 8px;font-size:11.5px;color:var(--rose);">
          <i class="fa-solid fa-scale-unbalanced"></i> + Add Competing Account
        </button>
        <form id="m-add-dispute-form" class="hidden" style="margin-top:8px;padding:10px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:8px;display:flex;flex-direction:column;gap:8px;">
          <input type="hidden" name="fact_id" value="">
          <div id="m-dispute-form-heading" style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;">Record Conflicting Source Account</div>
          <div class="tw-form-row">
            <select name="field_name" class="tw-select" style="width:100%;font-size:12px;">
              ${fieldOptions.map(([val, label]) => `<option value="${escapeHtml(val)}">${escapeHtml(label)}</option>`).join('')}
            </select>
            <input type="text" name="claim_label" class="tw-input" placeholder="Sub-topic / question (e.g. Who fired first?)" style="padding:5px 8px;font-size:12px;">
          </div>
          <div class="tw-form-row">
            <select name="source_id" id="m-dispute-source-select" class="tw-select" style="width:100%;font-size:12px;">
              <option value="">Loading sources...</option>
            </select>
            <input type="text" name="citation_detail" class="tw-input" placeholder="Page / pinpoint (e.g. p. 214)" style="padding:5px 8px;font-size:12px;">
          </div>
          <select name="disputed_note_id" class="tw-select" style="width:100%;font-size:12px;">${noteOpts}</select>
          <textarea name="alternative_value" rows="3" class="tw-textarea" placeholder="What does this source claim? *" required style="font-size:12.5px;"></textarea>
          <input type="text" name="notes" class="tw-input" placeholder="Historiography note (optional — e.g. partisan paper, written 20 years later)" style="padding:5px 8px;font-size:12px;">
          <div style="display:flex;justify-content:flex-end;gap:6px;">
            <button type="button" id="m-add-dispute-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Cancel</button>
            <button type="submit" id="m-add-dispute-submit" class="tw-btn tw-btn-primary" style="padding:4px 10px;font-size:11.5px;">Save Account</button>
          </div>
        </form>
      </div>`;
  }

  function _wireAddDisputeWidget(entityType, entityId, onSaved) {
    const addDisputeBtn = document.getElementById('m-toggle-add-dispute');
    const addDisputeForm = document.getElementById('m-add-dispute-form');
    if (!addDisputeBtn || !addDisputeForm) return;
    const heading = document.getElementById('m-dispute-form-heading');
    const submitBtn = document.getElementById('m-add-dispute-submit');

    const loadDisputeSources = async (selectedId = null) => {
      const sel = document.getElementById('m-dispute-source-select');
      try {
        const opts = await window.TW.editor.loadEditorOptions();
        sel.innerHTML = window.TW.editor.buildEntityOptionsHtml(opts.sources || [], selectedId, '— Optional Source —', '+ Add New Source…');
        window.TW.editor.wireQuickCreateSelect(sel, 'source');
      } catch {
        sel.innerHTML = '<option value="">Failed to load sources</option>';
      }
    };

    addDisputeBtn.onclick = async () => {
      if (!addDisputeForm.classList.contains('hidden') && !addDisputeForm.fact_id.value) {
        addDisputeForm.classList.add('hidden');
        return;
      }
      addDisputeForm.fact_id.value = '';
      if (addDisputeForm.claim_label) addDisputeForm.claim_label.value = '';
      if (addDisputeForm.citation_detail) addDisputeForm.citation_detail.value = '';
      if (addDisputeForm.disputed_note_id) addDisputeForm.disputed_note_id.value = '';
      addDisputeForm.alternative_value.value = '';
      addDisputeForm.notes.value = '';
      if (heading) heading.textContent = 'Record Conflicting Source Account';
      if (submitBtn) submitBtn.textContent = 'Save Account';
      addDisputeForm.classList.remove('hidden');
      await loadDisputeSources(null);
    };

    document.querySelectorAll('[data-edit-disputed-fact]').forEach(editBtn => {
      editBtn.onclick = async (e) => {
        e.stopPropagation();
        addDisputeForm.fact_id.value = editBtn.dataset.editDisputedFact;
        if (editBtn.dataset.dfField) addDisputeForm.field_name.value = editBtn.dataset.dfField;
        if (addDisputeForm.claim_label) addDisputeForm.claim_label.value = editBtn.dataset.dfClaimLabel || '';
        if (addDisputeForm.citation_detail) addDisputeForm.citation_detail.value = editBtn.dataset.dfCitationDetail || '';
        if (addDisputeForm.disputed_note_id) addDisputeForm.disputed_note_id.value = editBtn.dataset.dfNoteId || '';
        addDisputeForm.alternative_value.value = editBtn.dataset.dfVal || '';
        addDisputeForm.notes.value = editBtn.dataset.dfNotes || '';
        if (heading) heading.textContent = 'Edit Competing Account';
        if (submitBtn) submitBtn.textContent = 'Update Account';
        addDisputeForm.classList.remove('hidden');
        await loadDisputeSources(editBtn.dataset.dfSource || null);
        addDisputeForm.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      };
    });

    document.getElementById('m-add-dispute-cancel').onclick = () => addDisputeForm.classList.add('hidden');
    addDisputeForm.onsubmit = async (e) => {
      e.preventDefault();
      submitBtn.disabled = true;
      try {
        const resp = await fetch(window.TIMEWRIT_CONFIG.urls.saveDisputedFact, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          body: JSON.stringify({
            id: addDisputeForm.fact_id.value ? Number(addDisputeForm.fact_id.value) : null,
            entity_type: entityType,
            entity_id: entityId,
            field_name: addDisputeForm.field_name.value,
            claim_label: addDisputeForm.claim_label ? addDisputeForm.claim_label.value : '',
            disputed_note_id: addDisputeForm.disputed_note_id && addDisputeForm.disputed_note_id.value ? Number(addDisputeForm.disputed_note_id.value) : null,
            source_id: addDisputeForm.source_id.value ? Number(addDisputeForm.source_id.value) : null,
            citation_detail: addDisputeForm.citation_detail ? addDisputeForm.citation_detail.value : '',
            alternative_value: addDisputeForm.alternative_value.value,
            notes: addDisputeForm.notes.value,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.error || 'Could not save competing account');
        if (window.TW.editor) window.TW.editor.showToast(addDisputeForm.fact_id.value ? 'Competing account updated!' : 'Competing account recorded!');
        if (onSaved) await onSaved();
      } catch (err) {
        if (window.TW.editor) window.TW.editor.showToast(err.message, true);
        submitBtn.disabled = false;
      }
    };
  }

  function _wireDisputedFactDeletes(onChanged) {
    document.querySelectorAll('[data-toggle-resolve-dispute]').forEach(resBtn => {
      resBtn.onclick = async (e) => {
        e.stopPropagation();
        const factId = Number(resBtn.dataset.toggleResolveDispute);
        try {
          const resp = await fetch(`/api/disputed-facts/${factId}/toggle-resolved/`, {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.error || 'Could not update dispute status');
          window.TW.editor?.showToast(data.is_resolved ? 'Dispute marked resolved.' : 'Dispute reopened.');
          if (onChanged) await onChanged();
        } catch (err) {
          window.TW.editor?.showToast(err.message, true);
        }
      };
    });

    document.querySelectorAll('[data-delete-disputed-fact]').forEach(delBtn => {
      delBtn.onclick = async (e) => {
        e.stopPropagation();
        const factId = Number(delBtn.dataset.deleteDisputedFact);
        if (!window.confirm('Remove this competing account?')) return;
        try {
          const resp = await fetch(`/api/disputed-facts/${factId}/delete/`, {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.error || 'Could not remove competing account');
          if (window.TW.editor) window.TW.editor.showToast('Competing account removed.');
          if (onChanged) await onChanged();
        } catch (err) {
          if (window.TW.editor) window.TW.editor.showToast(err.message, true);
        }
      };
    });
  }

  const _SN_SUGGESTIONS = {
    person: ['Occupation', 'Appearance', 'Personality', 'Residence', 'Military Service', 'Education', 'Legal / Politics', 'Quote'],
    location: ['Architecture', 'Ownership', 'Condition', 'Layout', 'Signage', 'Use / Function', 'Geography', 'Quote'],
    timelineevent: ['Eyewitness Account', 'Casualties', 'Weather', 'Weaponry', 'Aftermath', 'Discrepancy', 'Timeline Detail', 'Quote'],
  };

  function _renderSingleSourcedNoteCard(n, canEdit) {
    const { escapeHtml, renderMarkdown, renderSourceTierBadge } = window.TW.utils;
    const typeCls = n.note_type === 'quote' ? 'is-quote' : (n.note_type === 'note' ? 'is-note' : '');
    const typeBadge = n.note_type === 'quote'
      ? '<span class="tw-sn-type-badge"><i class="fa-solid fa-quote-left" style="font-size:9px;margin-right:3px;"></i>Quote</span>'
      : (n.note_type === 'note' ? '<span class="tw-sn-type-badge">Analysis</span>' : '');
    const disputedBadge = (n.disputes && n.disputes.length)
      ? `<button type="button" class="tw-chip tw-chip-btn" data-jump-dispute="${n.disputes[0].id}" title="Jump to competing account" style="font-size:10px;padding:1px 6px;color:var(--rose);background:var(--rose-soft);border-color:rgba(225,29,72,.3);"><i class="fa-solid fa-scale-unbalanced" style="font-size:9px;"></i> Disputed${n.disputes.length > 1 ? ` (${n.disputes.length})` : ''}</button>`
      : '';
    const srcObj = n.source && typeof n.source === 'object' ? n.source : null;
    const pinpoint = n.citation_detail ? `<span>, ${escapeHtml(n.citation_detail)}</span>` : '';
    let footerHtml = '';
    if (srcObj && srcObj.id) {
      const tierBadge = renderSourceTierBadge(srcObj.source_tier, srcObj.source_tier_label);
      footerHtml = `
        <div class="tw-sn-footer">
          <a href="/sources/${srcObj.id}/" class="tw-sn-src-link" title="Open source cross-examination">
            <i class="fa-solid fa-book" style="font-size:9.5px;"></i>
            <span>${escapeHtml(srcObj.title)}</span>
          </a>${pinpoint}
          ${tierBadge}
        </div>`;
    } else if (n.citation_detail) {
      footerHtml = `<div class="tw-sn-footer"><span>${escapeHtml(n.citation_detail)}</span></div>`;
    } else {
      footerHtml = `<div class="tw-sn-footer"><span class="tw-sn-unsourced">Unsourced entry</span></div>`;
    }

    return `
      <div class="tw-sn-card ${typeCls}">
        ${(n.label || n.date_context || typeBadge || disputedBadge || canEdit) ? `
          <div class="tw-sn-header">
            <div class="tw-sn-meta">
              ${n.label ? `<span class="tw-sn-label">${escapeHtml(n.label)}</span>` : ''}
              ${n.date_context ? `<span class="tw-sn-period"><i class="fa-regular fa-calendar" style="margin-right:3px;opacity:.7;"></i>${escapeHtml(n.date_context)}</span>` : ''}
              ${typeBadge}
              ${disputedBadge}
            </div>
            ${canEdit && n.id ? `<button type="button" data-delete-sourced-note="${n.id}" title="Remove entry" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;flex-shrink:0;">&times;</button>` : ''}
          </div>` : ''}
        <div class="tw-sn-body tw-prose">${renderMarkdown(n.text || '')}</div>
        ${footerHtml}
      </div>`;
  }

  function _renderSourcedNotesSection(entityType, entityId, notes, canEdit = false) {
    const items = notes || [];
    if (!items.length && !canEdit) return '';
    const { escapeHtml } = window.TW.utils;
    const suggestions = _SN_SUGGESTIONS[entityType] || _SN_SUGGESTIONS.timelineevent;
    const listId = `m-sn-datalist-${entityType}`;

    const groupCounts = new Map();
    items.forEach(n => {
      const dg = (n.dispute_group || '').trim();
      if (dg) groupCounts.set(dg, (groupCounts.get(dg) || 0) + 1);
    });
    const renderedGroups = new Set();
    let cardsInner = '';
    if (items.length) {
      const blocks = [];
      items.forEach(n => {
        const dg = (n.dispute_group || '').trim();
        if (dg && (groupCounts.get(dg) || 0) >= 2) {
          if (renderedGroups.has(dg)) return;
          renderedGroups.add(dg);
          const groupNotes = items.filter(x => (x.dispute_group || '').trim() === dg);
          blocks.push(`
            <div style="border:1px solid rgba(225,29,72,.25);border-radius:8px;padding:10px;background:rgba(225,29,72,.04);">
              <div style="font-size:11px;font-weight:700;color:var(--rose);text-transform:uppercase;letter-spacing:.04em;margin-bottom:8px;">
                <i class="fa-solid fa-code-compare" style="margin-right:5px;"></i>Contested Point: ${escapeHtml(dg)}
              </div>
              <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:8px;">
                ${groupNotes.map(gn => _renderSingleSourcedNoteCard(gn, canEdit)).join('')}
              </div>
            </div>`);
        } else {
          blocks.push(_renderSingleSourcedNoteCard(n, canEdit));
        }
      });
      cardsInner = `<div class="tw-sn-list">${blocks.join('')}</div>`;
    } else {
      cardsInner = `<div style="font-size:12px;color:var(--text-muted);font-style:italic;">No sourced entries yet. Add individual claims or quotes below.</div>`;
    }
    const cardsHtml = cardsInner;
=======
    const cardsHtml = items.length ? `
      <div class="tw-sn-list">
        ${items.map(n => {
          const typeCls = n.note_type === 'quote' ? 'is-quote' : (n.note_type === 'note' ? 'is-note' : '');
          const typeBadge = n.note_type === 'quote'
            ? '<span class="tw-sn-type-badge"><i class="fa-solid fa-quote-left" style="font-size:9px;margin-right:3px;"></i>Quote</span>'
            : (n.note_type === 'note' ? '<span class="tw-sn-type-badge">Analysis</span>' : '');
          const privateBadge = n.is_private
            ? '<span class="tw-badge" style="background:rgba(244,63,94,.12);color:var(--rose);font-size:10px;padding:1px 6px;"><i class="fa-solid fa-lock" style="font-size:8.5px;margin-right:3px;"></i>Private</span>'
            : '';
          const srcObj = n.source && typeof n.source === 'object' ? n.source : null;
          const pinpoint = n.citation_detail ? `<span>, ${escapeHtml(n.citation_detail)}</span>` : '';
          let footerHtml = '';
          if (srcObj && srcObj.id) {
            const tierBadge = renderSourceTierBadge(srcObj.source_tier, srcObj.source_tier_label);
            footerHtml = `
              <div class="tw-sn-footer">
                <a href="/sources/${srcObj.id}/" class="tw-sn-src-link" title="Open source cross-examination">
                  <i class="fa-solid fa-book" style="font-size:9.5px;"></i>
                  <span>${escapeHtml(srcObj.title)}</span>
                </a>${pinpoint}
                ${tierBadge}
              </div>`;
          } else if (n.citation_detail) {
            footerHtml = `<div class="tw-sn-footer"><span>${escapeHtml(n.citation_detail)}</span></div>`;
          } else {
            footerHtml = `<div class="tw-sn-footer"><span class="tw-sn-unsourced">Unsourced entry</span></div>`;
          }

          return `
            <div class="tw-sn-card ${typeCls}">
              ${(n.label || n.date_context || typeBadge || privateBadge || canEdit) ? `
                <div class="tw-sn-header">
                  <div class="tw-sn-meta">
                    ${n.label ? `<span class="tw-sn-label">${escapeHtml(n.label)}</span>` : ''}
                    ${n.date_context ? `<span class="tw-sn-period"><i class="fa-regular fa-calendar" style="margin-right:3px;opacity:.7;"></i>${escapeHtml(n.date_context)}</span>` : ''}
                    ${typeBadge}
                    ${privateBadge}
                  </div>
                  ${canEdit && n.id ? `<button type="button" data-delete-sourced-note="${n.id}" title="Remove entry" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;flex-shrink:0;">&times;</button>` : ''}
                </div>` : ''}
              <div class="tw-sn-body tw-prose">${renderMarkdown(n.text || '')}</div>
              ${footerHtml}
            </div>`;
        }).join('')}
      </div>` : `<div style="font-size:12px;color:var(--text-muted);font-style:italic;">No sourced entries yet. Add individual claims or quotes below.</div>`;
>>>>>>> 43bbe31 (feat: implement Batch 1 schema completeness and inline UI)

    const addWidget = canEdit ? `
      <form id="m-add-sn-form" class="hidden" style="margin-top:8px;padding:10px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:8px;display:flex;flex-direction:column;gap:7px;">
        <div style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;">Add Sourced Fact or Quote</div>
        <div class="tw-sn-editor-top" style="grid-template-columns:115px 1fr 110px;">
          <select name="note_type" class="tw-select" style="width:100%;font-size:12px;">
            <option value="fact">Statement / Fact</option>
            <option value="quote">Direct Quote</option>
            <option value="note">Analysis / Note</option>
          </select>
          <input type="text" name="label" list="${listId}" class="tw-input" placeholder="Topic (e.g. Occupation, Architecture)" style="padding:5px 8px;font-size:12px;">
          <input type="text" name="date_context" class="tw-input" placeholder="Period (e.g. 1881)" style="padding:5px 8px;font-size:12px;">
        </div>
        <datalist id="${listId}">
          ${suggestions.map(s => `<option value="${escapeHtml(s)}">`).join('')}
        </datalist>
        <textarea name="text" rows="2" class="tw-textarea" placeholder="State one fact or paste an excerpt... *" required style="font-size:12.5px;"></textarea>
        <div class="tw-sn-editor-cite">
          <select name="source_id" id="m-sn-source-select" class="tw-select" style="width:100%;font-size:12px;">
            <option value="">Loading sources...</option>
          </select>
          <input type="text" name="citation_detail" class="tw-input" placeholder="Page / pinpoint (e.g. p. 42, col. 3)" style="padding:5px 8px;font-size:12px;">
        </div>
        <input type="text" name="dispute_group" class="tw-input" placeholder="Dispute group (optional — e.g. who-fired-first to compare quotes side-by-side)" style="padding:5px 8px;font-size:11.5px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <label class="tw-check-row" style="padding:0;font-size:11.5px;" title="Hide this note from public/unauthenticated views and exports">
            <input type="checkbox" name="is_private"> Private note
          </label>
          <div style="display:flex;gap:6px;">
            <button type="button" id="m-add-sn-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Cancel</button>
            <button type="submit" class="tw-btn tw-btn-primary" style="padding:4px 10px;font-size:11.5px;">Save Entry</button>
          </div>
        </div>
      </form>` : '';

    return `
      <div style="margin-top:10px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;">
          <div class="tw-section-label" style="margin:0;">Sourced Facts &amp; Quotes${items.length ? ` (${items.length})` : ''}</div>
          ${canEdit ? `<button type="button" class="tw-btn tw-btn-ghost" id="m-toggle-add-sn" style="padding:2px 8px;font-size:11px;color:var(--accent-text);"><i class="fa-solid fa-plus"></i> Add Entry</button>` : ''}
        </div>
        ${cardsHtml}
        ${addWidget}
      </div>`;
  }

  function _wireSourcedNotesWidget(entityType, entityId, onChanged) {
    const toggleBtn = document.getElementById('m-toggle-add-sn');
    const form = document.getElementById('m-add-sn-form');
    if (toggleBtn && form) {
      toggleBtn.onclick = async () => {
        form.classList.toggle('hidden');
        if (!form.classList.contains('hidden')) {
          const sel = document.getElementById('m-sn-source-select');
          try {
            const opts = await window.TW.editor.loadEditorOptions();
            sel.innerHTML = window.TW.editor.buildEntityOptionsHtml(opts.sources || [], null, '— Optional Source —', '+ Add New Source…');
            window.TW.editor.wireQuickCreateSelect(sel, 'source');
          } catch {
            if (sel) sel.innerHTML = '<option value="">Optional source...</option>';
          }
          form.querySelector('textarea[name="text"]')?.focus();
        }
      };
      document.getElementById('m-add-sn-cancel')?.addEventListener('click', () => form.classList.add('hidden'));
      form.onsubmit = async (e) => {
        e.preventDefault();
        const btn = form.querySelector('button[type="submit"]');
        btn.disabled = true;
        try {
          const resp = await fetch(window.TIMEWRIT_CONFIG.urls.saveSourcedNote, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({
              entity_type: entityType,
              entity_id: entityId,
              note_type: form.note_type.value,
              label: form.label.value,
              date_context: form.date_context.value,
              text: form.text.value,
              source_id: form.source_id.value ? Number(form.source_id.value) : null,
              citation_detail: form.citation_detail.value,
              dispute_group: form.dispute_group ? form.dispute_group.value : '',
              is_private: Boolean(form.is_private?.checked),
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Could not save entry');
          if (window.TW.editor) window.TW.editor.showToast('Sourced entry added!');
          if (onChanged) await onChanged();
        } catch (err) {
          if (window.TW.editor) window.TW.editor.showToast(err.message, true);
          btn.disabled = false;
        }
      };
    }

    document.querySelectorAll('[data-jump-dispute]').forEach(btn => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const target = document.getElementById(`m-dispute-${btn.dataset.jumpDispute}`);
        if (target) {
          target.scrollIntoView({ behavior: 'smooth', block: 'center' });
          target.style.boxShadow = '0 0 0 2px var(--rose)';
          setTimeout(() => { target.style.boxShadow = ''; }, 1400);
        }
      };
    });

    document.querySelectorAll('[data-delete-sourced-note]').forEach(delBtn => {
      delBtn.onclick = async (e) => {
        e.stopPropagation();
        const noteId = Number(delBtn.dataset.deleteSourcedNote);
        if (!window.confirm('Remove this sourced entry?')) return;
        try {
          const resp = await fetch(`/api/sourced-notes/${noteId}/delete/`, {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          });
          const data = await resp.json().catch(() => ({}));
          if (!resp.ok) throw new Error(data.error || 'Could not remove entry');
          if (window.TW.editor) window.TW.editor.showToast('Sourced entry removed.');
          if (onChanged) await onChanged();
        } catch (err) {
          if (window.TW.editor) window.TW.editor.showToast(err.message, true);
        }
      };
    });
  }

  // -------------------------------------------------------------------------
  // Event Inspector
  // -------------------------------------------------------------------------
  function openEvent(eventId) {
    const ev = (window.TW.state.events || []).find(e => Number(e.id) === Number(eventId));
    if (!ev) return;

    const { escapeHtml, formatDate, computeAgeAtDate, renderMarkdown, renderStatusBadge, renderDisputedFacts, renderSourcesList } = window.TW.utils;
    const evIsoDate = ev.start_date || ev.start;
    const startStr = formatDate(evIsoDate, ev.start_date_precision, ev.start_date_granularity);
    const endStr = ev.end_date ? ` — ${formatDate(ev.end_date, ev.end_date_precision, ev.end_date_granularity)}` : '';

    const disputedSources = [];
    if (ev.disputed_facts) {
      Object.values(ev.disputed_facts).forEach(list => {
        (list || []).forEach(d => { if (d && d.source) disputedSources.push(d.source); });
      });
    }
    const noteSources = (ev.sourced_notes || []).map(n => n.source).filter(Boolean);
    const sourceRefs = [
      ev.start_date_source,
      ev.end_date_source,
      ev.location_source,
      ev.end_location_source,
      ...(ev.description_sources || []),
      ...noteSources,
      ...disputedSources,
    ].filter(Boolean);

    const galleryHtml = (ev.images && ev.images.length) ? `
      <div>
        <div class="tw-section-label">Gallery</div>
        <div class="tw-gallery">
          ${ev.images.map(img => `<img src="${escapeHtml(img.url)}" alt="${escapeHtml(img.caption || '')}" title="${escapeHtml(img.caption || '')}" data-lightbox-src="${escapeHtml(img.url)}">`).join('')}
        </div>
      </div>` : '';

    const participantsByName = {};
    (ev.participants || []).forEach(part => {
      if (part && part.person_name) participantsByName[part.person_name] = part;
    });
    const peopleHtml = (ev.people && ev.people.length) ? `
      <div>
        <div class="tw-section-label">People Involved</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;">
          ${ev.people.map(name => {
            const p = window.TW.state.peopleByName[name];
            const part = participantsByName[name];
            const displayName = (part && part.display_name) || name;
            const roleTag = (part && part.role) ? ` <span style="opacity:.75;font-weight:500;">· ${escapeHtml(part.role)}</span>` : '';
            const age = p ? computeAgeAtDate(p.birth_date, evIsoDate) : null;
            const ageTag = age !== null ? ` <span style="opacity:.7;font-weight:500;">(${age})</span>` : '';
            const titleText = [
              displayName !== name ? `Canonical: ${name}` : '',
              age !== null ? `${displayName} was ${age} years old` : displayName,
            ].filter(Boolean).join(' · ');
            return p
              ? `<button type="button" class="tw-chip tw-chip-btn" data-open-person="${p.id}" title="${escapeHtml(titleText)}"><i class="fa-solid fa-user" style="color:var(--emerald);font-size:10px;"></i>${escapeHtml(displayName)}${roleTag}${ageTag}</button>`
              : `<span class="tw-chip">${escapeHtml(displayName)}${roleTag}</span>`;
          }).join('')}
        </div>
      </div>` : '';

    // Collapsible "Also Happening Nearby (±30 days)" within active timeline events
    let nearbyHtml = '';
    const evTime = evIsoDate ? Date.parse(String(evIsoDate).split('T')[0] + 'T00:00:00Z') : NaN;
    if (!Number.isNaN(evTime)) {
      const DAY_MS = 86400000;
      const nearby = (window.TW.state.events || [])
        .filter(other => {
          if (Number(other.id) === Number(ev.id)) return false;
          const oIso = other.start_date || other.start;
          if (!oIso) return false;
          const oTime = Date.parse(String(oIso).split('T')[0] + 'T00:00:00Z');
          return !Number.isNaN(oTime) && Math.abs(oTime - evTime) <= 30 * DAY_MS;
        })
        .map(other => {
          const oIso = other.start_date || other.start;
          const oTime = Date.parse(String(oIso).split('T')[0] + 'T00:00:00Z');
          const diffDays = Math.round((oTime - evTime) / DAY_MS);
          return { other, oTime, diffDays };
        })
        .sort((a, b) => a.oTime - b.oTime);

      if (nearby.length) {
        nearbyHtml = `
          <details style="border:1px solid var(--border-subtle);border-radius:8px;padding:8px 12px;background:var(--bg-subtle);">
            <summary style="cursor:pointer;font-size:11.5px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;color:var(--text-secondary);display:flex;align-items:center;justify-content:space-between;">
              <span><i class="fa-solid fa-clock" style="color:var(--accent);margin-right:6px;"></i>Also Happening Nearby (±30 days)</span>
              <span class="tw-chip" style="font-size:10.5px;">${nearby.length}</span>
            </summary>
            <div style="display:flex;flex-direction:column;gap:6px;margin-top:10px;">
              ${nearby.map(({ other, diffDays }) => {
                const offsetLabel = diffDays === 0 ? 'Same day' : (diffDays > 0 ? `+${diffDays}d` : `${diffDays}d`);
                return `
                  <button type="button" class="tw-card" data-open-event="${other.id}" style="padding:7px 10px;text-align:left;cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:8px;border:1px solid var(--border-subtle);background:var(--bg-surface);">
                    <span style="font-size:12.5px;font-weight:600;color:var(--text-primary);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(other.event_title || other.content)}</span>
                    <span style="font-size:11px;color:var(--text-muted);white-space:nowrap;flex-shrink:0;">
                      ${escapeHtml(formatDate(other.start_date || other.start, other.start_date_precision, other.start_date_granularity))}
                      <strong style="margin-left:4px;color:var(--accent-text);">(${offsetLabel})</strong>
                    </span>
                  </button>`;
              }).join('')}
            </div>
          </details>`;
      }
    }

    const canEditEv = typeof ev.can_edit === 'boolean'
      ? ev.can_edit
      : Boolean(window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff);

    const addDisputeHtml = _renderAddDisputeWidget([
      ['description', 'Historical Account'],
      ['claim', 'Specific Claim / Detail'],
      ['start_date', 'Start Date'],
      ['end_date', 'End Date'],
      ['location', 'Location'],
    ], canEditEv, ev.sourced_notes);

    const locChips = [];
    if (ev.location) {
      const locLabel = ev.location.display_name || ev.location.name;
      locChips.push(`<button type="button" class="tw-chip tw-chip-btn" data-open-location="${ev.location.id}"><i class="fa-solid fa-location-dot" style="color:var(--amber);font-size:10px;"></i>${escapeHtml(locLabel)}</button>`);
    }
    if (ev.end_location) {
      const endLocLabel = ev.end_location.display_name || ev.end_location.name;
      locChips.push(`<span style="color:var(--text-muted);font-size:12px;">&rarr;</span>`);
      locChips.push(`<button type="button" class="tw-chip tw-chip-btn" data-open-location="${ev.end_location.id}"><i class="fa-solid fa-flag-checkered" style="color:var(--accent);font-size:10px;"></i>${escapeHtml(endLocLabel)}</button>`);
    }

    const storiesHtml = (ev.stories && ev.stories.length) ? `
      <div>
        <div class="tw-section-label">Narrative Stories</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;">
          ${ev.stories.map(s => `<span class="tw-chip" style="border-left:3px solid ${escapeHtml(s.color || '#8b5cf6')};">${escapeHtml(s.title)}</span>`).join('')}
        </div>
      </div>` : '';

    const staleBanner = ev.is_stale ? `
      <div style="background:var(--amber-soft);border:1px solid rgba(217,119,6,.3);border-radius:8px;padding:10px 12px;font-size:12px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
        <div>
          <i class="fa-solid fa-clock-rotate-left" style="color:var(--amber);margin-right:6px;"></i>
          <strong>Upstream Update Available:</strong> The original event this was cloned from has changed.
        </div>
        ${canEditEv ? `<button type="button" class="tw-btn tw-btn-soft" data-open-clone-diff="${ev.id}" style="padding:4px 9px;font-size:11.5px;"><i class="fa-solid fa-code-compare"></i> View &amp; Sync</button>` : ''}
      </div>` : '';

    const parentBanner = ev.parent_id ? `
      <div>
        <button type="button" class="tw-chip tw-chip-btn" data-open-event="${ev.parent_id}">
          <i class="fa-solid fa-turn-up" style="color:var(--accent);font-size:10px;"></i>
          <span>Part of: <strong>${escapeHtml(ev.parent_title || 'Parent Event')}</strong></span>
        </button>
      </div>` : '';

    const subEvents = (window.TW.state.events || []).filter(e => Number(e.parent_id) === Number(ev.id));
    const subEventsHtml = subEvents.length ? `
      <div>
        <div class="tw-section-label">Nested Sub-Events (${subEvents.length})</div>
        <div style="display:flex;flex-direction:column;gap:6px;">
          ${subEvents.map(sub => `
            <button type="button" class="tw-card" data-open-event="${sub.id}" style="padding:8px 12px;text-align:left;cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:8px;border:1px solid var(--border-subtle);background:var(--bg-surface);">
              <span style="font-size:12.5px;font-weight:600;color:var(--text-primary);">↳ ${escapeHtml(sub.event_title || sub.content)}</span>
              <span style="font-size:11px;color:var(--text-muted);white-space:nowrap;">${escapeHtml(formatDate(sub.start_date || sub.start, sub.start_date_precision, sub.start_date_granularity))}</span>
            </button>`).join('')}
        </div>
      </div>` : '';

    const bodyHtml = `
      ${parentBanner}
      <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;">
        <div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;">
          ${renderStatusBadge(ev.status)}
          ${ev.is_era_band ? '<span class="tw-chip" style="font-size:10.5px;color:var(--purple);"><i class="fa-solid fa-layer-group"></i> Era Band</span>' : ''}
          <span style="font-size:13px;font-weight:700;color:var(--text-primary);"><i class="fa-regular fa-calendar" style="margin-right:5px;color:var(--accent);"></i>${escapeHtml(startStr + endStr)}${ev.start_time ? ` · ${escapeHtml(String(ev.start_time).slice(0, 5))}` : ''}</span>
        </div>
        ${evIsoDate ? `<button type="button" class="tw-btn tw-btn-ghost" data-snapshot-date="${escapeHtml(String(evIsoDate).split('T')[0])}" title="Open Time-Slice Snapshot for this date" style="padding:3px 8px;font-size:11px;color:var(--purple);"><i class="fa-solid fa-hourglass-half"></i> Snapshot</button>` : ''}
      </div>
      ${staleBanner}
      ${renderDisputedFacts(ev.disputed_facts, 'start_date', canEditEv)}
      ${renderDisputedFacts(ev.disputed_facts, 'end_date', canEditEv)}
      ${locChips.length ? `<div><div class="tw-section-label">Location</div><div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;">${locChips.join('')}</div>${renderDisputedFacts(ev.disputed_facts, 'location', canEditEv)}</div>` : ''}
      ${galleryHtml}
      <div>
        <div class="tw-section-label">Historical Account</div>
        ${(ev.description || !(ev.sourced_notes && ev.sourced_notes.length)) ? `<div class="tw-prose">${renderMarkdown(ev.description || '<em>No overview provided.</em>')}</div>` : ''}
        ${_renderSourcedNotesSection('timelineevent', ev.id, ev.sourced_notes, canEditEv)}
        ${renderDisputedFacts(ev.disputed_facts, 'description', canEditEv)}
        ${renderDisputedFacts(ev.disputed_facts, 'claim', canEditEv)}
        ${addDisputeHtml}
        ${_renderResolvedDisputesSection(ev.resolved_disputed_facts, canEditEv)}
        ${(ev.link || ev.wikipedia_url) ? `
          <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;">
            ${ev.wikipedia_url ? `<a href="${escapeHtml(ev.wikipedia_url)}" target="_blank" rel="noopener" class="tw-btn"><i class="fa-brands fa-wikipedia-w"></i> Wikipedia</a>` : ''}
            ${ev.link ? `<a href="${escapeHtml(ev.link)}" target="_blank" rel="noopener" class="tw-btn tw-btn-soft"><i class="fa-solid fa-arrow-up-right-from-square"></i> External Reference</a>` : ''}
          </div>` : ''}
      </div>
      ${subEventsHtml}
      ${peopleHtml}
      ${nearbyHtml}
      ${storiesHtml}
      ${_renderTagsAndAttachments(ev.tags, ev.attachments)}
      ${renderSourcesList(sourceRefs, ev.citations)}
      ${_renderResearchQuestions('timelineevent', ev.id, ev.research_questions, canEditEv)}
      ${_renderCommentsSection('timelineevent', ev.id, ev.public_comments)}
      <div style="display:flex;justify-content:flex-end;">
        <button type="button" class="tw-btn tw-btn-ghost" data-open-history="TimelineEvent:${ev.id}"><i class="fa-solid fa-clock-rotate-left"></i> Revision History</button>
      </div>`;

    _openDrawer(
      'Historical Event',
      ev.event_title || ev.content,
      `/admin/timeline/timelineevent/${ev.id}/change/`,
      bodyHtml,
      { type: 'event', id: ev.id, canEdit: canEditEv }
    );

    _wireAddDisputeWidget('timelineevent', ev.id, async () => {
      if (window.TW.app) await window.TW.app.refresh({ preserveWindow: true });
      openEvent(ev.id);
    });

    _wireDisputedFactDeletes(async () => {
      if (window.TW.app) await window.TW.app.refresh({ preserveWindow: true });
      openEvent(ev.id);
    });

    _wireSourcedNotesWidget('timelineevent', ev.id, async () => {
      if (window.TW.app) await window.TW.app.refresh({ preserveWindow: true });
      openEvent(ev.id);
    });

    _wireResearchQuestionsWidget('timelineevent', ev.id, async () => {
      if (window.TW.app) await window.TW.app.refresh({ preserveWindow: true });
      openEvent(ev.id);
    });

    const snapBtn = document.querySelector('#m-inspector-body [data-snapshot-date]');
    if (snapBtn && window.TW.app && window.TW.app.openSnapshotAtDate) {
      snapBtn.onclick = () => {
        const d = snapBtn.dataset.snapshotDate;
        closeDrawer();
        window.TW.app.openSnapshotAtDate(d);
      };
    }
  }

  // -------------------------------------------------------------------------
  // Person Inspector
  // -------------------------------------------------------------------------
  async function openPerson(personId) {
    _openDrawer('Person', 'Loading...', null, `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading profile...</div>`);
    try {
      const p = await window.TW.api.fetchPersonDetail(personId);
      if (!p) return;
      const { escapeHtml, formatDate, renderMarkdown, renderStatusBadge, renderDisputedFacts, renderSourcesList, renderSourceTierBadge } = window.TW.utils;

      const birthStr = p.birth_date ? formatDate(p.birth_date, p.birth_date_precision, p.birth_date_granularity) : 'Unknown';
      const deathStr = p.death_date ? formatDate(p.death_date, p.death_date_precision, p.death_date_granularity) : '—';
      const relSources = (p.relationships || []).map(r => r.source).filter(Boolean);
      const noteSources = (p.sourced_notes || []).map(n => n.source).filter(Boolean);
      const sourceRefs = [
        p.birth_date_source, p.birth_location_source,
        p.death_date_source, p.death_location_source,
        p.burial_location_source, ...(p.description_sources || []),
        ...noteSources,
        ...relSources,
      ].filter(Boolean);

      const canEditPerson = typeof p.can_edit === 'boolean'
        ? p.can_edit
        : Boolean(window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff);
      const canAddRel = canEditPerson;
      const allRels = p.relationships || [];
      const hasRels = allRels.length > 0;
      const isFam = (r) => r.is_familial !== false && ['parent', 'child', 'spouse', 'sibling', 'relative', 'guardian', 'ward'].includes(r.type);
      const familyRels = allRels.filter(isFam);
      const histRels = allRels.filter(r => !isFam(r));
      const hasFamilyTree = Boolean(p.family_tree && p.family_tree.links && p.family_tree.links.length);

      function _relDateSpan(r) {
        if (!r.start_date && !r.end_date) return '';
        const s = r.start_date ? formatDate(r.start_date, r.start_date_precision, r.start_date_granularity) : '?';
        const e = r.end_date ? formatDate(r.end_date, r.end_date_precision, r.end_date_granularity) : '';
        return e ? `${s} – ${e}` : s;
      }

      function _relRoleClass(type) {
        if (type === 'rival') return 'tw-rel-role-rival';
        if (type === 'romantic_partner') return 'tw-rel-role-romantic';
        if (['friend', 'business_partner', 'ally', 'colleague'].includes(type)) return 'tw-rel-role-ally';
        if (['employer', 'employee', 'commanding_officer', 'subordinate', 'mentor', 'student', 'attorney', 'client'].includes(type)) return 'tw-rel-role-hierarchy';
        return 'tw-rel-role-neutral';
      }

      const familyHtml = familyRels.length ? `
        <div style="margin-bottom:${histRels.length ? '10px' : '0'};">
          ${histRels.length ? '<div style="font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;color:var(--text-muted);margin-bottom:5px;">Family</div>' : ''}
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${familyRels.map(r => {
              const span = _relDateSpan(r);
              const tipParts = [span, r.notes, r.source ? `Source: ${r.source.title}${r.citation_detail ? ` (${r.citation_detail})` : ''}` : (r.citation_detail || '')].filter(Boolean);
              const label = r.type_label || r.type;
              return `
                <span class="tw-chip" ${tipParts.length ? `title="${escapeHtml(tipParts.join(' · '))}"` : ''} style="padding-right:${canAddRel && r.id ? '4px' : '9px'};">
                  <button type="button" data-open-person="${r.to_person_id}" style="border:none;background:transparent;padding:0;cursor:pointer;display:inline-flex;align-items:center;gap:5px;font-size:inherit;">
                    <span style="color:var(--text-muted);font-weight:500;">${escapeHtml(label)}:</span>
                    <strong>${escapeHtml(r.to_person)}</strong>
                    ${span ? `<span style="font-size:10.5px;color:var(--text-muted);">(${escapeHtml(span)})</span>` : ''}
                  </button>
                  ${canAddRel && r.id ? `<button type="button" data-edit-rel="${r.id}" title="Edit relationship" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 2px;margin-left:3px;font-size:10px;"><i class="fa-solid fa-pen"></i></button><button type="button" data-delete-rel="${r.id}" title="Remove relationship" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 3px;font-size:11px;">&times;</button>` : ''}
                </span>`;
            }).join('')}
          </div>
        </div>` : '';

      const histHtml = histRels.length ? `
        <div>
          <div style="font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;color:var(--text-muted);margin-bottom:6px;">Historical Connections</div>
          <div class="tw-rel-list">
            ${histRels.map(r => {
              const span = _relDateSpan(r);
              const label = r.type_label || r.type.replace(/_/g, ' ');
              const srcHtml = r.source && r.source.id
                ? `<span style="display:inline-flex;align-items:center;gap:4px;flex-wrap:wrap;"><a href="/sources/${r.source.id}/" style="color:var(--accent-text);font-size:11px;display:inline-flex;align-items:center;gap:4px;" title="Open source cross-examination"><i class="fa-solid fa-book" style="font-size:9.5px;"></i><span>${escapeHtml(r.source.title)}</span></a>${r.citation_detail ? `<span style="font-size:11px;color:var(--text-muted);">— ${escapeHtml(r.citation_detail)}</span>` : ''}${renderSourceTierBadge(r.source.source_tier, r.source.source_tier_label)}</span>`
                : (r.citation_detail ? `<span style="font-size:11px;color:var(--text-muted);">${escapeHtml(r.citation_detail)}</span>` : '');
              return `
                <div class="tw-rel-row">
                  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%;">
                    <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap;min-width:0;flex:1;">
                      <span class="tw-rel-role ${_relRoleClass(r.type)}">${escapeHtml(label)}</span>
                      <button type="button" data-open-person="${r.to_person_id}" class="tw-rel-person-btn">${escapeHtml(r.to_person)}</button>
                      ${span ? `<span style="font-size:11px;color:var(--text-muted);font-weight:600;"><i class="fa-regular fa-calendar" style="margin-right:3px;opacity:.7;"></i>${escapeHtml(span)}</span>` : ''}
                    </div>
                    ${canAddRel && r.id ? `<div style="display:inline-flex;align-items:center;gap:2px;flex-shrink:0;"><button type="button" data-edit-rel="${r.id}" title="Edit relationship" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:2px 4px;font-size:10.5px;"><i class="fa-solid fa-pen"></i></button><button type="button" data-delete-rel="${r.id}" title="Remove relationship" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;">&times;</button></div>` : ''}
                  </div>
                  ${(r.notes || srcHtml) ? `
                    <div style="width:100%;display:flex;flex-wrap:wrap;align-items:center;gap:8px;font-size:11.5px;color:var(--text-secondary);">
                      ${r.notes ? `<span>${escapeHtml(r.notes)}</span>` : ''}
                      ${srcHtml}
                    </div>` : ''}
                </div>`;
            }).join('')}
          </div>
        </div>` : '';

      const relsHtml = (hasRels || canAddRel) ? `
        <div>
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:8px;flex-wrap:wrap;">
            <div class="tw-section-label" style="margin:0;">Family &amp; Historical Relationships</div>
            <div style="display:flex;gap:6px;">
              ${canAddRel ? `<button type="button" class="tw-btn tw-btn-ghost" id="m-toggle-add-rel" style="padding:3px 8px;font-size:11px;color:var(--accent-text);"><i class="fa-solid fa-plus"></i> Add</button>` : ''}
              ${hasFamilyTree ? `<button type="button" class="tw-btn tw-btn-soft" id="m-open-family-tree" style="padding:3px 9px;font-size:11px;"><i class="fa-solid fa-sitemap"></i> Family Tree</button>` : ''}
            </div>
          </div>
          ${canAddRel ? `
          <form id="m-add-rel-form" class="hidden" style="margin-bottom:10px;padding:10px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:8px;display:flex;flex-direction:column;gap:8px;">
            <input type="hidden" name="rel_id" value="">
            <input type="hidden" name="edit_from_inverse" value="0">
            <div id="m-rel-form-heading" style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;">Link Relationship for ${escapeHtml(p.name)}</div>
            <div class="tw-form-row">
              <select name="relationship_type" class="tw-select" style="width:100%;" required>
                <optgroup label="Family &amp; Kin">
                  <option value="parent">Is Parent of...</option>
                  <option value="child">Is Child of...</option>
                  <option value="spouse">Is Spouse of...</option>
                  <option value="sibling">Is Sibling of...</option>
                  <option value="relative">Is Extended Relative / Kin of...</option>
                  <option value="guardian">Is Guardian of...</option>
                  <option value="ward">Is Ward of...</option>
                </optgroup>
                <optgroup label="Personal &amp; Conflict">
                  <option value="romantic_partner">Is Romantic Partner / Companion of...</option>
                  <option value="friend">Is Friend / Confidant of...</option>
                  <option value="ally">Is Ally of...</option>
                  <option value="rival">Is Rival / Enemy of...</option>
                </optgroup>
                <optgroup label="Professional, Military &amp; Legal">
                  <option value="business_partner">Is Business Partner of...</option>
                  <option value="colleague">Is Colleague / Peer of...</option>
                  <option value="associate">Is Associate of...</option>
                  <option value="employer">Is Employer of...</option>
                  <option value="employee">Is Employee of...</option>
                  <option value="commanding_officer">Is Commanding Officer of...</option>
                  <option value="subordinate">Is Subordinate of...</option>
                  <option value="mentor">Is Mentor / Teacher of...</option>
                  <option value="student">Is Student / Apprentice of...</option>
                  <option value="attorney">Is Attorney / Counsel for...</option>
                  <option value="client">Is Client of...</option>
                  <option value="witness">Is Witness for / against...</option>
                  <option value="other">Other Relation to...</option>
                </optgroup>
              </select>
              <select name="to_person_id" id="m-rel-target-select" class="tw-select" style="width:100%;" required>
                <option value="">Loading people...</option>
              </select>
            </div>
            <div class="tw-form-row-3">
              <input type="text" data-hist-date="1" name="start_date" class="tw-input" style="padding:5px 8px;font-size:12px;" placeholder="Start (YYYY-MM-DD / BCE)" title="Start date (e.g. marriage or partnership start)" aria-label="Start date">
              <select name="start_date_precision" class="tw-select" style="width:100%;font-size:11.5px;" title="Start date precision">
                <option value="exact">Exact</option>
                <option value="circa">Circa (c.)</option>
                <option value="before">Before</option>
                <option value="after">After</option>
                <option value="decade">Decade</option>
              </select>
              <select name="start_date_granularity" class="tw-select" style="width:100%;font-size:11.5px;" title="Start date resolution">
                <option value="day">Day</option>
                <option value="month">Month</option>
                <option value="year">Year</option>
              </select>
            </div>
            <div class="tw-form-row-3">
              <input type="text" data-hist-date="1" name="end_date" class="tw-input" style="padding:5px 8px;font-size:12px;" placeholder="End (YYYY-MM-DD / BCE)" title="End date (e.g. divorce or partnership end)" aria-label="End date">
              <select name="end_date_precision" class="tw-select" style="width:100%;font-size:11.5px;" title="End date precision">
                <option value="exact">Exact</option>
                <option value="circa">Circa (c.)</option>
                <option value="before">Before</option>
                <option value="after">After</option>
                <option value="decade">Decade</option>
              </select>
              <select name="end_date_granularity" class="tw-select" style="width:100%;font-size:11.5px;" title="End date resolution">
                <option value="day">Day</option>
                <option value="month">Month</option>
                <option value="year">Year</option>
              </select>
            </div>
            <div class="tw-form-row">
              <select name="source_id" id="m-rel-source-select" class="tw-select" style="width:100%;" title="Optional source citation">
                <option value="">Optional source citation...</option>
              </select>
              <input type="text" name="citation_detail" class="tw-input" style="padding:5px 8px;font-size:12px;" placeholder="p. ___ (optional)" title="Optional pinpoint citation">
            </div>
            <input type="text" name="notes" class="tw-input" style="padding:5px 8px;font-size:12px;" placeholder="Notes / context (optional)">
            <div style="display:flex;justify-content:flex-end;gap:6px;">
              <button type="button" id="m-add-rel-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Cancel</button>
              <button type="submit" id="m-add-rel-submit" class="tw-btn tw-btn-primary" style="padding:4px 10px;font-size:11.5px;">Save Link</button>
            </div>
          </form>` : ''}
          ${familyHtml}
          ${histHtml}
          ${!hasRels ? '<span style="font-size:12px;color:var(--text-muted);font-style:italic;">No relationships recorded yet.</span>' : ''}
        </div>` : '';

      const relatedEvents = (window.TW.state.events || []).filter(e => (e.people || []).includes(p.name));
      const miniEventsHtml = relatedEvents.length ? `
        <div>
          <div class="tw-section-label">Timeline Appearances (${relatedEvents.length})</div>
          <div style="display:flex;flex-direction:column;gap:6px;">
            ${relatedEvents.map(ev => `
              <button type="button" class="tw-card" data-open-event="${ev.id}" style="padding:8px 12px;text-align:left;cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:8px;border:1px solid var(--border-subtle);background:var(--bg-surface);">
                <span style="font-size:12.5px;font-weight:600;color:var(--text-primary);">${escapeHtml(ev.event_title || ev.content)}</span>
                <span style="font-size:11px;color:var(--text-muted);white-space:nowrap;">${escapeHtml(formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity))}</span>
              </button>`).join('')}
          </div>
        </div>` : '';

      const portrait = p.image ? `<img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.name)}" data-lightbox-src="${escapeHtml(p.image)}" style="width:96px;height:96px;object-fit:cover;border-radius:12px;border:1px solid var(--border-subtle);cursor:zoom-in;flex-shrink:0;">` : '';

      const bodyHtml = `
        <div style="display:flex;gap:14px;align-items:flex-start;">
          ${portrait}
          <div style="flex:1;display:flex;flex-direction:column;gap:6px;font-size:13px;">
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
              ${renderStatusBadge(p.status)}
              ${p.disambiguation ? `<span class="tw-chip">${escapeHtml(p.disambiguation)}</span>` : ''}
            </div>
            <div><strong>Born:</strong> ${escapeHtml(birthStr)}${p.birth_location_name ? ` — ${escapeHtml(p.birth_location_name)}` : ''}</div>
            <div><strong>Died:</strong> ${escapeHtml(deathStr)}${p.death_location_name ? ` — ${escapeHtml(p.death_location_name)}` : ''}</div>
            ${p.burial_location ? `<div><strong>Burial:</strong> ${escapeHtml(p.burial_location)}</div>` : ''}
          </div>
        </div>
        ${(p.aliases && p.aliases.length) ? `
          <div>
            <div class="tw-section-label">Also Known As</div>
            <div style="display:flex;flex-wrap:wrap;gap:6px;">
              ${p.aliases.map(a => {
                const span = (a.valid_from || a.valid_to) ? ` (${a.valid_from || '?'} – ${a.valid_to || '?'})` : '';
                return `<span class="tw-chip" title="${escapeHtml((a.alias_type_label || a.alias_type || 'Alias') + span)}"><strong>${escapeHtml(a.name)}</strong>${a.alias_type_label ? ` <span style="color:var(--text-muted);font-size:10.5px;">· ${escapeHtml(a.alias_type_label)}</span>` : ''}${span ? `<span style="color:var(--text-muted);font-size:10.5px;">${escapeHtml(span)}</span>` : ''}</span>`;
              }).join('')}
            </div>
          </div>` : ''}
        ${renderDisputedFacts(p.disputed_facts, 'name', canEditPerson)}
        ${renderDisputedFacts(p.disputed_facts, 'birth_date', canEditPerson)}
        ${renderDisputedFacts(p.disputed_facts, 'death_date', canEditPerson)}
        <div>
          <div class="tw-section-label">Biography</div>
          ${(p.description || !(p.sourced_notes && p.sourced_notes.length)) ? `<div class="tw-prose">${renderMarkdown(p.description || '<em>No biography recorded.</em>')}</div>` : ''}
          ${_renderSourcedNotesSection('person', p.id, p.sourced_notes, canEditPerson)}
          ${renderDisputedFacts(p.disputed_facts, 'description', canEditPerson)}
          ${renderDisputedFacts(p.disputed_facts, 'claim', canEditPerson)}
          ${_renderAddDisputeWidget([
            ['description', 'Biography'],
            ['claim', 'Specific Claim / Detail'],
            ['birth_date', 'Birth Date'],
            ['death_date', 'Death Date'],
            ['name', 'Name'],
          ], canEditPerson, p.sourced_notes)}
          ${_renderResolvedDisputesSection(p.resolved_disputed_facts, canEditPerson)}
          ${(p.link || p.wikipedia_url) ? `
            <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;">
              ${p.wikipedia_url ? `<a href="${escapeHtml(p.wikipedia_url)}" target="_blank" rel="noopener" class="tw-btn"><i class="fa-brands fa-wikipedia-w"></i> Wikipedia</a>` : ''}
              ${p.link ? `<a href="${escapeHtml(p.link)}" target="_blank" rel="noopener" class="tw-btn tw-btn-soft"><i class="fa-solid fa-arrow-up-right-from-square"></i> External Reference</a>` : ''}
            </div>` : ''}
        </div>
        ${relsHtml}
        ${miniEventsHtml}
        ${_renderTagsAndAttachments(p.tags, p.attachments)}
        ${renderSourcesList(sourceRefs, p.citations)}
        ${_renderResearchQuestions('person', p.id, p.research_questions, canEditPerson)}
        ${_renderCommentsSection('person', p.id, p.public_comments)}
        <div style="display:flex;justify-content:flex-end;">
          <button type="button" class="tw-btn tw-btn-ghost" data-open-history="Person:${p.id}"><i class="fa-solid fa-clock-rotate-left"></i> Revision History</button>
        </div>`;

      _openDrawer(
        'Historical Person',
        p.name,
        `/admin/timeline/person/${p.id}/change/`,
        bodyHtml,
        { type: 'person', id: p.id, canEdit: canEditPerson }
      );

      const treeBtn = document.getElementById('m-open-family-tree');
      if (treeBtn && p.family_tree) {
        treeBtn.onclick = () => openFamilyTreeModal(p.name, p.family_tree);
      }

      // Wire inline Add / Edit / Delete Relationship for editors
      const addRelBtn = document.getElementById('m-toggle-add-rel');
      const addRelForm = document.getElementById('m-add-rel-form');
      if (addRelBtn && addRelForm) {
        const relHeading = document.getElementById('m-rel-form-heading');
        const relSubmitBtn = document.getElementById('m-add-rel-submit');

        const loadRelSelects = async (selectedPersonId = null, selectedSourceId = null) => {
          const sel = document.getElementById('m-rel-target-select');
          const srcSel = document.getElementById('m-rel-source-select');
          try {
            const opts = await window.TW.editor.loadEditorOptions();
            const others = (opts.people || []).filter(op => Number(op.id) !== Number(p.id));
            sel.innerHTML = window.TW.editor.buildEntityOptionsHtml(others, selectedPersonId, 'Select person...', '+ Add New Person…');
            window.TW.editor.wireQuickCreateSelect(sel, 'person');
            if (srcSel) {
              srcSel.innerHTML = window.TW.editor.buildEntityOptionsHtml(opts.sources || [], selectedSourceId, 'Optional source citation...', '+ Add New Source…');
              window.TW.editor.wireQuickCreateSelect(srcSel, 'source');
            }
          } catch {
            sel.innerHTML = '<option value="">Failed to load people</option>';
            if (srcSel) srcSel.innerHTML = '<option value="">Optional source citation...</option>';
          }
        };

        addRelBtn.onclick = async () => {
          if (!addRelForm.classList.contains('hidden') && !addRelForm.rel_id.value) {
            addRelForm.classList.add('hidden');
            return;
          }
          addRelForm.rel_id.value = '';
          addRelForm.edit_from_inverse.value = '0';
          addRelForm.relationship_type.value = 'parent';
          addRelForm.start_date.value = '';
          addRelForm.start_date_precision.value = 'exact';
          addRelForm.start_date_granularity.value = 'day';
          addRelForm.end_date.value = '';
          addRelForm.end_date_precision.value = 'exact';
          addRelForm.end_date_granularity.value = 'day';
          if (addRelForm.citation_detail) addRelForm.citation_detail.value = '';
          addRelForm.notes.value = '';
          if (relHeading) relHeading.textContent = `Link Relationship for ${p.name}`;
          if (relSubmitBtn) relSubmitBtn.textContent = 'Save Link';
          addRelForm.classList.remove('hidden');
          window.TW.utils.wireHistoricalDateInputs(addRelForm);
          await loadRelSelects(null, null);
        };

        document.querySelectorAll('[data-edit-rel]').forEach(editBtn => {
          editBtn.onclick = async (e) => {
            e.stopPropagation();
            const relId = Number(editBtn.dataset.editRel);
            const r = allRels.find(item => Number(item.id) === relId);
            if (!r) return;
            addRelForm.rel_id.value = String(r.id);
            addRelForm.edit_from_inverse.value = r.is_from_self === false ? '1' : '0';
            addRelForm.relationship_type.value = r.raw_type || r.type || 'other';
            addRelForm.start_date.value = r.start_date || '';
            addRelForm.start_date_precision.value = r.start_date_precision || 'exact';
            addRelForm.start_date_granularity.value = r.start_date_granularity || 'day';
            addRelForm.end_date.value = r.end_date || '';
            addRelForm.end_date_precision.value = r.end_date_precision || 'exact';
            addRelForm.end_date_granularity.value = r.end_date_granularity || 'day';
            if (addRelForm.citation_detail) addRelForm.citation_detail.value = r.citation_detail || '';
            addRelForm.notes.value = r.notes || '';
            if (relHeading) relHeading.textContent = `Edit Relationship (${r.to_person})`;
            if (relSubmitBtn) relSubmitBtn.textContent = 'Update Link';
            addRelForm.classList.remove('hidden');
            window.TW.utils.wireHistoricalDateInputs(addRelForm);
            addRelForm.start_date.dispatchEvent(new Event('input'));
            addRelForm.end_date?.dispatchEvent(new Event('input'));
            await loadRelSelects(r.to_person_id, r.source ? r.source.id : null);
            addRelForm.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
          };
        });

        document.getElementById('m-add-rel-cancel').onclick = () => addRelForm.classList.add('hidden');
        addRelForm.onsubmit = async (e) => {
          e.preventDefault();
          relSubmitBtn.disabled = true;
          try {
            const srcVal = addRelForm.source_id ? addRelForm.source_id.value : '';
            const relIdVal = addRelForm.rel_id && addRelForm.rel_id.value ? Number(addRelForm.rel_id.value) : null;
            const normD = (v) => {
              const s = String(v || '').trim();
              if (!s) return null;
              return window.TW.utils.parseUserDateInput(s)?.iso || s;
            };
            const resp = await fetch(window.TIMEWRIT_CONFIG.urls.saveRelationship, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
              body: JSON.stringify({
                id: relIdVal,
                edit_from_inverse: addRelForm.edit_from_inverse && addRelForm.edit_from_inverse.value === '1',
                from_person_id: p.id,
                to_person_id: Number(addRelForm.to_person_id.value),
                relationship_type: addRelForm.relationship_type.value,
                start_date: normD(addRelForm.start_date.value),
                start_date_precision: addRelForm.start_date_precision.value,
                start_date_granularity: addRelForm.start_date_granularity.value,
                end_date: addRelForm.end_date ? normD(addRelForm.end_date.value) : null,
                end_date_precision: addRelForm.end_date_precision.value,
                end_date_granularity: addRelForm.end_date_granularity.value,
                source_id: srcVal ? Number(srcVal) : null,
                citation_detail: addRelForm.citation_detail ? addRelForm.citation_detail.value : '',
                notes: addRelForm.notes.value,
              }),
            });
            const data = await resp.json();
            if (!resp.ok) throw new Error(data.error || 'Could not save relationship');
            window.TW.editor.showToast(relIdVal ? 'Relationship updated!' : 'Relationship added!');
            openPerson(p.id);
          } catch (err) {
            window.TW.editor.showToast(err.message, true);
            relSubmitBtn.disabled = false;
          }
        };
      }

      document.querySelectorAll('[data-delete-rel]').forEach(delBtn => {
        delBtn.onclick = async (e) => {
          e.stopPropagation();
          const relId = Number(delBtn.dataset.deleteRel);
          if (!window.confirm('Remove this relationship?')) return;
          try {
            const resp = await fetch(`/api/relationships/${relId}/delete/`, {
              method: 'POST',
              headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            });
            if (!resp.ok) throw new Error('Could not remove relationship');
            window.TW.editor.showToast('Relationship removed.');
            openPerson(p.id);
          } catch (err) {
            window.TW.editor.showToast(err.message, true);
          }
        };
      });
      _wireAddDisputeWidget('person', p.id, () => openPerson(p.id));
      _wireDisputedFactDeletes(() => openPerson(p.id));
      _wireSourcedNotesWidget('person', p.id, () => openPerson(p.id));
      _wireResearchQuestionsWidget('person', p.id, () => openPerson(p.id));
    } catch (err) {
      _openDrawer('Person', 'Unavailable', null, `<p style="color:var(--rose);">${window.TW.utils.escapeHtml(err.message)}</p>`);
    }
  }

  // -------------------------------------------------------------------------
  // Location Inspector
  // -------------------------------------------------------------------------
  async function openLocation(locationId) {
    _openDrawer('Location', 'Loading...', null, `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading location...</div>`);
    try {
      const loc = await window.TW.api.fetchLocationDetail(locationId);
      if (!loc) return;
      const { escapeHtml, formatDate, renderMarkdown, renderStatusBadge, renderDisputedFacts, renderSourcesList } = window.TW.utils;

      const noteSources = (loc.sourced_notes || []).map(n => n.source).filter(Boolean);
      const sourceRefs = [
        loc.coordinates_source, loc.established_date_source, loc.ceased_date_source,
        ...(loc.description_sources || []),
        ...noteSources,
      ].filter(Boolean);

      const aliasesHtml = (loc.aliases && loc.aliases.length) ? `
        <div>
          <div class="tw-section-label">Historical Names &amp; Aliases</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${loc.aliases.map(a => `<span class="tw-chip">${escapeHtml(a.name)}${a.valid_from || a.valid_to ? ` (${a.valid_from || '?'} – ${a.valid_to || '?'})` : ''}</span>`).join('')}
          </div>
        </div>` : '';

      const relatedEvents = (window.TW.state.events || []).filter(e => e.location_name === loc.name || e.end_location_name === loc.name);
      const miniEventsHtml = relatedEvents.length ? `
        <div>
          <div class="tw-section-label">Events at this Location (${relatedEvents.length})</div>
          <div style="display:flex;flex-direction:column;gap:6px;">
            ${relatedEvents.map(ev => `
              <button type="button" class="tw-card" data-open-event="${ev.id}" style="padding:8px 12px;text-align:left;cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:8px;border:1px solid var(--border-subtle);background:var(--bg-surface);">
                <span style="font-size:12.5px;font-weight:600;color:var(--text-primary);">${escapeHtml(ev.event_title || ev.content)}</span>
                <span style="font-size:11px;color:var(--text-muted);white-space:nowrap;">${escapeHtml(formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity))}</span>
              </button>`).join('')}
          </div>
        </div>` : '';

      const canEditLoc = typeof loc.can_edit === 'boolean'
        ? loc.can_edit
        : Boolean(window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff);

      const photo = loc.image ? `<img src="${escapeHtml(loc.image)}" alt="${escapeHtml(loc.name)}" data-lightbox-src="${escapeHtml(loc.image)}" style="width:100%;max-height:190px;object-fit:cover;border-radius:10px;border:1px solid var(--border-subtle);cursor:zoom-in;">` : '';

      const bodyHtml = `
        ${photo}
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;">
          ${renderStatusBadge(loc.status)}
          ${loc.parent_name ? `<span class="tw-chip"><i class="fa-solid fa-layer-group" style="font-size:10px;"></i> ${escapeHtml(loc.display_name || loc.parent_name)}</span>` : ''}
          ${loc.coordinates ? `<span class="tw-chip" style="font-family:var(--font-mono);font-size:11px;"><i class="fa-solid fa-map-pin" style="color:var(--emerald);"></i> ${escapeHtml(loc.coordinates)}</span>` : ''}
        </div>
        ${loc.established_date || loc.ceased_date ? `
          <div style="font-size:13px;display:flex;gap:16px;flex-wrap:wrap;">
            ${loc.established_date ? `<span><strong>Established:</strong> ${escapeHtml(formatDate(loc.established_date, loc.established_date_precision, loc.established_date_granularity))}</span>` : ''}
            ${loc.ceased_date ? `<span><strong>Ceased:</strong> ${escapeHtml(formatDate(loc.ceased_date, loc.ceased_date_precision, loc.ceased_date_granularity))}</span>` : ''}
          </div>` : ''}
        ${renderDisputedFacts(loc.disputed_facts, 'name', canEditLoc)}
        ${renderDisputedFacts(loc.disputed_facts, 'established_date', canEditLoc)}
        ${renderDisputedFacts(loc.disputed_facts, 'ceased_date', canEditLoc)}
        ${aliasesHtml}
        <div>
          <div class="tw-section-label">Description</div>
          ${(loc.description || !(loc.sourced_notes && loc.sourced_notes.length)) ? `<div class="tw-prose">${renderMarkdown(loc.description || '<em>No description recorded.</em>')}</div>` : ''}
          ${_renderSourcedNotesSection('location', loc.id, loc.sourced_notes, canEditLoc)}
          ${renderDisputedFacts(loc.disputed_facts, 'description', canEditLoc)}
          ${renderDisputedFacts(loc.disputed_facts, 'claim', canEditLoc)}
          ${_renderAddDisputeWidget([
            ['description', 'Description'],
            ['claim', 'Specific Claim / Detail'],
            ['established_date', 'Established Date'],
            ['ceased_date', 'Ceased Date'],
            ['name', 'Name'],
          ], canEditLoc, loc.sourced_notes)}
          ${_renderResolvedDisputesSection(loc.resolved_disputed_facts, canEditLoc)}
          ${(loc.link || loc.wikipedia_url) ? `
            <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;">
              ${loc.wikipedia_url ? `<a href="${escapeHtml(loc.wikipedia_url)}" target="_blank" rel="noopener" class="tw-btn"><i class="fa-brands fa-wikipedia-w"></i> Wikipedia</a>` : ''}
              ${loc.link ? `<a href="${escapeHtml(loc.link)}" target="_blank" rel="noopener" class="tw-btn tw-btn-soft"><i class="fa-solid fa-arrow-up-right-from-square"></i> External Reference</a>` : ''}
            </div>` : ''}
        </div>
        ${miniEventsHtml}
        ${_renderTagsAndAttachments(loc.tags, loc.attachments)}
        ${renderSourcesList(sourceRefs, loc.citations)}
        ${_renderResearchQuestions('location', loc.id, loc.research_questions, canEditLoc)}
        ${_renderCommentsSection('location', loc.id, loc.public_comments)}
        <div style="display:flex;justify-content:flex-end;">
          <button type="button" class="tw-btn tw-btn-ghost" data-open-history="Location:${loc.id}"><i class="fa-solid fa-clock-rotate-left"></i> Revision History</button>
        </div>`;

      _openDrawer(
        'Historical Location',
        loc.name,
        `/admin/timeline/location/${loc.id}/change/`,
        bodyHtml,
        { type: 'location', id: loc.id, canEdit: canEditLoc }
      );
      _wireAddDisputeWidget('location', loc.id, () => openLocation(loc.id));
      _wireDisputedFactDeletes(() => openLocation(loc.id));
      _wireSourcedNotesWidget('location', loc.id, () => openLocation(loc.id));
      _wireResearchQuestionsWidget('location', loc.id, () => openLocation(loc.id));
    } catch (err) {
      _openDrawer('Location', 'Unavailable', null, `<p style="color:var(--rose);">${window.TW.utils.escapeHtml(err.message)}</p>`);
    }
  }

  // -------------------------------------------------------------------------
  // 5-Generation Interactive SVG Family Tree Modal
  // -------------------------------------------------------------------------
  function openFamilyTreeModal(personName, treeData) {
    const modal = document.getElementById('m-tree-modal');
    const title = document.getElementById('m-tree-title');
    const canvas = document.getElementById('m-tree-canvas');
    if (!modal || !canvas || !treeData) return;

    title.innerHTML = `<i class="fa-solid fa-sitemap" style="color:var(--accent);margin-right:8px;"></i>Family Tree — ${window.TW.utils.escapeHtml(personName)}`;

    const nodes = treeData.nodes || [];
    const links = treeData.links || [];
    const rootId = treeData.current_person_id;

    // Assign generation tier via BFS from rootId
    const tier = new Map([[rootId, 0]]);
    const queue = [rootId];
    while (queue.length) {
      const curr = queue.shift();
      const t = tier.get(curr);
      links.forEach(l => {
        if (l.type === 'parent') {
          if (l.target === curr && !tier.has(l.source)) { tier.set(l.source, t - 1); queue.push(l.source); }
          if (l.source === curr && !tier.has(l.target)) { tier.set(l.target, t + 1); queue.push(l.target); }
        } else if (l.type === 'spouse') {
          if (l.source === curr && !tier.has(l.target)) { tier.set(l.target, t); queue.push(l.target); }
          if (l.target === curr && !tier.has(l.source)) { tier.set(l.source, t); queue.push(l.source); }
        }
      });
    }

    const byTier = new Map();
    nodes.forEach(n => {
      const t = tier.has(n.id) ? tier.get(n.id) : 0;
      if (!byTier.has(t)) byTier.set(t, []);
      byTier.get(t).push(n);
    });

    const sortedTiers = Array.from(byTier.keys()).sort((a, b) => a - b);
    const boxW = 156, boxH = 48, gapX = 28, gapY = 74, pad = 36;
    const maxRowLen = Math.max(1, ...sortedTiers.map(t => byTier.get(t).length));
    const svgW = Math.max(640, maxRowLen * (boxW + gapX) + pad * 2);
    const svgH = Math.max(300, sortedTiers.length * (boxH + gapY) + pad * 2);

    const pos = new Map();
    sortedTiers.forEach((t, rowIdx) => {
      const row = byTier.get(t);
      const rowW = row.length * boxW + (row.length - 1) * gapX;
      const startX = (svgW - rowW) / 2;
      const y = pad + rowIdx * (boxH + gapY);
      row.forEach((n, i) => {
        pos.set(n.id, { x: startX + i * (boxW + gapX), y, node: n });
      });
    });

    const isDark = document.documentElement.classList.contains('dark');
    const lineColor = isDark ? '#475569' : '#94a3b8';
    const spouseColor = '#ec4899';

    let edgesSvg = '';
    links.forEach(l => {
      const a = pos.get(l.source);
      const b = pos.get(l.target);
      if (!a || !b) return;
      if (l.type === 'spouse') {
        const y1 = a.y + boxH / 2;
        const x1 = a.x < b.x ? a.x + boxW : a.x;
        const x2 = a.x < b.x ? b.x : b.x + boxW;
        edgesSvg += `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y1}" stroke="${spouseColor}" stroke-width="2" stroke-dasharray="4 3"/>`;
      } else {
        const x1 = a.x + boxW / 2, y1 = a.y + boxH;
        const x2 = b.x + boxW / 2, y2 = b.y;
        const midY = (y1 + y2) / 2;
        edgesSvg += `<path d="M ${x1} ${y1} C ${x1} ${midY}, ${x2} ${midY}, ${x2} ${y2}" fill="none" stroke="${lineColor}" stroke-width="1.8"/>`;
      }
    });

    let nodesSvg = '';
    pos.forEach(({ x, y, node }) => {
      const isRoot = node.id === rootId;
      const fill = isRoot ? (isDark ? '#1e3a8a' : '#eff6ff') : (isDark ? '#1e293b' : '#ffffff');
      const stroke = isRoot ? '#2563eb' : (isDark ? '#475569' : '#cbd5e1');
      const textFill = isDark ? '#f8fafc' : '#0f172a';
      const subFill = isDark ? '#94a3b8' : '#64748b';
      const label = node.name.length > 20 ? node.name.slice(0, 19) + '…' : node.name;
      nodesSvg += `
        <g class="m-tree-node" data-tree-person="${node.id}" style="cursor:pointer;">
          <rect x="${x}" y="${y}" width="${boxW}" height="${boxH}" rx="8" fill="${fill}" stroke="${stroke}" stroke-width="${isRoot ? 2.2 : 1.2}"/>
          <text x="${x + boxW / 2}" y="${y + 21}" text-anchor="middle" font-size="12" font-weight="700" fill="${textFill}">${window.TW.utils.escapeHtml(label)}</text>
          <text x="${x + boxW / 2}" y="${y + 37}" text-anchor="middle" font-size="10" fill="${subFill}">${window.TW.utils.escapeHtml(node.dates || '')}</text>
        </g>`;
    });

    canvas.innerHTML = `<svg width="${svgW}" height="${svgH}" viewBox="0 0 ${svgW} ${svgH}" style="display:block;">${edgesSvg}${nodesSvg}</svg>`;
    canvas.onclick = (e) => {
      const g = e.target.closest('[data-tree-person]');
      if (g) {
        modal.classList.add('hidden');
        openPerson(Number(g.dataset.treePerson));
      }
    };
    modal.classList.remove('hidden');
  }

  // -------------------------------------------------------------------------
  // Revision History Modal
  // -------------------------------------------------------------------------
  async function openHistoryModal(modelName, objId) {
    const modal = document.getElementById('m-history-modal');
    const body = document.getElementById('m-history-body');
    if (!modal || !body) return;
    body.innerHTML = `<div style="text-align:center;padding:24px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading history...</div>`;
    modal.classList.remove('hidden');

    try {
      const data = await window.TW.api.fetchHistory(modelName, objId);
      const { escapeHtml } = window.TW.utils;
      const list = data.history || [];
      if (!list.length) {
        body.innerHTML = `<p style="color:var(--text-muted);text-align:center;">No historical revisions recorded.</p>`;
        return;
      }
      body.innerHTML = list.map(rec => `
        <div class="tw-card" style="padding:12px 14px;margin-bottom:10px;">
          <div style="display:flex;justify-content:space-between;font-size:11.5px;color:var(--text-muted);margin-bottom:6px;">
            <strong>${escapeHtml(rec.user)} · ${escapeHtml(rec.type)}</strong>
            <span>${new Date(rec.date).toLocaleString()}</span>
          </div>
          ${(rec.changes || []).map(ch => `
            <div style="font-size:12px;margin-top:4px;">
              <strong style="color:var(--accent-text);">${escapeHtml(ch.field)}:</strong>
              ${ch.old ? `<span style="text-decoration:line-through;color:var(--rose);margin-right:6px;">${escapeHtml(ch.old)}</span>` : ''}
              <span>${escapeHtml(ch.new)}</span>
            </div>`).join('')}
        </div>`).join('');
    } catch (err) {
      body.innerHTML = `<p style="color:var(--rose);text-align:center;">${window.TW.utils.escapeHtml(err.message)}</p>`;
    }
  }

  // -------------------------------------------------------------------------
  // Clone Sync / Diff Modal
  // -------------------------------------------------------------------------
  async function openCloneDiffModal(eventId) {
    const modal = document.getElementById('m-clone-diff-modal');
    const body = document.getElementById('m-clone-diff-body');
    const applyBtn = document.getElementById('m-clone-diff-apply');
    if (!modal || !body || !applyBtn) return;

    body.innerHTML = `<div style="text-align:center;padding:28px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Comparing with upstream original...</div>`;
    applyBtn.disabled = true;
    modal.classList.remove('hidden');

    try {
      const resp = await fetch(`/api/events/${eventId}/clone-diff/`);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || 'Unable to load diff');

      const { escapeHtml } = window.TW.utils;
      const diffs = data.diffs || [];
      if (!diffs.length) {
        body.innerHTML = `<p style="text-align:center;color:var(--text-secondary);">All synced fields already match the upstream original (<strong>${escapeHtml(data.upstream_title)}</strong>). Click Sync to mark as up to date.</p>`;
      } else {
        body.innerHTML = `
          <p style="margin:0 0 12px;font-size:12.5px;color:var(--text-secondary);">
            Comparing against <strong>${escapeHtml(data.upstream_title)}</strong> (by ${escapeHtml(data.upstream_owner)}). Select the fields you want to pull into your copy:
          </p>
          <div style="display:flex;flex-direction:column;gap:10px;">
            ${diffs.map(d => `
              <label class="tw-card" style="padding:12px;display:block;cursor:pointer;">
                <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;">
                  <input type="checkbox" class="m-sync-field-cb" value="${escapeHtml(d.field)}" checked style="accent-color:var(--accent);">
                  <strong style="font-size:13px;">${escapeHtml(d.label)}</strong>
                </div>
                <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;font-size:12px;">
                  <div style="background:var(--rose-soft);padding:8px;border-radius:6px;">
                    <div style="font-size:10px;font-weight:700;text-transform:uppercase;color:var(--rose);margin-bottom:4px;">Your Copy</div>
                    <div style="white-space:pre-wrap;word-break:break-word;">${escapeHtml(d.local || '—')}</div>
                  </div>
                  <div style="background:var(--emerald-soft);padding:8px;border-radius:6px;">
                    <div style="font-size:10px;font-weight:700;text-transform:uppercase;color:var(--emerald);margin-bottom:4px;">Upstream Original</div>
                    <div style="white-space:pre-wrap;word-break:break-word;">${escapeHtml(d.upstream || '—')}</div>
                  </div>
                </div>
              </label>`).join('')}
          </div>`;
      }

      applyBtn.disabled = false;
      applyBtn.onclick = async () => {
        applyBtn.disabled = true;
        const fields = Array.from(body.querySelectorAll('.m-sync-field-cb:checked')).map(c => c.value);
        try {
          const syncResp = await fetch(`/api/events/${eventId}/sync-clone/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({ fields }),
          });
          const syncData = await syncResp.json();
          if (!syncResp.ok) throw new Error(syncData.error || 'Sync failed');
          modal.classList.add('hidden');
          if (window.TW.editor) window.TW.editor.showToast('Synced with upstream!');
          if (window.TW.app) await window.TW.app.refresh({ preserveWindow: true });
          openEvent(eventId);
        } catch (err) {
          if (window.TW.editor) window.TW.editor.showToast(err.message, true);
          applyBtn.disabled = false;
        }
      };
    } catch (err) {
      body.innerHTML = `<p style="color:var(--rose);text-align:center;">${window.TW.utils.escapeHtml(err.message)}</p>`;
    }
  }

  // Event delegation inside Inspector Drawer
  document.addEventListener('DOMContentLoaded', () => {
    const body = document.getElementById('m-inspector-body');
    if (body) {
      body.addEventListener('click', (e) => {
        const pBtn = e.target.closest('[data-open-person]');
        if (pBtn) { openPerson(Number(pBtn.dataset.openPerson)); return; }
        const lBtn = e.target.closest('[data-open-location]');
        if (lBtn) { openLocation(Number(lBtn.dataset.openLocation)); return; }
        const eBtn = e.target.closest('[data-open-event]');
        if (eBtn) { openEvent(Number(eBtn.dataset.openEvent)); return; }
        const lbImg = e.target.closest('[data-lightbox-src]');
        if (lbImg) { openLightbox(lbImg.dataset.lightboxSrc); return; }
        const diffBtn = e.target.closest('[data-open-clone-diff]');
        if (diffBtn) { openCloneDiffModal(Number(diffBtn.dataset.openCloneDiff)); return; }
        const hBtn = e.target.closest('[data-open-history]');
        if (hBtn) {
          const [model, id] = hBtn.dataset.openHistory.split(':');
          openHistoryModal(model, Number(id));
        }
      });

      body.addEventListener('submit', async (e) => {
        const form = e.target.closest('.m-comment-form');
        if (!form) return;
        e.preventDefault();
        const statusEl = form.querySelector('.m-comment-status');
        const btn = form.querySelector('button[type="submit"]');
        const fd = new FormData(form);
        fd.append('entity_type', form.dataset.entityType);
        fd.append('entity_id', form.dataset.entityId);

        btn.disabled = true;
        statusEl.textContent = 'Submitting...';
        try {
          const resp = await fetch(window.TIMEWRIT_CONFIG.urls.submitComment, {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: fd,
          });
          const data = await resp.json();
          if (resp.ok) {
            statusEl.style.color = 'var(--emerald)';
            statusEl.textContent = 'Submitted! Pending researcher approval.';
            form.reset();
          } else {
            statusEl.style.color = 'var(--rose)';
            statusEl.textContent = data.error || 'Submission failed.';
          }
        } catch {
          statusEl.style.color = 'var(--rose)';
          statusEl.textContent = 'Network error. Please try again.';
        } finally {
          btn.disabled = false;
        }
      });
    }

    document.getElementById('m-inspector-close')?.addEventListener('click', closeDrawer);
    document.getElementById('m-inspector-backdrop')?.addEventListener('click', closeDrawer);
    document.getElementById('m-inspector-expand')?.addEventListener('click', () => {
      document.getElementById('m-inspector')?.classList.toggle('expanded');
    });
    document.getElementById('m-lightbox')?.addEventListener('click', () => {
      document.getElementById('m-lightbox').classList.add('hidden');
    });
    document.querySelectorAll('[data-close-modal]').forEach(btn => {
      btn.addEventListener('click', () => {
        document.getElementById(btn.dataset.closeModal)?.classList.add('hidden');
      });
    });
  });

  // -------------------------------------------------------------------------
  // Active Timelines Overview & Inline Owner Rename/Edit
  // -------------------------------------------------------------------------
  function openTimelineOverview() {
    const selectedIds = new Set(window.TW.api.getSelectedTimelines().map(Number));
    const metaList = (window.TIMEWRIT_CONFIG.timelinesMeta || []).filter(t => selectedIds.has(Number(t.id)));
    const { escapeHtml, renderMarkdown } = window.TW.utils;
    const isAuth = Boolean(window.TIMEWRIT_CONFIG?.isAuthenticated);

    let bodyHtml = '';
    if (!metaList.length) {
      bodyHtml = `<p style="color:var(--text-muted);font-style:italic;">No timelines are currently selected. Use the <strong>Timelines</strong> picker in the toolbar to choose one.</p>`;
    } else {
      const allMetaList = window.TIMEWRIT_CONFIG.timelinesMeta || [];
      bodyHtml = metaList.map(tl => {
        const privPill = tl.is_private
          ? `<span class="tw-chip" style="font-size:10px;color:var(--rose);"><i class="fa-solid fa-lock"></i> Private</span>`
          : '';
        const parentPill = tl.parent_name
          ? `<span class="tw-chip" style="font-size:10px;"><i class="fa-solid fa-diagram-project" style="color:var(--accent);"></i> Under: ${escapeHtml(tl.parent_name)}</span>`
          : '';
        const researchPill = tl.needs_research
          ? `<span class="tw-chip" style="font-size:10px;color:var(--amber);"><i class="fa-solid fa-magnifying-glass"></i> Needs Research</span>`
          : '';
        const basemapLabels = {
          default: 'Earth — Classic Street (Default)',
          terrain: 'Earth — Historical Terrain',
          satellite: 'Earth — Satellite',
          minimal: 'Earth — Minimal Atlas',
          parchment: 'Canvas — Parchment (No Earth Tiles)',
          ocean: 'Canvas — Ocean Blue (No Earth Tiles)',
          dark_canvas: 'Canvas — Dark Slate (No Earth Tiles)',
          blank: 'Canvas — Clean Blank (No Earth Tiles)',
        };
        const canvasShort = {
          parchment: 'Parchment Canvas',
          ocean: 'Ocean Canvas',
          dark_canvas: 'Dark Canvas',
          blank: 'Blank Canvas',
        };
        const bmKey = tl.map_basemap || 'default';
        const basemapPill = canvasShort[bmKey]
          ? `<span class="tw-chip" style="font-size:10px;color:var(--amber);"><i class="fa-solid fa-scroll"></i> ${escapeHtml(canvasShort[bmKey])}</span>`
          : '';
        const cc = (tl.calendar_config && typeof tl.calendar_config === 'object') ? tl.calendar_config : {};
        const calPill = cc.enabled
          ? `<span class="tw-chip" style="font-size:10px;color:var(--purple);"><i class="fa-solid fa-calendar-days"></i> Calendar: ${escapeHtml(cc.name || cc.preset || 'Custom')}</span>`
          : '';
        const winPill = (tl.default_window_start && tl.default_window_end)
          ? `<span class="tw-chip" style="font-size:10px;color:var(--accent-text);"><i class="fa-solid fa-arrows-left-right"></i> Default View: ${escapeHtml(formatDate(tl.default_window_start, 'exact', 'day', cc))} &ndash; ${escapeHtml(formatDate(tl.default_window_end, 'exact', 'day', cc))}</span>`
          : '';
        const ccMonthsStr = Array.isArray(cc.months) && cc.months.length === 12 ? cc.months.join(', ') : '';
        const ccErasStr = Array.isArray(cc.eras) && cc.eras.length
          ? cc.eras.map(er => `${er.name || ''} | ${er.abbr || ''} | ${er.start_year}${er.reset_numbering === false ? ' | keep' : ' | reset'}`).join('\n')
          : '';
        const basemapOptsHtml = Object.entries(basemapLabels).map(([val, lbl]) =>
          `<option value="${val}" ${val === bmKey ? 'selected' : ''}>${escapeHtml(lbl)}</option>`
        ).join('');
        const roleLabels = { owner: 'Owner', editor: 'Editor', viewer: 'Viewer' };
        const rolePill = tl.role && roleLabels[tl.role]
          ? `<span class="tw-collab-role tw-collab-role-${escapeHtml(tl.role)}">${escapeHtml(roleLabels[tl.role])}</span>`
          : '';
        const sharedCount = Number(tl.collaborator_count || 0);
        const sharedPill = sharedCount > 0
          ? `<span class="tw-chip" data-collab-count="${tl.id}" style="font-size:10.5px;"><i class="fa-solid fa-users" style="color:var(--accent);"></i> Shared (${sharedCount})</span>`
          : `<span class="tw-chip hidden" data-collab-count="${tl.id}" style="font-size:10.5px;"></span>`;
        const showCollabBox = Boolean(tl.can_manage || tl.role === 'editor' || tl.role === 'viewer' || (isAuth && sharedCount > 0));
        const parentOptsHtml = [`<option value="">— Top-Level Timeline —</option>`].concat(
          allMetaList
            .filter(other => Number(other.id) !== Number(tl.id))
            .map(other => `<option value="${other.id}" ${Number(other.id) === Number(tl.parent_id) ? 'selected' : ''}>${escapeHtml(other.name)}</option>`)
        ).join('');

        return `
        <div class="tw-card" style="padding:16px;" data-tl-card="${tl.id}">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px;margin-bottom:8px;">
            <div>
              <h3 style="margin:0;font-family:var(--font-serif);font-size:18px;">${escapeHtml(tl.name)}</h3>
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:11.5px;color:var(--text-muted);margin-top:4px;">
                <span>Curated by <strong>${escapeHtml(tl.owner)}</strong></span>
                ${rolePill}
                ${privPill}
                ${parentPill}
                ${researchPill}
                ${basemapPill}
                ${calPill}
                ${winPill}
                ${sharedPill}
              </div>
            </div>
            ${tl.can_edit ? `<button type="button" class="tw-btn tw-btn-soft" data-edit-tl="${tl.id}" style="padding:4px 9px;font-size:11.5px;"><i class="fa-solid fa-pen"></i> Edit Settings</button>` : ''}
          </div>
          <div class="tw-prose" style="font-size:13.5px;">
            ${tl.description ? renderMarkdown(tl.description) : '<em style="color:var(--text-muted);">No description provided for this timeline yet.</em>'}
          </div>
          <form class="m-tl-edit-form hidden" data-tl-id="${tl.id}" data-can-manage="${tl.can_manage ? '1' : '0'}" style="margin-top:12px;padding-top:12px;border-top:1px solid var(--border-subtle);display:flex;flex-direction:column;gap:8px;">
            <div class="tw-form-row">
              <div class="tw-form-field">
                <label>Timeline Name *</label>
                <input type="text" name="name" class="tw-input" value="${escapeHtml(tl.name)}" required>
              </div>
              <div class="tw-form-field">
                <label>Parent Timeline</label>
                <select name="parent_id" class="tw-select" style="width:100%;">${parentOptsHtml}</select>
              </div>
            </div>
            <div class="tw-form-field">
              <label>Map Basemap / Canvas</label>
              <select name="map_basemap" class="tw-select" style="width:100%;">${basemapOptsHtml}</select>
            </div>
            <div style="border:1px solid var(--border-subtle);border-radius:8px;padding:8px 10px;background:var(--bg-subtle);display:flex;flex-direction:column;gap:6px;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                <span style="font-size:11.5px;font-weight:700;color:var(--text-primary);"><i class="fa-solid fa-arrows-left-right" style="color:var(--accent);margin-right:5px;"></i>Default View Timeframe <span style="font-weight:400;color:var(--text-muted);">(Optional — blank = Auto-Fit)</span></span>
                <div style="display:flex;gap:4px;">
                  <button type="button" class="tw-btn tw-btn-soft m-tl-use-window" style="padding:2px 7px;font-size:10.5px;"><i class="fa-solid fa-crosshairs"></i> Use Current View</button>
                  <button type="button" class="tw-btn m-tl-clear-window" style="padding:2px 7px;font-size:10.5px;">Clear</button>
                </div>
              </div>
              <div class="tw-form-row">
                <div class="tw-form-field">
                  <label>Default Start Date</label>
                  <input type="text" data-hist-date="1" name="default_window_start" class="tw-input" value="${escapeHtml(tl.default_window_start || '')}" placeholder="e.g. 1880-01-01">
                </div>
                <div class="tw-form-field">
                  <label>Default End Date</label>
                  <input type="text" data-hist-date="1" name="default_window_end" class="tw-input" value="${escapeHtml(tl.default_window_end || '')}" placeholder="e.g. 1881-12-31">
                </div>
              </div>
            </div>
            <div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap;">
              ${tl.can_manage ? `<label class="tw-check-row" style="padding:0;"><input type="checkbox" name="is_private" ${tl.is_private ? 'checked' : ''}> Private (Visible only to you &amp; collaborators)</label>` : ''}
              <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="needs_research" ${tl.needs_research ? 'checked' : ''}> Needs Research</label>
            </div>
            <div class="tw-form-field">
              <label>Description (Markdown)</label>
              <textarea name="description" rows="3" class="tw-textarea">${escapeHtml(tl.description || '')}</textarea>
            </div>
            <div class="tw-form-field">
              <label>Private Researcher Notes</label>
              <textarea name="researcher_notes" rows="2" class="tw-textarea">${escapeHtml(tl.researcher_notes || '')}</textarea>
            </div>
            <details class="tw-cal-skin-box" style="border:1px solid var(--border-subtle);border-radius:8px;padding:8px 10px;background:var(--bg-subtle);" ${cc.enabled ? 'open' : ''}>
              <summary style="cursor:pointer;font-size:12px;font-weight:700;color:var(--text-primary);display:flex;align-items:center;gap:6px;">
                <i class="fa-solid fa-calendar-days" style="color:var(--purple);"></i>
                <span>Calendar &amp; Era Skin (Optional — BCE or Custom World Calendar)</span>
              </summary>
              <div style="display:flex;flex-direction:column;gap:8px;margin-top:10px;">
                <label class="tw-check-row" style="padding:0;font-size:12px;font-weight:600;">
                  <input type="checkbox" name="cc_enabled" ${cc.enabled ? 'checked' : ''}>
                  <span>Enable Custom Calendar / Era Display Skin</span>
                </label>
                <div class="tw-form-row">
                  <div class="tw-form-field">
                    <label>Preset</label>
                    <select name="cc_preset" class="tw-select" style="width:100%;">
                      <option value="gregorian" ${(cc.preset || 'gregorian') === 'gregorian' ? 'selected' : ''}>Standard Gregorian (BCE/CE)</option>
                      <option value="bc_ad" ${cc.preset === 'bc_ad' ? 'selected' : ''}>Ancient History (BC / AD)</option>
                      <option value="roman_auc" ${cc.preset === 'roman_auc' ? 'selected' : ''}>Roman Ab Urbe Condita (AUC)</option>
                      <option value="fantasy_ages" ${cc.preset === 'fantasy_ages' ? 'selected' : ''}>Chronicle Ages (FA / SA / TA)</option>
                      <option value="dalereckoning" ${cc.preset === 'dalereckoning' ? 'selected' : ''}>Calendar of Harptos (DR / BDR)</option>
                      <option value="custom" ${cc.preset === 'custom' ? 'selected' : ''}>Custom</option>
                    </select>
                  </div>
                  <div class="tw-form-field">
                    <label>Calendar Name</label>
                    <input type="text" name="cc_name" class="tw-input" value="${escapeHtml(cc.name || '')}" placeholder="e.g. Dalereckoning">
                  </div>
                </div>
                <div class="tw-form-row-3">
                  <div class="tw-form-field">
                    <label>Before-Epoch Label</label>
                    <input type="text" name="cc_bce_label" class="tw-input" value="${escapeHtml(cc.bce_label || 'BCE')}" placeholder="BCE / BC / BDR">
                  </div>
                  <div class="tw-form-field">
                    <label>After-Epoch Label</label>
                    <input type="text" name="cc_ce_label" class="tw-input" value="${escapeHtml(cc.ce_label !== undefined ? cc.ce_label : 'CE')}" placeholder="CE / AD / DR">
                  </div>
                  <div class="tw-form-field">
                    <label>Year Offset</label>
                    <input type="number" name="cc_year_offset" class="tw-input" value="${Number(cc.year_offset || 0)}">
                  </div>
                </div>
                <div style="display:flex;gap:14px;flex-wrap:wrap;font-size:11.5px;">
                  <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="cc_show_ce_label" ${cc.show_ce_label ? 'checked' : ''}> Always show after-epoch label</label>
                  <label class="tw-check-row" style="padding:0;"><input type="checkbox" name="cc_hide_zero_year" ${cc.hide_zero_year !== false ? 'checked' : ''}> No Year 0 (1 BCE → 1 CE)</label>
                </div>
                <div class="tw-form-field">
                  <label>Custom 12 Month Names (comma-separated, optional)</label>
                  <input type="text" name="cc_months" class="tw-input" value="${escapeHtml(ccMonthsStr)}" placeholder="Hammer, Alturiak, Ches, Tarsakh, Mirtul, Kythorn, ...">
                  <span class="m-cc-months-msg" style="font-size:10.5px;color:var(--text-muted);"></span>
                </div>
                <div class="tw-form-field">
                  <label>Multi-Era Cutoffs (optional, one per line: <code>Name | Abbr | Start Year | reset/keep</code>)</label>
                  <textarea name="cc_eras" rows="2" class="tw-textarea" placeholder="First Age | FA | 1 | reset">${escapeHtml(ccErasStr)}</textarea>
                </div>
                <div class="m-cc-preview" style="font-size:11.5px;padding:6px 8px;border-radius:6px;background:var(--bg-surface);border:1px solid var(--border-subtle);color:var(--text-secondary);"></div>
              </div>
            </details>
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              ${tl.can_manage ? `<button type="button" class="tw-btn tw-btn-danger m-tl-delete-btn" data-tl-id="${tl.id}" data-tl-name="${escapeHtml(tl.name)}" style="font-size:11.5px;"><i class="fa-solid fa-trash"></i> Delete Timeline</button>` : '<span></span>'}
              <div style="display:flex;gap:8px;margin-left:auto;">
                <button type="button" class="tw-btn m-tl-edit-cancel">Cancel</button>
                <button type="submit" class="tw-btn tw-btn-primary"><i class="fa-solid fa-check"></i> Save Timeline</button>
              </div>
            </div>
          </form>
          ${showCollabBox ? `
            <div class="tw-collab-box" data-collab-box="${tl.id}">
              <div class="tw-collab-head">
                <span><i class="fa-solid fa-users" style="color:var(--accent);margin-right:6px;"></i>Collaborators &amp; Access</span>
              </div>
              <div class="tw-collab-list" data-collab-list="${tl.id}">
                <span style="font-size:11.5px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading collaborators...</span>
              </div>
              ${tl.can_manage ? `
                <form class="tw-collab-add-form" data-collab-form="${tl.id}">
                  <input type="text" name="username" class="tw-input" placeholder="Username or email..." required style="flex:1;min-width:130px;padding:5px 8px;font-size:12px;">
                  <select name="role" class="tw-select" style="font-size:12px;">
                    <option value="editor">Editor (Edit)</option>
                    <option value="viewer">Viewer (Read-only)</option>
                  </select>
                  <button type="submit" class="tw-btn tw-btn-primary" style="padding:5px 10px;font-size:11.5px;"><i class="fa-solid fa-user-plus"></i> Share</button>
                </form>
                <div class="tw-collab-err hidden" data-collab-err="${tl.id}"></div>
              ` : ''}
            </div>
          ` : ''}
        </div>`;
      }).join('');
    }

    _openDrawer(
      metaList.length === 1 ? 'Active Timeline' : `Active Timelines (${metaList.length})`,
      metaList.length === 1 ? metaList[0].name : 'Timeline Overview',
      metaList.length === 1 && metaList[0].can_edit ? `/admin/timeline/timeline/${metaList[0].id}/change/` : null,
      bodyHtml,
      null
    );

    const body = document.getElementById('m-inspector-body');
    if (!body) return;
    body.querySelectorAll('[data-edit-tl]').forEach(btn => {
      btn.addEventListener('click', () => {
        const card = btn.closest('[data-tl-card]');
        card?.querySelector('.m-tl-edit-form')?.classList.toggle('hidden');
      });
    });
    body.querySelectorAll('.m-tl-edit-cancel').forEach(btn => {
      btn.addEventListener('click', () => {
        btn.closest('.m-tl-edit-form')?.classList.add('hidden');
      });
    });
    body.querySelectorAll('.m-tl-delete-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const tlId = Number(btn.dataset.tlId);
        const tlName = btn.dataset.tlName || 'this timeline';
        if (!window.confirm(`Delete timeline "${tlName}"? Events belonging only to it will remain unlinked unless deleted separately.`)) return;
        btn.disabled = true;
        try {
          const resp = await fetch(`/api/timelines/${tlId}/delete/`, {
            method: 'POST',
            headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Unable to delete timeline');

          const metaArr = window.TIMEWRIT_CONFIG?.timelinesMeta;
          if (Array.isArray(metaArr)) {
            const idx = metaArr.findIndex(t => Number(t.id) === tlId);
            if (idx !== -1) metaArr.splice(idx, 1);
          }
          document.querySelector(`[data-tl-row="${tlId}"]`)?.remove();
          if (window.TW.editor) window.TW.editor.showToast('Timeline deleted.');
          if (window.TW.app) await window.TW.app.refresh({ preserveWindow: true });
          const remainingSelected = window.TW.api?.getSelectedTimelines?.() || [];
          if (remainingSelected.length) {
            openTimelineOverview();
          } else {
            closeDrawer();
          }
        } catch (err) {
          if (window.TW.editor) window.TW.editor.showToast(err.message, true);
          btn.disabled = false;
        }
      });
    });
    const _readCalCfgFromForm = (form) => {
      if (!form.cc_enabled) return {};
      const monthsRaw = (form.cc_months?.value || '').trim();
      const months = monthsRaw ? monthsRaw.split(',').map(s => s.trim()).filter(Boolean) : [];
      const eras = (form.cc_eras?.value || '').split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(line => {
        const parts = line.split('|').map(p => p.trim());
        const startYear = parseInt(parts[2], 10);
        if (!parts[0] && !parts[1]) return null;
        if (Number.isNaN(startYear)) return null;
        return {
          name: parts[0] || parts[1],
          abbr: parts[1] || parts[0].slice(0, 6),
          start_year: startYear,
          reset_numbering: (parts[3] || 'reset').toLowerCase() !== 'keep',
        };
      }).filter(Boolean);
      return {
        enabled: Boolean(form.cc_enabled.checked),
        preset: form.cc_preset ? form.cc_preset.value : 'custom',
        name: form.cc_name ? form.cc_name.value.trim() : '',
        bce_label: form.cc_bce_label ? (form.cc_bce_label.value.trim() || 'BCE') : 'BCE',
        ce_label: form.cc_ce_label ? form.cc_ce_label.value.trim() : 'CE',
        year_offset: form.cc_year_offset ? Number(form.cc_year_offset.value || 0) : 0,
        show_ce_label: Boolean(form.cc_show_ce_label && form.cc_show_ce_label.checked),
        hide_zero_year: Boolean(!form.cc_hide_zero_year || form.cc_hide_zero_year.checked),
        months: months.length === 12 ? months : [],
        eras,
      };
    };

    const _updateCalPreview = (form) => {
      const prevEl = form.querySelector('.m-cc-preview');
      const monthsMsg = form.querySelector('.m-cc-months-msg');
      const monthsRaw = (form.cc_months?.value || '').trim();
      const monthParts = monthsRaw ? monthsRaw.split(',').map(s => s.trim()).filter(Boolean) : [];
      if (monthsMsg) {
        if (!monthsRaw) {
          monthsMsg.textContent = 'Leave blank for standard Gregorian month names.';
          monthsMsg.style.color = 'var(--text-muted)';
        } else if (monthParts.length === 12) {
          monthsMsg.textContent = '12 custom months valid.';
          monthsMsg.style.color = 'var(--emerald)';
        } else {
          monthsMsg.textContent = `Entered ${monthParts.length} months (need exact 12 to override).`;
          monthsMsg.style.color = 'var(--amber)';
        }
      }
      if (!prevEl) return;
      const cfg = _readCalCfgFromForm(form);
      const { formatDate, escapeHtml } = window.TW.utils;
      const samples = ['-0043-03-15', '0001-01-01', '1492-07-04'];
      prevEl.innerHTML = `<strong>Preview:</strong> ${samples.map(s => escapeHtml(formatDate(s, 'exact', 'day', cfg))).join(' &middot; ')}`;
    };

    body.querySelectorAll('.m-tl-edit-form').forEach(form => {
      window.TW.utils.wireHistoricalDateInputs(form);
      form.querySelector('.m-tl-use-window')?.addEventListener('click', () => {
        const winIso = window.TW.timeline?.getWindowIso?.();
        if (!winIso) {
          window.TW.editor?.showToast('Open the Timeline view first to capture its current date range.', true);
          return;
        }
        if (form.default_window_start) {
          form.default_window_start.value = winIso.start;
          form.default_window_start.dispatchEvent(new Event('input'));
        }
        if (form.default_window_end) {
          form.default_window_end.value = winIso.end;
          form.default_window_end.dispatchEvent(new Event('input'));
        }
      });
      form.querySelector('.m-tl-clear-window')?.addEventListener('click', () => {
        if (form.default_window_start) {
          form.default_window_start.value = '';
          form.default_window_start.dispatchEvent(new Event('input'));
        }
        if (form.default_window_end) {
          form.default_window_end.value = '';
          form.default_window_end.dispatchEvent(new Event('input'));
        }
      });
      _updateCalPreview(form);
      form.querySelector('select[name="cc_preset"]')?.addEventListener('change', (e) => {
        const presetKey = e.target.value;
        const preset = window.TW.utils.CALENDAR_PRESETS?.[presetKey];
        if (preset) {
          form.cc_enabled.checked = Boolean(preset.enabled);
          form.cc_name.value = preset.name || '';
          form.cc_bce_label.value = preset.bce_label || 'BCE';
          form.cc_ce_label.value = preset.ce_label || '';
          form.cc_year_offset.value = String(preset.year_offset || 0);
          form.cc_show_ce_label.checked = Boolean(preset.show_ce_label);
          form.cc_hide_zero_year.checked = preset.hide_zero_year !== false;
          form.cc_months.value = (preset.months || []).join(', ');
          form.cc_eras.value = (preset.eras || []).map(er =>
            `${er.name} | ${er.abbr} | ${er.start_year} | ${er.reset_numbering === false ? 'keep' : 'reset'}`
          ).join('\n');
        }
        _updateCalPreview(form);
      });
      form.querySelector('.tw-cal-skin-box')?.addEventListener('input', () => _updateCalPreview(form));
      form.querySelector('.tw-cal-skin-box')?.addEventListener('change', () => _updateCalPreview(form));

      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const tlId = Number(form.dataset.tlId);
        const saveBtn = form.querySelector('button[type="submit"]');
        saveBtn.disabled = true;
        try {
          const bodyPayload = {
            name: form.name.value,
            parent_id: form.parent_id && form.parent_id.value ? Number(form.parent_id.value) : null,
            map_basemap: form.map_basemap ? form.map_basemap.value : 'default',
            calendar_config: _readCalCfgFromForm(form),
            default_window_start: (form.default_window_start?.value || '').trim(),
            default_window_end: (form.default_window_end?.value || '').trim(),
            description: form.description.value,
            needs_research: Boolean(form.needs_research && form.needs_research.checked),
            researcher_notes: form.researcher_notes ? form.researcher_notes.value : '',
          };
          if (form.dataset.canManage === '1' && form.is_private) {
            bodyPayload.is_private = Boolean(form.is_private.checked);
          }
          const resp = await fetch(`/api/timelines/${tlId}/save/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify(bodyPayload),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Unable to save timeline');

          // Update local metadata + checkbox label + context pill live
          const meta = (window.TIMEWRIT_CONFIG.timelinesMeta || []).find(t => Number(t.id) === tlId);
          const prevStart = meta ? (meta.default_window_start || '') : '';
          const prevEnd = meta ? (meta.default_window_end || '') : '';
          if (meta) {
            meta.name = data.timeline.name;
            meta.parent_id = data.timeline.parent_id;
            meta.parent_name = data.timeline.parent_name;
            meta.description = data.timeline.description;
            meta.map_basemap = data.timeline.map_basemap || 'default';
            meta.calendar_config = data.timeline.calendar_config || {};
            meta.default_window_start = data.timeline.default_window_start || '';
            meta.default_window_end = data.timeline.default_window_end || '';
            meta.is_private = Boolean(data.timeline.is_private);
            meta.needs_research = Boolean(data.timeline.needs_research);
            meta.researcher_notes = data.timeline.researcher_notes || '';
          }
          const windowChanged = meta
            ? (prevStart !== meta.default_window_start || prevEnd !== meta.default_window_end)
            : false;
          const row = document.querySelector(`[data-tl-row="${tlId}"]`);
          if (row) {
            const cb = row.querySelector('.m-timeline-cb');
            if (cb) cb.dataset.name = data.timeline.name;
            const lbl = row.querySelector('.m-tl-label-name');
            if (lbl) lbl.textContent = data.timeline.name;
          }
          if (window.TW.editor) window.TW.editor.showToast('Timeline updated!');
          window.TW.views?.syncBasemapFromTimelines?.(true);
          if (window.TW.app) await window.TW.app.refresh({ preserveWindow: !windowChanged });
          openTimelineOverview();
        } catch (err) {
          if (window.TW.editor) window.TW.editor.showToast(err.message, true);
          saveBtn.disabled = false;
        }
      });
    });

    function _syncCollabCount(tlId, count) {
      const meta = (window.TIMEWRIT_CONFIG.timelinesMeta || []).find(t => Number(t.id) === tlId);
      if (meta) meta.collaborator_count = count;
      const chip = body.querySelector(`[data-collab-count="${tlId}"]`);
      if (chip) {
        if (count > 0) {
          chip.innerHTML = `<i class="fa-solid fa-users" style="color:var(--accent);"></i> Shared (${count})`;
          chip.classList.remove('hidden');
        } else {
          chip.classList.add('hidden');
        }
      }
    }

    async function _loadCollaborators(tlId) {
      const listEl = body.querySelector(`[data-collab-list="${tlId}"]`);
      if (!listEl) return;
      try {
        const resp = await fetch(`/api/timelines/${tlId}/collaborators/`);
        if (!resp.ok) throw new Error('Unable to load collaborators');
        const data = await resp.json();
        const collabs = data.collaborators || [];
        const canManage = Boolean(data.can_manage);
        _syncCollabCount(tlId, collabs.length);

        if (!collabs.length) {
          listEl.innerHTML = `<span style="font-size:11.5px;color:var(--text-muted);font-style:italic;">Not shared with anyone yet.${canManage ? ' Invite a colleague below.' : ''}</span>`;
          return;
        }

        listEl.innerHTML = collabs.map(c => {
          const display = c.full_name ? `${escapeHtml(c.username)} (${escapeHtml(c.full_name)})` : escapeHtml(c.username);
          const ctrlHtml = canManage
            ? `<div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">
                 <select class="tw-select m-collab-role-sel" data-collab-username="${escapeHtml(c.username)}" style="font-size:11px;padding:2px 6px;">
                   <option value="editor" ${c.role === 'editor' ? 'selected' : ''}>Editor</option>
                   <option value="viewer" ${c.role === 'viewer' ? 'selected' : ''}>Viewer</option>
                 </select>
                 <button type="button" class="tw-btn tw-btn-ghost m-collab-rem-btn" data-collab-uid="${c.user_id}" title="Remove access" style="padding:2px 6px;font-size:12px;color:var(--rose);">&times;</button>
               </div>`
            : `<span class="tw-collab-role tw-collab-role-${escapeHtml(c.role)}">${escapeHtml(c.role)}</span>`;
          return `
            <div class="tw-collab-row">
              <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${display}</span>
              ${ctrlHtml}
            </div>`;
        }).join('');

        if (canManage) {
          listEl.querySelectorAll('.m-collab-role-sel').forEach(sel => {
            sel.addEventListener('change', async () => {
              sel.disabled = true;
              try {
                const r = await fetch(`/api/timelines/${tlId}/collaborators/save/`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
                  body: JSON.stringify({ username: sel.dataset.collabUsername, role: sel.value }),
                });
                const d = await r.json();
                if (!r.ok) throw new Error(d.error || 'Could not update role');
                window.TW.editor?.showToast('Collaborator role updated.');
                _loadCollaborators(tlId);
              } catch (err) {
                window.TW.editor?.showToast(err.message, true);
                _loadCollaborators(tlId);
              }
            });
          });
          listEl.querySelectorAll('.m-collab-rem-btn').forEach(btn => {
            btn.addEventListener('click', async () => {
              btn.disabled = true;
              try {
                const r = await fetch(`/api/timelines/${tlId}/collaborators/${btn.dataset.collabUid}/remove/`, {
                  method: 'POST',
                  headers: { 'X-CSRFToken': window.TW.utils.getCsrfToken() },
                });
                if (!r.ok) throw new Error('Could not remove collaborator');
                window.TW.editor?.showToast('Collaborator removed.');
                _loadCollaborators(tlId);
              } catch (err) {
                window.TW.editor?.showToast(err.message, true);
                btn.disabled = false;
              }
            });
          });
        }
      } catch (err) {
        listEl.innerHTML = `<span style="font-size:11.5px;color:var(--rose);">${escapeHtml(err.message)}</span>`;
      }
    }

    body.querySelectorAll('[data-collab-box]').forEach(box => {
      const tlId = Number(box.dataset.collabBox);
      _loadCollaborators(tlId);
    });

    body.querySelectorAll('.tw-collab-add-form').forEach(form => {
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const tlId = Number(form.dataset.collabForm);
        const errEl = body.querySelector(`[data-collab-err="${tlId}"]`);
        errEl?.classList.add('hidden');
        const btn = form.querySelector('button[type="submit"]');
        btn.disabled = true;
        try {
          const resp = await fetch(`/api/timelines/${tlId}/collaborators/save/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({
              username: form.username.value.trim(),
              role: form.role.value,
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Could not add collaborator');
          form.username.value = '';
          window.TW.editor?.showToast('Collaborator added!');
          await _loadCollaborators(tlId);
        } catch (err) {
          if (errEl) {
            errEl.textContent = err.message;
            errEl.classList.remove('hidden');
          }
        } finally {
          btn.disabled = false;
        }
      });
    });
  }

  window.TW.inspector = {
    openEvent,
    openPerson,
    openLocation,
    openTimelineOverview,
    closeDrawer,
    openFamilyTreeModal,
    openHistoryModal,
    openLightbox,
  };
})();
