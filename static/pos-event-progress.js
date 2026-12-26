(() => {
  const strip = document.getElementById('pos-event-progress');
  const event = document.getElementById('pos-trading-event');
  if (!strip || !event) return;
  const clock = document.getElementById('pos-progress-clock');
  const error = document.getElementById('pos-progress-error');
  const sync = document.getElementById('pos-progress-sync');
  const history = document.getElementById('pos-progress-history');
  const historyList = document.getElementById('pos-progress-history-list');
  const controls = [...strip.querySelectorAll('[data-delta]')];
  const adjustGroup = strip.querySelector('.pos-progress-adjust');
  const popup = document.getElementById('pos-popup');
  const timer = document.getElementById('pos-paint-timer');
  const elapsed = document.getElementById('pos-paint-elapsed');
  const toggle = document.getElementById('pos-paint-toggle');
  const discard = document.getElementById('pos-paint-cancel');
  const average = document.getElementById('pos-paint-average');
  const timings = new Map();
  let timedEvent, timing;
  const formatter = new Intl.DateTimeFormat('en-GB', {hour: 'numeric', minute: '2-digit', timeZone: 'Europe/London'});
  let progress, sequence = 0, saving = false, lastSynced = 0, syncFailed = false;

  function duration(milliseconds) {
    const seconds = Math.round(milliseconds / 1000);
    return Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
  }

  function drawTimer() {
    timer.hidden = !timedEvent;
    const summary = document.getElementById('pos-paint-summary');
    if (summary) {
      summary.hidden = !timedEvent || !timing?.start;
      if (!summary.hidden) summary.textContent = 'Painting '+duration(Math.max(0, Date.now() - timing.start));
    }
    if (!timedEvent) return;
    elapsed.textContent = duration(timing.start ? Math.max(0, Date.now() - timing.start) : timing.last || 0);
    toggle.textContent = timing.start ? 'Finish & record paint' : 'Start paint timer';
    discard.hidden = !timing.start;
    average.textContent = timing.count
      ? duration(timing.total / timing.count) + ' average across ' + timing.count + ' timed paints on this till'
      : 'No timed paints on this till yet';
  }

  function selectTimerEvent() {
    timedEvent = event.value;
    if (timedEvent && !timings.has(timedEvent)) {
      let saved;
      try { saved = JSON.parse(localStorage.getItem('pos-paint-timer:' + timedEvent)); } catch (_) {}
      timings.set(timedEvent, saved || {start: 0, last: 0, total: 0, count: 0});
    }
    timing = timings.get(timedEvent);
    drawTimer();
  }

  function saveTiming() {
    try { localStorage.setItem('pos-paint-timer:' + timedEvent, JSON.stringify(timing)); } catch (_) {}
    drawTimer();
  }

  toggle.addEventListener('click', () => {
    if (timing.start) {
      timing.last = Math.max(0, Date.now() - timing.start);
      timing.total += timing.last;
      timing.count++;
      timing.start = 0;
    } else {
      timing.start = Date.now();
    }
    saveTiming();
  });
  discard.addEventListener('click', () => {
    timing.start = 0;
    saveTiming();
  });

  function renderSync(now = Date.now()) {
    const stale = syncFailed || (!!lastSynced && now - lastSynced >= 30000);
    const time = lastSynced ? formatter.format(lastSynced) : '';
    const text = stale ? (time ? `Updates delayed · last synced ${time}` : 'No live data yet') :
      (time ? `Synced ${time}` : 'Syncing…');
    if (sync.textContent !== text) sync.textContent = text;
    sync.toggleAttribute('data-stale', stale);
    const manualAllowed = progress?.manual_allowed === true;
    adjustGroup.hidden = !manualAllowed;
    for (const button of controls) button.disabled = !manualAllowed || saving || stale || !progress ||
      (button.dataset.delta === '-1' && progress.total <= 0);
  }

  function renderHistory() {
    history.hidden = !progress;
    const changes = progress?.history || [];
    historyList.replaceChildren(...changes.map(change => {
      const item = document.createElement('li');
      item.textContent = `${change.delta > 0 ? '+' : '−'}${Math.abs(change.delta)} · ${change.actor} · ${change.time} (UK)`;
      return item;
    }));
    document.getElementById('pos-progress-history-empty').hidden = !!changes.length;
  }

  function drawClock(now = Date.now()) {
    if (!progress) return;
    if (!progress.finish) {
      clock.textContent = 'Finish time not set';
      strip.dataset.tone = '';
      return;
    }
    const finish = new Date(progress.finish);
    const remaining = (finish - now) / 60000;
    const paidTime = progress.extended && now >= Date.parse(progress.scheduled);
    strip.dataset.tone = remaining <= 0 ? 'red' : paidTime || remaining <= progress.warning_minutes ? 'orange' : 'green';
    if (remaining <= 0) {
      const over = Math.floor(-remaining);
      clock.textContent = over ? `${over} min over · finished at ${formatter.format(finish)}` : `Time over · finished at ${formatter.format(finish)}`;
    } else {
      const extensionLabel = progress.extension_billed ? 'Added to booking' : 'Paid extension';
      clock.textContent = `${paidTime ? extensionLabel + ' · ' : ''}${Math.ceil(remaining)} min left · finishes at ${formatter.format(finish)}`;
    }
  }

  function render() {
    const total = document.getElementById('pos-progress-total');
    const label = progress ? `${progress.total} painted` : 'Painted total unavailable';
    if (total.textContent !== label) total.textContent = label;
    document.getElementById('pos-progress-breakdown').textContent = progress ?
      `${progress.automatic} recorded${progress.adjustment ? ` · ${progress.adjustment > 0 ? '+' : '−'}${Math.abs(progress.adjustment)} ${progress.manual_allowed ? 'manual' : 'historical adjustment'}` : (progress.manual_allowed ? ' · Manual count available' : '')}` : '';
    renderSync();
    drawClock();
  }

  async function refresh(delta) {
    const id = event.value;
    const token = ++sequence;
    strip.hidden = !id;
    const extraTime = document.getElementById('pos-add-booking-time-link');
    if (extraTime) {
      const destination = new URL(extraTime.href);
      const day = event.selectedOptions[0]?.dataset.bookingDay;
      if (day) destination.searchParams.set('booking_day', day);
      else destination.searchParams.delete('booking_day');
      extraTime.href = destination.href;
    }
    if (!id) return;
    const url = new URL(strip.dataset.url, location.href);
    url.searchParams.set('event_id', id);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    const options = {headers: {Accept: 'application/json'}, cache: 'no-store', signal: controller.signal};
    if (delta) {
      saving = true;
      options.method = 'POST';
      options.body = new URLSearchParams({delta, csrf_token: document.getElementById('pos-checkout').elements.csrf_token.value});
      if (window.crypto?.randomUUID) options.body.set('request_id', window.crypto.randomUUID());
      render();
    }
    try {
      const response = await fetch(url, options);
      if (!response.ok || response.redirected) throw Error();
      const data = await response.json();
      if (sequence === token && event.value === id) {
        progress = data;
        lastSynced = Date.now();
        syncFailed = false;
        document.getElementById('pos-progress-name').textContent = data.name + ' · ' + data.setting;
        error.textContent = '';
        renderHistory();
      }
    } catch (_) {
      if (sequence === token) {
        syncFailed = true;
        error.textContent = delta ? 'Adjustment could not be confirmed. Check the total after it syncs.' : '';
      }
    } finally {
      clearTimeout(timeout);
      if (delta) saving = false;
      render();
    }
  }

  event.addEventListener('change', () => {
    selectTimerEvent();
    progress = null;
    lastSynced = 0;
    syncFailed = false;
    document.getElementById('pos-progress-name').textContent = '';
    clock.textContent = '';
    error.textContent = '';
    strip.dataset.tone = '';
    render();
    renderHistory();
    refresh();
  });
  for (const button of controls) button.addEventListener('click', () => { if (!saving && progress?.manual_allowed === true && !button.disabled) refresh(button.dataset.delta); });
  document.getElementById('pos-popup-open').addEventListener('click', () => { if (!saving) refresh(); });
  setInterval(() => { if (popup.open) { drawClock(); renderSync(); drawTimer(); } }, 1000);
  setInterval(() => { if (popup.open && !saving) refresh(); }, 15000);
  const summaryOpen = document.getElementById('pos-quick-summary-open');
  const quickSummary = document.getElementById('pos-quick-summary');
  if (summaryOpen && quickSummary) {
    const node = id => document.getElementById('pos-quick-'+id);
    const currency = new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'});
    const pound = value => value === null || value === undefined ? 'Not recorded' : currency.format(Number(value));
    let summarySequence = 0;
    async function loadSummary(){
      const id=event.value, requestId=++summarySequence;
      node('summary-body').hidden=true;
      node('summary-status').textContent='Checking confirmed till totals…';
      if(!id)return;
      const url=new URL(summaryOpen.dataset.url,location.href);url.searchParams.set('event_id',id);
      try {
        const response=await fetch(url,{headers:{Accept:'application/json'},cache:'no-store'});
        if(!response.ok||response.redirected)throw Error();
        const data=await response.json();
        if(requestId!==summarySequence||!quickSummary.open||event.value!==id)return;
        node('summary-event').textContent=data.name+' · '+data.date;
        for(const field of ['net','gross','refunds'])node(field).textContent=pound(data[field]);
        node('painted').textContent=data.painted ?? 'Not recorded';
        node('cash').textContent=pound(data.cash_net);node('card').textContent=pound(data.card_net);
        node('outstanding').textContent=data.unresolved.count+' transaction'+(data.unresolved.count===1?'':'s')+' · '+pound(data.unresolved.amount);
        node('ready').textContent=data.unresolved.not_started+' card checkout'+(data.unresolved.not_started===1?'':'s')+' not started.';
        node('cashup-scope').textContent=data.cashup.scope;
        node('cashup-status').textContent=data.cashup.status;
        node('cashup-values').hidden=data.cashup.variance===null||data.cashup.variance===undefined;
        node('expected').textContent=pound(data.cashup.expected);node('counted').textContent=pound(data.cashup.counted);
        node('variance').textContent=pound(data.cashup.variance);
        node('variance').dataset.tone=Number(data.cashup.variance)===0?'green':'red';
        node('cashup-link').href=data.cashup.url;
        node('summary-status').textContent='Live totals · refreshed '+formatter.format(new Date())+' UK';
        node('summary-body').hidden=false;
      }catch(_){
        if(requestId===summarySequence)node('summary-status').textContent='Unable to confirm totals. Check the connection and try again.';
      }
    }
    summaryOpen.disabled=!event.value;
    summaryOpen.addEventListener('click',()=>{if(event.value){quickSummary.showModal();loadSummary();}});
    node('summary-close').addEventListener('click',()=>quickSummary.close());
    node('summary-refresh').addEventListener('click',loadSummary);
    event.addEventListener('change',()=>{summaryOpen.disabled=!event.value;++summarySequence;if(quickSummary.open)quickSummary.close();});
  }
  render();
  selectTimerEvent();
  refresh();
})();
