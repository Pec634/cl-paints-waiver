(() => {
  const blockForm = document.querySelector('[data-calendar-block]');
  if (blockForm) {
    const reason = blockForm.elements.kind;
    const client = blockForm.elements.client_id;
    const planning=blockForm.querySelector('[data-planning-fields]');
    const expiry=blockForm.querySelector('[data-hold-period]');
    const account=blockForm.querySelector('[data-calendar-account]');
    const hint=blockForm.querySelector('[data-calendar-account-hint]');
    const requirement=blockForm.querySelector('[data-account-requirement]');
    const updateClient = () => {
      const soft=['provisional','enquiry_note'].includes(reason.value);
      const exclusive=['client_hold','giveaway_hold'].includes(reason.value);
      if(client){client.disabled=!(soft||exclusive);client.required=exclusive;}
      if(account)account.hidden=!(soft||exclusive);
      if(hint)hint.hidden=!exclusive;
      if(requirement)requirement.textContent=exclusive?'(required)':'(optional)';
      if(planning){planning.hidden=!soft;for(const field of [blockForm.elements.contact_name,blockForm.elements.contact_email]){field.disabled=!soft;field.required=soft;}}
      if(expiry){expiry.hidden=reason.value!=='provisional';blockForm.elements.hold_hours.disabled=reason.value!=='provisional';blockForm.elements.hold_hours.required=reason.value==='provisional';}
    };
    reason.addEventListener('change', updateClient);
    client?.addEventListener('change',()=>{
      const option=client.selectedOptions[0];
      if(option?.value && ['provisional','enquiry_note'].includes(reason.value)){
        blockForm.elements.contact_name.value=option.dataset.name||'';
        blockForm.elements.contact_email.value=option.dataset.email||'';
      }
    });
    updateClient();
  }
  const updateExpiry=()=>document.querySelectorAll('[data-planning-expiry]').forEach(node=>{
    const minutes=Math.max(0,Math.ceil((Date.parse(node.dataset.planningExpiry)-Date.now())/60000));
    node.textContent=minutes===0?'Expired':(Math.floor(minutes/60)?Math.floor(minutes/60)+'h ':'')+(minutes%60)+'m remaining';
  });
  updateExpiry();if(document.querySelector('[data-planning-expiry]'))setInterval(updateExpiry,60000);
  const dialog = document.getElementById('calendar-event-dialog');
  const content = document.getElementById('calendar-dialog-content');
  let opener;
  const stream = document.querySelector('[data-calendar-stream]');
  if (stream) {
    const months = stream.querySelector('[data-calendar-months]');
    const selectedMonth = months.firstElementChild.dataset.calendarMonth;
    const jumpToToday = () => {
      const today = stream.querySelector('#calendar-today');
      if (!today) return false;
      const viewport = stream.getBoundingClientRect();
      const day = today.getBoundingClientRect();
      stream.scrollTop += day.top - viewport.top - Math.max(0, (stream.clientHeight - day.height) / 2);
      if (day.left < viewport.left || day.right > viewport.right) {
        stream.scrollLeft += day.left - viewport.left - Math.max(0, (stream.clientWidth - day.width) / 2);
      }
      today.focus({preventScroll: true});
      return true;
    };
    document.querySelector('[data-calendar-today]').addEventListener('click', event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      const destination = new URL(event.currentTarget.href);
      if (destination.searchParams.get('month') !== selectedMonth) return;
      if (jumpToToday()) event.preventDefault();
    });
    if (location.hash === '#calendar-today') jumpToToday();
    const status = document.querySelector('[data-calendar-status]');
    const edges = [...stream.querySelectorAll('[data-calendar-edge]')];
    const adjacentMonth = edge => edge.dataset.calendarEdge === 'previous'
      ? months.firstElementChild.dataset.previous : months.lastElementChild.dataset.next;
    const observer = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
      entries.forEach(entry => { if (entry.isIntersecting) loadMonth(entry.target); });
    }, {root: stream}) : null;

    async function loadMonth(edge) {
      const month = adjacentMonth(edge);
      const button = edge.querySelector('button');
      if (!month || button.disabled) return;
      button.disabled = true;
      status.textContent = 'Loading calendar month…';
      try {
        const url = new URL(stream.dataset.url, location.href);
        url.searchParams.set('month', month);
        url.searchParams.set('fragment', 'month');
        const response = await fetch(url);
        if (!response.ok || response.redirected) throw new Error('Calendar request failed');
        const page = new DOMParser().parseFromString(await response.text(), 'text/html');
        const panel = page.querySelector('[data-calendar-month]');
        if (panel?.dataset.calendarMonth !== month) throw new Error('Calendar month missing');
        if (edge.dataset.calendarEdge === 'previous') {
          const first = months.firstElementChild;
          const offset = first.getBoundingClientRect().top;
          months.prepend(panel);
          stream.scrollTop += first.getBoundingClientRect().top - offset;
        } else {
          months.append(panel);
        }
        status.textContent = `${panel.querySelector('h3').textContent} loaded.`;
        edge.hidden = !adjacentMonth(edge);
        if (edge.hidden) observer?.unobserve(edge);
      } catch {
        status.textContent = 'This month could not load. Use the load button to retry.';
      } finally {
        button.disabled = false;
      }
    }

    edges.forEach(edge => {
      edge.hidden = !adjacentMonth(edge);
      if (edge.hidden) return;
      edge.querySelector('button').addEventListener('click', () => loadMonth(edge));
      observer?.observe(edge);
    });
  }
  document.querySelectorAll('.booking-row').forEach(row => {
    const details = row.querySelector('.booking-detail:not(.booking-action-detail)');
    if (!details) return;
    row.tabIndex = 0;
    row.setAttribute('aria-haspopup', 'dialog');
    const open = event => {
      if (event.target.closest('a, button, input, select, textarea, .booking-manage-detail, .booking-action-detail')) return;
      if (!dialog || typeof dialog.showModal !== 'function') { details.open = true; return; }
      event.preventDefault();
      opener = row;
      content.replaceChildren(details.querySelector('.calendar-detail-content').cloneNode(true));
      dialog.showModal();
    };
    row.addEventListener('click', open);
    row.addEventListener('keydown', event => {
      if (event.target === row && ['Enter', ' '].includes(event.key)) open(event);
    });
  });
  document.addEventListener('click', event => {
      const link = event.target.closest('[data-calendar-detail]');
      if (!link) return;
      const details = document.getElementById(link.dataset.calendarDetail);
      const source = details?.querySelector('.calendar-detail-content');
      if (!source) return;
      if (!dialog || typeof dialog.showModal !== 'function') {
        details.hidden = false;
        const schedule = details.closest('.calendar-schedule-panel');
        if (schedule) schedule.open = true;
        details.open = true;
        return;
      }
      event.preventDefault();
      opener = link;
      content.replaceChildren(source.cloneNode(true));
      dialog.showModal();
  });
  if (!dialog) return;
  dialog.querySelector('[data-calendar-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const bounds = dialog.getBoundingClientRect();
    if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
  });
  dialog.addEventListener('close', () => { content.replaceChildren(); opener?.focus(); });
  const revealHash = () => {
    if(location.hash==='#calendar-entries'){const entries=document.getElementById('calendar-entries');if(entries?.tagName==='DETAILS')entries.open=true;}
    if (/^#calendar-booking-\d+-\d+$/.test(location.hash)) {
      const booking = document.getElementById(location.hash.slice(1));
      if (booking) {
        booking.scrollIntoView({block: 'center', inline: 'nearest'});
        booking.focus({preventScroll: true});
      }
      return;
    }
    if (!/^#calendar-detail-(?:\d{4}-\d{2}-)?\d+$/.test(location.hash)) return;
    const details = document.getElementById(location.hash.slice(1));
    if (!details) return;
    const schedule = details.closest('.calendar-schedule-panel');
    if (schedule) schedule.open = true;
    details.hidden = false;
    details.open = true;
    details.scrollIntoView({block: 'nearest'});
  };
  window.addEventListener('hashchange', revealHash);
  revealHash();
})();
