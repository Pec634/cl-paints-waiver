(() => {
  const form = document.getElementById('pos-extra-time');
  if (!form) return;
  const booking = form.elements.booking_day;
  const duration = form.elements.duration;
  const output = document.getElementById('pos-extra-time-finish');

  function updateFinish() {
    const finish = booking.selectedOptions[0]?.dataset.finish;
    if (!finish) {
      output.textContent = '';
      return;
    }
    const [hour, minute] = finish.split(':').map(Number);
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
    }).formatToParts(new Date());
    const now = Number(parts.find(part => part.type === 'hour').value) * 60
      + Number(parts.find(part => part.type === 'minute').value);
    const end = Math.max(hour * 60 + minute, now + 1) + Number(duration.value.split(':')[0]);
    if (end >= 24 * 60) {
      output.textContent = 'This extension would finish after midnight.';
      return;
    }
    const hhmm = [Math.floor(end / 60), end % 60].map(value => String(value).padStart(2, '0')).join(':');
    output.textContent = `Estimated finish ${hhmm}. The exact finish is confirmed after payment.`;
  }
  form.addEventListener('change', updateFinish);
  updateFinish();
})();
