(() => {
  const form = document.querySelector('[data-email-history-search]');
  if (!form) return;

  const results = document.querySelector('[data-email-history-results]');
  const announcement = results.querySelector('[data-email-history-announcement]');
  const list = results.querySelector('[data-email-history-list]');
  const error = document.querySelector('[data-email-history-error]');
  let timer;
  let request;

  async function refresh(controller) {
    list.setAttribute('aria-busy', 'true');
    error.hidden = true;
    const url = new URL(form.action);
    for (const [name, value] of new FormData(form)) {
      if (value.trim()) url.searchParams.set(name, value.trim());
    }
    try {
      const response = await fetch(url, {
        headers: {'X-Email-History-Results': '1'},
        cache: 'no-store',
        signal: controller.signal,
      });
      if (!response.ok || response.redirected) throw new Error('Email history request failed');
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      if (controller.signal.aborted) return;
      const updated = page.querySelector('[data-email-history-results]');
      const updatedAnnouncement = updated?.querySelector('[data-email-history-announcement]');
      const updatedList = updated?.querySelector('[data-email-history-list]');
      if (!updatedAnnouncement || !updatedList) throw new Error('Email history results missing');

      window.history.replaceState(window.history.state, '', url);
      list.replaceChildren(...updatedList.childNodes);
      announcement.replaceChildren(...updatedAnnouncement.childNodes);
    } catch {
      if (controller.signal.aborted) return;
      error.hidden = false;
      error.textContent = 'Could not update email history. Select Apply filters to try again.';
    } finally {
      if (!controller.signal.aborted) list.removeAttribute('aria-busy');
    }
  }

  function queueSearch() {
    clearTimeout(timer);
    request?.abort();
    const controller = new AbortController();
    request = controller;
    timer = setTimeout(() => refresh(controller), 180);
  }

  for (const input of form.querySelectorAll('input[type="search"]')) {
    input.addEventListener('input', event => {
      if (!event.isComposing) queueSearch();
    });
    input.addEventListener('compositionend', queueSearch);
  }
  form.addEventListener('submit', () => {
    clearTimeout(timer);
    request?.abort();
  });
})();
