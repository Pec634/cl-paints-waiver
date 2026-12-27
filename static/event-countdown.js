/* Dashboard shows starts; POS safely follows the selected event's confirmed time. */
(() => {
  const cards = [...document.querySelectorAll('[data-event-countdown]')];
  const workspaceCards = [...document.querySelectorAll('[data-workspace-start]')];
  const field = document.getElementById('pos-trading-event');
  const booking = document.getElementById('pos-booking-timer');
  const bookingField = document.getElementById('pos-booking-timer-field');
  const timing = document.getElementById('pos-event-timing');
  const till = document.getElementById('pos-event-countdown');
  const extension = document.getElementById('pos-event-extension');
  const sync = document.getElementById('pos-event-sync');
  if (!cards.length && !workspaceCards.length && !till) return;

  const read = value => value ? Date.parse(value) : NaN;
  const duration = (milliseconds, urgent=false) => {
    if (urgent) {
      const seconds = Math.max(1, Math.ceil(milliseconds / 1000));
      return Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
    }
    if (milliseconds < 60000) return 'under 1 min';
    const minutes = Math.floor(milliseconds / 60000);
    return [[Math.floor(minutes / 1440),'d'],[Math.floor(minutes % 1440 / 60),'h'],[minutes % 60,'m']]
      .filter(([amount]) => amount).map(([amount,unit]) => amount + unit).join(' ');
  };
  const set = (node, label) => { if (node && node.textContent !== label) node.textContent = label; };
  function render(now) {
    cards.forEach(node => {
      const at=read(node.dataset.eventCountdown);
      set(node, !Number.isFinite(at) ? 'Start time not set' : at > now ? 'Starts in '+duration(at-now) : 'Start time passed');
    });
    workspaceCards.forEach(node=>{
      const start=read(node.dataset.workspaceStart),finish=read(node.dataset.workspaceFinish),left=finish-now;
      let label,tone='neutral';
      if (!Number.isFinite(start)) label='Start time not set';
      else if (start>now) {label='Starts in '+duration(start-now);tone='upcoming';}
      else if(!Number.isFinite(finish)) label='Start time passed · Finish time not set';
      else if(left<=0){label='Event time ended';tone='red';}
      else{tone=left<=15*60000?'amber':'green';label='Time left: '+duration(left,left<=5*60000);}
      node.dataset.timeTone=tone;
      set(node,label);
    });
    if (!till) return;
    const trading = field?.selectedOptions[0];
    const selected = trading?.value ? trading : booking?.selectedOptions[0];
    if (bookingField) bookingField.hidden = !!trading?.value;
    if (timing) timing.hidden = !selected?.value;
    till.hidden = !selected?.value;
    if (till.hidden) return;
    const meta=selected.dataset, start=read(meta.eventStart), finish=read(meta.eventFinish);
    const left=finish-now;
    let label,tone='neutral';
    if (!Number.isFinite(start)) label = meta.timingUnavailable==='yes'?'Timing unavailable':'Start time not set';
    else if (start > now) { label='Starts in '+duration(start-now);tone='upcoming'; }
    else if (!Number.isFinite(finish)) label='Start time passed · Finish time not set';
    else if (left <= 0) {label='Event time ended';tone='red';}
    else {
      tone=left<=15*60000?'amber':'green';
      label='Time left: '+duration(left,left<=5*60000);
    }
    till.dataset.timeTone=tone;
    set(till,label);
    if (extension) {
      const paid=Number(meta.eventExtra)||0;
      const text=[meta.eventLocalFinish && 'Finish '+meta.eventLocalFinish+' UK',paid>0 && '+'+paid+' min paid extra time'].filter(Boolean).join(' · ');
      set(extension,text);
      extension.hidden=!text;
    }
  }

  function renderNow() { render(Date.now()); }
  const storageKey='cl-paints.booking-timer:'+timing?.dataset.timingDay;
  if (booking) {
    try {
      const saved=sessionStorage.getItem(storageKey);
      if ([...booking.options].some(option=>option.value===saved)) booking.value=saved;
    } catch (_) {}
    booking.addEventListener('change',()=>{
      try { sessionStorage.setItem(storageKey,booking.value); } catch (_) {}
      renderNow();refresh();
    });
  }
  let refreshing=false;
  async function refresh() {
    const url=timing?.dataset.timingUrl;
    if (!url||refreshing||document.hidden||!(field?.value||booking?.value)) return;
    refreshing=true;
    try {
      const response=await fetch(url,{credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});
      if (!response.ok||response.redirected) throw Error('Timing refresh unavailable');
      const data=await response.json();
      const matches=data.day===timing.dataset.timingDay;
      const byBooking=Object.fromEntries((data.bookings||[]).map(row=>[row.key,row]));
      for (const [selector,rows] of [[field,data.trading||{}],[booking,byBooking]]) {
        for (const option of selector?.options||[]) {
          if (!option.value) continue;
          const row=matches ? rows[option.value] : null;
          Object.assign(option.dataset,{eventStart:row?.start||'',eventFinish:row?.finish||'',
            eventExtra:row?.extra||0,eventLocalFinish:row?.local_finish||'',timingUnavailable:row?'no':'yes'});
        }
      }
      if (sync) sync.hidden=true;
      renderNow();
    } catch (_) { if (sync) sync.hidden=false; }
    finally { refreshing=false; }
  }
  field?.addEventListener('change',()=>{renderNow();refresh();});
  document.addEventListener('visibilitychange', () => { if (!document.hidden) {renderNow();refresh();} });
  window.addEventListener('pageshow',()=>{renderNow();refresh();});
  window.addEventListener('focus',refresh);
  renderNow();
  setInterval(renderNow,1000);
  if (timing?.dataset.timingUrl) setInterval(refresh,20000);
})();
