(() => {
  const get = id => document.getElementById(id);
  const popup = get('pos-popup');
  const shortcuts = popup?.querySelector('.pos-till-shortcuts');
  if (!shortcuts) return;

  const dialogs = {history: get('pos-history'), waivers: get('pos-waiver-panel')};
  const waiverShortcut = shortcuts.querySelector('[data-pos-shortcut="waivers"]');
  const targets = {
    items: get('pos-library-title'),
    waivers: get('pos-query'),
    basket: get('pos-basket-title'),
    payment: get('pos-payment-title'),
    history: get('pos-history-title')
  };
  const shortcutsVisible = () => shortcuts.getClientRects().length > 0;

  function selectShortcut(section) {
    shortcuts.querySelector('[aria-current]')?.removeAttribute('aria-current');
    shortcuts.querySelector(`[data-pos-shortcut="${section}"]`)?.setAttribute('aria-current', 'location');
  }

  function showSection(section, focus = true) {
    const target = targets[section];
    const dialog = dialogs[section];
    if (dialog) {
      if (!dialog.open) dialog.showModal();
      target.focus({preventScroll: true});
      return;
    }
    selectShortcut(section);
    popup.querySelectorAll('.pos-header-menu[open]').forEach(menu => { menu.open = false; });
    target.scrollIntoView({block: 'start', inline: 'nearest'});
    if (focus) {
      const payment = section === 'payment' && popup.querySelector('.pos-payment-actions button:not([hidden]):not(:disabled)');
      (payment || target).focus({preventScroll: true});
    }
  }

  for (const dialog of Object.values(dialogs)) {
    dialog.querySelector('[data-pos-section-close]').addEventListener('click', () => dialog.close());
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
  document.addEventListener('pos-waivers-open', () => showSection('waivers'));
  document.addEventListener('pos-basket-updated', event => {
    const linked = Boolean(event.detail.waiver);
    waiverShortcut.classList.toggle('pos-customer-linked', linked);
    waiverShortcut.setAttribute('aria-label', linked ? 'Waivers, waiver linked' : 'Waivers');
  });

  function openLinkedDialog() {
    const match = Object.entries(dialogs).find(([, dialog]) => '#' + dialog.id === location.hash);
    if (match && shortcutsVisible()) showSection(match[0]);
  }
  selectShortcut('items');
  openLinkedDialog();
  const requested = Object.entries(dialogs).find(([, dialog]) => dialog.dataset.reopen === 'yes');
  if (requested && !location.hash && shortcutsVisible()) showSection(requested[0]);
  window.addEventListener('hashchange', openLinkedDialog);
})();
