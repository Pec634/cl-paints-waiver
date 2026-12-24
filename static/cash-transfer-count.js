document.querySelectorAll('[data-counted-transfer]').forEach(form => {
  const fields = [...form.querySelectorAll('[data-transfer-pence]')];
  const output = form.querySelector('[data-transfer-total]');
  const currency = new Intl.NumberFormat('en-GB', {style: 'currency', currency: 'GBP'});
  const update = () => {
    const pence = fields.reduce((total, field) => total + Number(field.value) * Number(field.dataset.transferPence), 0);
    output.textContent = fields.every(field => field.validity.valid) ? currency.format(pence / 100) : 'Check quantities';
  };
  form.addEventListener('input', update);
  update();
});
