(() => {
  const form = document.querySelector('[data-payment-schedule]');
  if (!form) return;
  if (location.hash === '#payment-tools') document.getElementById('payment-tools').open = true;
  const deposit = form.elements.namedItem('deposit');
  const depositDue = form.elements.namedItem('deposit_due');
  const mode = form.querySelector('[data-schedule-mode]');
  const depositFields = form.querySelector('[data-schedule-deposit]');
  const depositPreview = form.querySelector('[data-deposit-preview]');
  const depositAmount = form.querySelector('[data-deposit-amount]');
  const balanceAmount = form.querySelector('[data-balance-amount]');
  const balanceLabel = form.querySelector('[data-balance-label]');
  const total = Number(form.dataset.totalPence);
  const paid = Number(form.dataset.paidPence);
  const outstanding = Math.max(0, total - paid);
  const pounds = new Intl.NumberFormat('en-GB', {style: 'currency', currency: 'GBP'});

  function render() {
    const split = mode.value === 'deposit';
    depositFields.hidden = !split;
    deposit.disabled = depositDue.disabled = !split;
    deposit.min = split ? '0.01' : '0';
    depositPreview.hidden = !split;
    const valid = !split || deposit.validity.valid;
    const requested = split && valid ? Math.round(deposit.valueAsNumber * 100) : 0;
    const due = split ? Math.min(outstanding, Math.max(0, requested - paid)) : 0;
    depositAmount.textContent = valid ? pounds.format(due / 100) : 'Enter a valid deposit';
    balanceAmount.textContent = valid ? pounds.format((outstanding - due) / 100) : '—';
    balanceLabel.textContent = due > 0 ? 'Balance after deposit' : 'Remaining to pay';
  }

  mode.value = deposit.valueAsNumber > 0 ? 'deposit' : 'full';
  mode.disabled = total <= 0;
  form.querySelector('[data-schedule-choice]').hidden = false;
  mode.addEventListener('change', render);
  deposit.addEventListener('input', render);
  if (location.hash === '#payment-schedule') form.closest('details').open = true;
  render();
})();

(() => {
  const amount = document.getElementById('historical-extra-time-total');
  if (!amount) return;
  const blocks = document.getElementById('historical-extra-time-blocks');
  const down = document.getElementById('historical-extra-time-down');
  const up = document.getElementById('historical-extra-time-up');
  const rate = Number(blocks.form.elements.namedItem('extra_time_rate').value);
  const pounds = new Intl.NumberFormat('en-GB', {style: 'currency', currency: 'GBP'});
  function render() {
    const count = blocks.valueAsNumber;
    down.disabled = !blocks.validity.valid || count === 0;
    amount.textContent = blocks.validity.valid
      ? `${count * 15} minutes · ${pounds.format(rate * count)}`
      : 'Enter a whole number of blocks';
  }
  for (const [button, step] of [[down, -1], [up, 1]]) {
    button.hidden = false;
    button.addEventListener('click', () => {
      const count = blocks.validity.valid ? blocks.valueAsNumber : 0;
      blocks.value = Math.max(0, count + step);
      blocks.dispatchEvent(new Event('input', {bubbles: true}));
      if (button.disabled) blocks.focus();
    });
  }
  blocks.addEventListener('input', render);
  render();
})();
