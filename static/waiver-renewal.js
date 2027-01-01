(() => {
    const copy = document.getElementById('renewal-copy');
    const link = document.getElementById('renewal-link');
    if (!copy || !link) return;
    copy.addEventListener('click', async () => {
        const status = document.getElementById('renewal-copy-status');
        try {
            await navigator.clipboard.writeText(link.value);
            status.textContent = 'Renewal link copied.';
        } catch {
            link.focus(); link.select();
            status.textContent = 'Select and copy the link above.';
        }
    });
})();
