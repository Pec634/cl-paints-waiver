(() => {
    const list = document.querySelector('[data-booking-detail-url]');
    if (!list) return;

    const actions = list.querySelector('.booking-actions-menu');
    if (actions) {
        document.addEventListener('click', event => {
            if (!actions.contains(event.target) || event.target.closest('.booking-actions-menu nav a')) actions.open = false;
        });
        actions.addEventListener('keydown', event => {
            if (event.key === 'Escape' && actions.open) {
                actions.open = false;
                actions.querySelector('summary').focus();
                event.stopPropagation();
            }
        });
    }

    function followBookingLink() {
        const match = /^#booking-(\d+)$/.exec(window.location.hash);
        if (!match) return;
        const detail = new URL(list.dataset.bookingDetailUrl, window.location.href);
        detail.pathname = detail.pathname.replace(/0$/, match[1]);
        window.location.replace(detail.href);
    }

    followBookingLink();
    window.addEventListener('hashchange', followBookingLink);
})();
