(() => {
  const sale = document.getElementById('pos-sale-reference');
  const start = document.querySelector('[data-reader-start]');
  const launch = document.querySelector('[data-reader-launch]');
  const verify = document.querySelector('[data-payment-verify]');
  const feedback = document.getElementById('pos-verification-status');
  const paymentState = document.getElementById('pos-payment-state');
  const showPaymentState = (state, title, message) => {
    if (!paymentState) return;
    paymentState.dataset.state = state;
    paymentState.querySelector('strong').textContent = title;
    paymentState.querySelector('p').textContent = message;
  };
  const once = (key, action) => {
    try {
      if (sessionStorage.getItem(key)) return;
      sessionStorage.setItem(key, '1');
    } catch (_) {}
    action();
  };
  if (start?.dataset.autoStart === 'true') {
    once('clpaints-pos-start-' + sale.dataset.reference, () => start.requestSubmit());
  }
  if (verify && !launch) {
    const transactionCode = new URLSearchParams(location.hash.slice(1)).get('sumup_transaction');
    let checking = false, finished = false, attempts = 0, retryTimer;
    const canRetry = () => !document.hidden && navigator.onLine;
    const resumeCheck = () => {
      clearTimeout(retryTimer);
      if (canRetry()) checkPayment();
    };
    async function checkPayment() {
      if (checking || finished) return;
      checking = true;
      if (feedback) feedback.textContent = 'Checking payment with SumUp…';
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 30000);
      try {
        const body = new FormData(verify);
        if (transactionCode && /^[A-Za-z0-9_-]{1,100}$/.test(transactionCode)) {
          body.set('transaction_code', transactionCode);
        }
        const response = await fetch(verify.action, {
          method: 'POST', body, headers: {Accept: 'application/json'},
          credentials: 'same-origin', signal: controller.signal
        });
        if (response.redirected || !response.ok) throw new Error('Payment check unavailable');
        const result = await response.json();
        if (result.status === 'Paid' && result.next_url) {
          finished = true;
          showPaymentState('paid', 'Payment received', 'SumUp has confirmed this payment.');
          location.replace(result.next_url);
        } else if (['Cancelled', 'Failed'].includes(result.status)) {
          finished = true;
          showPaymentState('failed', result.status === 'Cancelled' ? 'Order cancelled' : 'Payment failed', 'This sale has not been paid.');
          location.replace(sale.dataset.saleUrl + '?review=1');
        } else if (result.status === 'Cancellation review') {
          showPaymentState('pending', 'Order cancelled · payment check outstanding', 'This order is in History. SumUp verification continues; confirm its outcome before charging again.');
          if (feedback) feedback.textContent = '';
        } else {
          showPaymentState('pending', 'Card payment unconfirmed', 'The till is checking this payment automatically. Confirm its outcome before charging again.');
          if (feedback) feedback.textContent = '';
        }
      } catch (_) {
        if (paymentState?.querySelector('strong')?.textContent.startsWith('Order cancelled')) {
          showPaymentState('pending', 'Order cancelled · payment check outstanding', 'SumUp checks will retry when connected. Confirm the outcome before charging again.');
        } else showPaymentState('pending', 'Payment confirmation unavailable', 'The till will retry when it can connect. Confirm this payment before charging again.');
        if (feedback) feedback.textContent = '';
      } finally {
        clearTimeout(timeout);
        checking = false;
        attempts++;
        if (!finished && canRetry()) retryTimer = setTimeout(resumeCheck, attempts < 10 ? 2000 : 15000);
      }
    }
    document.addEventListener('visibilitychange', resumeCheck);
    window.addEventListener('online', resumeCheck);
    window.addEventListener('offline', resumeCheck);
    window.addEventListener('pageshow', event => { if (event.persisted) resumeCheck(); });
    checkPayment();
  }
  if (sale?.dataset.paidConfirmed === 'true') {
    const deadline = Date.now() + 5000;
    const count = document.getElementById('pos-return-countdown');
    const next = () => location.replace(sale.dataset.nextTillUrl);
    window.setTimeout(next, 5000);
    window.setInterval(() => { if(count) count.textContent = String(Math.max(0, Math.ceil((deadline-Date.now())/1000))); }, 1000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() >= deadline) next(); });
  }
  if (sale?.dataset.paymentTimeLeft) {
    const deadline = Date.now() + Number(sale.dataset.paymentTimeLeft);
    const expire = () => location.replace(sale.dataset.tillUrl);
    window.setTimeout(expire, Number(sale.dataset.paymentTimeLeft));
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && Date.now() >= deadline) expire();
    });
  }
  const form = document.querySelector('[data-refund-form]');
  if (form) {
    const fields = [...form.querySelectorAll('[data-refund-price]')];
    const update = () => {
      const total = fields.reduce((sum,field) => sum+Number(field.value)*Number(field.dataset.refundPrice),0);
      form.querySelector('[data-refund-total]').textContent = 'Refund total £'+(total/100).toFixed(2);
    };
    const all = form.querySelector('[data-refund-all]');
    all.hidden = false;
    all.onclick = () => { fields.forEach(field => { field.value=field.max; }); update(); };
    fields.forEach(field => field.addEventListener('input',update));
  }
  try {
    const submitted = sessionStorage.getItem('clpaints-pos-submitted');
    if (sale && 'POS-' + submitted === sale.dataset.reference) {
      sessionStorage.removeItem('clpaints-pos-draft');
      sessionStorage.removeItem('clpaints-pos-submitted');
    }
  } catch (_) {}
})();
