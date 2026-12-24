document.querySelectorAll('[data-counted-transfer]').forEach(form => {
  const rows = [...form.querySelectorAll('[data-transfer-pence]')].map(quantity => ({
    quantity,
    moved: form.elements[`transferred_${quantity.dataset.transferPence}`],
  }));
  const output = form.querySelector('[data-transfer-total]');
  const currency = new Intl.NumberFormat('en-GB', {style: 'currency', currency: 'GBP'});
  const update = () => {
    let pence = 0;
    for (const {quantity, moved} of rows) {
      moved.disabled = !quantity.validity.valid || Number(quantity.value) <= 0;
      if (moved.disabled) moved.checked = false;
      if (moved.checked) pence += Number(quantity.value) * Number(quantity.dataset.transferPence);
    }
    output.textContent = currency.format(pence / 100);
  };
  form.addEventListener('input', update);
  update();
});
