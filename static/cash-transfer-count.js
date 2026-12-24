document.querySelectorAll('[data-float-confirm]').forEach(form => {
  const moved = form.elements.moved;
  moved.addEventListener('change', () => {
    if (!moved.checked) return;
    if (form.reportValidity()) form.requestSubmit();
    else moved.checked = false;
  });
});

document.querySelectorAll('[data-counted-transfer]').forEach(form => {
  const rows = [...form.querySelectorAll('[data-transfer-pence]')].map(quantity => ({
    quantity,
    moved: form.elements[`transferred_${quantity.dataset.transferPence}`],
    row: quantity.closest('.cash-transfer-row'),
  }));
  const direction = form.elements.source;
  const output = form.querySelector('[data-transfer-total]');
  const currency = new Intl.NumberFormat('en-GB', {style: 'currency', currency: 'GBP'});
  const update = () => {
    let pence = 0;
    for (const {quantity, moved, row} of rows) {
      moved.disabled = !quantity.validity.valid || Number(quantity.value) <= 0;
      if (moved.disabled) moved.checked = false;
      const confirmed = moved.checked ? Number(quantity.value) : 0;
      pence += confirmed * Number(quantity.dataset.transferPence);
      const remaining = row.querySelector('[data-transfer-remaining]');
      if (row.dataset.target === undefined || !direction.value) {
        row.removeAttribute('data-transfer-state');
        remaining.textContent = '';
        continue;
      }
      const change = direction.value === 'safe' ? confirmed : -confirmed;
      const difference = Number(row.dataset.target) - Number(row.dataset.counted) - change;
      row.dataset.transferState = difference === 0 && confirmed ? 'complete' : 'pending';
      remaining.textContent = difference === 0
        ? (confirmed ? 'Complete when saved' : 'Matches default')
        : `${Math.abs(difference)} left to move ${difference > 0 ? 'Safe to Till' : 'Till to Safe'}`;
    }
    output.textContent = currency.format(pence / 100);
  };
  direction.addEventListener('change', () => {
    for (const {moved} of rows) moved.checked = false;
    update();
  });
  form.addEventListener('input', update);
  update();
});
