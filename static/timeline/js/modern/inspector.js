(function () {
  'use strict';

  window.TW = window.TW || {};

  let currentInspectTarget = null;

  function _openDrawer(eyebrow, title, adminUrl, bodyHtml, editTarget = null) {
    currentInspectTarget = editTarget ? { type: editTarget.type, id: editTarget.id } : null;
    const drawer = document.getElementById('m-inspector');
    const backdrop = document.getElementById('m-inspector-backdrop');
    const eyebrowEl = document.getElementById('m-inspector-eyebrow');
    const titleEl = document.getElementById('m-inspector-title');
    const bodyEl = document.getElementById('m-inspector-body');
    const adminLink = document.getElementById('m-inspector-admin-link');
    const editBtn = document.getElementById('m-inspector-edit-btn');
    const mergeBtn = document.getElementById('m-inspector-merge-btn');

    eyebrowEl.textContent = eyebrow;
    titleEl.textContent = title;
    bodyEl.classList.remove('is-editing');
    bodyEl.scrollTop = 0;
    bodyEl.innerHTML = bodyHtml;

    const allowEdit = editTarget && (
      typeof editTarget.canEdit === 'boolean'
        ? editTarget.canEdit
        : Boolean(window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff)
    );

    if (editBtn) {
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

    if (mergeBtn) {
      if (allowEdit && (editTarget.type === 'person' || editTarget.type === 'location' || editTarget.type === 'event') && window.TW.editor?.openMergeModal) {
        mergeBtn.classList.remove('hidden');
        mergeBtn.onclick = () => window.TW.editor.openMergeModal(editTarget.type, editTarget.id);
      } else {
        mergeBtn.classList.add('hidden');
        mergeBtn.onclick = null;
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
    currentInspectTarget = null;
    document.getElementById('m-inspector')?.classList.remove('open');
    document.getElementById('m-inspector-backdrop')?.classList.add('hidden');
    if (window.TW.app && window.TW.app.setOpenUrlParam) {
      window.TW.app.setOpenUrlParam(null);
    }
  }

  function openLightbox(src, meta = {}) {
    const lb = document.getElementById('m-lightbox');
    const img = document.getElementById('m-lightbox-img');
    const capEl = document.getElementById('m-lightbox-caption');
    if (lb && img) {
      img.src = src;
      if (capEl) {
        const { escapeHtml, renderImageCreditHtml } = window.TW.utils;
        const captionTxt = (meta.caption || '').trim();
        const creditHtml = renderImageCreditHtml({
          attribution: meta.attribution || '',
          sourceUrl: meta.sourceUrl || '',
          license: meta.license || '',
        }, { light: true });
        if (captionTxt || creditHtml) {
          capEl.innerHTML = `${captionTxt ? `<div style="font-weight:600;margin-bottom:2px;">${escapeHtml(captionTxt)}</div>` : ''}${creditHtml}`;
          capEl.classList.remove('hidden');
        } else {
          capEl.innerHTML = '';
          capEl.classList.add('hidden');
        }
      }
      lb.classList.remove('hidden');
    }
  }

  function _renderTagsAndAttachments(tags, attachments) {
    const { escapeHtml, renderImageCreditHtml } = window.TW.utils;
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
            ${attachments.map(a => {
              const creditHtml = renderImageCreditHtml({
                attribution: a.image_attribution,
                sourceUrl: a.image_source_url,
                license: a.image_license,
              });
              return `
                <div class="tw-card" style="padding:8px 12px;display:flex;flex-direction:column;gap:3px;font-size:12.5px;">
                  <a href="${escapeHtml(a.url || '#')}" target="_blank" rel="noopener" style="display:flex;align-items:center;gap:10px;color:inherit;text-decoration:none;">
                    <i class="fa-solid fa-paperclip" style="color:var(--accent);"></i>
                    <span style="font-weight:600;flex:1;">${escapeHtml(a.title)}</span>
                    <span class="tw-chip" style="font-size:10px;">${escapeHtml(a.type || 'file')}</span>
                  </a>
                  ${creditHtml}
                </div>`;
            }).join('')}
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

    if (!list.length) {
      return formHtml;
    }

    const cardsHtml = `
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
      </div>`;

    return `
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;">
          <div class="tw-section-label" style="margin:0;">Research Questions (${list.length})</div>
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

  function _renderAddDisputeWidget(fieldOptions, canEdit = false, showInlineButton = true) {
    if (!canEdit) return '';
    const { escapeHtml } = window.TW.utils;
    return `
      <div style="margin-top:${showInlineButton ? '8px' : '0'};">
        ${showInlineButton ? `<button type="button" class="tw-btn tw-btn-ghost" id="m-toggle-add-dispute" style="padding:3px 8px;font-size:11.5px;color:var(--rose);">
          <i class="fa-solid fa-scale-unbalanced"></i> + Add Field Dispute
        </button>` : ''}
        <form id="m-add-dispute-form" class="hidden" style="margin-top:8px;padding:10px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:8px;display:flex;flex-direction:column;gap:8px;">
          <input type="hidden" name="fact_id" value="">
          <div id="m-dispute-form-heading" style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;">Record Conflicting Field Value</div>
          <div style="font-size:11px;color:var(--text-muted);line-height:1.4;">
            Record a competing or alternative value/claim (<code>alternative_value</code>) for a specific field or contested question rather than creating a primary or standalone event. For side-by-side competing primary-source quotes/accounts, use a <strong>Sourced Fact &amp; Quote</strong> with a shared competing accounts group tag above.
          </div>
          <select name="field_name" class="tw-select" style="width:100%;font-size:12px;">
            ${fieldOptions.map(([val, label]) => `<option value="${escapeHtml(val)}">${escapeHtml(label)}</option>`).join('')}
          </select>
          <div class="tw-form-row">
            <select name="source_id" id="m-dispute-source-select" class="tw-select" style="width:100%;font-size:12px;">
              <option value="">Loading sources...</option>
            </select>
            <input type="text" name="citation_detail" class="tw-input" placeholder="Page / pinpoint (e.g. p. 214)" style="padding:5px 8px;font-size:12px;">
          </div>
          <textarea name="alternative_value" rows="3" class="tw-textarea" placeholder="Conflicting value claimed by this source (e.g. alternate date, place, or title) *" required style="font-size:12.5px;"></textarea>
          <input type="text" name="notes" class="tw-input" placeholder="Historiography note (optional — e.g. partisan paper, written 20 years later)" style="padding:5px 8px;font-size:12px;">
          <div style="display:flex;justify-content:flex-end;gap:6px;">
            <button type="button" id="m-add-dispute-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Cancel</button>
            <button type="submit" id="m-add-dispute-submit" class="tw-btn tw-btn-primary" style="padding:4px 10px;font-size:11.5px;">Save Field Dispute</button>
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
      if (addDisputeForm.citation_detail) addDisputeForm.citation_detail.value = '';
      addDisputeForm.alternative_value.value = '';
      addDisputeForm.notes.value = '';
      if (heading) heading.textContent = 'Record Conflicting Field Value';
      if (submitBtn) submitBtn.textContent = 'Save Field Dispute';
      addDisputeForm.classList.remove('hidden');
      await loadDisputeSources(null);
    };

    document.querySelectorAll('[data-edit-disputed-fact]').forEach(editBtn => {
      editBtn.onclick = async (e) => {
        e.stopPropagation();
        addDisputeForm.fact_id.value = editBtn.dataset.editDisputedFact;
        if (editBtn.dataset.dfField) addDisputeForm.field_name.value = editBtn.dataset.dfField;
        if (addDisputeForm.citation_detail) addDisputeForm.citation_detail.value = editBtn.dataset.dfCitationDetail || '';
        addDisputeForm.alternative_value.value = editBtn.dataset.dfVal || '';
        addDisputeForm.notes.value = editBtn.dataset.dfNotes || '';
        if (heading) heading.textContent = 'Edit Field Dispute';
        if (submitBtn) submitBtn.textContent = 'Update Field Dispute';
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
    const { escapeHtml, renderMarkdown, renderSourceTierBadge, formatHistoriographicalLabel } = window.TW.utils;
    const displayLabel = formatHistoriographicalLabel ? formatHistoriographicalLabel(n.label) : (n.label || '');
    const typeCls = n.note_type === 'quote' ? 'is-quote' : (n.note_type === 'note' ? 'is-note' : '');
    const typeBadge = n.note_type === 'quote'
      ? '<span class="tw-sn-type-badge"><i class="fa-solid fa-quote-left" style="font-size:9px;margin-right:3px;"></i>Quote</span>'
      : (n.note_type === 'note' ? '<span class="tw-sn-type-badge">Analysis</span>' : '');
    const disputedBadge = (n.disputes && n.disputes.length)
      ? `<button type="button" class="tw-chip tw-chip-btn" data-jump-dispute="${n.disputes[0].id}" title="Jump to competing account" style="font-size:10px;padding:1px 6px;color:var(--rose);background:var(--rose-soft);border-color:rgba(225,29,72,.3);"><i class="fa-solid fa-scale-unbalanced" style="font-size:9px;"></i> Disputed${n.disputes.length > 1 ? ` (${n.disputes.length})` : ''}</button>`
      : '';
    const privateBadge = n.is_private
      ? '<span class="tw-badge" style="background:rgba(244,63,94,.12);color:var(--rose);font-size:10px;padding:1px 6px;"><i class="fa-solid fa-lock" style="font-size:8.5px;margin-right:3px;"></i>Private</span>'
      : '';
    const prov = n.passage_provenance && typeof n.passage_provenance === 'object' ? n.passage_provenance : null;
    let passageBacklinkHtml = '';
    if (prov && prov.full_quote && prov.full_quote.trim() !== (n.text || '').trim()) {
      const pMetaBits = [
        prov.passage_id ? `(${escapeHtml(prov.passage_id)})` : '',
        prov.citation_detail ? `· ${escapeHtml(prov.citation_detail)}` : '',
      ].filter(Boolean).join(' ');
      passageBacklinkHtml = `
        <details class="tw-sn-passage-ref">
          <summary>
            <i class="fa-solid fa-book-open" style="font-size:9.5px;margin-right:4px;color:var(--accent);"></i>
            View full passage ${pMetaBits}
          </summary>
          <blockquote class="tw-sn-full-passage-quote">${escapeHtml(prov.full_quote)}</blockquote>
        </details>`;
    }
    const passageChipHtml = (prov && prov.passage_id)
      ? `<span class="tw-chip" style="font-size:10px;padding:1px 6px;margin-left:auto;">Passage ${escapeHtml(prov.passage_id)}</span>`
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
          ${passageChipHtml}
        </div>`;
    } else if (n.citation_detail) {
      footerHtml = `<div class="tw-sn-footer"><span>${escapeHtml(n.citation_detail)}</span>${passageChipHtml}</div>`;
    } else {
      footerHtml = `<div class="tw-sn-footer"><span class="tw-sn-unsourced">Unsourced entry</span>${passageChipHtml}</div>`;
    }

    const linkedDisputesHtml = (n.disputes && n.disputes.length)
      ? `<div style="margin-top:6px;padding:6px 8px;border-radius:6px;border:1px solid rgba(225,29,72,.22);background:rgba(225,29,72,.03);display:flex;flex-direction:column;gap:4px;">
           ${n.disputes.map(d => `
             <div style="font-size:11px;display:flex;align-items:flex-start;justify-content:space-between;gap:6px;">
               <div style="min-width:0;flex:1;color:var(--text-secondary);">
                 <strong style="color:var(--rose);"><i class="fa-solid fa-scale-unbalanced" style="font-size:9.5px;margin-right:3px;"></i>${escapeHtml(formatHistoriographicalLabel ? formatHistoriographicalLabel(d.claim_label, 'Competing Account') : (d.claim_label || 'Competing Account'))}</strong>:
                 <span>${escapeHtml((d.alternative_value || '').slice(0, 140))}${(d.alternative_value || '').length > 140 ? '…' : ''}</span>
               </div>
               <button type="button" data-jump-dispute="${d.id}" class="tw-btn tw-btn-ghost" style="padding:1px 6px;font-size:10px;color:var(--rose);flex-shrink:0;">View</button>
             </div>`).join('')}
         </div>`
      : '';

    return `
      <div class="tw-sn-card ${typeCls}"${n.id ? ` id="m-sn-${n.id}"` : ''}>
        ${(displayLabel || n.date_context || typeBadge || disputedBadge || privateBadge || canEdit) ? `
          <div class="tw-sn-header">
            <div class="tw-sn-meta">
              ${displayLabel ? `<span class="tw-sn-label">${escapeHtml(displayLabel)}</span>` : ''}
              ${n.date_context ? `<span class="tw-sn-period"><i class="fa-regular fa-calendar" style="margin-right:3px;opacity:.7;"></i>${escapeHtml(n.date_context)}</span>` : ''}
              ${typeBadge}
              ${disputedBadge}
              ${privateBadge}
            </div>
            ${canEdit && n.id ? `
              <div style="display:inline-flex;align-items:center;gap:2px;flex-shrink:0;">
                <button type="button" data-edit-sourced-note="${n.id}" title="Edit entry &amp; full passage" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:2px 4px;font-size:10.5px;"><i class="fa-solid fa-pen"></i></button>
                <button type="button" data-delete-sourced-note="${n.id}" title="Remove entry" style="border:none;background:transparent;color:var(--text-muted);cursor:pointer;padding:0 4px;font-size:13px;line-height:1;">&times;</button>
              </div>` : ''}
          </div>` : ''}
        <div class="tw-sn-body tw-prose">${renderMarkdown(n.text || '')}</div>
        ${linkedDisputesHtml}
        ${passageBacklinkHtml}
        ${footerHtml}
      </div>`;
  }

  function _isRawStagedMention(n) {
    if (!n) return false;
    const lbl = (n.label || '').trim();
    if (n.note_type !== 'quote') return false;
    if (/^Staged\s+Disputed\s+Fact$/i.test(lbl)) return false;
    return /^Staged\s+/i.test(lbl) || /^(?:Biographical Mention|Place Mention|Relationship Mention|Source Mention)$/i.test(lbl);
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

    const curatedNotes = [];
    const stagedMentions = [];
    items.forEach(n => {
      const dg = (n.dispute_group || '').trim();
      const inContestedGroup = Boolean(dg && (groupCounts.get(dg) || 0) >= 2);
      if (!inContestedGroup && _isRawStagedMention(n)) {
        stagedMentions.push(n);
      } else {
        curatedNotes.push(n);
      }
    });

    const _buildNoteBlocks = (noteList) => {
      const renderedGroups = new Set();
      const blocks = [];
      noteList.forEach(n => {
        const dg = (n.dispute_group || '').trim();
        if (dg && (groupCounts.get(dg) || 0) >= 2) {
          if (renderedGroups.has(dg)) return;
          renderedGroups.add(dg);
          const groupNotes = noteList.filter(x => (x.dispute_group || '').trim() === dg);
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
      return blocks.join('');
    };

    const curatedHtml = curatedNotes.length
      ? `<div class="tw-sn-list">${_buildNoteBlocks(curatedNotes)}</div>`
      : '';

    const stagedDetailsHtml = stagedMentions.length ? `
      <details class="tw-staged-mentions-details" ${curatedNotes.length === 0 ? 'open' : ''} style="margin-top:${curatedNotes.length ? '10px' : '0'};border:1px solid var(--border-subtle);border-radius:8px;padding:7px 10px;background:var(--bg-subtle);">
        <summary style="cursor:pointer;font-size:11.5px;font-weight:700;color:var(--text-secondary);display:flex;align-items:center;justify-content:space-between;gap:8px;">
          <span><i class="fa-solid fa-quote-left" style="color:var(--accent);margin-right:5px;font-size:10.5px;"></i>Source Mentions (${stagedMentions.length})</span>
          <span style="font-size:10.5px;font-weight:500;color:var(--text-muted);">Passage excerpts</span>
        </summary>
        <div class="tw-sn-list" style="margin-top:8px;">
          ${_buildNoteBlocks(stagedMentions)}
        </div>
      </details>` : '';

    const cardsHtml = (curatedHtml || stagedDetailsHtml)
      ? `${curatedHtml}${stagedDetailsHtml}`
      : `<div style="font-size:12px;color:var(--text-muted);font-style:italic;">No sourced entries yet. Add individual claims or quotes below.</div>`;

    const addWidget = canEdit ? `
      <form id="m-add-sn-form" class="hidden" style="margin-top:8px;padding:10px;background:var(--bg-subtle);border:1px solid var(--border-subtle);border-radius:8px;display:flex;flex-direction:column;gap:7px;">
        <input type="hidden" name="note_id" value="">
        <input type="hidden" name="batch_id" value="">
        <div id="m-sn-form-heading" style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;">Add Sourced Fact or Quote</div>
        <div style="font-size:11px;color:var(--text-muted);line-height:1.35;">
          Attach a quote, fact, or analysis note to this record. For a competing value/claim on a field, use <strong>+ Add Dispute</strong> instead.
        </div>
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
        <input type="text" name="dispute_group" class="tw-input" placeholder="Competing accounts group (optional — give 2+ quotes the same tag, e.g. who-fired-first, to compare side-by-side)" style="padding:5px 8px;font-size:11.5px;">
        <details id="m-sn-fulltext-details" class="tw-sn-fulltext-details">
          <summary><i class="fa-solid fa-book-open" style="font-size:9.5px;margin-right:4px;color:var(--accent);"></i>Full Source Passage &amp; Metadata (Optional)</summary>
          <div class="tw-sn-fulltext-body">
            <textarea name="full_quote" rows="3" class="tw-textarea" placeholder="Optional full source passage / extended verbatim quote..." style="font-size:12px;"></textarea>
            <div class="tw-form-row">
              <input type="text" name="page_range" class="tw-input" placeholder="Page range (e.g. pp. 34–35)" style="padding:4px 8px;font-size:11.5px;">
              <input type="text" name="passage_id" class="tw-input" placeholder="Passage ID (e.g. P1)" style="padding:4px 8px;font-size:11.5px;">
            </div>
          </div>
        </details>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <label class="tw-check-row" style="padding:0;font-size:11.5px;" title="Hide this note from public/unauthenticated views and exports">
            <input type="checkbox" name="is_private"> Private note
          </label>
          <div style="display:flex;gap:6px;">
            <button type="button" id="m-add-sn-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Cancel</button>
            <button type="submit" id="m-add-sn-submit" class="tw-btn tw-btn-primary" style="padding:4px 10px;font-size:11.5px;">Save Entry</button>
          </div>
        </div>
      </form>` : '';

    if (!items.length) {
      return addWidget;
    }

    return `
      <div style="margin-top:10px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;flex-wrap:wrap;">
          <div class="tw-section-label" style="margin:0;">Sourced Facts &amp; Quotes (${items.length})</div>
          ${canEdit ? `
            <div style="display:flex;align-items:center;gap:4px;">
              <button type="button" class="tw-btn tw-btn-ghost" id="m-synthesize-notes-btn" style="padding:2px 8px;font-size:11px;color:var(--purple);" title="Use AI (Gemini) to consolidate overlapping raw quotes into concise chronological facts"><i class="fa-solid fa-wand-magic-sparkles"></i> Synthesize Notes</button>
              <button type="button" class="tw-btn tw-btn-ghost" id="m-toggle-add-sn" style="padding:2px 8px;font-size:11px;color:var(--accent-text);"><i class="fa-solid fa-plus"></i> Add Entry</button>
            </div>` : ''}
        </div>
        <div id="m-sn-synth-panel" class="hidden" style="margin-bottom:8px;padding:10px;background:var(--bg-subtle);border:1px solid rgba(124,58,237,.35);border-radius:8px;display:flex;flex-direction:column;gap:8px;"></div>
        ${cardsHtml}
        ${addWidget}
      </div>`;
  }

  function _renderEmptyResearchPills({ hasCitations, hasNotes, hasDisputes, hasQuestions, canEdit }) {
    if (!canEdit) return '';
    const pills = [];
    if (!hasCitations) {
      pills.push(`<button type="button" id="m-pill-add-citation" class="tw-pill-add" title="Citations: attach field-level proof and page pinpoints to a source"><i class="fa-solid fa-bookmark" style="color:var(--accent);"></i> + Add Citation</button>`);
    }
    if (!hasNotes) {
      pills.push(`<button type="button" id="m-toggle-add-sn" class="tw-pill-add" title="Sourced Notes: save verbatim quotes, source facts, or private analysis"><i class="fa-solid fa-quote-left" style="color:var(--emerald);"></i> + Add Note</button>`);
    }
    if (!hasDisputes) {
      pills.push(`<button type="button" id="m-toggle-add-dispute" class="tw-pill-add" title="Disputed Facts: record conflicting scalar claims (alternate dates, places, or names)"><i class="fa-solid fa-scale-unbalanced" style="color:var(--rose);"></i> + Add Dispute</button>`);
    }
    if (!hasQuestions) {
      pills.push(`<button type="button" id="m-toggle-add-rq" class="tw-pill-add" title="Research Questions: log open follow-up tasks to verify later"><i class="fa-solid fa-circle-question" style="color:var(--purple);"></i> + Add Question</button>`);
    }
    if (!pills.length) return '';
    return `<div class="tw-pill-bar">${pills.join('')}</div>`;
  }

  function _wireCitationPill(entityType, entityId) {
    const btn = document.getElementById('m-pill-add-citation');
    if (!btn) return;
    btn.onclick = () => {
      if (entityType === 'event') window.TW.editor?.openEventEditor(entityId);
      else if (entityType === 'person') window.TW.editor?.openPersonEditor(entityId);
      else if (entityType === 'location') window.TW.editor?.openLocationEditor(entityId);
    };
  }

  function _renderHistoryFooter(modelName, entityId, canEdit) {
    if (!canEdit) return '';
    return `
      <div class="tw-inspector-footer">
        <button type="button" class="tw-inspector-history-link" data-open-history="${modelName}:${entityId}" title="View revision history and merge log">
          <i class="fa-solid fa-clock-rotate-left"></i> History
        </button>
      </div>`;
  }

  function _applyInspectorHighlight(opts = {}) {
    if (!opts) return;
    let target = null;
    if (opts.highlightNoteId) {
      target = document.getElementById(`m-sn-${opts.highlightNoteId}`);
    } else if (opts.highlightDisputeId) {
      target = document.getElementById(`m-dispute-${opts.highlightDisputeId}`);
    }
    if (target) {
      const parentDetails = target.closest('details');
      if (parentDetails && !parentDetails.open) {
        parentDetails.open = true;
      }
      setTimeout(() => {
        target.scrollIntoView({ behavior: 'smooth', block: 'center' });
        target.style.boxShadow = '0 0 0 2px var(--accent)';
        setTimeout(() => { target.style.boxShadow = ''; }, 1600);
      }, 80);
    }
  }

  function _wireSourcedNotesWidget(entityType, entityId, onChanged, notes = []) {
    const toggleBtn = document.getElementById('m-toggle-add-sn');
    const form = document.getElementById('m-add-sn-form');
    const noteById = new Map((notes || []).filter(n => n && n.id).map(n => [Number(n.id), n]));
    const _populateSourceSelect = async (selectedSrcId = null) => {
      const sel = document.getElementById('m-sn-source-select');
      if (!sel) return;
      try {
        const opts = await window.TW.editor.loadEditorOptions();
        sel.innerHTML = window.TW.editor.buildEntityOptionsHtml(opts.sources || [], selectedSrcId, '— Optional Source —', '+ Add New Source…');
        window.TW.editor.wireQuickCreateSelect(sel, 'source');
      } catch {
        sel.innerHTML = '<option value="">Optional source...</option>';
      }
    };
    const _resetSnForm = () => {
      if (!form) return;
      form.reset();
      if (form.note_id) form.note_id.value = '';
      if (form.batch_id) form.batch_id.value = '';
      const heading = document.getElementById('m-sn-form-heading');
      if (heading) heading.textContent = 'Add Sourced Fact or Quote';
      const submitBtn = document.getElementById('m-add-sn-submit');
      if (submitBtn) submitBtn.textContent = 'Save Entry';
      const ftDetails = document.getElementById('m-sn-fulltext-details');
      if (ftDetails) ftDetails.open = false;
    };

    if (toggleBtn && form) {
      toggleBtn.onclick = async () => {
        const opening = form.classList.contains('hidden') || Boolean(form.note_id?.value);
        _resetSnForm();
        if (opening) {
          form.classList.remove('hidden');
          await _populateSourceSelect(null);
          form.querySelector('textarea[name="text"]')?.focus();
        } else {
          form.classList.add('hidden');
        }
      };
      document.getElementById('m-add-sn-cancel')?.addEventListener('click', () => {
        _resetSnForm();
        form.classList.add('hidden');
      });
      form.onsubmit = async (e) => {
        e.preventDefault();
        const btn = form.querySelector('button[type="submit"]');
        btn.disabled = true;
        try {
          const noteId = form.note_id?.value ? Number(form.note_id.value) : null;
          const batchId = form.batch_id?.value && /^\d+$/.test(form.batch_id.value) ? Number(form.batch_id.value) : null;
          const resp = await fetch(window.TIMEWRIT_CONFIG.urls.saveSourcedNote, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({
              id: noteId || undefined,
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
              full_quote: form.full_quote ? form.full_quote.value : '',
              page_range: form.page_range ? form.page_range.value : '',
              passage_id: form.passage_id ? form.passage_id.value : '',
              batch_id: batchId,
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Could not save entry');
          if (window.TW.editor) window.TW.editor.showToast(noteId ? 'Sourced entry updated!' : 'Sourced entry added!');
          if (onChanged) await onChanged();
        } catch (err) {
          if (window.TW.editor) window.TW.editor.showToast(err.message, true);
          btn.disabled = false;
        }
      };
    }

    document.querySelectorAll('[data-edit-sourced-note]').forEach(editBtn => {
      editBtn.onclick = async (e) => {
        e.stopPropagation();
        if (!form) return;
        const noteId = Number(editBtn.dataset.editSourcedNote);
        const n = noteById.get(noteId);
        if (!n) return;
        const prov = (n.passage_provenance && typeof n.passage_provenance === 'object') ? n.passage_provenance : {};
        form.classList.remove('hidden');
        if (form.note_id) form.note_id.value = String(n.id);
        if (form.batch_id) form.batch_id.value = prov.batch_id ? String(prov.batch_id) : '';
        form.note_type.value = n.note_type || 'fact';
        form.label.value = n.label || '';
        form.date_context.value = n.date_context || '';
        form.text.value = n.text || '';
        form.citation_detail.value = n.citation_detail || '';
        if (form.dispute_group) form.dispute_group.value = n.dispute_group || '';
        if (form.is_private) form.is_private.checked = Boolean(n.is_private);
        if (form.full_quote) form.full_quote.value = prov.full_quote || '';
        if (form.page_range) form.page_range.value = prov.page_range || '';
        if (form.passage_id) form.passage_id.value = prov.passage_id || '';
        const ftDetails = document.getElementById('m-sn-fulltext-details');
        if (ftDetails) ftDetails.open = Boolean(prov.full_quote || prov.page_range || prov.passage_id);
        const heading = document.getElementById('m-sn-form-heading');
        if (heading) heading.textContent = 'Edit Sourced Entry';
        const submitBtn = document.getElementById('m-add-sn-submit');
        if (submitBtn) submitBtn.textContent = 'Save Changes';
        await _populateSourceSelect(n.source_id || (n.source && n.source.id) || null);
        form.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        form.querySelector('textarea[name="text"]')?.focus();
      };
    });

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

    document.querySelectorAll('[data-jump-note]').forEach(btn => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const target = document.getElementById(`m-sn-${btn.dataset.jumpNote}`);
        if (target) {
          target.scrollIntoView({ behavior: 'smooth', block: 'center' });
          target.style.boxShadow = '0 0 0 2px var(--accent)';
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

    const synthBtn = document.getElementById('m-synthesize-notes-btn');
    const synthPanel = document.getElementById('m-sn-synth-panel');
    if (synthBtn && synthPanel) {
      synthBtn.onclick = async () => {
        const url = window.TIMEWRIT_CONFIG?.urls?.synthesizeSourcedNotes || '/api/sourced-notes/synthesize/';
        const apiKey = (
          sessionStorage.getItem('tw_gemini_api_key_session')
          || localStorage.getItem('tw_gemini_api_key_local')
          || ''
        ).trim();
        const model = (localStorage.getItem('tw_gemini_model') || 'gemini-3.5-flash-lite').trim() || 'gemini-3.5-flash-lite';

        synthBtn.disabled = true;
        synthPanel.classList.remove('hidden');
        synthPanel.innerHTML = `<div style="font-size:12px;color:var(--text-muted);padding:6px 0;"><i class="fa-solid fa-spinner fa-spin"></i> Synthesizing notes with Gemini (${window.TW.utils.escapeHtml(model)})...</div>`;

        try {
          const resp = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
            body: JSON.stringify({
              entity_type: entityType,
              entity_id: entityId,
              api_key: apiKey,
              model,
            }),
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || 'Synthesis failed');

          const items = data.synthesized_notes || [];
          const { escapeHtml } = window.TW.utils;
          if (!items.length) {
            synthPanel.innerHTML = `
              <div style="font-size:12px;color:var(--text-muted);">No consolidated facts were returned.</div>
              <div style="display:flex;justify-content:flex-end;">
                <button type="button" id="m-sn-synth-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Close</button>
              </div>`;
            document.getElementById('m-sn-synth-cancel')?.addEventListener('click', () => synthPanel.classList.add('hidden'));
            synthBtn.disabled = false;
            return;
          }

          synthPanel.innerHTML = `
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <div style="font-size:11px;font-weight:700;color:var(--purple);text-transform:uppercase;letter-spacing:.04em;">
                <i class="fa-solid fa-wand-magic-sparkles" style="margin-right:4px;"></i>Proposed Chronological Facts (${items.length})
              </div>
              <span style="font-size:10.5px;color:var(--text-muted);">Original quotes stay intact below</span>
            </div>
            <div style="display:flex;flex-direction:column;gap:6px;">
              ${items.map((item, idx) => `
                <label style="display:flex;gap:8px;align-items:flex-start;padding:7px 9px;border-radius:6px;border:1px solid var(--border-subtle);background:var(--bg-surface);cursor:pointer;font-size:12px;">
                  <input type="checkbox" class="m-sn-synth-cb" data-synth-idx="${idx}" checked style="margin-top:3px;">
                  <div style="flex:1;min-width:0;">
                    <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:2px;">
                      ${item.label ? `<span class="tw-sn-label">${escapeHtml(item.label)}</span>` : ''}
                      ${item.date_context ? `<span class="tw-sn-period">${escapeHtml(item.date_context)}</span>` : ''}
                    </div>
                    <div style="color:var(--text-primary);line-height:1.4;">${escapeHtml(item.text)}</div>
                    ${(item.source_title || item.citation_detail) ? `
                      <div style="font-size:11px;color:var(--text-muted);margin-top:3px;">
                        ${item.source_title ? `<i class="fa-solid fa-book" style="font-size:9.5px;margin-right:3px;"></i>${escapeHtml(item.source_title)}` : ''}${item.citation_detail ? `, ${escapeHtml(item.citation_detail)}` : ''}
                      </div>` : ''}
                  </div>
                </label>`).join('')}
            </div>
            <div style="display:flex;justify-content:flex-end;gap:6px;">
              <button type="button" id="m-sn-synth-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Cancel</button>
              <button type="button" id="m-sn-synth-confirm" class="tw-btn tw-btn-primary" style="padding:4px 10px;font-size:11.5px;">Confirm &amp; Save Selected</button>
            </div>`;

          document.getElementById('m-sn-synth-cancel')?.addEventListener('click', () => {
            synthPanel.classList.add('hidden');
            synthBtn.disabled = false;
          });

          const confirmBtn = document.getElementById('m-sn-synth-confirm');
          confirmBtn?.addEventListener('click', async () => {
            const selected = Array.from(synthPanel.querySelectorAll('.m-sn-synth-cb:checked'))
              .map(cb => items[Number(cb.dataset.synthIdx)])
              .filter(Boolean);
            if (!selected.length) {
              window.TW.editor?.showToast('Select at least one synthesized fact to save.', true);
              return;
            }
            confirmBtn.disabled = true;
            try {
              let savedCount = 0;
              for (const item of selected) {
                const saveResp = await fetch(window.TIMEWRIT_CONFIG.urls.saveSourcedNote, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.TW.utils.getCsrfToken() },
                  body: JSON.stringify({
                    entity_type: entityType,
                    entity_id: entityId,
                    note_type: 'fact',
                    label: item.label || '',
                    date_context: item.date_context || '',
                    text: item.text,
                    source_id: item.source_id || null,
                    citation_detail: item.citation_detail || '',
                    is_private: false,
                  }),
                });
                const saveData = await saveResp.json();
                if (!saveResp.ok) throw new Error(saveData.error || 'Could not save synthesized fact');
                savedCount += 1;
              }
              window.TW.editor?.showToast(`Saved ${savedCount} synthesized fact(s)!`);
              if (onChanged) await onChanged();
            } catch (err) {
              window.TW.editor?.showToast(err.message, true);
              confirmBtn.disabled = false;
            }
          });
        } catch (err) {
          synthPanel.innerHTML = `
            <div style="font-size:12px;color:var(--rose);">${window.TW.utils.escapeHtml(err.message)}</div>
            <div style="display:flex;justify-content:flex-end;">
              <button type="button" id="m-sn-synth-cancel" class="tw-btn" style="padding:4px 9px;font-size:11.5px;">Close</button>
            </div>`;
          document.getElementById('m-sn-synth-cancel')?.addEventListener('click', () => synthPanel.classList.add('hidden'));
        } finally {
          synthBtn.disabled = false;
        }
      };
    }
  }

  function _renderFilterableEventsList(relatedEvents, headingPrefix, filterInputId, listId, labelId) {
    if (!relatedEvents || !relatedEvents.length) return '';
    const { escapeHtml, formatDate } = window.TW.utils;
    const showFilter = relatedEvents.length > 10;
    return `
      <div>
        <div id="${labelId}" class="tw-section-label">${escapeHtml(headingPrefix)} (${relatedEvents.length})</div>
        ${showFilter ? `<input type="search" id="${filterInputId}" class="tw-input" placeholder="Filter ${relatedEvents.length} events..." style="padding:5px 9px;font-size:12px;margin-bottom:8px;">` : ''}
        <div id="${listId}" style="display:flex;flex-direction:column;gap:6px;">
          ${relatedEvents.map(ev => {
            const titleTxt = ev.event_title || ev.content || '';
            const dateTxt = formatDate(ev.start_date || ev.start, ev.start_date_precision, ev.start_date_granularity);
            const searchTxt = `${titleTxt} ${dateTxt}`.toLowerCase();
            return `
              <button type="button" class="tw-card" data-open-event="${ev.id}" data-ev-filter-text="${escapeHtml(searchTxt)}" style="padding:8px 12px;text-align:left;cursor:pointer;display:flex;justify-content:space-between;align-items:center;gap:8px;border:1px solid var(--border-subtle);background:var(--bg-surface);">
                <span style="font-size:12.5px;font-weight:600;color:var(--text-primary);">${escapeHtml(titleTxt)}</span>
                <span style="font-size:11px;color:var(--text-muted);white-space:nowrap;">${escapeHtml(dateTxt)}</span>
              </button>`;
          }).join('')}
        </div>
      </div>`;
  }

  function _wireFilterableEventsList(headingPrefix, filterInputId, listId, labelId, totalCount) {
    const inp = document.getElementById(filterInputId);
    const listEl = document.getElementById(listId);
    const labelEl = document.getElementById(labelId);
    if (!inp || !listEl) return;
    inp.addEventListener('input', () => {
      const q = inp.value.trim().toLowerCase();
      let shown = 0;
      listEl.querySelectorAll('[data-open-event]').forEach(btn => {
        const match = !q || (btn.dataset.evFilterText || '').includes(q);
        btn.style.display = match ? 'flex' : 'none';
        if (match) shown += 1;
      });
      if (labelEl) {
        labelEl.textContent = q
          ? `${headingPrefix} (${shown} / ${totalCount})`
          : `${headingPrefix} (${totalCount})`;
      }
    });
  }

  // -------------------------------------------------------------------------
  // Event Inspector
  // -------------------------------------------------------------------------
  async function openEvent(eventId, opts = {}) {
    let ev = (window.TW.state.events || []).find(e => Number(e.id) === Number(eventId));
    if (!ev) {
      try {
        const resp = await fetch(`/api/events/${eventId}/`);
        if (resp.ok) {
          const data = await resp.json();
          ev = data.event || data;
          (data.sources || []).forEach(s => { window.TW.state.sourcesById[s.id] = s; });
        }
      } catch {
        ev = null;
      }
    }
    if (!ev) return;

    const { escapeHtml, formatDate, computeAgeAtDate, renderMarkdown, renderDisputedFacts, renderSourcesList, formatCanonicalAliasTooltip, formatAgeBadge, formatTimeRange } = window.TW.utils;
    const evIsoDate = ev.start_date || ev.start;
    const startStr = formatDate(evIsoDate, ev.start_date_precision, ev.start_date_granularity);
    const formattedEnd = ev.end_date ? formatDate(ev.end_date, ev.end_date_precision, ev.end_date_granularity) : '';
    const endStr = (formattedEnd && formattedEnd !== startStr) ? ` — ${formattedEnd}` : '';
    const timeRange = formatTimeRange(ev.start_time, ev.end_time);

    const disputedSources = [];
    if (ev.disputed_facts) {
      Object.values(ev.disputed_facts).forEach(list => {
        (list || []).forEach(d => { if (d && d.source) disputedSources.push(d.source); });
      });
    }
    const noteSources = (ev.sourced_notes || []).map(n => n.source).filter(Boolean);
    const citSources = (ev.citations || []).map(c => c && c.source_id).filter(Boolean);
    const sourceRefs = [
      ...citSources,
      ...noteSources,
      ...disputedSources,
    ].filter(Boolean);

    const galleryHtml = (ev.images && ev.images.length) ? `
      <div>
        <div class="tw-section-label">Gallery</div>
        <div class="tw-gallery">
          ${ev.images.map(img => {
            const creditHtml = window.TW.utils.renderImageCreditHtml({
              attribution: img.image_attribution,
              sourceUrl: img.image_source_url,
              license: img.image_license,
            });
            return `
              <figure style="margin:0;display:flex;flex-direction:column;gap:3px;">
                <img src="${escapeHtml(img.url)}" alt="${escapeHtml(img.caption || '')}" title="${escapeHtml(img.caption || '')}" data-lightbox-src="${escapeHtml(img.url)}" data-lightbox-caption="${escapeHtml(img.caption || '')}" data-lightbox-attribution="${escapeHtml(img.image_attribution || '')}" data-lightbox-source-url="${escapeHtml(img.image_source_url || '')}" data-lightbox-license="${escapeHtml(img.image_license || '')}">
                ${creditHtml}
              </figure>`;
          }).join('')}
        </div>
      </div>` : '';

    const participantRows = (ev.participants && ev.participants.length)
      ? ev.participants.map(part => {
          const canon = part.name || part.person_name || part.display_name || '';
          const p = window.TW.state.peopleById?.[part.person_id] || window.TW.state.peopleByName[canon];
          const aliasName = part.display_name || '';
          const age = (part.age_at_event !== null && part.age_at_event !== undefined)
            ? part.age_at_event
            : (p ? computeAgeAtDate(p.birth_date, evIsoDate) : null);
          const ageLbl = formatAgeBadge(age, part.birth_date_precision || p?.birth_date_precision, part.age_at_event_label);
          return { p, canon, aliasName, role: part.role || '', ageLbl, validFrom: part.alias_valid_from, validTo: part.alias_valid_to };
        })
      : (ev.people || []).map(name => {
          const p = window.TW.state.peopleByName[name];
          const age = p ? computeAgeAtDate(p.birth_date, evIsoDate) : null;
          const ageLbl = formatAgeBadge(age, p?.birth_date_precision);
          return { p, canon: name, aliasName: '', role: '', ageLbl, validFrom: null, validTo: null };
        });

    const peopleHtml = participantRows.length ? `
      <div>
        <div class="tw-section-label">People Involved</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;">
          ${participantRows.map(row => {
            const roleTag = row.role ? ` <span style="opacity:.75;font-weight:500;">· ${escapeHtml(row.role)}</span>` : '';
            const ageTag = row.ageLbl ? ` <span style="opacity:.7;font-weight:500;">(${escapeHtml(row.ageLbl)})</span>` : '';
            const titleText = formatCanonicalAliasTooltip(
              row.canon,
              row.aliasName,
              row.validFrom,
              row.validTo,
              row.ageLbl ? `${row.canon} (${row.ageLbl})` : row.canon
            );
            return row.p
              ? `<button type="button" class="tw-chip tw-chip-btn" data-open-person="${row.p.id}" title="${escapeHtml(titleText)}"><i class="fa-solid fa-user" style="color:var(--emerald);font-size:10px;"></i>${escapeHtml(row.canon)}${roleTag}${ageTag}</button>`
              : `<span class="tw-chip" title="${escapeHtml(titleText)}">${escapeHtml(row.canon)}${roleTag}${ageTag}</span>`;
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

    const hasEvCitations = sourceRefs.length > 0;
    const hasEvNotes = Boolean(ev.sourced_notes && ev.sourced_notes.length);
    const hasEvDisputes = Boolean(
      (ev.disputed_facts && Object.values(ev.disputed_facts).some(arr => arr && arr.length))
      || (ev.resolved_disputed_facts && ev.resolved_disputed_facts.length)
    );
    const hasEvQuestions = Boolean(ev.research_questions && ev.research_questions.length);

    const addDisputeHtml = _renderAddDisputeWidget([
      ['start_date', 'Start Date'],
      ['end_date', 'End Date'],
      ['location', 'Location'],
      ['end_location', 'End Location'],
      ['title', 'Title'],
      ['description', 'Description'],
      ['claim', 'Specific Claim / Detail'],
    ], canEditEv, hasEvDisputes);

    const locChips = [];
    if (ev.location) {
      const locLabel = ev.location.name || ev.location.display_name;
      const locTip = formatCanonicalAliasTooltip(locLabel, ev.location.display_name, ev.location.alias_valid_from, ev.location.alias_valid_to);
      locChips.push(`<button type="button" class="tw-chip tw-chip-btn" data-open-location="${ev.location.id}" title="${escapeHtml(locTip)}"><i class="fa-solid fa-location-dot" style="color:var(--amber);font-size:10px;"></i>${escapeHtml(locLabel)}</button>`);
    }
    if (ev.end_location) {
      const endLocLabel = ev.end_location.name || ev.end_location.display_name;
      const endLocTip = formatCanonicalAliasTooltip(endLocLabel, ev.end_location.display_name, ev.end_location.alias_valid_from, ev.end_location.alias_valid_to);
      locChips.push(`<span style="color:var(--text-muted);font-size:12px;">&rarr;</span>`);
      locChips.push(`<button type="button" class="tw-chip tw-chip-btn" data-open-location="${ev.end_location.id}" title="${escapeHtml(endLocTip)}"><i class="fa-solid fa-flag-checkered" style="color:var(--accent);font-size:10px;"></i>${escapeHtml(endLocLabel)}</button>`);
    }

    const storiesHtml = (ev.stories && ev.stories.length) ? `
      <div>
        <div class="tw-section-label">Narrative Stories</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;">
          ${ev.stories.map(s => `<span class="tw-chip" style="border-left:3px solid ${escapeHtml(s.color || '#8b5cf6')};">${escapeHtml(s.title)}</span>`).join('')}
        </div>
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

    const rollupSources = window.TW.api?.getEventRollupSources?.(ev) || [];
    const rollupBadgesHtml = rollupSources.map(name =>
      `<span class="tw-rollup-badge" title="Rolled up from sub-timeline: ${escapeHtml(name)}"><i class="fa-solid fa-turn-up" style="font-size:9px;"></i> ${escapeHtml(name)}</span>`
    ).join('');

    const bodyHtml = `
      ${parentBanner}
      <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;">
        <div style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;">
          ${ev.is_era_band ? '<span class="tw-chip" style="font-size:10.5px;color:var(--purple);"><i class="fa-solid fa-layer-group"></i> Era Band</span>' : ''}
          ${rollupBadgesHtml}
          <span style="font-size:13px;font-weight:700;color:var(--text-primary);"><i class="fa-regular fa-calendar" style="margin-right:5px;color:var(--accent);"></i>${escapeHtml(startStr + endStr)}${timeRange ? ` · ${escapeHtml(timeRange)}` : ''}</span>
        </div>
        ${evIsoDate ? `<button type="button" class="tw-btn tw-btn-ghost" data-snapshot-date="${escapeHtml(String(evIsoDate).split('T')[0])}" title="Open Time-Slice Snapshot for this date" style="padding:3px 8px;font-size:11px;color:var(--purple);"><i class="fa-solid fa-hourglass-half"></i> Snapshot</button>` : ''}
      </div>
      ${renderDisputedFacts(ev.disputed_facts, 'title', canEditEv)}
      ${renderDisputedFacts(ev.disputed_facts, 'start_date', canEditEv)}
      ${renderDisputedFacts(ev.disputed_facts, 'end_date', canEditEv)}
      ${locChips.length ? `<div><div class="tw-section-label">Location</div><div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px;">${locChips.join('')}</div>${renderDisputedFacts(ev.disputed_facts, 'location', canEditEv)}${renderDisputedFacts(ev.disputed_facts, 'end_location', canEditEv)}</div>` : ''}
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
      ${_renderEmptyResearchPills({ hasCitations: hasEvCitations, hasNotes: hasEvNotes, hasDisputes: hasEvDisputes, hasQuestions: hasEvQuestions, canEdit: canEditEv })}
      ${_renderHistoryFooter('TimelineEvent', ev.id, canEditEv)}`;

    _openDrawer(
      'Historical Event',
      ev.event_title || ev.content,
      `/admin/timeline/timelineevent/${ev.id}/change/`,
      bodyHtml,
      { type: 'event', id: ev.id, canEdit: canEditEv }
    );

    _wireCitationPill('event', ev.id);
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
    }, ev.sourced_notes || []);

    _wireResearchQuestionsWidget('timelineevent', ev.id, async () => {
      if (window.TW.app) await window.TW.app.refresh({ preserveWindow: true });
      openEvent(ev.id);
    });

    _applyInspectorHighlight(opts);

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
  async function openPerson(personId, opts = {}) {
    _openDrawer('Person', 'Loading...', null, `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading profile...</div>`);
    try {
      const p = await window.TW.api.fetchPersonDetail(personId);
      if (!p) return;
      const { escapeHtml, formatDate, renderMarkdown, renderDisputedFacts, renderSourcesList, renderSourceTierBadge } = window.TW.utils;

      const birthStr = p.birth_date ? formatDate(p.birth_date, p.birth_date_precision, p.birth_date_granularity) : 'Unknown';
      const deathStr = p.death_date ? formatDate(p.death_date, p.death_date_precision, p.death_date_granularity) : '—';
      const relSources = (p.relationships || []).map(r => r.source).filter(Boolean);
      const noteSources = (p.sourced_notes || []).map(n => n.source).filter(Boolean);
      const citSources = (p.citations || []).map(c => c && c.source_id).filter(Boolean);
      const sourceRefs = [
        ...citSources,
        ...noteSources,
        ...relSources,
      ].filter(Boolean);

      const canEditPerson = typeof p.can_edit === 'boolean'
        ? p.can_edit
        : Boolean(window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff);
      const canAddRel = canEditPerson;
      const rawRels = p.relationships || [];
      const seenRelKeys = new Set();
      const allRels = [];
      for (const r of rawRels) {
        const key = `${r.to_person_id}|${r.type}|${r.start_date || ''}|${r.end_date || ''}`;
        if (seenRelKeys.has(key)) continue;
        seenRelKeys.add(key);
        allRels.push(r);
      }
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
      const timelinesHtml = (p.timeline_names && p.timeline_names.length) ? `
        <div>
          <div class="tw-section-label">Associated Timelines</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${p.timeline_names.map(tName => `<span class="tw-chip"><i class="fa-solid fa-layer-group" style="font-size:10px;color:var(--accent);"></i> ${escapeHtml(tName)}</span>`).join('')}
          </div>
        </div>` : '';
      const miniEventsHtml = relatedEvents.length
        ? _renderFilterableEventsList(
            relatedEvents,
            'Timeline Appearances',
            'm-person-events-filter',
            'm-person-events-list',
            'm-person-events-label'
          )
        : `<div style="padding:10px 12px;border:1px dashed var(--border-subtle);border-radius:8px;font-size:12px;color:var(--text-muted);background:var(--bg-subtle);">
             <i class="fa-regular fa-calendar-xmark" style="margin-right:6px;"></i>
             No linked events in the active timeline yet. Edit or create an event to place this person on the timeline.
           </div>`;

      const portraitCredit = p.image ? window.TW.utils.renderImageCreditHtml({
        attribution: p.image_attribution,
        sourceUrl: p.image_source_url,
        license: p.image_license,
      }) : '';
      const portrait = p.image ? `
        <div style="display:flex;flex-direction:column;max-width:110px;flex-shrink:0;">
          <img src="${escapeHtml(p.image)}" alt="${escapeHtml(p.name)}" data-lightbox-src="${escapeHtml(p.image)}" data-lightbox-caption="${escapeHtml(p.name || '')}" data-lightbox-attribution="${escapeHtml(p.image_attribution || '')}" data-lightbox-source-url="${escapeHtml(p.image_source_url || '')}" data-lightbox-license="${escapeHtml(p.image_license || '')}" style="width:96px;height:96px;object-fit:cover;border-radius:12px;border:1px solid var(--border-subtle);cursor:zoom-in;">
          ${portraitCredit}
        </div>` : '';

      const hasPersonCitations = sourceRefs.length > 0;
      const hasPersonNotes = Boolean(p.sourced_notes && p.sourced_notes.length);
      const hasPersonDisputes = Boolean(
        (p.disputed_facts && Object.values(p.disputed_facts).some(arr => arr && arr.length))
        || (p.resolved_disputed_facts && p.resolved_disputed_facts.length)
      );
      const hasPersonQuestions = Boolean(p.research_questions && p.research_questions.length);

      const bodyHtml = `
        <div style="display:flex;gap:14px;align-items:flex-start;">
          ${portrait}
          <div style="flex:1;display:flex;flex-direction:column;gap:6px;font-size:13px;">
            ${p.disambiguation ? `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;"><span class="tw-chip">${escapeHtml(p.disambiguation)}</span></div>` : ''}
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
        ${timelinesHtml}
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
            ['birth_date', 'Birth Date'],
            ['death_date', 'Death Date'],
            ['name', 'Name'],
            ['description', 'Biography'],
            ['claim', 'Specific Claim / Detail'],
          ], canEditPerson, hasPersonDisputes)}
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
        ${_renderEmptyResearchPills({ hasCitations: hasPersonCitations, hasNotes: hasPersonNotes, hasDisputes: hasPersonDisputes, hasQuestions: hasPersonQuestions, canEdit: canEditPerson })}
        ${_renderHistoryFooter('Person', p.id, canEditPerson)}`;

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
      _wireCitationPill('person', p.id);
      _wireFilterableEventsList('Timeline Appearances', 'm-person-events-filter', 'm-person-events-list', 'm-person-events-label', relatedEvents.length);
      _wireAddDisputeWidget('person', p.id, () => openPerson(p.id));
      _wireDisputedFactDeletes(() => openPerson(p.id));
      _wireSourcedNotesWidget('person', p.id, () => openPerson(p.id), p.sourced_notes || []);
      _wireResearchQuestionsWidget('person', p.id, () => openPerson(p.id));
      _applyInspectorHighlight(opts);
    } catch (err) {
      _openDrawer('Person', 'Unavailable', null, `<p style="color:var(--rose);">${window.TW.utils.escapeHtml(err.message)}</p>`);
    }
  }

  // -------------------------------------------------------------------------
  // Location Inspector
  // -------------------------------------------------------------------------
  async function openLocation(locationId, opts = {}) {
    _openDrawer('Location', 'Loading...', null, `<div style="text-align:center;padding:36px;color:var(--text-muted);"><i class="fa-solid fa-spinner fa-spin"></i> Loading location...</div>`);
    try {
      const loc = await window.TW.api.fetchLocationDetail(locationId);
      if (!loc) return;
      const { escapeHtml, formatDate, renderMarkdown, renderDisputedFacts, renderSourcesList } = window.TW.utils;

      const noteSources = (loc.sourced_notes || []).map(n => n.source).filter(Boolean);
      const citSources = (loc.citations || []).map(c => c && c.source_id).filter(Boolean);
      const sourceRefs = [
        ...citSources,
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
      const timelinesHtml = (loc.timeline_names && loc.timeline_names.length) ? `
        <div>
          <div class="tw-section-label">Associated Timelines</div>
          <div style="display:flex;flex-wrap:wrap;gap:6px;">
            ${loc.timeline_names.map(tName => `<span class="tw-chip"><i class="fa-solid fa-layer-group" style="font-size:10px;color:var(--accent);"></i> ${escapeHtml(tName)}</span>`).join('')}
          </div>
        </div>` : '';
      const miniEventsHtml = relatedEvents.length
        ? _renderFilterableEventsList(
            relatedEvents,
            'Events at this Location',
            'm-loc-events-filter',
            'm-loc-events-list',
            'm-loc-events-label'
          )
        : `<div style="padding:10px 12px;border:1px dashed var(--border-subtle);border-radius:8px;font-size:12px;color:var(--text-muted);background:var(--bg-subtle);">
             <i class="fa-regular fa-calendar-xmark" style="margin-right:6px;"></i>
             No linked events in the active timeline yet. Edit or create an event to place this location on the timeline.
           </div>`;

      const canEditLoc = typeof loc.can_edit === 'boolean'
        ? loc.can_edit
        : Boolean(window.TIMEWRIT_CONFIG.canEditWorkspace || window.TIMEWRIT_CONFIG.isStaff);

      const photoCredit = loc.image ? window.TW.utils.renderImageCreditHtml({
        attribution: loc.image_attribution,
        sourceUrl: loc.image_source_url,
        license: loc.image_license,
      }) : '';
      const photo = loc.image ? `
        <div>
          <img src="${escapeHtml(loc.image)}" alt="${escapeHtml(loc.name)}" data-lightbox-src="${escapeHtml(loc.image)}" data-lightbox-caption="${escapeHtml(loc.name || '')}" data-lightbox-attribution="${escapeHtml(loc.image_attribution || '')}" data-lightbox-source-url="${escapeHtml(loc.image_source_url || '')}" data-lightbox-license="${escapeHtml(loc.image_license || '')}" style="width:100%;max-height:190px;object-fit:cover;border-radius:10px;border:1px solid var(--border-subtle);cursor:zoom-in;display:block;">
          ${photoCredit}
        </div>` : '';

      const hasLocCitations = sourceRefs.length > 0;
      const hasLocNotes = Boolean(loc.sourced_notes && loc.sourced_notes.length);
      const hasLocDisputes = Boolean(
        (loc.disputed_facts && Object.values(loc.disputed_facts).some(arr => arr && arr.length))
        || (loc.resolved_disputed_facts && loc.resolved_disputed_facts.length)
      );
      const hasLocQuestions = Boolean(loc.research_questions && loc.research_questions.length);

      const bodyHtml = `
        ${photo}
        ${(loc.parent_name || loc.coordinates || loc.effective_coordinates) ? `
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;">
          ${loc.parent_name ? `<span class="tw-chip"><i class="fa-solid fa-layer-group" style="font-size:10px;"></i> ${escapeHtml(loc.display_name || loc.parent_name)}</span>` : ''}
          ${loc.coordinates
            ? `<span class="tw-chip" style="font-family:var(--font-mono);font-size:11px;"><i class="fa-solid fa-map-pin" style="color:var(--emerald);"></i> ${escapeHtml(loc.coordinates)}</span>`
            : (loc.effective_coordinates ? `<span class="tw-chip" style="font-family:var(--font-mono);font-size:11px;color:var(--amber);" title="Inherited from parent location until pinned precisely"><i class="fa-solid fa-circle-dot" style="color:var(--amber);"></i> ${escapeHtml(loc.effective_coordinates)} (approx. via ${escapeHtml(loc.coordinates_source_name || loc.parent_name || 'parent')})</span>` : '')}
        </div>` : ''}
        ${loc.established_date || loc.ceased_date ? `
          <div style="font-size:13px;display:flex;gap:16px;flex-wrap:wrap;">
            ${loc.established_date ? `<span><strong>Established:</strong> ${escapeHtml(formatDate(loc.established_date, loc.established_date_precision, loc.established_date_granularity))}</span>` : ''}
            ${loc.ceased_date ? `<span><strong>Ceased:</strong> ${escapeHtml(formatDate(loc.ceased_date, loc.ceased_date_precision, loc.ceased_date_granularity))}</span>` : ''}
          </div>` : ''}
        ${renderDisputedFacts(loc.disputed_facts, 'name', canEditLoc)}
        ${renderDisputedFacts(loc.disputed_facts, 'established_date', canEditLoc)}
        ${renderDisputedFacts(loc.disputed_facts, 'ceased_date', canEditLoc)}
        ${aliasesHtml}
        ${timelinesHtml}
        <div>
          <div class="tw-section-label">Description</div>
          ${(loc.description || !(loc.sourced_notes && loc.sourced_notes.length)) ? `<div class="tw-prose">${renderMarkdown(loc.description || '<em>No description recorded.</em>')}</div>` : ''}
          ${_renderSourcedNotesSection('location', loc.id, loc.sourced_notes, canEditLoc)}
          ${renderDisputedFacts(loc.disputed_facts, 'description', canEditLoc)}
          ${renderDisputedFacts(loc.disputed_facts, 'claim', canEditLoc)}
          ${_renderAddDisputeWidget([
            ['established_date', 'Established Date'],
            ['ceased_date', 'Ceased Date'],
            ['name', 'Name'],
            ['description', 'Description'],
            ['claim', 'Specific Claim / Detail'],
          ], canEditLoc, hasLocDisputes)}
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
        ${_renderEmptyResearchPills({ hasCitations: hasLocCitations, hasNotes: hasLocNotes, hasDisputes: hasLocDisputes, hasQuestions: hasLocQuestions, canEdit: canEditLoc })}
        ${_renderHistoryFooter('Location', loc.id, canEditLoc)}`;

      _openDrawer(
        'Historical Location',
        loc.name,
        `/admin/timeline/location/${loc.id}/change/`,
        bodyHtml,
        { type: 'location', id: loc.id, canEdit: canEditLoc }
      );
      _wireCitationPill('location', loc.id);
      _wireFilterableEventsList('Events at this Location', 'm-loc-events-filter', 'm-loc-events-list', 'm-loc-events-label', relatedEvents.length);
      _wireAddDisputeWidget('location', loc.id, () => openLocation(loc.id));
      _wireDisputedFactDeletes(() => openLocation(loc.id));
      _wireSourcedNotesWidget('location', loc.id, () => openLocation(loc.id), loc.sourced_notes || []);
      _wireResearchQuestionsWidget('location', loc.id, () => openLocation(loc.id));
      _applyInspectorHighlight(opts);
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
      const badgeStyles = {
        create: 'color:var(--emerald);background:var(--emerald-soft, rgba(16,185,129,.12));',
        update: 'color:var(--accent-text);background:var(--accent-soft);',
        merge: 'color:var(--purple);background:var(--purple-soft);',
        delete: 'color:var(--rose);background:var(--rose-soft);',
      };
      body.innerHTML = `
        <div style="display:flex;flex-direction:column;gap:10px;border-left:2px solid var(--border-strong);padding-left:14px;margin-left:6px;">
          ${list.map(rec => {
            const ct = rec.change_type || (rec.type === 'Merged' ? 'merge' : 'update');
            const badgeStyle = badgeStyles[ct] || badgeStyles.update;
            return `
              <div class="tw-card" style="padding:11px 14px;">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:11.5px;color:var(--text-muted);margin-bottom:6px;">
                  <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                    <span class="tw-chip" style="font-size:10px;font-weight:700;${badgeStyle}">${escapeHtml(rec.type)}</span>
                    <strong style="color:var(--text-primary);">${escapeHtml(rec.user)}</strong>
                  </div>
                  <span style="font-family:var(--font-mono);font-size:10.5px;">${new Date(rec.timestamp || rec.date).toLocaleString()}</span>
                </div>
                ${(rec.changes || []).map(ch => `
                  <div style="font-size:12px;margin-top:4px;line-height:1.45;">
                    <strong style="color:var(--accent-text);">${escapeHtml(ch.field)}:</strong>
                    ${ch.old ? `<span style="text-decoration:line-through;color:var(--rose);margin-right:6px;">${escapeHtml(ch.old)}</span><span style="color:var(--text-muted);margin-right:6px;">&rarr;</span>` : ''}
                    <span>${escapeHtml(ch.new || '—')}</span>
                  </div>`).join('')}
              </div>`;
          }).join('')}
        </div>`;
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
        if (lbImg) {
          openLightbox(lbImg.dataset.lightboxSrc, {
            caption: lbImg.dataset.lightboxCaption || '',
            attribution: lbImg.dataset.lightboxAttribution || '',
            sourceUrl: lbImg.dataset.lightboxSourceUrl || '',
            license: lbImg.dataset.lightboxLicense || '',
          });
          return;
        }
        const hBtn = e.target.closest('[data-open-history]');
        if (hBtn) {
          const [model, id] = hBtn.dataset.openHistory.split(':');
          openHistoryModal(model, Number(id));
        }
      });
    }

    document.getElementById('m-inspector-close')?.addEventListener('click', closeDrawer);
    document.getElementById('m-inspector-backdrop')?.addEventListener('click', closeDrawer);
    document.getElementById('m-inspector-expand')?.addEventListener('click', () => {
      document.getElementById('m-inspector')?.classList.toggle('expanded');
    });
    document.getElementById('m-lightbox')?.addEventListener('click', (e) => {
      if (e.target.closest('#m-lightbox-caption a')) return;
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
    const { escapeHtml, formatDate, renderMarkdown } = window.TW.utils;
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
              <textarea name="private_note_text" rows="2" class="tw-textarea">${escapeHtml(((tl.sourced_notes || []).find(n => n && n.is_private && n.note_type === 'note') || {}).text || '')}</textarea>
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
        const tl = (window.TIMEWRIT_CONFIG.timelinesMeta || []).find(t => Number(t.id) === tlId) || {};
        const saveBtn = form.querySelector('button[type="submit"]');
        saveBtn.disabled = true;
        try {
          const privateText = (form.private_note_text ? form.private_note_text.value : '').trim();
          const existingNotes = (tl.sourced_notes || []).filter(n => !(n && n.is_private && n.note_type === 'note'));
          const existingPrivate = (tl.sourced_notes || []).find(n => n && n.is_private && n.note_type === 'note');
          const nextNotes = existingNotes.map(n => ({
            id: n.id,
            note_type: n.note_type || 'fact',
            label: n.label || '',
            date_context: n.date_context || '',
            text: n.text || '',
            source_id: n.source_id || null,
            citation_detail: n.citation_detail || '',
            dispute_group: n.dispute_group || '',
            is_private: Boolean(n.is_private),
          }));
          if (privateText) {
            nextNotes.push({
              id: existingPrivate ? existingPrivate.id : undefined,
              note_type: 'note',
              label: 'Researcher Note',
              text: privateText,
              is_private: true,
            });
          }
          const bodyPayload = {
            name: form.name.value,
            parent_id: form.parent_id && form.parent_id.value ? Number(form.parent_id.value) : null,
            map_basemap: form.map_basemap ? form.map_basemap.value : 'default',
            calendar_config: _readCalCfgFromForm(form),
            default_window_start: (form.default_window_start?.value || '').trim(),
            default_window_end: (form.default_window_end?.value || '').trim(),
            description: form.description.value,
            needs_research: Boolean(form.needs_research && form.needs_research.checked),
            sourced_notes: nextNotes,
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
            meta.sourced_notes = data.timeline.sourced_notes || [];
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

  async function refreshCurrent() {
    const drawer = document.getElementById('m-inspector');
    const bodyEl = document.getElementById('m-inspector-body');
    if (!drawer || !drawer.classList.contains('open')) return;
    if (bodyEl && bodyEl.classList.contains('is-editing')) return;
    if (!currentInspectTarget || !currentInspectTarget.id) return;
    const { type, id } = currentInspectTarget;
    try {
      if (type === 'event') await openEvent(id);
      else if (type === 'person') await openPerson(id);
      else if (type === 'location') await openLocation(id);
    } catch {
      closeDrawer();
    }
  }

  window.TW.inspector = {
    openEvent,
    openPerson,
    openLocation,
    openTimelineOverview,
    closeDrawer,
    refreshCurrent,
    openFamilyTreeModal,
    openHistoryModal,
    openLightbox,
  };
})();
