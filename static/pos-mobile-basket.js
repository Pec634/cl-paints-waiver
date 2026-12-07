(() => {
  const get = id => document.getElementById(id);
  const popup = get('pos-popup');
  const shortcuts = popup?.querySelector('.pos-till-shortcuts');
  if (!shortcuts) return;

  const history = get('pos-history');
  const waiverFold = get('pos-waiver-fold');
  const waiverShortcut = shortcuts.querySelector('[data-pos-shortcut="waivers"]');
  const targets = {
    items: get('pos-library-title'),
    waivers: get('pos-query'),
    basket: get('pos-basket-title'),
    history: history.querySelector('summary')
  };
  const shortcutsVisible = () => shortcuts.getClientRects().length > 0;

  function showSection(section, focus = true) {
    const target = targets[section];
    if (section === 'history') history.open = true;
    if (section === 'waivers') waiverFold.open = true;
    popup.querySelectorAll('.pos-header-menu[open]').forEach(menu => { menu.open = false; });
    target.scrollIntoView({block: 'start', inline: 'nearest'});
    if (focus) target.focus({preventScroll: true});
  }

  shortcuts.addEventListener('click', event => {
    const link = event.target.closest('[data-pos-shortcut]');
    if (!link || event.button !== 0 || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    showSection(link.dataset.posShortcut);
  });
  document.addEventListener('pos-basket-open', () => {
    if (shortcutsVisible()) showSection('basket');
  });
  document.addEventListener('pos-basket-close', () => {
    if (shortcutsVisible()) showSection('items');
  });
  document.addEventListener('pos-basket-updated', event => {
    const linked = Boolean(event.detail.waiver);
    waiverShortcut.classList.toggle('pos-customer-linked', linked);
    waiverShortcut.setAttribute('aria-label', linked ? 'Waivers, waiver linked' : 'Waivers');
  });

  // Direct search results still open at the right section on a narrow till.
  if (!location.hash && !get('pos-cash-receipt')) {
    const searchSection = history.open ? 'history' : targets.waivers.value ? 'waivers' : null;
    if (searchSection && shortcutsVisible()) showSection(searchSection, false);
  }
})();
