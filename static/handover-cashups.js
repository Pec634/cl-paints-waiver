(() => {
  const form = document.querySelector('[data-handover-form]');
  const section = form?.querySelector('[data-handover-cashups]');
  if (!section) return;

  const complete = form.querySelector('button[name="action"][value="complete"]');
  const statusText = section.querySelector('[data-cashup-status] strong');
  const refreshButton = section.querySelector('[data-refresh-cashup-status]');
  const message = section.querySelector('[data-cashup-refresh-message]');
  const phases = JSON.parse(section.dataset.phases);
  const frames = [...section.querySelectorAll('[data-cashup-frame]')];
  const dirtyFrames = new Set();
  const setPending = count => {
    if (complete) {
      complete.disabled = count > 0;
      complete.title = count ? 'Finish all event cash-ups first' : '';
    }
    if (!statusText) return;
    const text = count
      ? `${count} event cash-up${count === 1 ? '' : 's'} left to complete.`
      : 'All event cash-ups are complete.';
    if (statusText.textContent !== text) statusText.textContent = text;
  };
  setPending(Number(section.dataset.pending));

  let refreshing = false;
  let refreshQueued = false;
  const refresh = async () => {
    if (refreshing) {
      refreshQueued = true;
      return;
    }
    refreshing = true;
    refreshButton.disabled = true;
    refreshButton.textContent = 'Refreshing…';
    try {
      const url = new URL(location.href);
      url.searchParams.set('cashup_status', '1');
      url.searchParams.set('date', form.elements.handover_date.value);
      const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', headers: {Accept: 'application/json'}});
      if (!response.ok || !response.headers.get('Content-Type')?.includes('application/json')) throw new Error();
      const status = await response.json();
      for (const event of status.events) {
        const label = section.querySelector(`[data-booking="${event.booking_id}"][data-day="${event.day}"]`);
        if (!label || !phases[event.phase]) continue;
        const [text, action] = phases[event.phase];
        label.dataset.phase = event.phase;
        label.textContent = text;
        label.closest('summary').querySelector('[data-event-cashup-action]').textContent = action;
      }
      setPending(status.pending);
      message.hidden = true;
    } catch {
      message.textContent = 'Could not refresh cash-up status. Check your connection and sign-in, then try again.';
      message.hidden = false;
    } finally {
      refreshing = false;
      if (refreshQueued) {
        refreshQueued = false;
        refresh();
      } else {
        refreshButton.disabled = false;
        refreshButton.textContent = 'Refresh status';
      }
    }
  };
  refreshButton?.addEventListener('click', refresh);
  for (const frame of frames) {
    const details = frame.closest('[data-event-cashup]');
    details.addEventListener('toggle', () => {
      if (details.open && !frame.hasAttribute('src')) frame.src = frame.dataset.src;
    });
    frame.addEventListener('load', () => {
      if (frame.hasAttribute('src')) refresh();
    });
  }

  window.addEventListener('beforeunload', event => {
    if (!dirtyFrames.size) return;
    event.preventDefault();
    event.returnValue = '';
  });
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || event.data?.type !== 'handover-cashup') return;
    const frame = frames.find(frame => frame.contentWindow === event.source);
    if (!frame) return;
    if (event.data.dirty) dirtyFrames.add(frame);
    else dirtyFrames.delete(frame);
    const height = Number(event.data.height);
    if (Number.isFinite(height)) frame.style.height = Math.max(400, Math.min(height, 20000)) + 'px';
  });
})();
