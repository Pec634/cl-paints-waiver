document.addEventListener('click', async event => {
    const button = event.target.closest('[data-waiver-action]');
    if (!button || button.disabled) return;

    const {waiverAction, waiverReference, waiverUrl, waiverReturn} = button.dataset;
    const token = button.closest('[data-waiver-csrf]')?.dataset.waiverCsrf;
    const confirmed = waiverAction === 'archive'
        ? window.confirm(`Archive waiver ${waiverReference}? The record will be available in Archived Waivers.`)
        : window.prompt(`Permanently delete waiver ${waiverReference} and its participants? Type DELETE to continue.`) === 'DELETE';
    if (!confirmed) return;

    button.disabled = true;
    try {
        const response = await fetch(waiverUrl, {
            method: 'POST',
            headers: {'Accept': 'application/json', 'X-CSRF-Token': token || ''}
        });
        const result = await response.json();
        if (!response.ok || !result.success) {
            window.alert(result.error || 'The waiver could not be updated.');
            return;
        }
        if (waiverReturn) window.location.assign(waiverReturn);
        else window.location.reload();
    } catch (_) {
        window.alert('The waiver could not be updated. Refresh the page and try again.');
    } finally {
        button.disabled = false;
    }
});
