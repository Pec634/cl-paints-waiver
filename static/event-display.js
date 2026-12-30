(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const body = document.body, url = body.dataset.statusUrl;
  let state = JSON.parse(byId('initial-state').textContent), received = performance.now();
  let online = true, wakeLock = null, polling = false;
  const time = raw => raw ? Date.parse(raw) : NaN;
  const now = () => time(state.server_time) + performance.now() - received;
  const duration = ms => {
    const seconds = Math.max(0, Math.ceil(ms / 1000));
    const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60), remainder = seconds % 60;
    return `${hours ? hours + ':' : ''}${String(minutes).padStart(2, '0')}:${String(remainder).padStart(2, '0')}`;
  };
  const text = (id,value) => { const e = byId(id); if (e.textContent !== value) e.textContent = value; };
  function render() {
    const t = now(), start = time(state.start), end = time(state.finish);
    const stale = !online || performance.now() - received > 16000;
    let status = stale ? 'Unavailable' : state.status;
    // Do not optimistically open an event on the screen; wait for a live server confirmation.
    if (!stale && status === 'Starting Soon' && Number.isFinite(start) && t >= start) status = 'Closed';
    if (!stale && status !== 'Closed' && Number.isFinite(end)) {
      if (t >= end) status = 'Closed';
      else if (status === 'Open' && end - t <= (state.closing_soon_minutes ?? 15) * 60000) status = 'Closing Soon';
    }
    body.dataset.status = status;
    body.dataset.layout = ['balanced','qr_focus','event_focus'].includes(state.layout) ? state.layout : 'balanced';
    text('status', status.toUpperCase());
    text('event-name', state.name); text('event-date', state.date);
    text('session-time', [state.start_label, state.finish_label].filter(Boolean).join(' – ') || 'Ask our team');
    const captions = {'Starting Soon':'We’ll be ready shortly. Please have your waiver ready.', Open:'We’re ready to paint!', 'Closing Soon':'Please check availability with our team.', Paused:'We are taking a short break. Please check back soon.', 'Last Customers':'We are finishing our current customers and cannot accept new ones.', Closed:'We are not accepting customers right now.', Unavailable:'Please check with our team.'};
    text('status-caption', status === 'Unavailable' ? captions[status] : (state.status_messages?.[status] || captions[status]));
    let label = 'SESSION STATUS', value = status === 'Unavailable' ? '—' : status;
    if (!stale && Number.isFinite(start) && t < start) {label = 'STARTS IN'; value = duration(start-t);}
    else if (!stale && status !== 'Closed' && Number.isFinite(end) && end > t) {label = 'TIME LEFT'; value = duration(end-t);}
    text('countdown-label',label); text('countdown',value);
    byId('session-time-card').hidden=state.show_times===false;
    byId('countdown-card').hidden=state.show_countdown===false;
    byId('display-timing').hidden=state.show_times===false&&state.show_countdown===false;
    const accepting = ['Open','Closing Soon'].includes(status);
    const eventWaiverVisible = !stale && state.show_waiver && (accepting || (status==='Starting Soon' && state.event_waiver_available));
    byId('event-qr').hidden = !eventWaiverVisible;
    byId('social-qr').hidden = stale || eventWaiverVisible || !state.show_social;
    byId('designs-qr').hidden = stale || !(accepting || state.show_designs_outside_session !== false) || !state.has_designs || !state.show_designs;
    byId('no-qr').hidden = stale || !['event-qr','social-qr','designs-qr'].every(id=>byId(id).hidden);
    byId('announcement').hidden=stale||!state.announcement; text('announcement-text',state.announcement||'');
    byId('offline').hidden = !stale;
    byId('prices').hidden = stale || !state.show_prices || (!accepting && state.show_prices_outside_session===false);
    text('connection',stale?'● Live connection lost':'● Live event display');
  }
  function prices(){
    const prices = state.prices.length ? state.prices : [{label:'Pay per paint', price:'Ask our team'}];
    byId('prices').replaceChildren(...prices.map(item=>{
      const box=document.createElement('div'), label=document.createElement('span'), value=document.createElement('strong');
      label.textContent=item.label;value.textContent=item.price;box.append(label,value);return box;
    }));
  }
  async function refresh(){
    if (polling) return;
    polling=true;
    const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),5000);
    try{
      const response=await fetch(url,{credentials:'omit',cache:'no-store',redirect:'error',signal:controller.signal,headers:{Accept:'application/json'}});
      if(!response.ok) throw new Error('Unavailable');
      const next=await response.json();
      if(!['Starting Soon','Open','Closing Soon','Paused','Last Customers','Closed'].includes(next.status)||!Number.isFinite(time(next.server_time))||!Array.isArray(next.prices))throw new Error('Invalid display response');
      const changed=JSON.stringify(next.prices)!==JSON.stringify(state.prices);
      state=next;received=performance.now();online=true;if(changed)prices();
    }catch(_){online=false;}finally{clearTimeout(timeout);polling=false;render();}
  }
  async function requestWakeLock(){try{if(navigator.wakeLock&&!document.hidden&&(!wakeLock||wakeLock.released))wakeLock=await navigator.wakeLock.request('screen');}catch(_){}}
  byId('fullscreen').addEventListener('click',async()=>{
    try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();}catch(_){}
    await requestWakeLock();
  });
  document.addEventListener('fullscreenchange',()=>text('fullscreen',document.fullscreenElement?'Exit full screen':'Full screen ⛶'));
  document.addEventListener('visibilitychange',()=>{if(!document.hidden){refresh();if(document.fullscreenElement)requestWakeLock();}});
  render();setInterval(render,1000);setInterval(refresh,5000);refresh();
})();
