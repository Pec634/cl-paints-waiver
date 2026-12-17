document.addEventListener("DOMContentLoaded", () => {
    // Collapse the existing admin navigation on mobile; without JavaScript
    // the links remain visible. Desktop navigation is unaffected.
    document.querySelectorAll(".admin aside").forEach((sidebar, index) => {
        const navigation = sidebar.querySelector("nav");
        if (!navigation) return;

        navigation.id = navigation.id || `admin-navigation-${index}`;
        const menuButton = document.createElement("button");
        menuButton.type = "button";
        menuButton.className = "admin-menu-toggle";
        menuButton.setAttribute("aria-controls", navigation.id);
        menuButton.setAttribute("aria-expanded", "false");
        menuButton.innerHTML = '<span class="admin-menu-icon" aria-hidden="true"><span></span><span></span><span></span></span><span>Menu</span>';

        function setMenuOpen(open) {
            sidebar.classList.toggle("admin-menu-open", open);
            menuButton.setAttribute("aria-expanded", String(open));
        }

        menuButton.addEventListener("click", () => {
            setMenuOpen(!sidebar.classList.contains("admin-menu-open"));
        });
        sidebar.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && sidebar.classList.contains("admin-menu-open")) {
                setMenuOpen(false);
                menuButton.focus();
            }
        });

        sidebar.insertBefore(menuButton, navigation);
        sidebar.classList.add("admin-menu-ready");
        const shortcuts = document.createElement('nav');
        shortcuts.className = 'portal-mobile-shortcuts';
        shortcuts.setAttribute('aria-label', 'Quick navigation');
        [...navigation.querySelectorAll('a')].filter(link => ['/admin/dashboard', '/admin/bookings', '/admin/events'].includes(link.getAttribute('href'))).forEach(link => {
            const shortcut = link.cloneNode(true);
            if (shortcut.classList.contains('active')) shortcut.setAttribute('aria-current', 'page');
            shortcuts.append(shortcut);
        });
        sidebar.append(shortcuts);
        navigation.addEventListener('click', event => {
            if (event.target.closest('a')) setMenuOpen(false);
        });
        document.addEventListener('click', event => {
            if (!sidebar.contains(event.target)) setMenuOpen(false);
        });
        window.matchMedia('(max-width: 800px)').addEventListener('change', () => setMenuOpen(false));
    });
    // Dashboard links can point inside a collapsed booking row.
    const revealBooking = () => {
        const target = document.getElementById(location.hash.slice(1));
        if (target?.classList.contains('booking-row')) {
            const details = target.querySelector('details');
            if (details) details.open = true;
        }
    };
    revealBooking();
    window.addEventListener('hashchange', revealBooking);

});
