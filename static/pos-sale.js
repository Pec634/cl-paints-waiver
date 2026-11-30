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
  if (launch) {
    once('clpaints-pos-reader-' + sale.dataset.reference, () => location.assign(launch.href));
  }
  let checking = false, attempts = 0, finished = false;
  const checkPayment = async () => {
    if (!verify || checking || finished || document.hidden) return;
    checking = true;
    if (feedback) feedback.textContent = 'Checking payment with SumUp…';
    try {
      const response = await fetch(verify.action, {method:'POST', body:new FormData(verify), headers:{Accept:'application/json'}, credentials:'same-origin'});
      if (response.redirected || !response.ok) throw new Error('Payment check unavailable');
      const result = await response.json();
      if (result.status === 'Paid' && result.next_url) {
        showPaymentState('paid', 'Payment received', 'SumUp has confirmed this payment.');
        finished = true;
        location.replace(result.next_url);
        return;
      }
      if (result.status === 'Failed') {
        showPaymentState('failed', 'Payment failed', 'Payment was declined or cancelled. This sale has not been paid.');
        finished = true;
        if (feedback) feedback.textContent = 'Payment was declined or cancelled. This sale has not been paid.';
        return;
      }
      showPaymentState('pending', 'Waiting for card payment', 'SumUp has not confirmed payment yet. Check this sale before attempting another payment.');
    } catch (_) {
      showPaymentState('pending', 'Payment confirmation unavailable', 'Check your connection. Do not take another payment until this sale has been checked.');
      if (feedback) feedback.textContent = 'Payment is not confirmed yet. Retrying automatically. Do not take another payment for this sale.';
    } finally { checking = false; }
    if (++attempts < 60) window.setTimeout(checkPayment, 2000);
    else if (feedback) feedback.textContent = 'Payment could not be confirmed. Use “Check payment with SumUp” to retry. Payment status is still unknown; check before taking another payment.';
  };
  if (verify && !launch) checkPayment();
  document.addEventListener('visibilitychange', () => { if (!document.hidden && verify) checkPayment(); });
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
