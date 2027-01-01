(() => {
    const root = document.querySelector('[data-pack-workspace]');
    if (!root) return;
    const tablist = root.querySelector('[role="tablist"]');
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    const panels = new Map(Array.from(root.querySelectorAll('[data-pack-view]'), panel => [panel.id, panel]));
    function show(tab, moveFocus = false) {
        const id = tab.getAttribute('aria-controls');
        if (!panels.has(id)) return;
        for (const button of tabs) {
            const selected = button === tab;
            button.setAttribute('aria-selected', String(selected));
            button.tabIndex = selected ? 0 : -1;
        }
        for (const [key, panel] of panels) panel.hidden = key !== id;
        if (moveFocus) tab.focus({preventScroll:true});
    }
    tabs.forEach((tab, i) => {
        tab.addEventListener('click', () => show(tab));
        tab.addEventListener('keydown', event => {
            const index = {ArrowLeft:(i+tabs.length-1)%tabs.length,ArrowRight:(i+1)%tabs.length,Home:0,End:tabs.length-1}[event.key];
            if (index === undefined) return;
            event.preventDefault();
            show(tabs[index], true);
        });
    });
    const initial = tabs.find(tab => tab.getAttribute('aria-controls') === root.dataset.initialTab) || tabs[0];
    show(initial);
    tablist.hidden = false;
})();
