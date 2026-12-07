(() => {
  const {checklistRevision, checklistCsrf} = document.body.dataset;
  const tasks = [...document.querySelectorAll('.party-sheet-task input')];
  const progress = document.querySelector('[data-checklist-progress]');
  const status = document.querySelector('[data-checklist-save-status]');
  const retry = document.querySelector('[data-checklist-retry]');
  const printButton = document.querySelector('[data-print-checklist]');
  if (!checklistRevision) return;
  const pending = new Map();
  let saving = false;

  function updateProgress() {
    const completed = tasks.filter((task) => task.checked);
    progress.textContent = `${completed.length} of ${tasks.length} complete`;
  }

  async function save() {
    if (saving || !pending.size) return;
    saving = true;
    retry.hidden = true;
    status.textContent = 'Saving progress…';
    try {
      while (pending.size) {
        const [item, checked] = pending.entries().next().value;
        const response = await fetch(location.pathname, {
          method: 'POST',
          headers: {'Content-Type': 'application/json', 'X-CSRF-Token': checklistCsrf},
          body: JSON.stringify({revision: checklistRevision, item, checked})
        });
        if (response.status === 409) {
          tasks.forEach(task => { task.disabled = true; });
          status.textContent = 'The checklist has changed. Reload the page before updating it.';
          return;
        }
        if (!response.ok || response.redirected) throw new Error('Save failed');
        const completed = new Set((await response.json()).completed);
        if (pending.get(item) === checked) pending.delete(item);
        tasks.forEach(task => {
          const index = Number(task.value);
          if (!pending.has(index)) task.checked = completed.has(index);
        });
        updateProgress();
      }
      status.textContent = 'Progress saved.';
    } catch {
      status.textContent = 'These changes have not been saved. Please retry.';
      retry.hidden = false;
    } finally {
      saving = false;
    }
  }

  tasks.forEach(task => {
    task.disabled = false;
    task.addEventListener('change', () => {
      pending.set(Number(task.value), task.checked);
      updateProgress();
      save();
    });
  });
  retry.addEventListener('click', save);
  printButton.hidden = false;
  printButton.addEventListener('click', () => window.print());
})();
