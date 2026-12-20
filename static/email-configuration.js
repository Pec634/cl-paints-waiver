// Open the chosen settings section from its shortcut or a direct link.
(() => {
    const openTarget = () => {
        const item = document.getElementById(location.hash.slice(1));
        if (item?.matches('details.email-config-details')) item.open = true;
    };
    openTarget();
    window.addEventListener('hashchange', openTarget);
    document.addEventListener('invalid', (event) => {
        let group = event.target.closest('details');
        while (group?.matches('.email-config-details, .email-reply-topic')) {
            group.open = true;
            group = group.parentElement?.closest('details');
        }
    }, true);
})();
