document.querySelectorAll('[data-party-designer]').forEach((designer) => {
  const sheet = designer.querySelector('.party-sheet');
  const field = (name) => designer.querySelector(`[name="${name}"]`);
  const updatePreview = () => {
    for (const key of ['title', 'subtitle', 'footer']) {
      sheet.querySelector(`[data-sheet-${key}]`).textContent = field(`design_${key}`).value;
    }
    for (const key of ['layout', 'font', 'columns', 'paper']) {
      sheet.dataset[key] = field(`design_${key}`).value;
    }
    sheet.style.setProperty('--party-accent', field('design_accent').value);
    const items = field('checklist').value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
    sheet.querySelector('[data-sheet-items]').replaceChildren(...items.map((item) => {
      const row = document.createElement('li');
      const box = document.createElement('span');
      box.className = 'party-sheet-box';
      box.setAttribute('aria-hidden', 'true');
      const label = document.createElement('span');
      label.textContent = item;
      row.append(box, label);
      return row;
    }));
  };
  designer.addEventListener('input', updatePreview);
});
