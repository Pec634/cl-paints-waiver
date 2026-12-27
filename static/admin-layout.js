/* Progressive enhancement of existing management controls.
 * No new submitting controls, storage, requests, changes to permissions, or POS changes.
 */
(() => {
  function init() {
    const main = document.querySelector('.admin main:not(.pos-main),main[data-admin-edit-layout]');
    if (!main || main.matches('.editor-workspace-main,.kiosk-main') ||
        document.documentElement.classList.contains('income-detail-embedded')) return;
    main.classList.add('admin-layout-ready');
    const phone = matchMedia('(max-width: 600px)').matches;
    const params = new URLSearchParams(location.search);
    const ignore = new Set(['','all','any','default','overview','0']);
    // Preserve older search/pagination functionality and the existing controls.
    main.querySelectorAll('form.portal-filter,form.reports-filters,form.management-filter,form.booking-list-controls,form[data-admin-filter]').forEach(form => {
      if ((form.getAttribute('method') || 'get').toLowerCase() !== 'get' || form.closest('details,[data-no-admin-layout]')) return;
      const fields = [...form.querySelectorAll('input[type=search],input[type=date],input[type=text],select')].filter(field => field.name && !field.disabled && !field.hidden);
      if (fields.length < 2) return;
      const applied = fields.some(field => params.has(field.name) && !ignore.has((params.get(field.name) || '').toLowerCase()));
      const details = document.createElement('details');
      details.className = 'admin-filter-fold';
      details.open = !phone || applied;
      const summary = document.createElement('summary');
      summary.textContent = 'Search & filters';
      if (applied) {
        const label = document.createElement('span');
        label.className = 'workspace-badge';
        label.dataset.tone = 'info';
        label.textContent = 'Filters applied';
        summary.append(label);
      }
      const after = form.nextElementSibling;
      const reset = after?.matches('button[type=button]') && after.textContent.trim() === 'Reset remembered filters' ? after : null;
      form.before(details);
      details.append(summary, form);
      if (reset) details.append(reset);
      form.addEventListener('invalid', () => { details.open = true; }, true);
    });

    // Opt-in table cards keep real cells, links, records and pagination; no
    // clone or new data source. Complex comparison matrices remain tables.
    main.querySelectorAll('table[data-admin-responsive-table]').forEach(table => {
      const header = table.tHead;
      if (!header || header.rows.length !== 1) return;
      const headings = [...header.rows[0].cells].map(cell => cell.textContent.trim());
      if (!headings.length || headings.some(label => !label)
          || [...header.rows[0].cells].some(cell => cell.colSpan !== 1 || cell.rowSpan !== 1)) return;
      const rows = [...table.tBodies].flatMap(body => [...body.rows]).concat(table.tFoot ? [...table.tFoot.rows] : []);
      if (rows.some(row => !(row.cells.length === 1 && row.cells[0].colSpan === headings.length)
          && (row.cells.length !== headings.length || [...row.cells].some(cell => cell.colSpan !== 1 || cell.rowSpan !== 1)))) return;
      table.classList.add('admin-responsive-table');
      table.setAttribute('role', 'table');
      header.setAttribute('role', 'rowgroup');
      for (const body of table.tBodies) body.setAttribute('role', 'rowgroup');
      if (table.tFoot) table.tFoot.setAttribute('role', 'rowgroup');
      header.rows[0].setAttribute('role', 'row');
      [...header.rows[0].cells].forEach(cell => cell.setAttribute('role','columnheader'));
      rows.forEach(row => {
        row.setAttribute('role','row');
        [...row.cells].forEach((cell, i) => {
          cell.setAttribute('role', cell.tagName === 'TH' ? 'rowheader' : 'cell');
          if (row.cells.length === headings.length) cell.dataset.columnLabel = headings[i];
        });
      });
    });

    // Keep native validation and server checks authoritative. Add an inline
    // explanation without copying values, preventing native focus, or submitting.
    let index = 0;
    const errors = new WeakMap();
    const clearError = field => {
      const record = errors.get(field);
      if (!record) return;
      record.note.remove();
      if (record.previousInvalid === null) field.removeAttribute('aria-invalid');
      else field.setAttribute('aria-invalid', record.previousInvalid);
      const described = (field.getAttribute('aria-describedby') || '').split(/\s+/).filter(id => id && id !== record.note.id);
      if (described.length) field.setAttribute('aria-describedby', described.join(' '));
      else field.removeAttribute('aria-describedby');
      errors.delete(field);
    };
    const fieldMessage = field => {
      if (field.validity.valueMissing) return 'This field is required.';
      if (field.validity.typeMismatch && field.type === 'email') return 'Enter a valid email address.';
      if (field.validity.badInput && field.type === 'number') return 'Enter a valid number.';
      return field.validationMessage || 'Check this field and try again.';
    };
    main.addEventListener('invalid', event => {
      const field = event.target;
      if (!field.matches('input:not([type=hidden]),select,textarea') || !field.form || field.form.hasAttribute('novalidate') ||
          field.closest('[data-no-admin-layout],dialog') || field.disabled) return;
      for (let parent = field.parentElement; parent && parent !== main; parent = parent.parentElement) {
        if (parent.tagName === 'DETAILS') parent.open = true;
      }
      const current = errors.get(field);
      if (current) { current.note.textContent = fieldMessage(field); return; }
      const note = document.createElement('span');
      note.className = 'admin-field-error';
      do { note.id = 'admin-field-error-' + (++index); } while (document.getElementById(note.id));
      note.textContent = fieldMessage(field);
      const label = field.closest('label');
      (label || field).after(note);
      errors.set(field, {note, previousInvalid: field.getAttribute('aria-invalid')});
      field.setAttribute('aria-invalid','true');
      field.setAttribute('aria-describedby', [field.getAttribute('aria-describedby'), note.id].filter(Boolean).join(' '));
    }, true);
    for (const type of ['input','change']) main.addEventListener(type, event => {
      const field = event.target;
      if (!errors.has(field)) return;
      if (field.validity.valid) clearError(field);
      else errors.get(field).note.textContent = fieldMessage(field);
    });
    main.addEventListener('reset', event => {
      if (event.target instanceof HTMLFormElement) [...event.target.elements].forEach(clearError);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
