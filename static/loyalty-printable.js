(() => {
  const controls = document.getElementById('sign-controls');
  const sign = document.getElementById('loyalty-sign');
  const status = document.getElementById('editor-status');
  const workspaceStatus = document.querySelector('[data-workspace-status]');
  const markUnsaved = () => { workspaceStatus.textContent = 'Unsaved design changes'; };
  const print = document.getElementById('print-sign');
  const editor = document.querySelector('[data-sign-editor]') || document.body;
  const key = `cl-${editor.dataset.signKind || 'loyalty'}-sign-v1-${editor.dataset.eventId}`;
  const fields = ['heading', 'reward', 'instructions', 'footer', 'paper', 'orientation', 'theme', 'headingSize', 'qrSize', 'logo'];
  const choices = {paper: ['A4', 'A5'], orientation: ['portrait', 'landscape'], theme: ['simple', 'brand'], headingSize: ['small', 'medium', 'large'], qrSize: ['small', 'medium', 'large']};
  const board = sign.querySelector('[data-sign-qr-board]');
  const layout = board ? qrLayout(board) : null;
  const images = [...sign.querySelectorAll('#sign-qr, .sign-qr-image')];
  if (layout) {
    fields.push('qrLayout');
    choices.qrLayout = ['grid', 'brick'];
  }

  function connectCanvasSetting(element, field) {
    if (!element) return;
    const input = controls.elements[field];
    const select = () => {
      const group = input.closest('.printable-setting-group');
      if (group) group.open = true;
      sign.querySelector('[aria-pressed="true"][data-edit-printable]')?.setAttribute('aria-pressed', 'false');
      element.setAttribute('aria-pressed', 'true');
      input.focus();
    };
    element.dataset.editPrintable = '';
    element.setAttribute('role', 'button');
    element.setAttribute('aria-label', `Edit ${input.labels[0].firstChild.textContent.trim()}`);
    element.setAttribute('aria-pressed', 'false');
    element.tabIndex = 0;
    element.addEventListener('click', select);
    element.addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      select();
    });
  }

  sign.querySelectorAll('[data-sign-text]').forEach(element => connectCanvasSetting(element, element.dataset.signText));
  if (!layout) connectCanvasSetting(sign.querySelector('#sign-qr'), 'qrSize');

  function updateReadiness() {
    const visible = layout ? images.filter(image => board.contains(image)) : images;
    const failed = visible.some(image => image.complete && !image.naturalWidth);
    const loading = visible.some(image => !image.complete);
    print.disabled = !visible.length || failed || loading;
    if (failed) {
      status.textContent = layout ? 'A selected QR code could not load. Reload the editor or remove that code before printing.'
        : 'The event QR code could not load. Reload this page before printing.';
    } else {
      status.textContent = !visible.length ? 'Select at least one QR code to print.'
        : loading ? 'Loading QR codes…'
        : 'Ready to print. Choose Save as PDF in the print window to download.';
    }
  }

  function update() {
    sign.querySelectorAll('[data-sign-text]').forEach(node => {
      node.textContent = controls.elements[node.dataset.signText].value;
    });
    for (const name of Object.keys(choices)) sign.dataset[name] = controls.elements[name].value;
    document.getElementById('sign-logo').hidden = !controls.elements.logo.checked;
    document.getElementById('print-page-size').textContent = `@page{size:${controls.elements.paper.value} ${controls.elements.orientation.value};margin:0}`;
  }

  function qrLayout(board) {
    const slots = [...board.querySelectorAll('[data-sign-qr-slot]')];
    const buttons = slots.map(slot => slot.querySelector('button'));
    const reserve = sign.querySelector('[data-sign-qr-reserve]');
    const tiles = new Map([...sign.querySelectorAll('[data-sign-qr-code]')].map(tile => [tile.dataset.signQrCode, tile]));
    const labels = new Map([...tiles].map(([code, tile]) => [code, tile.querySelector('figcaption').textContent]));
    const toggles = [...controls.querySelectorAll('[data-sign-qr-choice]')];
    const addAll = controls.querySelector('#sign-add-all');
    const feedback = controls.querySelector('#sign-qr-placement-status');
    const defaults = slots.map(slot => slot.querySelector('[data-sign-qr-code]')?.dataset.signQrCode || null);
    const insertionOrder = [1, 0, 2, 4, 3, 5];
    let positions = [...defaults];
    let selected = -1;
    let dragged = -1;
    let dropTarget;

    const positionLabel = index => `row ${Math.floor(index / 3) + 1}, column ${index % 3 + 1}`;
    function updateSlots() {
      for (const [code, tile] of tiles) {
        const index = positions.indexOf(code);
        const destination = index < 0 ? reserve : slots[index];
        if (tile.parentElement !== destination) destination.prepend(tile);
        const image = tile.querySelector('img[data-src]');
        if (index >= 0 && image) {
          image.src = image.dataset.src;
          delete image.dataset.src;
        }
      }
      for (const [index, button] of buttons.entries()) {
        const code = positions[index];
        slots[index].toggleAttribute('data-occupied', Boolean(code));
        button.draggable = Boolean(code);
        button.setAttribute('aria-pressed', String(selected === index));
        button.setAttribute('aria-label', `${labels.get(code) || 'Empty slot'}, ${positionLabel(index)}`);
      }
      for (const toggle of toggles) toggle.checked = positions.includes(toggle.value);
      addAll.disabled = toggles.every(toggle => toggle.checked);
    }

    function add(code) {
      const index = insertionOrder.find(slot => !positions[slot]);
      if (index !== undefined && !positions.includes(code)) positions[index] = code;
    }

    function move(from, to) {
      if (from === to || !positions[from]) return;
      const code = positions[from];
      [positions[from], positions[to]] = [positions[to], code];
      selected = -1;
      updateSlots();
      feedback.textContent = `${labels.get(code)} moved to ${positionLabel(to)}.`;
      markUnsaved();
      buttons[to].focus({preventScroll: true});
    }

    function highlight(target) {
      dropTarget?.removeAttribute('data-drop-target');
      dropTarget = target;
      dropTarget?.setAttribute('data-drop-target', '');
    }

    for (const [index, button] of buttons.entries()) {
      button.addEventListener('click', () => {
        if (selected !== -1 && selected !== index) {
          move(selected, index);
          return;
        }
        selected = positions[index] && selected !== index ? index : -1;
        updateSlots();
        feedback.textContent = selected !== -1 ? `${labels.get(positions[index])} selected. Choose a destination slot.`
          : positions[index] ? '' : 'Select a QR code, then choose this slot.';
      });
      button.addEventListener('dragstart', event => {
        if (!positions[index]) return;
        dragged = index;
        selected = -1;
        updateSlots();
        event.dataTransfer.setData('text/plain', positions[index]);
        event.dataTransfer.effectAllowed = 'move';
      });
      button.addEventListener('dragover', event => {
        if (dragged === -1 || dragged === index) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        highlight(slots[index]);
      });
      button.addEventListener('drop', event => {
        if (dragged === -1) return;
        event.preventDefault();
        move(dragged, index);
        dragged = -1;
        highlight();
      });
      button.addEventListener('dragend', () => {
        dragged = -1;
        highlight();
      });
    }
    board.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        selected = -1;
        updateSlots();
        feedback.textContent = '';
      }
    });
    for (const toggle of toggles) {
      toggle.addEventListener('change', () => {
        if (toggle.checked) add(toggle.value);
        else positions[positions.indexOf(toggle.value)] = null;
        selected = -1;
        updateSlots();
        feedback.textContent = '';
        updateReadiness();
      });
    }
    addAll.addEventListener('click', () => {
      for (const code of tiles.keys()) add(code);
      selected = -1;
      updateSlots();
      feedback.textContent = 'All available QR codes added.';
      markUnsaved();
      updateReadiness();
    });

    return {
      save: () => [...positions],
      restore(saved) {
        const used = new Set();
        positions = Array.isArray(saved) && saved.length === slots.length ? saved.map(code => {
          if (!tiles.has(code) || used.has(code)) return null;
          used.add(code);
          return code;
        }) : [...defaults];
        selected = -1;
        updateSlots();
        feedback.textContent = '';
      },
    };
  }

  for (const image of images) {
    image.addEventListener('load', updateReadiness);
    image.addEventListener('error', updateReadiness);
  }
  let saved;
  try {
    saved = JSON.parse(localStorage.getItem(key) || 'null');
    if (saved && typeof saved === 'object') {
      for (const name of fields) {
        const field = controls.elements[name];
        if (name === 'logo') field.checked = saved[name] === true;
        else if (choices[name]) {
          if (choices[name].includes(saved[name])) field.value = saved[name];
        } else if (typeof saved[name] === 'string') {
          field.value = field.maxLength < 0 ? saved[name] : saved[name].slice(0, field.maxLength);
        }
      }
    }
  } catch (_) { /* Editing and printing remain available. */ }
  layout?.restore(saved?.qrSlots);
  if (saved && typeof saved === 'object') workspaceStatus.textContent = 'Saved on this device';
  controls.addEventListener('submit', event => event.preventDefault());
  controls.addEventListener('input', () => { update(); markUnsaved(); });
  controls.addEventListener('change', () => { update(); markUnsaved(); });
  document.getElementById('save-sign').addEventListener('click', () => {
    const design = {};
    for (const name of fields) design[name] = name === 'logo' ? controls.elements[name].checked : controls.elements[name].value;
    if (layout) design.qrSlots = layout.save();
    try {
      localStorage.setItem(key, JSON.stringify(design));
      workspaceStatus.textContent = 'Saved on this device';
      status.textContent = 'Design saved for this event on this device.';
    } catch (_) {
      workspaceStatus.textContent = 'Design could not be saved';
      status.textContent = 'Could not save on this device. You can still print or save as PDF.';
    }
  });
  document.getElementById('reset-sign').addEventListener('click', () => {
    controls.reset();
    layout?.restore();
    update();
    updateReadiness();
    try { localStorage.removeItem(key); } catch (_) { /* Editing and printing remain available. */ }
    workspaceStatus.textContent = 'Default design restored';
    if (!print.disabled) status.textContent = 'Default design restored.';
  });
  print.addEventListener('click', () => { if (!print.disabled) window.print(); });
  update();
  updateReadiness();
})();
