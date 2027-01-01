(() => {
  'use strict';
  const get = id => document.getElementById(id);
  let items = [], waiver = null;
  let removedLine = null, undoTimer;
  const clearUndo = () => { removedLine = null; clearTimeout(undoTimer); get('pos-undo-removal').hidden = true; };
  get('pos-undo-button').onclick = () => {
    if (!removedLine) return;
    const line = removedLine.item;
    const existing = items.find(item => item.name === line.name && item.pence === line.pence && item.product_id === line.product_id);
    if ((existing && existing.quantity + line.quantity > 999) || (!existing && items.length >= 50)) {
      get('pos-error').textContent = 'Cannot undo: the basket has reached its quantity or line limit.'; return;
    }
    if (existing) existing.quantity += line.quantity;
    else items.splice(Math.min(removedLine.index, items.length), 0, line);
    clearUndo(); render();
  };
  let connectionLost = !navigator.onLine, checkingConnection = false;
  const connection = get('pos-connection');
  const showConnection = (state, message) => { connection.dataset.state = state; connection.textContent = message; };
  async function checkConnection() {
    if (checkingConnection || document.hidden) return;
    if (!navigator.onLine) { connectionLost = true; showConnection('offline', 'Offline — reconnect before taking payment.'); return; }
    checkingConnection = true;
    const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 5000);
    try {
      const response = await fetch(connection.dataset.checkUrl, {credentials:'same-origin', cache:'no-store', signal:controller.signal, headers:{Accept:'application/json','X-Portal-Refresh':'1'}});
      if (!response.ok || response.redirected || (await response.json()).connected !== true) throw Error('Unavailable');
      connectionLost = false; showConnection('online', 'Connected to till server');
    } catch (_) { connectionLost = true; showConnection('offline', 'Till server unavailable — check your connection or sign in again before payment.'); }
    finally { checkingConnection = false; clearTimeout(timeout); }
  }
  window.addEventListener('offline', () => { connectionLost = true; showConnection('offline', 'Offline — reconnect before taking payment.'); });
  window.addEventListener('online', checkConnection);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) checkConnection(); });
  setTimeout(checkConnection, 1000);
  setInterval(checkConnection, 15000);
  const storageKey = 'clpaints-pos-draft';
  const newSaleToken = get('pos-checkout').elements.sale_token.value;
  const isRecovery = () => get('pos-checkout').elements.sale_token.value.startsWith('retry-');
  const receipt = get('pos-cash-receipt');
  try {
    if (receipt && receipt.dataset.completedReference === 'POS-' + sessionStorage.getItem('clpaints-pos-submitted')) {
      sessionStorage.removeItem(storageKey);
      sessionStorage.removeItem('clpaints-pos-submitted');
    }
  } catch (_) {}
  if (receipt) {
    const next = get('pos-next-sale');
    const confirmation = document.createElement('dialog');
    confirmation.className = 'pos-sale-confirmation';
    confirmation.setAttribute('aria-label', 'Sale confirmation');
    if (typeof confirmation.showModal === 'function') {
      receipt.before(confirmation);
      confirmation.append(receipt);
      confirmation.showModal();
    }
    const dismiss = () => {
      if (confirmation.open) confirmation.close();
      receipt.hidden = true;
      history.replaceState(history.state, '', next.href);
      document.dispatchEvent(new Event('pos-basket-close'));
    };
    const timer = setTimeout(dismiss, 30000);
    confirmation.addEventListener('cancel', event => {
      event.preventDefault();
      clearTimeout(timer);
      dismiss();
    });
    next.addEventListener('click', event => {
      event.preventDefault();
      clearTimeout(timer);
      dismiss();
    });
  }
  // Keep only the current tab's unfinished basket; never store consent records.
  try {
    const draft = JSON.parse(sessionStorage.getItem(storageKey) || 'null');
    if (draft && Array.isArray(draft.items)) items = draft.items.filter(item =>
      Number.isSafeInteger(item.product_id) && item.product_id > 0 &&
      typeof item.name === 'string' && Number.isInteger(item.quantity) && item.quantity > 0 &&
      Number.isInteger(item.pence) && item.pence > 0).slice(0, 50);
    if (typeof draft?.saleToken==='string' && /^[A-Za-z0-9_-]{20,50}$/.test(draft.saleToken)) {
      get('pos-checkout').elements.sale_token.value=draft.saleToken;
    }
  } catch (_) { /* A blocked storage area must not prevent checkout. */ }
  const save = () => { try { sessionStorage.setItem(storageKey, JSON.stringify({items,saleToken:get('pos-checkout').elements.sale_token.value})); } catch (_) {} };
  const money = pence => `£${(pence / 100).toFixed(2)}`;
  const quantityWarning = get('pos-participant-quantity-warning');
  const hasOwn = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const parsePrice = value => /^\d+(\.\d{1,2})?$/.test(value) && Number(value) > 0 && Number(value) <= 99999 ? Math.round(Number(value) * 100) : null;
  const variationPrice = (button, prices, variation) =>
    parsePrice(hasOwn(prices, variation) ? prices[variation] : button.dataset.productPrice);
  function paintGate() {
    const event = get('pos-trading-event');
    const publicEvent = event?.selectedOptions[0]?.dataset.loyaltyEligible === 'true';
    const quantity = items.filter(item => products.some(button => Number(button.dataset.productId) === item.product_id &&
      (button.dataset.paintingItem === 'true' || button.dataset.loyaltyReward === 'true'))).reduce((sum,item)=>sum+item.quantity,0);
    const loyaltyIds = [...document.querySelectorAll('input[name=loyalty_participant_id]:checked:not(:disabled)')].map(field=>String(field.value));
    const people = waiver?.paintedPeople || [];
    let ids = [...new Set(people.map(person=>String(person.id)))];
    if (publicEvent && quantity > 0 && !ids.length) {
      ids = [...new Set(loyaltyIds)];
      if (!ids.length && quantity === 1 && waiver?.participantId) ids = [String(waiver.participantId)];
    }
    const required = !!publicEvent && quantity > 0;
    let error = '';
    if (quantity > 0 && waiver?.participantAgeEligible === false) error = 'This participant is not eligible for face painting. Minimum age is 3.';
    else if (required && !waiver) error = 'A valid waiver is required before taking payment for face painting.';
    else if (required && ids.length !== quantity) error = `Select ${quantity} painted participant${quantity===1?'':'s'} on the waiver. ${ids.length} selected.`;
    else if (required && loyaltyIds.some(id=>!ids.includes(id))) error = 'Loyalty recipients must be among the painted participants.';
    else if (required && rewardDiscount() && waiver?.participantId && !ids.includes(String(waiver.participantId))) error = 'Select the free face-paint recipient as one of the painted participants.';
    return {required,quantity,ids,error,people};
  }

  function refreshPaymentGate(gate) {
    const total=amountDue(),freeSale=!!rewardDiscount()&&!total;
    const unavailable=!items.length||total>9999999||!!gate.error;
    get('pos-cash-open').disabled=unavailable||freeSale;
    get('pos-reward-complete').disabled=unavailable||!freeSale;
    const card=get('pos-card-pay');
    if(card){
      const readerUnavailable=card.dataset.readerUnavailable==='true';
      const unconfigured=card.dataset.unconfigured==='true';
      card.disabled=unavailable||freeSale||readerUnavailable||unconfigured||total<100;
      card.classList.toggle('pos-card-ready',!card.disabled);
      const status=get('pos-card-status');
      status.dataset.state=card.disabled?'unavailable':'ready';
      status.textContent=gate.error?'Complete the waiver check before taking payment.':
        unconfigured?'Card payment is unavailable until SumUp is configured on the website server.':
        readerUnavailable?'Open the CL Paints POS Android app to take card payments.':
        !items.length?'Add an item to enable card payment.':
        total<100?'Card payments start at £1.00.':
        total>9999999?'The basket exceeds the maximum sale amount.':'Card payment is ready. Tap Card to open SumUp.';
    }
    if(gate.error&&!get('pos-cash-panel').hidden)closeCash();
    updateCash();
  }
  function updateSaleOptions() {
    const selectedEvent = get('pos-trading-event');
    const recipients = document.querySelectorAll('input[name=loyalty_participant_id]:checked').length;
    const summary = [selectedEvent?.value ? selectedEvent.selectedOptions[0].textContent : 'Daily till'];
    if (waiver) summary.push(`${recipients} loyalty recipient${recipients === 1 ? '' : 's'}`);
    summary.push(get('pos-receipt-requested').checked ? 'Email receipt requested' : 'No email receipt');
    get('pos-options-summary').textContent = summary.join(' · ');
    const selectedPeople = [...document.querySelectorAll('input[name=loyalty_participant_id]:checked:not(:disabled)')]
      .map(field => field.closest('label')?.textContent.trim()).filter(Boolean);
    const painted = waiver?.paintedPeople || [];
    get('pos-total-customer').textContent = waiver ? `${waiver.label} · ${painted.length ? 'Being painted: ' + painted.map(person=>person.name).join(', ') : selectedPeople.length ? 'Selected: ' + selectedPeople.join(', ') : waiver.participantName || 'Whole waiver / account'}` : 'No waiver linked';
    const gate = paintGate();
    const count = gate.ids.length;
    const paintingQuantity = gate.quantity;
    const action = get('pos-checkout-waiver-action');
    if (action) action.hidden = !gate.error;
    quantityWarning.hidden = !gate.error && !gate.required && (!count || !items.length || paintingQuantity===count);
    quantityWarning.dataset.state = gate.error ? 'blocked' : gate.required ? 'ready' : 'notice';
    quantityWarning.textContent = gate.error || (gate.required ? `Waiver linked · ${count} of ${paintingQuantity} painted participants selected.` :
      `Check painting quantity: ${count} participant${count===1?'':'s'} selected and ${paintingQuantity} face paints in the basket.`);
    let paintedFields = get('pos-painted-fields');
    if(!paintedFields){paintedFields=document.createElement('span');paintedFields.id='pos-painted-fields';get('pos-checkout').append(paintedFields);}
    paintedFields.replaceChildren();
    gate.ids.forEach(id=>{const field=document.createElement('input');field.type='hidden';field.name='painted_participant_id';field.value=id;paintedFields.append(field);});
    refreshPaymentGate(gate);
  }
  function updateEventSelection(){
    const event=get('pos-trading-event');
    const eligible=event?.selectedOptions[0]?.dataset.loyaltyEligible==='true';
    const loyaltyEvent=get('pos-loyalty-event');
    if(loyaltyEvent)loyaltyEvent.value=eligible?event.value:'';
    const fields=get('pos-loyalty-fields');
    if(fields)fields.hidden=!waiver||!eligible;
    document.querySelectorAll('input[name=loyalty_participant_id]').forEach(checkbox=>{
      checkbox.disabled=!eligible;
      if(!eligible)checkbox.checked=false;
    });
    if(event)event.required=!!document.querySelector('input[name=loyalty_participant_id]:checked:not(:disabled)');
    updateSaleOptions();
  }
  get('pos-trading-event')?.addEventListener('change',updateEventSelection);
  let tillEventSave=Promise.resolve(),savingTillEvent=false,pendingTillEventSaves=0;
  get('pos-trading-event')?.addEventListener('change',()=>{
    const field=get('pos-trading-event'),selected=field.value;
    savingTillEvent=true;
    pendingTillEventSaves++;
    get('pos-till-event-status').textContent='Linking till to event…';
    tillEventSave=tillEventSave.then(async()=>{
      const body=new FormData();body.set('csrf_token',get('pos-checkout').elements.csrf_token.value);body.set('pos_event_id',selected);
      try{
        const response=await fetch(field.dataset.saveUrl,{method:'POST',body,credentials:'same-origin',headers:{Accept:'application/json'}});
        if(!response.ok||response.redirected)throw Error('Not saved');
        if(!(await response.json()).saved)throw Error('Not saved');
        if(field.value===selected)get('pos-till-event-status').textContent=selected?'Till linked. New sales will use this event.':'Till set to daily sales without an event.';
      }catch(_){if(field.value===selected)get('pos-till-event-status').textContent='Could not remember this selection yet. It will be saved when a sale is completed.';}
      finally{pendingTillEventSaves--;savingTillEvent=pendingTillEventSaves>0;}
    });
  });
  function updateReceipt() {
    const requested = get('pos-receipt-requested').checked;
    get('pos-receipt-fields').hidden = !requested;
    get('pos-receipt-email').disabled = !requested;
    get('pos-receipt-email').required = requested;
    if (requested) get('pos-sale-options').open = true;
    updateSaleOptions();
  }
  get('pos-receipt-requested').addEventListener('change', () => {
    updateReceipt();
    if (get('pos-receipt-requested').checked) get('pos-receipt-email').focus();
  });
  function updateLoyalty(people = [], selectedId = '') {
    const fields = get('pos-loyalty-fields'), list = get('pos-loyalty-people');
    if (!fields) return;
    fields.hidden = !waiver;
    if (waiver) get('pos-sale-options').open = true;
    if (!list) {updateEventSelection();return;}
    list.replaceChildren();
    people = people.filter(person => person.dataset.ageEligible !== 'false');
    people.forEach(person => {
      const label = document.createElement('label'); label.className = 'pos-loyalty-person';
      const checkbox = document.createElement('input'); checkbox.type = 'checkbox';
      checkbox.name = 'loyalty_participant_id'; checkbox.value = person.value;
      checkbox.checked = Number(person.dataset.points) < 3 && (person.value === selectedId || people.length === 1);
      label.append(checkbox, document.createTextNode(`${person.textContent} · ${person.dataset.points || 0}/3 points${Number(person.dataset.points) >= 3 ? ' · Free paint ready' : ''}`));
      list.append(label);
    });
    updateEventSelection();
  }
  function rewardDiscount() {
    const person = waiver?.people?.find(person => String(person.id) === waiver.participantId);
    if (waiver?.participantAgeEligible === false || Number(person?.points) !== 3) return 0;
    const line = items.find(item => {
      const product = products.find(button => Number(button.dataset.productId) === item.product_id);
      return product?.dataset.loyaltyReward === 'true' &&
        variationPrice(product, JSON.parse(product.dataset.variationPrices || '{}'), item.variation) === item.pence;
    });
    return line?.pence || 0;
  }
  const amountDue = () => items.reduce((sum, item) => sum + item.quantity * item.pence, 0) - rewardDiscount();
  function updateCash() {
    const total = amountDue();
    const field = get('pos-cash-tender');
    const raw = field.value;
    const tender = /^\d+(\.\d{1,2})?$/.test(raw) && Number(raw) <= 999999.99 ? Math.round(Number(raw) * 100) : null;
    const valid = items.length > 0 && !paintGate().error && total <= 9999999 && tender !== null && tender >= total;
    get('pos-cash-confirm').disabled = !valid;
    get('pos-cash-cancel').disabled = false;
    get('pos-cash-change').textContent = tender === null ? 'Enter the amount received.' : tender < total ? `Still to receive: ${money(total - tender)}` : `Change to give: ${money(tender - total)}`;
  }
  function closeCash() {
    get('pos-cash-panel').hidden = true;
    get('pos-cash-open').setAttribute('aria-expanded', 'false');
    get('pos-cash-tender').value = '';
    get('pos-cash-tender').disabled = true;
  }
  function addItem(item) {
    const existing = items.find(line => line.name === item.name && line.pence === item.pence && line.product_id === item.product_id);
    if (existing && existing.quantity + item.quantity <= 999) existing.quantity += item.quantity;
    else if (items.length < 50) items.push(item);
    else { get('pos-error').textContent = 'A sale can contain up to 50 lines.'; return; }
    get('pos-error').textContent = '';
    render();
    if (get('pos-library-status')) get('pos-library-status').textContent = `${item.name} added to basket.`;
    return true;
  }
  function render() {
    get('pos-basket').replaceChildren();
    get('pos-basket-empty').hidden = items.length > 0;
    get('pos-clear-basket').disabled = items.length === 0;
    if (get('pos-hold-basket')) get('pos-hold-basket').disabled = !items.length || isRecovery();
    let total = 0;
    items.forEach((item, index) => {
      total += item.quantity * item.pence;
      const row = document.createElement('li');
      const heading = document.createElement('div'); heading.className = 'pos-line-heading';
      const name = document.createElement('strong'); name.textContent = item.name;
      const lineTotal = document.createElement('span'); lineTotal.textContent = money(item.quantity * item.pence);
      heading.append(name, lineTotal);
      const remove = document.createElement('button');
      remove.type = 'button'; remove.textContent = 'Remove'; remove.setAttribute('aria-label', `Remove ${item.name}`);
      remove.onclick = () => {
        clearUndo(); removedLine = {item:{...item}, index}; items.splice(index, 1); render();
        get('pos-undo-message').textContent = `${item.name} removed.`;
        get('pos-undo-removal').hidden = false;
        undoTimer = setTimeout(clearUndo, 8000);
      };
      heading.append(remove); row.append(heading);
      const fields = document.createElement('div'); fields.className = 'pos-line-controls';
      const quantity = document.createElement('input'); quantity.type = 'number'; quantity.min = '1'; quantity.max = '999'; quantity.step = '1'; quantity.value = item.quantity;
      quantity.setAttribute('aria-label', `Quantity for ${item.name}`);
      quantity.addEventListener('change', () => {
        const value = Number(quantity.value);
        if (!Number.isInteger(value) || value < 1 || value > 999) { quantity.value = item.quantity; get('pos-error').textContent = 'Quantity must be a whole number from 1 to 999.'; return; }
        item.quantity = value; get('pos-error').textContent = ''; render();
      });
      const unitPrice = document.createElement('p');
      unitPrice.className = 'pos-unit-price';
      unitPrice.textContent = `${money(item.pence)} each`;
      const stepper = document.createElement('div'); stepper.className = 'pos-quantity-stepper';
      stepper.setAttribute('role', 'group');
      stepper.setAttribute('aria-label', `Quantity for ${item.name}`);
      const stepButton = (delta, text) => {
        const button = document.createElement('button'); button.type = 'button'; button.textContent = text;
        button.dataset.quantityStep = String(delta);
        button.setAttribute('aria-label', `${delta < 0 ? 'Decrease' : 'Increase'} quantity for ${item.name}`);
        button.disabled = delta < 0 ? item.quantity <= 1 : item.quantity >= 999;
        button.onclick = () => {
          item.quantity += delta; render();
          const next = get('pos-basket').children[index]?.querySelector(`[data-quantity-step="${delta}"]`);
          if (next && !next.disabled) next.focus();
          else get('pos-basket').children[index]?.querySelector('input').focus();
        };
        return button;
      };
      stepper.append(stepButton(-1, '−'), quantity, stepButton(1, '+'));
      fields.append(unitPrice, stepper);
      row.append(fields); get('pos-basket').append(row);
    });
    const discount = rewardDiscount();
    total -= discount;
    get('pos-reward-discount').value = String(discount);
    const rewardSummary = get('pos-reward-summary');
    rewardSummary.hidden = !discount;
    rewardSummary.textContent = discount ? `Free face paint for ${waiver.participantName} · ${money(discount)} off` : '';
    const freeSale = !!discount && !total;
    get('pos-total').textContent = `Total ${money(total)}`;
    if(get('pos-mobile-basket-count')){
      const count=items.reduce((sum,item)=>sum+item.quantity,0);
      get('pos-mobile-basket-count').textContent=count;
      get('pos-mobile-basket-total').textContent=money(total);
      get('pos-mobile-basket-toggle').setAttribute('aria-label',`Basket: ${count} items, total ${money(total)}`);
    }
    get('pos-items').value = JSON.stringify(items.map(i => ({name:i.name, quantity:i.quantity, price:(i.pence / 100).toFixed(2), ...(i.product_id ? {product_id:i.product_id} : {}), ...(i.variation ? {variation:i.variation} : {})})));
    get('pos-waiver-id').value = waiver ? waiver.id : '';
    get('pos-participant-id').value = waiver?.participantId || '';
    get('pos-linked').textContent = waiver ? `Linked: ${waiver.label}${waiver.participantName ? ' · ' + waiver.participantName : ''}` : 'No waiver linked';
    get('pos-waiver-selection').textContent = waiver ? `${get('pos-linked').textContent} — open to change` : '';
    get('pos-waiver-selection').hidden = !waiver;
    get('pos-clear-waiver').disabled = !waiver;
    const giveawayLink = get('pos-basket-giveaway');
    if (giveawayLink) {
      giveawayLink.hidden = !waiver;
      if (waiver) {
        const url = new URL(giveawayLink.dataset.url, location.href);
        url.searchParams.set('waiver_id', waiver.id);
        giveawayLink.href = url;
      } else giveawayLink.removeAttribute('href');
    }
    document.querySelectorAll('[data-product-id]').forEach(button => {
      const count = items.filter(item => item.product_id === Number(button.dataset.productId)).reduce((sum,item) => sum + item.quantity, 0);
      button.dataset.basketQuantity = String(count);
      const priceLabel = button.dataset.variationPrices && button.dataset.variationPrices !== '{}' ? 'See variation prices' : `£${button.dataset.productPrice}`;
      button.setAttribute('aria-label', `${button.dataset.productName}, ${priceLabel}${count ? `, ${count} in basket` : ''}`);
    });
    document.dispatchEvent(new CustomEvent('pos-basket-updated', {detail:{waiver:waiver?.label || ''}}));
    const basketUnavailable = !items.length || total > 9999999;
    for (const control of get('pos-checkout').elements) {
      if (control.tagName === 'BUTTON' && control.id !== 'pos-card-pay') control.disabled = basketUnavailable;
    }
    get('pos-reward-complete').hidden = !freeSale;
    get('pos-cash-open').hidden = freeSale;
    if (freeSale) closeCash();
    const card=get('pos-card-pay');
    if(card){
      const unavailable = card.dataset.readerUnavailable === 'true';
      const unconfigured = card.dataset.unconfigured === 'true';
      card.hidden = freeSale;
      // Recalculate rather than inheriting a disabled state from an earlier basket render.
      card.disabled = basketUnavailable || freeSale || unavailable || unconfigured || total < 100;
      const status = get('pos-card-status');
      status.hidden = freeSale;
      status.dataset.state = card.disabled ? 'unavailable' : 'ready';
      card.classList.toggle('pos-card-ready', !card.disabled);
      status.textContent = unconfigured ? 'Card payment is unavailable until SumUp is configured on the website server.' :
        unavailable ? 'Open the CL Paints POS Android app to take card payments.' :
        !items.length ? 'Add an item to enable card payment.' :
        total < 100 ? 'Card payments start at £1.00.' :
        total > 9999999 ? 'The basket exceeds the maximum sale amount.' : 'Card payment is ready. Tap Card to open SumUp.';
    }
    if (!items.length) closeCash();
    updateCash();
    updateSaleOptions();
    save();
  }
  const products = [...document.querySelectorAll('[data-product-id]')];
  let productOrder = products.map(button=>Number(button.dataset.productId));
  const library = get('pos-library');
  library.querySelector('[data-pos-open-on-load]')?.showModal();
  const orderForm = get('pos-tile-order-form');
  const batchForm = get('pos-batch-editor');
  const pendingEdits = new Map();
  const variationColourEditors = new Map();
  const favouriteEditors = new Map();
  const colourPalettes = new WeakMap();
  const colourDialog = get('pos-colour-dialog');
  const validColour = value => /^#[0-9a-f]{6}$/i.test(value);
  function setColourValue(select, value) {
    if (validColour(value) && ![...select.options].some(option => option.value === value)) {
      select.add(new Option(value, value));
    }
    select.value = value;
  }
  function tileColourText(value) {
    if (!validColour(value)) return '#241733';
    const channels = value.slice(1).match(/../g).map(channel => parseInt(channel, 16) / 255)
      .map(channel => channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4);
    const luminance = channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
    return luminance > 0.179 ? '#111' : '#fff';
  }
  let openColourDialog;
  if (colourDialog) {
    const wheel = get('pos-colour-wheel');
    const presets = get('pos-colour-presets');
    const hex = get('pos-colour-hex');
    const sample = get('pos-colour-sample');
    const apply = get('pos-colour-apply');
    const lightness = [0.94, 0.86, 0.77, 0.68, 0.57, 0.46];
    const shades = lightness.map(light => Array.from({length: 12}, (_, hue) => {
      const amplitude = 0.85 * Math.min(light, 1 - light);
      const rgb = [0, 8, 4].map(offset => {
        const angle = (offset + hue) % 12;
        const channel = light - amplitude * Math.max(-1, Math.min(angle - 3, 9 - angle, 1));
        return Math.round(channel * 255).toString(16).padStart(2, '0');
      });
      return '#' + rgb.join('');
    }));
    for (let index = shades.length - 1; index >= 0; index--) {
      const ring = document.createElement('div');
      ring.className = 'pos-colour-wheel-ring';
      ring.style.width = `${(index + 1) * 100 / shades.length}%`;
      ring.style.background = 'conic-gradient(' + shades[index].map((colour, hue) =>
        `${colour} ${hue * 30}deg ${(hue + 1) * 30}deg`).join(', ') + ')';
      wheel.append(ring);
    }
    let activeSelect;
    function preview(value) {
      hex.value = value;
      apply.disabled = !!value && !validColour(value);
      sample.style.backgroundColor = validColour(value) ? value : '#fff1f7';
      for (const swatch of presets.children) {
        swatch.setAttribute('aria-pressed', String(swatch.dataset.colour.toLowerCase() === value.toLowerCase()));
      }
    }
    hex.addEventListener('input', () => preview(hex.value));
    wheel.addEventListener('click', event => {
      const bounds = wheel.getBoundingClientRect();
      const x = event.clientX - bounds.left - bounds.width / 2;
      const y = event.clientY - bounds.top - bounds.height / 2;
      const radius = Math.hypot(x, y) / (bounds.width / 2);
      if (radius > 1) return;
      const hue = Math.floor(((Math.atan2(x, -y) * 180 / Math.PI + 360) % 360) / 30);
      const shade = Math.min(shades.length - 1, Math.floor(radius * shades.length));
      preview(radius < 0.08 ? '#ffffff' : shades[shade][hue]);
    });
    apply.addEventListener('click', () => {
      const select = activeSelect;
      const value = hex.value.toLowerCase();
      if (value && !validColour(value)) return;
      colourDialog.close();
      if (select.value === value) return;
      setColourValue(select, value);
      select.dispatchEvent(new Event('input', {bubbles: true}));
      select.dispatchEvent(new Event('change', {bubbles: true}));
    });
    openColourDialog = (select, label) => {
      activeSelect = select;
      get('pos-colour-title').textContent = label;
      presets.replaceChildren(...[...select.options].filter(option => option.textContent !== option.value).map(option => {
        const swatch = document.createElement('button');
        swatch.type = 'button';
        swatch.className = 'pos-colour-swatch';
        swatch.dataset.colour = option.value;
        swatch.title = option.textContent.trim();
        swatch.setAttribute('aria-label', swatch.title);
        swatch.style.setProperty('--pos-swatch-colour', option.value || '#fff');
        swatch.addEventListener('click', () => preview(option.value));
        return swatch;
      }));
      preview(select.value);
      colourDialog.showModal();
    };
  }
  function addColourPalette(select, label) {
    if (select.dataset.savedColour) {
      setColourValue(select, select.dataset.savedColour);
      for (const option of select.options) option.defaultSelected = option.value === select.dataset.savedColour;
    }
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'pos-secondary pos-colour-trigger';
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.setAttribute('aria-label', label);
    trigger.textContent = 'Choose colour';
    trigger.addEventListener('click', () => openColourDialog(select, label));
    function sync() {
      trigger.style.setProperty('--pos-swatch-colour', select.value || '#fff1f7');
      trigger.disabled = select.disabled;
    }
    colourPalettes.set(select, sync);
    select.addEventListener('change', sync);
    select.hidden = true;
    (select.closest('label') || select).after(trigger);
    sync();
  }
  for (const select of library.querySelectorAll('select[name=tile_colour]')) {
    addColourPalette(select, select.getAttribute('aria-label') || 'Tile colour');
  }
  for (const button of products) {
    const entry = button.closest('.pos-product-entry');
    if (entry.style.getPropertyValue('--pos-tile-colour')) {
      entry.style.setProperty('--pos-tile-text', tileColourText(entry.style.getPropertyValue('--pos-tile-colour')));
    }
  }
  const itemFields = form => {
    const fields = new FormData(form);
    fields.delete('csrf_token');
    return Object.fromEntries(fields);
  };
  function renderVariationColours(form) {
    const container = form.querySelector('[data-pos-variation-colours]');
    const variations = [...new Set(form.elements.variations.value.split(/\r?\n/).map(name => name.trim()).filter(Boolean))];
    const stored = form.elements.variation_colours;
    const colours = new Map(Object.entries(JSON.parse(stored.value)));
    const stockField = form.elements.variation_stock;
    const stocks = new Map(Object.entries(JSON.parse(stockField.value)));
    const priceField = form.elements.variation_prices;
    const prices = new Map(Object.entries(JSON.parse(priceField.value)));
    const rows = variations.slice(0, 50).map(name => {
      const row = document.createElement('div');
      const label = document.createElement('label');
      label.textContent = `Tile colour for ${name}`;
      const select = form.elements.tile_colour.cloneNode(true);
      select.removeAttribute('name');
      select.options[0].textContent = 'Use item colour';
      select.dataset.savedColour = colours.get(name) || '';
      setColourValue(select, select.dataset.savedColour);
      select.addEventListener('change', () => {
        if (select.value) colours.set(name, select.value);
        else colours.delete(name);
        stored.value = JSON.stringify(Object.fromEntries(colours));
      });
      label.append(select);
      row.append(label);
      addColourPalette(select, label.firstChild.textContent);
      const stockLabel = document.createElement('label');
      stockLabel.textContent = `Stock on hand for ${name}`;
      const stock = document.createElement('input');
      stock.type = 'number';
      stock.min = '0';
      stock.max = '9999999';
      stock.step = '1';
      stock.placeholder = 'Uses shared stock';
      stock.value = stocks.get(name) ?? '';
      stock.addEventListener('input', () => {
        if (!stock.validity.valid) return;
        if (stock.value === '') stocks.delete(name);
        else stocks.set(name, Number(stock.value));
        stockField.value = JSON.stringify(Object.fromEntries(stocks));
      });
      stockLabel.append(stock);
      row.append(stockLabel);
      const priceLabel = document.createElement('label');
      priceLabel.textContent = `Price for ${name} (£)`;
      const price = document.createElement('input');
      price.type = 'number';
      price.min = '0.01';
      price.max = '99999';
      price.step = '0.01';
      price.inputMode = 'decimal';
      price.placeholder = 'Uses item price';
      price.value = prices.get(name) ?? '';
      price.addEventListener('input', () => {
        if (!price.validity.valid) return;
        if (price.value === '') prices.delete(name);
        else prices.set(name, Number(price.value).toFixed(2));
        priceField.value = JSON.stringify(Object.fromEntries(prices));
      });
      priceLabel.append(price);
      row.append(priceLabel);
      return row;
    });
    container.replaceChildren(...rows);
    container.hidden = !rows.length;
  }
  for (const form of library.querySelectorAll('.pos-item-editor')) {
    renderVariationColours(form);
    form.elements.variations.addEventListener('input', () => renderVariationColours(form));
  }
  library.addEventListener('click', event => {
    const opener = event.target.closest('[data-pos-library-open]');
    const closer = event.target.closest('[data-pos-library-close]');
    if (opener) {
      const dialog = get(opener.dataset.posLibraryOpen);
      const form = dialog.querySelector('[data-pos-queue-edit]');
      if (form) {
        form.reset();
        const queued = pendingEdits.get(form.elements.product_id.value);
        if (queued) {
          for (const field of form.elements) {
            if (field.type === 'checkbox') field.checked = queued[field.name] === field.value;
            else if (field.name === 'tile_colour') setColourValue(field, queued[field.name]);
            else if (hasOwn(queued, field.name)) field.value = queued[field.name];
          }
        }
        form.querySelector('[data-pos-discard-edit]').hidden = !queued;
        colourPalettes.get(form.elements.tile_colour)?.();
        renderVariationColours(form);
      }
      dialog.showModal();
      dialog.querySelector('input[name=name]')?.focus();
    }
    if (closer) closer.closest('dialog').close();
  });
  if (batchForm) {
    const status = get('pos-batch-status');
    const save = batchForm.querySelector('button');
    const editors = [...library.querySelectorAll('[data-pos-queue-edit]')];
    const inlineFields = [...library.querySelectorAll('[data-pos-inline-edit]')];
    let saving = false;
    function report(message) {
      save.disabled = saving || !pendingEdits.size;
      status.textContent = message || (pendingEdits.size
        ? `${pendingEdits.size} item${pendingEdits.size === 1 ? '' : 's'} queued.`
        : 'No item changes queued.');
    }
    for (const form of editors) {
      const original = itemFields(form);
      const row = form.closest('tr');
      const fieldsInRow = row.querySelectorAll('[data-pos-inline-edit]');
      function queue(fields) {
        const changed = [...new Set([...Object.keys(fields), ...Object.keys(original)])].some(key=>fields[key]!==original[key]);
        if (changed) pendingEdits.set(fields.product_id, fields);
        else pendingEdits.delete(fields.product_id);
        row.querySelector('[data-pos-edit-pending]').hidden = !changed;
        report();
      }
      favouriteEditors.set(original.product_id, enabled => {
        // Keep the existing item editor and queued edits in step with direct pinning.
        form.elements.shortcut.defaultChecked = enabled;
        form.elements.shortcut.checked = enabled;
        if (enabled) original.shortcut = 'yes';
        else delete original.shortcut;
        const pending = pendingEdits.get(original.product_id);
        if (pending) {
          const next = {...pending};
          if (enabled) next.shortcut = 'yes';
          else delete next.shortcut;
          queue(next);
        }
      });
      variationColourEditors.set(original.product_id, {
        options: row.querySelector('[data-pos-inline-edit][name=tile_colour]'),
        set(variation, colour) {
          if (saving) return;
          const fields = pendingEdits.get(original.product_id) || original;
          const colours = new Map(Object.entries(JSON.parse(fields.variation_colours)));
          if (colour) colours.set(variation, colour);
          else colours.delete(variation);
          queue({...fields, variation_colours: JSON.stringify(Object.fromEntries(colours))});
        },
        saved(colours, names) {
          const pending = pendingEdits.get(original.product_id);
          original.variation_colours = JSON.stringify(colours);
          form.elements.variation_colours.defaultValue = original.variation_colours;
          if (!pending) return;
          const unsaved = Object.entries(JSON.parse(pending.variation_colours))
            .filter(([name]) => !names.includes(name));
          queue({...pending, variation_colours: JSON.stringify({...colours, ...Object.fromEntries(unsaved)})});
        }
      });
      for (const field of fieldsInRow) {
        field.addEventListener('input', () => {
          if (saving) return;
          const previous = pendingEdits.get(original.product_id) || original;
          queue({...previous, [field.name]: field.value});
        });
      }
      form.addEventListener('submit', event => {
        event.preventDefault();
        if (saving) return;
        const fields = itemFields(form);
        fieldsInRow.forEach(field => {
          if (field.name === 'tile_colour') setColourValue(field, fields[field.name]);
          else field.value = fields[field.name];
          colourPalettes.get(field)?.();
        });
        queue(fields);
        form.closest('dialog').close();
      });
      form.querySelector('[data-pos-discard-edit]').addEventListener('click', () => {
        if (saving) return;
        fieldsInRow.forEach(field => {
          field.value = original[field.name];
          colourPalettes.get(field)?.();
        });
        queue(original);
        form.closest('dialog').close();
      });
    }
    window.addEventListener('beforeunload', event => {
      if (pendingEdits.size) {
        event.preventDefault();
        event.returnValue = true;
      }
    });
    batchForm.addEventListener('submit', async event => {
      event.preventDefault();
      if (saving || !pendingEdits.size) return;
      const invalid = inlineFields.find(field => !field.validity.valid);
      if (invalid) {
        invalid.reportValidity();
        return;
      }
      saving = true;
      inlineFields.forEach(field => {
        field.disabled = true;
        colourPalettes.get(field)?.();
      });
      report('Saving item changes…');
      const body = new FormData(batchForm);
      body.set('edits', JSON.stringify([...pendingEdits.values()]));
      try {
        const response = await fetch(batchForm.action, {method: 'POST', body, headers: {Accept: 'application/json'}});
        if (response.redirected) throw new Error('Sign in again before saving item changes.');
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Could not save item changes.');
        pendingEdits.clear();
        const destination = new URL(result.location, location.href);
        if (destination.pathname === location.pathname && destination.search === location.search) {
          history.replaceState(history.state, '', destination);
          location.reload();
        } else {
          location.assign(destination);
        }
      } catch (error) {
        saving = false;
        inlineFields.forEach(field => {
          field.disabled = false;
          colourPalettes.get(field)?.();
        });
        report(error instanceof SyntaxError ? 'Could not save item changes. Try again.' : error.message);
      }
    });
  }
  if (orderForm) {
    const dialog = get('pos-tile-order');
    const list = orderForm.querySelector('ol');
    const columns = orderForm.elements.columns;
    const feedback = get('pos-order-feedback');
    const saveButton = orderForm.querySelector('[type=submit]');
    let savedRows = [...list.children];
    let savedColumns = columns.value;
    let drag = null;
    let saving = false;
    library.querySelector('[data-pos-library-open=pos-tile-order]').addEventListener('click', () => {
      const colours = new Map([...library.querySelectorAll('[data-pos-inline-edit][name=tile_colour]')]
        .map(field => [field.closest('tr').dataset.posManagedItem, field.value]));
      for (const row of list.children) {
        const colour = colours.get(row.querySelector('[name=product_id]').value);
        row.style.setProperty('--pos-tile-text', tileColourText(colour));
        if (colour) row.style.setProperty('--pos-tile-colour', colour);
        else row.style.removeProperty('--pos-tile-colour');
      }
    });
    const updateControls = () => {
      [...list.children].forEach((row, index) => {
        row.querySelector('[data-pos-move=up]').disabled = saving || index === 0;
        row.querySelector('[data-pos-move=down]').disabled = saving || index === list.children.length - 1;
      });
      saveButton.disabled = saving;
      columns.disabled = saving;
      orderForm.querySelector('[data-pos-library-close]').disabled = saving;
    };
    columns.addEventListener('change', () => { list.dataset.columns = columns.value; });
    list.addEventListener('pointerdown', event => {
      const grip = event.target.closest('[data-pos-drag]');
      if (!grip || saving || drag || event.button !== 0) return;
      const row = grip.closest('li');
      drag = {id: event.pointerId, row, original: [...list.children]};
      row.dataset.dragging = '';
      list.setPointerCapture(event.pointerId);
    });
    list.addEventListener('pointermove', event => {
      if (drag?.id !== event.pointerId) return;
      const bounds = dialog.getBoundingClientRect();
      if (event.clientY < bounds.top + 28) dialog.scrollTop -= 12;
      if (event.clientY > bounds.bottom - 28) dialog.scrollTop += 12;
      const target = document.elementFromPoint(event.clientX, event.clientY)?.closest('li');
      if (target?.parentElement !== list || target === drag.row) return;
      const rows = [...list.children];
      if (rows.indexOf(target) < rows.indexOf(drag.row)) target.before(drag.row);
      else target.after(drag.row);
      updateControls();
    });
    function finishDrag(event, cancelled) {
      if (drag?.id !== event.pointerId) return;
      delete drag.row.dataset.dragging;
      if (cancelled) list.replaceChildren(...drag.original);
      drag = null;
      updateControls();
    }
    list.addEventListener('pointerup', event => finishDrag(event, false));
    list.addEventListener('pointercancel', event => finishDrag(event, true));
    list.addEventListener('lostpointercapture', event => finishDrag(event, true));
    list.addEventListener('click', event => {
      const button = event.target.closest('[data-pos-move]');
      if (!button) return;
      const row = button.closest('li');
      if (button.dataset.posMove === 'up') row.previousElementSibling.before(row);
      else row.nextElementSibling.after(row);
      updateControls();
      (button.disabled ? row.querySelector('[data-pos-move]:enabled') : button).focus();
    });
    dialog.addEventListener('cancel', event => {
      if (saving) event.preventDefault();
    });
    dialog.addEventListener('close', () => {
      list.replaceChildren(...savedRows);
      columns.value = savedColumns;
      list.dataset.columns = savedColumns;
      feedback.textContent = '';
      updateControls();
    });
    orderForm.addEventListener('submit', async event => {
      event.preventDefault();
      if (saving) return;
      const body = new FormData(orderForm);
      saving = true;
      updateControls();
      feedback.textContent = 'Saving tile order…';
      try {
        const response = await fetch(orderForm.action, {method: 'POST', body, headers: {Accept: 'application/json'}});
        if (response.redirected) throw new Error('Sign in again before saving the tile order.');
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Could not save the tile order.');
        const tiles = new Map(products.map(button => [Number(button.dataset.productId), button.closest('.pos-product-entry')]));
        const rows = new Map([...library.querySelectorAll('[data-pos-managed-item]')].map(row => [Number(row.dataset.posManagedItem), row]));
        const grid = library.querySelector('.pos-product-grid');
        const table = library.querySelector('.pos-management-table tbody');
        productOrder = [...data.product_ids];
        grid.append(...data.product_ids.map(id => tiles.get(id)));
        sortFavourites();
        grid.dataset.columns = String(data.columns);
        table.append(...data.product_ids.map(id => rows.get(id)));
        savedRows = [...list.children];
        savedColumns = String(data.columns);
        dialog.close();
        get('pos-order-saved').textContent = 'Tile order saved.';
      } catch (error) {
        feedback.textContent = error instanceof SyntaxError ? 'Could not save the tile order. Try again.' : error.message;
      } finally {
        saving = false;
        updateControls();
      }
    });
  }
  const picker = get('pos-variation-picker');
  const variationGrid = get('pos-variation-grid');
  const variationBasketStatus = get('pos-variation-basket-status');
  const editVariationColours = get('pos-variation-edit-colours');
  const saveVariationColours = get('pos-variation-save-colours');
  const variationColourStatus = get('pos-variation-colour-status');
  let showVariations;
  let savePickerColours;
  let variationSaving = false;
  saveVariationColours?.addEventListener('click', () => savePickerColours());
  picker.addEventListener('cancel', event => {
    if (variationSaving) event.preventDefault();
  });
  editVariationColours?.addEventListener('click', () => {
    const editing = editVariationColours.getAttribute('aria-pressed') !== 'true';
    editVariationColours.setAttribute('aria-pressed', String(editing));
    editVariationColours.textContent = editing ? 'Done editing' : 'Edit colours';
    variationColourStatus.hidden = !editing;
    variationColourStatus.textContent = 'Choose a variation to change its colour.';
    showVariations(editing);
  });
  const tileFeedbackTimers = new WeakMap();
  products.forEach(button => button.addEventListener('click', () => {
    clearTimeout(tileFeedbackTimers.get(button));
    button.classList.remove('pos-tile-tapped');
    void button.offsetWidth;
    button.classList.add('pos-tile-tapped');
    tileFeedbackTimers.set(button, setTimeout(() => button.classList.remove('pos-tile-tapped'), 1000));
    const pence = parsePrice(button.dataset.productPrice);
    if (pence === null) return;
    const item = {name: button.dataset.productName, quantity: 1, pence, product_id: Number(button.dataset.productId)};
    if (!button.dataset.variations) {
      addItem(item);
      return;
    }
    get('pos-variation-title').textContent = item.name;
    variationBasketStatus.textContent = '';
    const variations = JSON.parse(button.dataset.variations);
    const prices = JSON.parse(button.dataset.variationPrices || '{}');
    const showPrices = Object.keys(prices).length > 0;
    const editor = variationColourEditors.get(button.dataset.productId);
    function colourChanges() {
      const queued = pendingEdits.get(button.dataset.productId);
      if (!queued) return [];
      const saved = new Map(Object.entries(JSON.parse(button.dataset.variationColours)));
      const pending = new Map(Object.entries(JSON.parse(queued.variation_colours)));
      return variations.filter(name => saved.get(name) !== pending.get(name))
        .map(name => [name, pending.get(name) ?? null]);
    }
    function renderChoices(editing) {
      if (saveVariationColours) {
        saveVariationColours.hidden = !editing;
        saveVariationColours.disabled = variationSaving || !colourChanges().length;
      }
      const queued = editing ? pendingEdits.get(button.dataset.productId) : null;
      const colours = JSON.parse(queued?.variation_colours || button.dataset.variationColours);
      const stocks = JSON.parse(button.dataset.variationStock || '{}');
      const itemColour = queued?.tile_colour ?? button.closest('.pos-product-entry').style.getPropertyValue('--pos-tile-colour');
      variationGrid.replaceChildren(...variations.map(variation => {
        const choice = document.createElement('button');
        choice.type = 'button';
        const stock = hasOwn(stocks, variation) ? stocks[variation] : Number(button.dataset.sharedStock || NaN);
        choice.disabled = variationSaving || (!editing && stock === 0);
        choice.className = 'pos-variation-tile';
        const name = document.createElement('strong');
        name.textContent = variation;
        choice.append(name);
        const pence = variationPrice(button, prices, variation);
        if (!editing && showPrices) {
          const price = document.createElement('span');
          price.className = 'pos-variation-price';
          price.textContent = money(pence);
          choice.append(price);
        }
        if (!editing && hasOwn(stocks, variation)) {
          const availability = document.createElement('small');
          availability.textContent = stock === 0 ? 'Out of stock' : `${stock} left`;
          choice.append(availability);
        }
        const colour = (hasOwn(colours, variation) && colours[variation]) || itemColour;
        choice.style.setProperty('--pos-tile-colour', colour);
        choice.style.setProperty('--pos-tile-text', tileColourText(colour));
        choice.addEventListener('click', () => {
          if (editing) {
            const select = editor.options.cloneNode(true);
            select.options[0].textContent = 'Use item colour';
            setColourValue(select, hasOwn(colours, variation) ? colours[variation] : '');
            select.addEventListener('change', () => {
              editor.set(variation, select.value);
              renderChoices(true);
              variationColourStatus.textContent = 'Select Save colours to apply your changes.';
              [...variationGrid.children].find(tile => tile.textContent === variation)?.focus();
            });
            openColourDialog(select, `Tile colour for ${variation}`);
            return;
          }
          if (button.disabled || pence === null) return;
          if (addItem({...item, name: `${item.name} · ${variation}`, variation, pence})) {
            const quantity = items.filter(line => line.product_id === item.product_id && line.variation === variation)
              .reduce((total, line) => total + line.quantity, 0);
            variationBasketStatus.textContent = `${variation} added. ${quantity} in basket.`;
          } else {
            variationBasketStatus.textContent = get('pos-error').textContent;
          }
        });
        return choice;
      }));
    }
    showVariations = renderChoices;
    savePickerColours = async () => {
      const changes = colourChanges();
      if (variationSaving || !changes.length) return;
      variationSaving = true;
      const cancel = picker.querySelector('[data-pos-library-close]');
      cancel.disabled = editVariationColours.disabled = true;
      variationColourStatus.textContent = 'Saving colours…';
      renderChoices(true);
      const body = new FormData();
      body.set('csrf_token', batchForm.elements.csrf_token.value);
      body.set('changes', JSON.stringify(Object.fromEntries(changes)));
      try {
        const response = await fetch(button.dataset.variationSaveUrl, {
          method: 'POST', body, headers: {Accept: 'application/json'}
        });
        if (response.redirected) throw new Error('Sign in again before saving colours.');
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Could not save colours.');
        button.dataset.variationColours = JSON.stringify(result.colours);
        editor.saved(result.colours, variations);
        variationColourStatus.textContent = 'Colours saved.';
      } catch (error) {
        variationColourStatus.textContent = error instanceof SyntaxError ? 'Could not save colours. Try again.' : error.message;
      } finally {
        variationSaving = false;
        cancel.disabled = editVariationColours.disabled = false;
        renderChoices(true);
        editVariationColours.focus();
      }
    };
    if (editVariationColours) {
      editVariationColours.setAttribute('aria-pressed', 'false');
      editVariationColours.textContent = 'Edit colours';
      variationColourStatus.hidden = true;
    }
    renderChoices(false);
    picker.showModal();
    variationGrid.querySelector('button')?.focus();
  }));
  const sellingGrid = library.querySelector('.pos-product-grid');
  function sortFavourites() {
    // Keep one original tile per product; saved manager order is preserved inside
    // the favourites and ordinary-item groups. The manager's reorder UI is unchanged.
    const ordered = new Map(products.map(button => [Number(button.dataset.productId), button]));
    const first = productOrder.map(id=>ordered.get(id)).filter(Boolean);
    sellingGrid.append(...[...first.filter(b=>b.dataset.productShortcut==='true'),
      ...first.filter(b=>b.dataset.productShortcut!=='true')].map(b=>b.closest('.pos-product-entry')));
  }
  sortFavourites();
  const mobileColumns = get('pos-mobile-columns');
  if (mobileColumns) {
    try {
      const saved = localStorage.getItem('clpaints-pos-mobile-columns');
      if (saved === '2' || saved === '3') mobileColumns.value = saved;
    } catch (_) {}
    sellingGrid.dataset.mobileColumns = mobileColumns.value;
    mobileColumns.addEventListener('change', () => {
      if (!['2','3'].includes(mobileColumns.value)) return;
      sellingGrid.dataset.mobileColumns = mobileColumns.value;
      try { localStorage.setItem('clpaints-pos-mobile-columns', mobileColumns.value); } catch (_) {}
    });
  }
  const editFavourites = get('pos-edit-favourites');
  const favouriteStatus = get('pos-favourites-status');
  function updatePin(button, pinned) {
    button.dataset.productShortcut = String(pinned);
    button.querySelector('strong').textContent = (pinned ? '★ ' : '')+button.dataset.productName;
    const pin = button.closest('.pos-product-entry').querySelector('[data-pos-favourite-url]');
    if (pin) {
      pin.setAttribute('aria-pressed', String(pinned));
      pin.setAttribute('aria-label', (pinned?'Unpin ':'Pin ')+button.dataset.productName);
      pin.textContent = pinned?'★ Unpin':'☆ Pin';
    }
  }
  if (editFavourites) {
    for (const button of products) {
      const pin = button.closest('.pos-product-entry').querySelector('[data-pos-favourite-url]');
      if (!pin) continue;
      updatePin(button,button.dataset.productShortcut==='true');
      pin.addEventListener('click', async () => {
        if (pin.disabled) return;
        pin.disabled = true;
        const pinned = button.dataset.productShortcut !== 'true';
        try {
          const response = await fetch(pin.dataset.posFavouriteUrl, {method:'POST',
            credentials:'same-origin',headers:{Accept:'application/json'},
            body:new URLSearchParams({csrf_token:get('pos-checkout').elements.csrf_token.value,favourite:pinned?'yes':'no'})});
          if (response.redirected || !response.ok) throw new Error('Could not save favourite.');
          const result = await response.json();
          if (Number(result.product_id)!==Number(button.dataset.productId) || typeof result.favourite!=='boolean')
            throw new Error('Could not confirm favourite.');
          updatePin(button,result.favourite);
          favouriteEditors.get(button.dataset.productId)?.(result.favourite);
          sortFavourites();filterProducts();render();
          favouriteStatus.hidden = false;
          favouriteStatus.textContent = button.dataset.productName+(result.favourite?' pinned to the top.':' unpinned.');
        } catch (_) {
          favouriteStatus.hidden=false;
          favouriteStatus.textContent='Could not save this favourite. Try again.';
        } finally {
          pin.disabled=false;
          if (!pin.hidden && !pin.closest('.pos-product-entry').hidden) pin.focus({preventScroll:true});
        }
      });
    }
    editFavourites.addEventListener('click', () => {
      const enabled = editFavourites.getAttribute('aria-pressed') !== 'true';
      editFavourites.setAttribute('aria-pressed', String(enabled));
      editFavourites.textContent = enabled?'Done editing favourites':'Edit favourites';
      favouriteStatus.hidden=!enabled;
      if (enabled) favouriteStatus.textContent='Pin or unpin items below. Changes are saved for every till.';
      library.querySelectorAll('[data-pos-favourite-url]').forEach(pin => {pin.hidden=!enabled;});
    });
  }
  function updateEventSummary() {
    const selected=get('pos-trading-event')?.selectedOptions[0];
    const timer=get('pos-booking-timer')?.selectedOptions[0];
    const label=get('pos-event-selection-label');
    if(label) label.textContent=selected?.value ? selected.textContent.trim() :
      timer?.value ? timer.textContent.trim()+' · Timer only' : 'Daily till';
  }
  get('pos-trading-event')?.addEventListener('change',updateEventSummary);
  get('pos-booking-timer')?.addEventListener('change',updateEventSummary);
  updateEventSummary();
  function filterProducts() {
    const query = get('pos-library-search').value.trim().toLowerCase();
    const category=get('pos-product-category')?.value || '';
    const shortcuts=get('pos-shortcuts-only')?.checked;
    products.forEach(button => {
      const matches = button.dataset.productName.toLowerCase().includes(query) ||
        (query && JSON.parse(button.dataset.variations || '[]').some(name => name.toLowerCase().includes(query)));
      button.hidden = button.dataset.archived === 'true' || !matches ||
        (category && button.dataset.productCategory!==category) || (shortcuts && button.dataset.productShortcut!=='true');
      button.closest('.pos-product-entry').hidden = button.hidden;
    });
    get('pos-library-status').textContent = `${products.filter(button => !button.closest('.pos-product-entry').hidden).length} items shown`;
    const filterCount = get('pos-active-filter-count');
    if (filterCount) {
      const active = Number(Boolean(category))+Number(Boolean(shortcuts));
      filterCount.hidden = !active;
      filterCount.textContent = active || '';
    }
  }
  get('pos-library-search')?.addEventListener('input',filterProducts);
  get('pos-product-category')?.addEventListener('change',filterProducts);
  const eventMenuButton = get('pos-save-event-menu');
  const eventMenuKey = () => {
    const eventId = get('pos-trading-event')?.value;
    return eventId ? `clpaints-pos-menu-${eventId}` : null;
  };
  function loadEventMenu() {
    const key = eventMenuKey();
    if (eventMenuButton) eventMenuButton.hidden = !key;
    let menu;
    try { if (key) menu = JSON.parse(localStorage.getItem(key)); } catch (_) {}
    const category = get('pos-product-category');
    category.value = [...category.options].some(option => option.value === menu?.category) ? menu.category : '';
    get('pos-shortcuts-only').checked = menu?.quickOnly === true;
    get('pos-library-search').value = '';
    filterProducts();
  }
  get('pos-trading-event')?.addEventListener('change', loadEventMenu);
  eventMenuButton?.addEventListener('click', () => {
    const key = eventMenuKey();
    if (!key) return;
    try {
      localStorage.setItem(key, JSON.stringify({
        category: get('pos-product-category').value,
        quickOnly: get('pos-shortcuts-only').checked,
      }));
      get('pos-library-status').textContent = 'Item filters saved for this event on this device.';
    } catch (_) {
      get('pos-library-status').textContent = 'This browser could not save the event filters.';
    }
  });
  get('pos-show-all-items').addEventListener('click', () => {
    get('pos-library-search').value = '';
    get('pos-product-category').value = '';
    get('pos-shortcuts-only').checked = false;
    filterProducts();
  });
  loadEventMenu();
  let refreshingStock = false;
  setInterval(async () => {
    if (document.hidden || refreshingStock || !products.length) return;
    refreshingStock = true;
    try {
      const response = await fetch(get('pos-library').dataset.stockUrl, {
        cache: 'no-store', headers: {Accept: 'application/json', 'X-Portal-Refresh': '1'}
      });
      if (!response.ok || response.redirected) return;
      const stock = await response.json();
      let archiveChanged = false;
      products.forEach(button => {
        const entry = stock[button.dataset.productId];
        const archived = Boolean(entry?.archived);
        if (archived !== (button.dataset.archived === 'true')) archiveChanged = true;
        button.dataset.archived = String(archived);
        button.disabled = archived || entry?.available === 0;
        button.dataset.variationStock = JSON.stringify(entry?.variations || {});
        button.dataset.sharedStock = entry?.shared ?? '';
        let warning = button.querySelector('.pos-stock-warning');
        if (!warning && entry?.low) {
          warning = document.createElement('span');
          warning.className = 'pos-stock-warning';
          button.append(warning);
        }
        if (warning) {
          warning.hidden = !entry?.low;
          warning.textContent = entry?.low ? (entry.available ? `Low stock · ${entry.available} left` : 'Out of stock') : '';
        }
      });
      if (archiveChanged) filterProducts();
    } catch (_) {
      // Leave the last available stock information in place until the next refresh.
    } finally {
      refreshingStock = false;
    }
  }, 5000);
  get('pos-shortcuts-only')?.addEventListener('change',filterProducts);
  const waiverResults = get('pos-waiver-results');
  const waiverDialog = get('pos-waiver-panel');
  const giveawayDialog = get('pos-giveaway-dialog');
  if (typeof giveawayDialog?.showModal === 'function') {
    const frame = get('pos-giveaway-frame');
    let trigger;
    get('pos-popup').addEventListener('click', event => {
      const link = event.target.closest('a[data-pos-giveaway]');
      if (!link?.href || event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      const url = new URL(link.href);
      if (url.origin !== location.origin) return;
      event.preventDefault();
      trigger = link;
      url.searchParams.set('embedded', '1');
      frame.src = url;
      giveawayDialog.showModal();
    });
    get('pos-giveaway-close').addEventListener('click', () => giveawayDialog.close());
    giveawayDialog.addEventListener('close', () => {
      if (giveawayDialog.open) return;
      frame.removeAttribute('src');
      if (trigger === get('pos-basket-giveaway') && !trigger.hidden) trigger.focus();
      else if (waiverDialog.open) get('pos-query').focus();
      trigger = null;
    });
  }
  function linkWaiver(button) {
    const participant = button.closest('.pos-waiver')?.querySelector('.pos-participant');
    const paintedPeople = [...button.closest('.pos-waiver').querySelectorAll('.pos-paint-person:checked')].map(field=>({id:field.value,name:field.dataset.personName}));
    waiver = {id:button.dataset.waiverId, label:button.dataset.waiverLabel,
      paintedPeople,
      participantAgeEligible:participant?.selectedOptions[0]?.dataset.ageEligible !== 'false',
      participantId:participant?.value || '', participantName:participant?.value ? participant.selectedOptions[0].textContent : '',
      people:participant ? [...participant.options].filter(option=>option.value && option.dataset.ageEligible !== 'false').map(option=>({id:option.value,name:option.textContent,points:option.dataset.points || '0'})) : []}; render();
    updateLoyalty(participant ? [...participant.options].filter(option => option.value) : [], participant?.value || '');
    if(paintedPeople.length){
      document.querySelectorAll('input[name=loyalty_participant_id]').forEach(field=>{field.checked=!field.disabled && paintedPeople.some(person=>person.id===field.value) && Number(waiver.people.find(person=>person.id===field.value)?.points || 0)<3;});
      updateSaleOptions();
    }
    const receiptEmail = get('pos-receipt-email');
    if (!receiptEmail.value || receiptEmail.value === receiptEmail.dataset.prefilled) {
      receiptEmail.value = button.dataset.waiverEmail || '';
      receiptEmail.dataset.prefilled = receiptEmail.value;
    }
    if (waiverDialog.open) waiverDialog.close();
  }
  waiverResults.addEventListener('click', event => {
    const button = event.target.closest('button[data-waiver-id]');
    if (button && waiverResults.contains(button)) linkWaiver(button);
  });
  waiverResults.addEventListener('change', event => {
    if(event.target.matches('.pos-paint-person')){
      const row=event.target.closest('.pos-waiver'), selected=[...row.querySelectorAll('.pos-paint-person:checked')], choice=row.querySelector('.pos-participant');
      if(choice)choice.value=selected.length===1?selected[0].value:'';
      return;
    }
    const select = event.target.closest('.pos-participant');
    if (!select) return;
    const button = select.closest('.pos-waiver').querySelector('[data-waiver-id]');
    if (waiver?.id === button.dataset.waiverId) button.click();
  });
  const searchForm = get('pos-search'), searchInput = get('pos-query');
  const waiverCreateDialog = get('pos-waiver-create-dialog');
  if (typeof waiverCreateDialog?.showModal === 'function') {
    const launch = get('pos-new-waiver');
    const frame = get('pos-waiver-create-frame');
    const status = get('pos-waiver-create-status');
    let pending;
    let linked = false;
    function showSavedReference(reference) {
      status.textContent = `Waiver ${reference} saved. Search this reference to link it to the basket.`;
      status.hidden = false;
    }
    launch.addEventListener('click', event => {
      if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      const url = new URL(launch.href);
      if (url.origin !== location.origin) return;
      event.preventDefault();
      status.hidden = true;
      linked = false;
      url.searchParams.set('embedded', '1');
      frame.src = url;
      waiverCreateDialog.showModal();
    });
    get('pos-waiver-create-close').addEventListener('click', () => waiverCreateDialog.close());
    waiverCreateDialog.addEventListener('close', () => {
      if (waiverCreateDialog.open) return;
      frame.removeAttribute('src');
      if (pending) {
        pending.controller.abort();
        showSavedReference(pending.reference);
        pending = null;
      }
      if (!linked) launch.focus();
    });
    window.addEventListener('message', async event => {
      const data = event.data;
      if (!waiverCreateDialog.open || pending || event.origin !== location.origin || event.source !== frame.contentWindow ||
          data?.type !== 'pos-waiver-created' || !Number.isSafeInteger(data.waiverId) || data.waiverId < 1 ||
          typeof data.reference !== 'string' || !data.reference) return;
      const operation = {controller: new AbortController(), reference: data.reference};
      pending = operation;
      let button;
      try {
        const url = new URL(searchForm.dataset.searchUrl, location.href);
        url.searchParams.set('waiver_id', String(data.waiverId));
        const response = await fetch(url, {signal: operation.controller.signal, credentials: 'same-origin',
          cache: 'no-store', headers: {Accept: 'application/json'}});
        if (!response.ok || response.redirected) throw new Error('Waiver lookup unavailable');
        const result = await response.json();
        if (pending !== operation || !waiverCreateDialog.open) return;
        const template = document.createElement('template');
        template.innerHTML = result.html;
        button = template.content.querySelector(`button[data-waiver-id="${data.waiverId}"]`);
        if (!button) throw new Error('Waiver unavailable for linking');
      } catch (_) {
        if (pending !== operation || !waiverCreateDialog.open) return;
        pending = null;
        showSavedReference(operation.reference);
        waiverCreateDialog.close();
        return;
      }
      pending = null;
      linked = true;
      waiverCreateDialog.close();
      linkWaiver(button);
    });
  }
  const searchStatus = get('pos-waiver-search-status'), recentWaivers = get('pos-recent-waivers');
  const searchAllWaivers = get('pos-search-all-waivers');
  let searchTimer, searchController, lastWaiverHtml, searchVersion = 0;
  async function searchWaivers(version, background = false) {
    const query = searchInput.value.trim();
    searchAllWaivers.hidden = !recentWaivers.checked;
    if (!query && !recentWaivers.checked) {
      lastWaiverHtml = null;
      waiverResults.replaceChildren();
      searchStatus.textContent = 'Start typing a name, email or waiver reference.';
      waiverResults.removeAttribute('aria-busy');
      return;
    }
    searchController = new AbortController();
    searchStatus.textContent = 'Searching waivers…';
    waiverResults.setAttribute('aria-busy', 'true');
    try {
      const url = new URL(searchForm.dataset.searchUrl, location.href);
      url.searchParams.set('q', query);
      url.searchParams.set('recent', recentWaivers.checked ? '1' : '0');
      const headers = {Accept: 'application/json'};
      if (background) headers['X-Portal-Refresh'] = '1';
      const response = await fetch(url, {signal:searchController.signal, credentials:'same-origin', cache:'no-store', headers});
      if (!response.ok || response.redirected) throw new Error('Search unavailable');
      const data = await response.json();
      if (version !== searchVersion) return;
      if (typeof data.html !== 'string' || !Number.isInteger(data.count)) throw new Error('Invalid search response');
      if (data.html !== lastWaiverHtml && (!background || (!waiverResults.contains(document.activeElement) && !waiverResults.querySelector('.pos-paint-person:checked')))) {
        lastWaiverHtml = data.html;
        waiverResults.innerHTML = data.html;
        if (!background) waiverResults.scrollTop = 0;
      }
      searchStatus.textContent = `${data.count === 30 ? 'Showing the latest ' : ''}${data.count} matching waiver${data.count === 1 ? '' : 's'}${recentWaivers.checked ? ' completed in the last 24 hours. Older waivers are hidden.' : ' across all completion dates.'}`;
    } catch (error) {
      if (version !== searchVersion || error.name === 'AbortError' || background) return;
      lastWaiverHtml = null;
      waiverResults.replaceChildren();
      searchStatus.textContent = 'Could not update waiver results. Check your connection or sign-in, then try Search again.';
    } finally {
      if (version === searchVersion) waiverResults.removeAttribute('aria-busy');
    }
  }
  function queueWaiverSearch(immediate = false) {
    clearTimeout(searchTimer);
    searchController?.abort();
    const version = ++searchVersion;
    if (immediate || !searchInput.value.trim()) searchWaivers(version);
    else searchTimer = setTimeout(() => searchWaivers(version), 200);
  }
  recentWaivers.addEventListener('change', () => queueWaiverSearch(true));
  searchAllWaivers.addEventListener('click', () => { recentWaivers.checked = false; queueWaiverSearch(true); });
  setInterval(() => {
    if (!document.hidden && waiverDialog.open && (recentWaivers.checked || searchInput.value.trim()) &&
        !waiverResults.hasAttribute('aria-busy')) searchWaivers(++searchVersion, true);
  }, 3000);
  searchInput.addEventListener('input', event => { recentWaivers.checked = false; if (!event.isComposing) queueWaiverSearch(); });
  searchInput.addEventListener('compositionend', () => { recentWaivers.checked = false; queueWaiverSearch(); });
  searchInput.addEventListener('keydown',event=>{
    if(event.key==='ArrowDown'){
      const first=waiverResults.querySelector('button[data-waiver-id]')||waiverResults.querySelector('a');
      if(first){event.preventDefault();first.focus();}
    }
  });
  searchForm.addEventListener('submit', event => { event.preventDefault(); queueWaiverSearch(true); });
  const showWaivers = () => document.dispatchEvent(new Event('pos-waivers-open'));
  get('pos-change-waiver')?.addEventListener('click',showWaivers);
  get('pos-checkout-waiver-action')?.addEventListener('click',showWaivers);
  get('pos-clear-waiver').onclick = () => {
    waiver = null;
    const receiptEmail = get('pos-receipt-email');
    if (receiptEmail.value === receiptEmail.dataset.prefilled) receiptEmail.value = '';
    delete receiptEmail.dataset.prefilled;
    render();
    updateLoyalty();
  };
  get('pos-clear-basket').onclick = () => {
    clearUndo();
    items = [];
    if (isRecovery()) get('pos-checkout').elements.sale_token.value = newSaleToken;
    get('pos-error').textContent = '';
    render();
    if (get('pos-library-status')) get('pos-library-status').textContent = 'Basket cleared.';
  };
  get('pos-cash-open').onclick = () => {
    get('pos-cash-panel').hidden = false;
    get('pos-cash-open').setAttribute('aria-expanded', 'true');
    get('pos-cash-tender').disabled = false;
    updateCash();
    get('pos-cash-tender').focus();
  };
  get('pos-cash-tender').addEventListener('input', updateCash);
  get('pos-cash-keypad').addEventListener('click', event => {
    const button = event.target.closest('[data-cash-key]');
    if (!button) return;
    const tender = get('pos-cash-tender');
    const key = button.dataset.cashKey;
    let start = tender.selectionStart;
    let end = tender.selectionEnd;
    let replacement = key;
    if (key === 'clear') {
      start = 0;
      end = tender.value.length;
      replacement = '';
    } else if (key === 'backspace') {
      if (start === end) start = Math.max(0, start - 1);
      replacement = '';
    } else if (key === '.' && start === 0) {
      replacement = '0.';
    }
    const next = tender.value.slice(0, start) + replacement + tender.value.slice(end);
    if (replacement && !/^\d{0,6}(\.\d{0,2})?$/.test(next)) return;
    tender.setRangeText(replacement, start, end, 'end');
    tender.focus({preventScroll: true});
    updateCash();
  });
  document.querySelectorAll('[data-cash-tender]').forEach(button => button.addEventListener('click', () => {
    const total = amountDue();
    get('pos-cash-tender').value = button.dataset.cashTender === 'exact' ? (total/100).toFixed(2) : Number(button.dataset.cashTender).toFixed(2);
    updateCash();
  }));
  get('pos-cash-cancel').onclick = () => { closeCash(); get('pos-cash-open').focus(); };
  if (get('pos-hold-basket')) {
    const base = get('pos-hold-basket').dataset.heldUrl;
    const feedback = get('pos-held-status');
    const api = async (path, payload) => {
      const response = await fetch(path,{method:payload ? 'POST':'GET',credentials:'same-origin',cache:'no-store',
        headers:{Accept:'application/json',...(payload ? {'Content-Type':'application/json'} : {})},
        ...(payload ? {body:JSON.stringify({...payload,csrf_token:get('pos-checkout').elements.csrf_token.value})} : {})});
      if (!response.ok || response.redirected) throw new Error('Could not save or load this basket. Check your sign-in and try again.');
      return response.json();
    };
    const refresh = async () => {
      try {
        const data = await api(base);
        get('pos-held-list').replaceChildren();
        data.baskets.forEach(basket => {
          const row = document.createElement('div'); row.className='pos-held-row';
          const label = document.createElement('span');label.textContent=basket.label+(basket.status==='Resumed' ? ' · Previously resumed, not yet paid' : '');
          const resume = document.createElement('button');resume.type='button';resume.textContent='Resume';
          resume.onclick = async () => {
            if (items.length) {feedback.textContent='Hold or clear the current basket before resuming another.';return;}
            resume.disabled=true;
            try {
              const data=await api(base+'/'+basket.id+'/resume',{}), saved=data.payload;
              clearUndo();
              const savedTiles = saved.items.filter(item => Number.isSafeInteger(item.product_id) && item.product_id > 0);
              items=savedTiles.map(item=>({name:item.name,quantity:item.quantity,pence:Math.round(Number(item.price)*100),...(item.product_id ? {product_id:item.product_id} : {}), variation:item.variation}));
              waiver=saved.waiver || null;
              get('pos-checkout').elements.sale_token.value=data.sale_token;
              get('pos-receipt-requested').checked=!!saved.receipt_requested;
              get('pos-receipt-email').value=saved.receipt_email || '';
              // The till's current event applies when resuming a held basket.
              updateEventSelection();
              const people=(saved.loyalty_people || []);
              updateLoyalty(people.map(person=>({value:String(person.id),textContent:person.name,dataset:{points:String(person.points || 0)}})),waiver?.participantId || '');
              document.querySelectorAll('input[name=loyalty_participant_id]').forEach(field=>{field.checked=people.some(person=>String(person.id)===field.value && person.checked);});
              updateEventSelection();
              updateReceipt();render();
              document.dispatchEvent(new Event('pos-basket-open'));
              feedback.textContent = savedTiles.length === saved.items.length
                ? 'Basket resumed. Check prices, waiver validity and event before payment.'
                : 'Custom lines were skipped. Add any missing items from till tiles.';
            } catch(error) {feedback.textContent=error.message;}
            resume.disabled=false;
          };
          row.append(label,resume);get('pos-held-list').append(row);
        });
        if (!data.baskets.length) get('pos-held-list').textContent='No held baskets.';
      } catch(error) {feedback.textContent=error.message;}
    };
    get('pos-refresh-held').onclick=refresh;
    get('pos-held-controls').addEventListener('toggle',()=>{if(get('pos-held-controls').open)refresh();});
    get('pos-hold-basket').onclick=async () => {
      if (isRecovery()) {feedback.textContent='Complete or clear the restored basket first; it is tied to the previous failed checkout.';return;}
      const label=get('pos-hold-label').value.trim();
      if (!label) {feedback.textContent='Enter a name for this held basket.';return;}
      get('pos-hold-basket').disabled=true;
      try {
        const data=await api(base,{label,items:JSON.parse(get('pos-items').value),waiver,
          receipt_email:get('pos-receipt-email').value,receipt_requested:get('pos-receipt-requested').checked,
          trading_event_id:get('pos-trading-event')?.value || '',loyalty_event_id:get('pos-loyalty-event')?.value || '',
          loyalty_people:(waiver?.people || []).map(person=>({...person,checked:[...document.querySelectorAll('input[name=loyalty_participant_id]')].some(field=>field.value===String(person.id)&&field.checked)}))});
        clearUndo();items=[];waiver=null;closeCash();updateLoyalty();get('pos-receipt-requested').checked=false;get('pos-receipt-email').value='';updateReceipt();
        get('pos-checkout').elements.sale_token.value=data.next_sale_token;
        get('pos-hold-label').value='';render();
        feedback.textContent='Basket held. Ready for the next customer.';await refresh();
      } catch(error) {feedback.textContent=error.message;render();}
    };
  }
  get('pos-checkout').addEventListener('change', updateSaleOptions);
  get('pos-checkout').addEventListener('invalid', event => {
    if (get('pos-sale-options').contains(event.target)) get('pos-sale-options').open = true;
  }, true);
  get('pos-checkout').addEventListener('submit', event => {
    if (connectionLost || !navigator.onLine) { event.preventDefault(); get('pos-error').textContent = 'Reconnect to the till server before taking payment. If a customer already tapped their card, check pending payments before charging again.'; checkConnection(); return; }
    if(savingTillEvent){event.preventDefault();get('pos-error').textContent='Please wait while the till event is saved, then try payment again.';return;}
    const gate=paintGate();
    if(gate.error){event.preventDefault();updateSaleOptions();get('pos-checkout-waiver-action')?.focus();return;}
    const eventField = get('pos-trading-event');
    if (eventField) {
      eventField.required = !!document.querySelector('input[name=loyalty_participant_id]:checked');
      if (!eventField.checkValidity()) {
        event.preventDefault();
        get('pos-sale-options').open = true;
        eventField.reportValidity();
        return;
      }
    }
    if (get('pos-receipt-requested').checked && !get('pos-receipt-email').checkValidity()) {
      event.preventDefault();
      get('pos-sale-options').open = true;
      get('pos-receipt-email').reportValidity();
      return;
    }
    if (event.submitter?.value === 'Cash') {
      updateCash();
      if (get('pos-cash-panel').hidden || get('pos-cash-confirm').disabled) { event.preventDefault(); return; }
    }
    // Remove the draft only when a sale page is reached, so failed submissions can recover.
    clearUndo();
    try { sessionStorage.setItem('clpaints-pos-submitted', get('pos-checkout').elements.sale_token.value); } catch (_) {}
  });
  const recoveryPayload = get('pos-recovery-payload');
  if (recoveryPayload) {
    const message = get('pos-recovery-message'), apply = get('pos-recovery-apply');
    try {
      const recovery = JSON.parse(recoveryPayload.textContent);
      const removeRecoveryParam = () => {
        const url = new URL(location.href); url.searchParams.delete('restore_sale');
        history.replaceState(history.state, '', url);
      };
      const restoreBasket = () => {
        if (items.length) {
          message.textContent = 'Hold or clear the current basket before restoring this checkout.';
          apply.hidden = false; return;
        }
        clearUndo();
        items = recovery.items;
        get('pos-checkout').elements.sale_token.value = recovery.sale_token;
        waiver = null; closeCash(); updateLoyalty();
        get('pos-receipt-requested').checked = false;
        get('pos-receipt-email').value = ''; delete get('pos-receipt-email').dataset.prefilled;
        updateReceipt(); updateEventSelection(); render();
        apply.hidden = true;
        message.textContent = `Basket from sale #${recovery.sale_id} restored. ${recovery.changed ? 'Prices or discounts have changed; ' : ''}review current prices, re-link any waiver and select the payment method again. No charge has been made. Finish or clear this basket before holding another.`;
        removeRecoveryParam();
        document.dispatchEvent(new Event('pos-basket-open'));
      };
      apply.onclick = restoreBasket;
      if (isRecovery() && get('pos-checkout').elements.sale_token.value === recovery.sale_token && items.length) {
        message.textContent = 'This recovered basket is already open. Your edits have been kept; review it before payment.';
        removeRecoveryParam();
      } else restoreBasket();
    } catch (_) { message.textContent = 'This basket could not be restored. Review the sale and current item library.'; }
  }
  updateReceipt();
  updateEventSelection();
  render();
})();
