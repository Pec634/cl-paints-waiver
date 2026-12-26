(() => {
  const slider = document.getElementById('report-rewind-range');
  if (!slider) return;
  const label = document.getElementById('report-rewind-date'), mode = document.getElementById('report-rewind-mode');
  const prev = document.getElementById('report-rewind-prev'), next = document.getElementById('report-rewind-next');
  const today = document.getElementById('report-rewind-today');
  const from = Date.parse(slider.dataset.start + 'T00:00:00Z'), max = Number(slider.max);
  let applied = Number(slider.value), appliedMode = mode.textContent, pending = null, active = false;
  let serial = 0, appliedSerial = 0, scrollFrame = null;
  const recent = new Map(); // Brief, bounded in-page cache; not persisted.
  const isoDate = value => new Date(from + value * 86400000).toISOString().slice(0,10);
  const displayDate = value => new Intl.DateTimeFormat('en-GB',{dateStyle:'medium',timeZone:'UTC'}).format(new Date(isoDate(value)+'T00:00:00Z'));
  slider.dataset.appliedDate = isoDate(applied);
  const iso = () => new Date(from + Number(slider.value) * 86400000).toISOString().slice(0, 10);
  const updateLabel = () => {
    label.textContent = new Intl.DateTimeFormat('en-GB', {dateStyle:'long', timeZone:'UTC'}).format(new Date(iso()+'T00:00:00Z'));
    slider.setAttribute('aria-valuetext', label.textContent);
    prev.disabled = Number(slider.value) === 0;
    next.disabled = Number(slider.value) === max;
  };
  function replaceReport(selector, incoming) {
    const current = document.querySelector(selector), fresh = incoming.querySelector(selector);
    if (!current || !fresh) throw new Error('Incomplete report response');
    const open = [...current.querySelectorAll('details')].map(el => el.open);
    const clone = document.importNode(fresh, true);
    clone.querySelectorAll('details').forEach((el, i) => { if (i < open.length) el.open = open[i]; });
    if (current.matches('[data-report-view]')) clone.hidden = current.hidden;
    current.replaceWith(clone);
  }
  function updateReports(incoming, url) {
    const view = document.getElementById('report-view-input').value;
    const preferences = {view,measure:document.getElementById('report-trend-measure')?.value,
      breakdown:document.getElementById('report-trend-breakdown')?.value};
    const selectors = ['.report-period-chip','[data-report-view="overview"]','[data-report-view="details"]',
      '[data-report-view="locations"]','main > .report-method','#reportChartData','#reportMapData'];
    // Validate every required part before making any changes. Login or error
    // pages must not replace the current view or pass as a report refresh.
    for (const selector of selectors) {
      if (!incoming.querySelector(selector) || !document.querySelector(selector)) throw new Error('Incomplete report response');
    }
    if (!incoming.getElementById('report-rewind-mode') || !incoming.getElementById('report-rewind-range'))
      throw new Error('Report date missing');
    const x = window.scrollX, y = window.scrollY;
    window.CL_REPORT_CLEAR_MAP?.();
    for (const selector of selectors) replaceReport(selector,incoming);
    const note = document.querySelector('.report-rewind-note'), newNote = incoming.querySelector('.report-rewind-note');
    if (note && newNote) note.replaceWith(document.importNode(newNote,true));
    else if (note) note.remove();
    else if (newNote) document.querySelector('[data-report-view="overview"]').before(document.importNode(newNote,true));
    // Keep top actions in place, but update their dates so exports and income
    // links always refer to the figures currently visible.
    const oldLinks = document.querySelectorAll('.reports-main > header .client-action-row a');
    const newLinks = incoming.querySelectorAll('.reports-main > header .client-action-row a');
    if (oldLinks.length === newLinks.length) oldLinks.forEach((a,i)=>{a.href=newLinks[i].getAttribute('href');});
    url.searchParams.set('view', view);
    history.replaceState(null,'',url.href);
    window.CL_REPORT_INIT_CHARTS?.(preferences);
    window.CL_REPORT_INIT_MAP?.();
    window.CL_REPORT_PREVIEW_BIND?.(); // No-op in production; rewires sample-only links/forms.
    // Prevent browser scroll anchoring/reflow from moving the view when cards
    // change size. The timeline itself is never removed, so focus survives.
    window.scrollTo({left:x,top:y,behavior:'instant'});
    if (scrollFrame !== null) cancelAnimationFrame(scrollFrame);
    scrollFrame = requestAnimationFrame(() => {window.scrollTo({left:x,top:y,behavior:'instant'});scrollFrame=null;});
    mode.textContent = incoming.getElementById('report-rewind-mode').textContent;
  }
  function targetFor(selected, latest) {
    const url = new URL(location.href), params = url.searchParams;
    if (latest && slider.dataset.last === slider.dataset.fullEnd && slider.dataset.last === slider.dataset.today) params.delete('as_of');
    else params.set('as_of', isoDate(selected));
    return window.CL_REPORT_PREVIEW_URL ? new URL(window.CL_REPORT_PREVIEW_URL(params),location.origin) : url;
  }
  function keyFor(target) {
    const copy = new URL(target.href);
    copy.searchParams.delete('view');
    return copy.href;
  }
  function remember(key, html) {
    recent.delete(key);
    recent.set(key,{html, time:Date.now()});
    while (recent.size > 14) recent.delete(recent.keys().next().value);
  }
  function cached(job) {
    const preview = window.CL_REPORT_PREVIEW_FRAME?.(job.target);
    if (preview) return preview;
    const entry = recent.get(keyFor(job.target));
    return entry && Date.now()-entry.time < 5000 ? entry.html : null;
  }
  function apply(job, html) {
    const incoming = new DOMParser().parseFromString(html,'text/html');
    const actual = Number(incoming.getElementById('report-rewind-range')?.value);
    if (actual !== job.selected) throw new Error('Incorrect report date');
    // Never let late network results overwrite newer displayed frames.
    if (job.seq < appliedSerial || (Number(slider.value) === applied && job.selected !== applied)) return;
    slider.dataset.appliedDate = isoDate(job.selected);
    updateReports(incoming,job.target);
    applied = job.selected;
    appliedSerial = job.seq;
    appliedMode = incoming.getElementById('report-rewind-mode').textContent;
    status();
  }
  function status() {
    if (Number(slider.value) === applied) {
      mode.textContent = appliedMode;
      slider.removeAttribute('aria-busy');
    } else {
      mode.textContent = 'Showing '+displayDate(applied)+' · updating…';
      slider.setAttribute('aria-busy','true');
    }
  }
  async function drain() {
    if (active || !pending) return;
    const job = pending;
    pending = null;
    active = true;
    try {
      let html = cached(job);
      if (!html) {
        const response = await fetch(job.target.href,{credentials:'same-origin',
          headers:{'X-Portal-Refresh':'1','X-Report-Rewind':'1'}});
        if (!response.ok) throw new Error('Report request failed');
        html = await response.text();
        // Validate before storing. Authentication/error pages are never cached.
        const probe = new DOMParser().parseFromString(html,'text/html');
        if (Number(probe.getElementById('report-rewind-range')?.value) !== job.selected)
          throw new Error('Incorrect report date');
        remember(keyFor(job.target),html);
      }
      if (job.seq >= appliedSerial) apply(job,html);
    } catch (error) {
      if (job.seq === serial && !pending) {
        slider.value=applied; updateLabel();
        mode.textContent='Could not refresh. Showing previous figures; try again.';
        slider.removeAttribute('aria-busy');
      }
    } finally {
      active=false;
      if (pending) drain();
    }
  }
  function navigate(latest = false) {
    const selected=Number(slider.value), job={selected,seq:++serial,target:targetFor(selected,latest)};
    // A selected date already on screen is authoritative; discard older work.
    if (selected === applied && !latest) {
      pending=null; appliedSerial=job.seq; status(); return;
    }
    const html=cached(job);
    if (html) {
      pending=null;
      try { apply(job,html); } catch (_) {
        pending=job; status(); drain();
      }
      return;
    }
    // One live request at a time; rapidly moving fingers replace the queued
    // date rather than creating dozens of expensive concurrent DB queries.
    // Intermediate completed dates can be shown, and the latest always wins.
    pending=job; status(); drain();
  }
  slider.addEventListener('input', () => {updateLabel();navigate(Number(slider.value)===max);});
  slider.addEventListener('change',()=>{if(Number(slider.value)!==applied&&!active&&!pending)navigate(Number(slider.value)===max);});
  prev.addEventListener('click',()=>{slider.value=Math.max(0,Number(slider.value)-1);updateLabel();navigate();});
  next.addEventListener('click',()=>{slider.value=Math.min(max,Number(slider.value)+1);updateLabel();navigate(Number(slider.value)===max);});
  today.addEventListener('click',()=>{slider.value=max;updateLabel();navigate(true);});
  updateLabel();
})();
