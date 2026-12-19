(() => {
    const paths = ['/admin/bookings', '/admin/calendar'];
    const current = new URL(location.href);
    const list = document.querySelector('.calendar-booking-list');
    const grid = document.querySelector('[data-calendar-stream]');
    const key = path => 'cl-paints-bookings-view:' + path;
    const read = path => {
        try { return JSON.parse(sessionStorage.getItem(key(path))); } catch (_) { return null; }
    };

    if (paths.includes(current.pathname)) {
        const saved = read(current.pathname);
        if (!current.hash && saved?.search === current.search) {
            requestAnimationFrame(() => {
                window.scrollTo(0, saved.scroll);
                if (list) list.scrollTop = saved.listScroll;
                if (grid) grid.scrollTop = saved.gridScroll;
            });
        }
        window.addEventListener('pagehide', () => {
            try {
                sessionStorage.setItem(key(current.pathname), JSON.stringify({
                    search: current.search, scroll: window.scrollY,
                    listScroll: list?.scrollTop || 0, gridScroll: grid?.scrollTop || 0,
                }));
            } catch (_) {}
        });
    }

    document.querySelectorAll('[data-bookings-switch]:not([aria-current])').forEach(link => {
        const destination = new URL(link.href);
        const explicit = new URLSearchParams(destination.search);
        const saved = read(destination.pathname);
        destination.search = saved?.search || '';
        explicit.forEach((value, name) => {
            if (destination.searchParams.get(name) !== value) destination.searchParams.set(name, value);
        });
        if (paths.includes(current.pathname)) {
            const calendar = destination.pathname === '/admin/calendar';
            const query = current.searchParams.get('q') || '';
            const oldQuery = destination.searchParams.get('q') || '';
            if (query && query !== oldQuery) {
                destination.searchParams.set('q', query);
                destination.searchParams.delete(calendar ? 'search_page' : 'page');
            }
        }
        link.href = destination.href;
    });
})();
