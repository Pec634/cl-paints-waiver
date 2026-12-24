const floatFigures = document.getElementById('float-movement-figures');
if (floatFigures) {
  const feedback = document.getElementById('float-movement-feedback');
  let saving = false;

  floatFigures.addEventListener('change', event => {
    const moved = event.target;
    const form = moved.form;
    if (moved.name !== 'moved' || !form?.hasAttribute('data-float-confirm') || !moved.checked) return;
    if (form.reportValidity()) form.requestSubmit();
    else moved.checked = false;
  });

  floatFigures.addEventListener('submit', async event => {
    const form = event.target;
    if (event.defaultPrevented || !form.hasAttribute('data-float-confirm')) return;
    event.preventDefault();
    if (saving) {
      form.elements.moved.checked = false;
      return;
    }
    saving = true;
    const body = new FormData(form);
    const moved = form.elements.moved;
    moved.disabled = true;
    floatFigures.setAttribute('aria-busy', 'true');
    feedback.textContent = 'Saving movement…';
    try {
      const response = await fetch(form.getAttribute('action'), {method: 'POST', body, credentials: 'same-origin', cache: 'no-store'});
      if (!response.ok) throw new Error('Could not verify the movement. Review the latest cash history before trying again.');
      const next = new DOMParser().parseFromString(await response.text(), 'text/html');
      const nextFigures = next.getElementById(floatFigures.id);
      if (!nextFigures) throw new Error('Could not verify the movement. Check your sign-in and review cash history.');

      const error = next.querySelector('#portal-main > .booking-admin-error');
      const focusInsideForm = form.contains(document.activeElement);
      const scroll = window.scrollY;
      for (const draft of floatFigures.querySelectorAll('[data-float-confirm]')) {
        if (draft === form || draft.elements.quantity.value === draft.elements.quantity.defaultValue) continue;
        const updated = next.getElementById(draft.id);
        if (updated?.matches('form') && updated.elements.counted.value === draft.elements.counted.value &&
            updated.elements.target.value === draft.elements.target.value) {
          updated.elements.quantity.value = draft.elements.quantity.value;
        }
      }
      for (const id of ['cash-balances', 'money-history']) {
        const current = document.getElementById(id);
        const replacement = next.getElementById(id);
        if (current && replacement && (id !== 'money-history' || !/[?&](start|end|page)=/.test(location.search))) {
          current.replaceWith(replacement);
        }
      }
      const transferVersion = next.querySelector('#cash-transfer input[name=version]');
      if (transferVersion) {
        const token = transferVersion.form.elements.movement_token.value;
        for (const input of document.querySelectorAll('input[name=movement_token]')) input.value = token;
        for (const selector of ['#cash-transfer', '#counted-transfer']) {
          const transfer = document.querySelector(`${selector} input[name=version]`);
          if (transfer) transfer.value = transferVersion.value;
        }
      }
      floatFigures.replaceChildren(...nextFigures.childNodes);
      feedback.textContent = error?.textContent || 'Movement saved.';
      if (focusInsideForm) {
        const updated = document.getElementById(form.id);
        if (updated instanceof HTMLFormElement) updated.elements.quantity.focus({preventScroll: true});
        else {
          feedback.tabIndex = -1;
          feedback.focus({preventScroll: true});
        }
      }
      window.scrollTo({top: scroll, behavior: 'instant'});
    } catch (error) {
      moved.checked = false;
      feedback.textContent = error instanceof TypeError
        ? 'Could not verify the movement. Review cash history before trying again.' : error.message;
    } finally {
      moved.disabled = false;
      floatFigures.removeAttribute('aria-busy');
      saving = false;
    }
  });
}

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
