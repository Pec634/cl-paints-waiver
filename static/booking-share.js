(() => {
  document.querySelectorAll('[data-booking-copy]').forEach(button => {
    const field = document.getElementById(button.dataset.bookingCopy);
    const status = document.getElementById(button.dataset.copyStatus);
    button.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(field.value);
        status.textContent = button.dataset.copyMessage;
      } catch {
        field.focus();
        field.select();
        status.textContent = 'Link selected. Copy it using your device’s copy command.';
      }
    });
  });
})();
