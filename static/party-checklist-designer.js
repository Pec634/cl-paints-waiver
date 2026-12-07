document.querySelectorAll('[data-party-designer]').forEach((designer) => {
  const sheet = designer.querySelector('.party-sheet');
  const field = (name) => designer.querySelector(`[name="${name}"]`);
  const text = field('checklist');
  const identities = field('checklist_task_ids');
  const editor = designer.querySelector('[data-party-rows]');
  const list = editor.querySelector('[data-party-row-list]');
  const status = editor.querySelector('[data-party-editor-status]');
  const names = {task: 'Task', heading: 'Section heading', note: 'Note'};
  const prefixes = {task: '', heading: '# ', note: '> '};
  const parseRows = () => text.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(line => {
    const kind = line.startsWith('# ') ? 'heading' : line.startsWith('> ') ? 'note' : 'task';
    return {kind, label: line.slice(prefixes[kind].length).trim()};
  });
  let rows = parseRows();
  const savedIds = JSON.parse(identities.value);
  let taskIndex = 0;
  rows.forEach(row => { if (row.kind === 'task') row.id = savedIds[taskIndex++]; });
  let draggedIndex = null;
  const updatePreview = () => {
    for (const key of ['title', 'subtitle', 'footer']) {
      sheet.querySelector(`[data-sheet-${key}]`).textContent = field(`design_${key}`).value;
    }
    for (const key of ['layout', 'font', 'columns', 'paper']) {
      sheet.dataset[key] = field(`design_${key}`).value;
    }
    sheet.style.setProperty('--party-accent', field('design_accent').value);
    sheet.querySelector('[data-sheet-items]').replaceChildren(...rows.filter(item => item.label.trim()).map(({kind, label}) => {
      const row = document.createElement('li');
      row.className = `party-sheet-${kind}-row`;
      if (kind === 'task') {
        const box = document.createElement('span');
        box.className = 'party-sheet-box';
        box.setAttribute('aria-hidden', 'true');
        row.append(box);
      }
      const content = document.createElement({task: 'span', heading: 'h2', note: 'p'}[kind]);
      content.textContent = label.trim();
      row.append(content);
      return row;
    }));
  };

  const sync = () => {
    text.value = rows.filter(row => row.label.trim()).map(row => prefixes[row.kind] + row.label.trim()).join('\n');
    identities.value = JSON.stringify(rows.filter(row => row.kind === 'task' && row.label.trim()).map(row => row.id ?? null));
    status.textContent = text.value.length > text.maxLength ? 'Keep the checklist to 4,000 characters or fewer.' : '';
    updatePreview();
  };

  function sectionEnd(index) {
    if (rows[index].kind !== 'heading') return index + 1;
    const next = rows.findIndex((row, position) => position > index && row.kind === 'heading');
    return next === -1 ? rows.length : next;
  }

  function stepDestination(index, offset) {
    if (rows[index].kind !== 'heading') return index + (offset < 0 ? -1 : 2);
    if (offset > 0) {
      const next = sectionEnd(index);
      return next < rows.length ? sectionEnd(next) : rows.length;
    }
    for (let previous = index - 1; previous >= 0; previous--) {
      if (rows[previous].kind === 'heading') return previous;
    }
    return index;
  }

  function canMove(index, destination) {
    return destination >= 0 && destination <= rows.length &&
      (destination < index || destination > sectionEnd(index));
  }

  function moveRows(index, destination) {
    if (!canMove(index, destination)) return;
    const moved = rows.splice(index, sectionEnd(index) - index);
    const target = destination > index ? destination - moved.length : destination;
    rows.splice(target, 0, ...moved);
    sync();
    renderRows(target);
  }

  function renderRows(focusIndex) {
    list.replaceChildren(...rows.map((row, index) => {
      const item = document.createElement('li');
      item.dataset.kind = row.kind;
      const label = document.createElement('label');
      label.textContent = names[row.kind];
      const input = document.createElement('input');
      input.value = row.label;
      input.maxLength = text.maxLength;
      input.addEventListener('input', () => { row.label = input.value; sync(); });
      label.append(input);
      const actions = document.createElement('div');
      actions.className = 'party-editor-actions';
      const grip = document.createElement('span');
      grip.draggable = true;
      grip.title = 'Drag to move';
      grip.textContent = '⠿';
      grip.setAttribute('aria-hidden', 'true');
      grip.addEventListener('dragstart', event => {
        draggedIndex = index;
        event.dataTransfer.setData('text/plain', 'checklist-row');
        event.dataTransfer.effectAllowed = 'move';
      });
      grip.addEventListener('dragend', () => {
        draggedIndex = null;
        list.querySelectorAll('[data-drop-target]').forEach(target => target.removeAttribute('data-drop-target'));
      });
      function dropDestination(event) {
        if (draggedIndex === null || (rows[draggedIndex].kind === 'heading' && row.kind !== 'heading')) return null;
        const box = item.getBoundingClientRect();
        const before = event.clientY < box.top + box.height / 2;
        return before ? index : rows[draggedIndex].kind === 'heading' ? sectionEnd(index) : index + 1;
      }
      item.addEventListener('dragover', event => {
        const destination = dropDestination(event);
        if (destination === null || !canMove(draggedIndex, destination)) return;
        event.preventDefault();
        item.setAttribute('data-drop-target', '');
      });
      item.addEventListener('dragleave', event => {
        if (!item.contains(event.relatedTarget)) item.removeAttribute('data-drop-target');
      });
      item.addEventListener('drop', event => {
        const destination = dropDestination(event);
        if (destination === null) return;
        event.preventDefault();
        const source = draggedIndex;
        draggedIndex = null;
        item.removeAttribute('data-drop-target');
        moveRows(source, destination);
      });
      actions.append(grip);
      for (const [caption, symbol, offset] of [['Move up', '↑', -1], ['Move down', '↓', 1], ['Remove', '×', 0]]) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn';
        button.textContent = symbol;
        button.title = caption;
        button.setAttribute('aria-label', `${caption} ${names[row.kind].toLowerCase()} ${index + 1}`);
        const destination = offset ? stepDestination(index, offset) : index;
        button.disabled = offset !== 0 && !canMove(index, destination);
        button.addEventListener('click', () => {
          if (offset) {
            moveRows(index, destination);
            return;
          }
          rows.splice(index, 1);
          sync();
          renderRows(Math.min(index, rows.length - 1));
        });
        actions.append(button);
      }
      item.append(label, actions);
      return item;
    }));
    if (focusIndex !== undefined) {
      (list.children[focusIndex]?.querySelector('input') || editor.querySelector('[data-add-row]')).focus();
    }
  }

  editor.querySelectorAll('[data-add-row]').forEach(button => button.addEventListener('click', () => {
    rows.push({kind: button.dataset.addRow, label: '', id: ''});
    renderRows(rows.length - 1);
  }));
  designer.addEventListener('input', event => {
    if (event.target === text) {
      const matches = new Map();
      rows.filter(row => row.kind === 'task').forEach(row => {
        const label = row.label.trim();
        if (!matches.has(label)) matches.set(label, []);
        matches.get(label).push(row.id);
      });
      rows = parseRows();
      rows.filter(row => row.kind === 'task').forEach(row => { row.id = matches.get(row.label)?.shift(); });
      identities.value = JSON.stringify(rows.filter(row => row.kind === 'task').map(row => row.id ?? null));
      renderRows();
    }
    if (event.target === text || event.target.name?.startsWith('design_')) updatePreview();
  });
  designer.closest('form').addEventListener('submit', event => {
    if (text.value.length <= text.maxLength) return;
    event.preventDefault();
    text.closest('details').open = true;
    text.focus();
  });
  editor.hidden = false;
  renderRows();
});
