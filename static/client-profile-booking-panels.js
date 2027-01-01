(() => {
    const panels = Array.from(document.querySelectorAll('[data-client-booking-panel]'));
    if (!panels.length) return;

    function load(panel) {
        const holder = panel.querySelector('[data-client-booking-frame]');
        if (!holder || holder.querySelector('iframe')) return;
        const url = new URL(holder.dataset.src, window.location.origin);
        if (url.origin !== window.location.origin || !/^\/admin\/bookings\/\d+\/(activity|share|messages)$/.test(url.pathname)) return;
        const frame = document.createElement('iframe');
        frame.title = holder.dataset.title;
        // The existing same-origin workspace styling hides admin navigation
        // inside an embedded editor without changing the page or permissions.
        frame.setAttribute('data-workspace-editor', 'client-booking-tool');
        frame.setAttribute('referrerpolicy', 'no-referrer');
        let observer;
        function resize() {
            try {
                const doc = frame.contentDocument;
                const main = doc?.querySelector('main');
                if (!main || !panel.open) return;
                frame.style.height = Math.max(360, Math.min(1200, Math.ceil(main.scrollHeight + 16))) + 'px';
            } catch (_) { /* External navigation uses the fixed frame size. */ }
        }
        frame.addEventListener('load', () => {
            if (observer) observer.disconnect();
            try {
                const main = frame.contentDocument?.querySelector('main');
                if (main && typeof ResizeObserver === 'function') {
                    observer = new ResizeObserver(resize);
                    observer.observe(main);
                }
            } catch (_) {}
            resize();
        });
        frame.src = url.href;
        holder.append(frame);
        panel._clientBookingResize = resize;
    }

    for (const panel of panels) {
        panel.addEventListener('toggle', () => {
            if (!panel.open) return;
            for (const other of panels) if (other !== panel && other.open) other.open = false;
            load(panel);
            panel._clientBookingResize?.();
        });
        const close = panel.querySelector('[data-close-client-booking-panel]');
        close?.addEventListener('click', () => {
            panel.open = false;
            panel.querySelector('summary')?.focus({preventScroll:true});
        });
    }
})();
