(() => {
    const dialog = document.querySelector('.income-detail-dialog');
    if (!dialog || typeof dialog.showModal !== 'function') return;
    const title = dialog.querySelector('h2');
    const frame = dialog.querySelector('[data-income-detail-frame]');
    let opener;

    for (const link of document.querySelectorAll('[data-income-detail]')) {
        link.setAttribute('aria-haspopup', 'dialog');
        link.addEventListener('click', event => {
            if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey
                || event.shiftKey || event.altKey || link.origin !== location.origin) return;
            event.preventDefault();
            opener = link;
            title.textContent = link.dataset.incomeDetail;
            frame.title = title.textContent;
            const source = new URL(link.href);
            source.searchParams.set('income_detail', '1');
            frame.src = source.href;
            dialog.showModal();
        });
    }

    frame.addEventListener('load', () => {
        const content = frame.contentDocument;
        if (!dialog.open || !content || content.URL === 'about:blank') return;
        content.documentElement.classList.add('income-detail-embedded');
        for (const link of content.querySelectorAll('a[href]')) {
            link.removeAttribute('href');
            link.removeAttribute('tabindex');
        }
        const activeUrl = new URL(content.URL);
        const anchor = content.getElementById(activeUrl.hash.slice(1));
        if (anchor) requestAnimationFrame(() => anchor.scrollIntoView());
        content.addEventListener('keydown', event => {
            if (event.key === 'Escape' && !event.defaultPrevented) {
                dialog.close();
            }
        });
    });

    dialog.addEventListener('close', () => {
        if (dialog.open) return;
        frame.removeAttribute('src');
        opener?.focus({preventScroll: true});
    });
})();
