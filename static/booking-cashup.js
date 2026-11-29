(() => {
  const form = document.querySelector('[data-cashup-form]');
  const preview = document.querySelector('[data-cashup-preview]');
  if (!form) return;
  const feedback = document.createElement('p');
  feedback.className = 'booking-admin-error sheet-wide';
  feedback.setAttribute('role', 'alert');
  feedback.setAttribute('tabindex', '-1');
  feedback.hidden = true;
  form.querySelector('[data-cashup-checks]').prepend(feedback);
  // Report validation beside the save action, including fields out of view.
  // Keep the normal POST and its submitter so the server receives action=open.
  form.noValidate = true;
  form.addEventListener('submit', event => {
    const checking = ['open', 'close', 'correct'].includes(event.submitter?.value);
    for (const name of ['till_checked', 'safe_checked']) {
      form.elements.namedItem(name).required = checking;
    }
    const invalid = [...form.elements].filter(field => field.willValidate && !field.validity.valid);
    if (!invalid.length) { feedback.hidden = true; return; }
    event.preventDefault();
    const names = invalid.map(field => {
      const label = field.labels?.[0];
      return label ? label.textContent.trim().replace(/\s+/g, ' ') : field.name;
    });
    feedback.textContent = 'Before saving, check ' + names.join('; ') + '. ' + invalid[0].validationMessage;
    feedback.hidden = false;
    for (const field of invalid) {
      for (let ancestor = field.parentElement; ancestor !== form; ancestor = ancestor.parentElement) {
        if (ancestor.tagName === 'DETAILS') ancestor.open = true;
      }
    }
    feedback.scrollIntoView({block: 'center'});
    feedback.focus({preventScroll: true});
  });
  if (!preview) return;
  const opening = form.querySelector('[data-saved-opening]').dataset;
  const openingTill = Math.round(Number(opening.till) * 100);
  const openingSafe = Math.round(Number(opening.safe) * 100);
  const currency = new Intl.NumberFormat('en-GB', {style: 'currency', currency: 'GBP'});
  const message = preview.querySelector('[data-cashup-message]');
  const outputs = form.querySelectorAll('[data-cashup-value]');
  const amount = name => {
    const input = form.elements.namedItem(name);
    const match = /^(\d+)(?:\.(\d{0,2}))?$/.exec(input?.value || '');
    if (!match || !input.checkValidity()) throw new Error('Check the amounts');
    return Number(match[1]) * 100 + Number((match[2] || '').padEnd(2, '0'));
  };
  const update = () => {
    try {
      const netCash = amount('cash_sales') - amount('cash_refunds') + Number(form.dataset.posCash || 0) - Number(form.dataset.posCashRefunds || 0);
      const net = netCash + amount('card_sales') - amount('card_refunds') + Number(form.dataset.posCard || 0) - Number(form.dataset.posCardRefunds || 0);
      const shared = amount('share_till') + amount('share_safe') + amount('share_bank');
      const shareDue = Math.round(Math.max(0, net) * amount('share_percent') / 10000);
      const till = openingTill + netCash - Number(form.dataset.posOpening || 0) + amount('safe_to_till') - amount('till_to_safe') - amount('share_till') + amount('till_other_in') - amount('till_other_out') + Number(form.dataset.invoiceTill || 0);
      const safe = openingSafe + amount('till_to_safe') - amount('safe_to_till') - amount('share_safe') + amount('safe_other_in') - amount('safe_other_out') + Number(form.dataset.invoiceSafe || 0);
      const countedTill = amount('closing_till'), countedSafe = amount('closing_safe');
      const values = {net, shared, share_due: shareDue, share_remaining: shareDue - shared,
        retained: net - shared, expected_till: till, expected_safe: safe,
        counted_till: countedTill, counted_safe: countedSafe, till_variance: countedTill - till, safe_variance: countedSafe - safe};
      outputs.forEach(output => {
        const key = output.dataset.cashupValue;
        const value = values[key];
        const difference = key.endsWith('_variance') && value !== 0;
        output.textContent = difference
          ? currency.format(Math.abs(value) / 100) + (value < 0 ? ' short' : ' over')
          : currency.format(value / 100);
        output.classList.toggle('cashup-variance', difference);
      });
      const summary = values.till_variance || values.safe_variance
        ? 'Explain any remaining difference in the notes before completing the cash-up.'
        : 'The entered counts match the expected balances.';
      if (message.textContent !== summary) message.textContent = summary;
    } catch {
      outputs.forEach(output => {
        output.textContent = '\u2014';
        output.classList.remove('cashup-variance');
      });
      message.textContent = 'Enter valid amounts to compare the till and safe balances.';
    }
  };
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  update();
})();
