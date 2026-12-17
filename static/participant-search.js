(() => {
    const form = document.getElementById('participantSearchForm');
    const input = document.getElementById('participantSearch');
    const message = document.getElementById('participantSearchStatus');
    const records = document.getElementById('participantFolders');
    let displayedQuery = input.value.trim();
    let timer;
    let activeRequest;

    async function search(query) {
        const pageUrl = new URL(form.action);
        if (query) pageUrl.searchParams.set('q', query);
        const fragmentUrl = new URL(pageUrl);
        fragmentUrl.searchParams.set('fragment', 'records');
        const controller = new AbortController();
        activeRequest = controller;
        records.setAttribute('aria-busy', 'true');
        try {
            const response = await fetch(fragmentUrl, {cache: 'no-store', signal: controller.signal});
            if (!response.ok || response.redirected) throw new Error('Unable to load records');
            const page = new DOMParser().parseFromString(await response.text(), 'text/html');
            if (controller.signal.aborted || input.value.trim() !== query) return;
            records.replaceChildren(...page.body.childNodes);
            displayedQuery = query;
            history.replaceState(history.state, '', pageUrl);
            document.dispatchEvent(new Event('participant-records-refreshed'));
        } catch (_) {
            if (!controller.signal.aborted) {
                message.textContent = 'Could not load results. Use Search to try again.';
                message.hidden = false;
            }
        } finally {
            if (activeRequest === controller) {
                activeRequest = null;
                records.removeAttribute('aria-busy');
            }
        }
    }

    input.addEventListener('input', () => {
        clearTimeout(timer);
        activeRequest?.abort();
        message.hidden = true;
        const query = input.value.trim();
        if (query !== displayedQuery) timer = setTimeout(() => search(query), 300);
    });
})();
