(() => {
  const dialog = document.getElementById('booking-confirmation-documents');
  if (!dialog || typeof dialog.showModal !== 'function') return;

  const picker = dialog.querySelector('form');
  const insurance = picker.querySelector('input[value="insurance"]');
  const filename = dialog.querySelector('[data-insurance-filename]');
  const confirmButton = dialog.querySelector('[data-confirm-with-documents]');
  let pending;

  function updateConfirmLabel() {
    confirmButton.textContent = picker.querySelector('input:checked')
      ? 'Confirm and publish selected documents'
      : 'Confirm without publishing a pack';
  }

  document.addEventListener('submit', (event) => {
    const button = event.submitter;
    if (!button?.hasAttribute('data-booking-confirmation') || button === pending?.resuming) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    pending = { form: event.target, button };
    picker.reset();
    const insuranceFilename = button.dataset.insuranceFilename;
    insurance.disabled = !insuranceFilename;
    filename.textContent = insuranceFilename ? `· ${insuranceFilename}` : '· No document uploaded';
    updateConfirmLabel();
    dialog.showModal();
  }, true);

  picker.addEventListener('change', updateConfirmLabel);
  dialog.querySelector('[data-cancel-confirmation]').addEventListener('click', () => dialog.close());
  picker.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!pending) return;
    const { form, button } = pending;
    const selected = new FormData(picker).getAll('item');
    const fields = [];
    for (const [name, value] of [['select_event_pack', 'yes'], ...selected.map(item => ['event_pack_item', item])]) {
      const field = document.createElement('input');
      field.type = 'hidden';
      field.name = name;
      field.value = value;
      form.append(field);
      fields.push(field);
    }
    if (!form.elements.namedItem('csrf_token')) {
      const field = document.createElement('input');
      field.type = 'hidden';
      field.name = 'csrf_token';
      field.value = dialog.dataset.csrf;
      form.append(field);
      fields.push(field);
    }
    pending.resuming = button;
    dialog.close();
    form.requestSubmit(button);
    fields.forEach(field => field.remove());
    pending = undefined;
  });
})();
