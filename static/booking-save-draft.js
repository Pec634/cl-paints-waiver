(() => {
  const button = document.querySelector('[data-save-booking-draft]');
  if (!button) return;
  const form = button.form;
  const status = document.getElementById('booking-draft-status');
  const fieldNames = JSON.parse(button.dataset.fields);
  const submit = form.querySelector('.booking-submit');

  button.addEventListener('click', async () => {
    form.dispatchEvent(new Event('native-draft-collect'));
    const data = new FormData(form);
    const fields = Object.fromEntries(fieldNames.filter(name => data.has(name)).map(name => [name, data.get(name)]));
    fields.booking_extras = data.getAll('booking_extras');
    const wasDisabled = submit.disabled;
    submit.disabled = true;
    button.disabled = true;
    status.textContent = 'Saving draft…';
    try {
      const response = await fetch(button.dataset.saveBookingDraft, {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': data.get('csrf_token')},
        body: JSON.stringify({
          key: data.get('draft_key'), version: Number(data.get('draft_version')),
          fields, schedule: JSON.parse(data.get('event_schedule'))
        })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'The draft could not be saved.');
      form.elements.draft_version.value = result.version;
      history.replaceState(null, '', result.resume_url);
      status.textContent = `Draft saved ${result.saved_at}. Resume it any time from My bookings.`;
    } catch (error) {
      status.textContent = error instanceof SyntaxError ? 'The draft could not be saved. Please try again.' : error.message;
    } finally {
      button.disabled = false;
      submit.disabled = wasDisabled;
    }
  });
})();
