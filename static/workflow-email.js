(async () => {
  'use strict';
  const endpoint=document.getElementById('live-workflow').dataset.api;
  const saveStatus=document.getElementById('workflow-save-status');
  const feedback=(message)=>{
    const box=document.getElementById('demo-feedback');
    box.hidden=false;box.textContent=message;
  };
  let state={rules:[],history:[],live:[]},csrf='',busy=false;
  const api=async(data)=>{
    const headers={Accept:'application/json'};
    if(data)Object.assign(headers,{'Content-Type':'application/json','X-Workflow-CSRF':csrf});
    const response=await fetch(endpoint,{method:data?'POST':'GET',headers,body:data?JSON.stringify(data):undefined,cache:'no-store'});
    const received=await response.json();
    if(!response.ok)throw Error(received.error||'The workflow settings could not be saved.');
    csrf=received.csrf;state.rules=received.rules.map(row=>({...row,trigger:row.triggers[0]}));state.live=received.history;
    return received;
  };
  try {await api();} catch(error){feedback(error.message);return;}
  const save=async(data,onSuccess)=>{
    if(busy)return;
    busy=true;
    try {const received=await api(data);onSuccess(received);renderHistory();}
    catch(error){feedback(error.message);saveStatus.textContent='Changes could not be saved';}
    finally {busy=false;}
  };
  const form=document.getElementById('rule-editor'), list=document.querySelector('.email-rule-list');
  const markUnsaved=()=>{saveStatus.textContent='Unsaved changes';};
  form.addEventListener('input',markUnsaved);
  form.addEventListener('change',markUnsaved);
  const fields=['title','trigger','wait','unit','subject','body'];
  const defaults=Object.fromEntries(fields.map(field=>[field,form.elements[field].value]));
  const label=(field,value)=>Array.from(form.elements[field].options).find(o=>o.value===value)?.textContent||value;
  const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text)e.textContent=text;return e};
  const conditions={
    awaiting:'Enquiry is still awaiting a reply', review:'Booking is still under review',
    confirmed:'Booking is still confirmed', unpaid:'Deposit is still unpaid', open:'Booking is not cancelled',
    complete:'Event is marked complete', saleValid:'Sale hasn’t been refunded or voided',
    alterationPending:'The client has not acknowledged this alteration',
  };
  const defaultConditions={website:['awaiting'],portal:['awaiting'],booking:['review','open'],
    confirmed:['confirmed','open'],deposit:['unpaid','open'],completed:['complete','open'],sale:['saleValid'],
    'booking-alteration':['alterationPending','open']};
  const available={
    website:['awaiting'],portal:['awaiting'],booking:['review','unpaid','open'],
    confirmed:['confirmed','unpaid','open'],deposit:['unpaid','confirmed','open'],completed:['complete','open'],sale:['saleValid'],
    'booking-alteration':['alterationPending','open'],
  };
  const testCases={
    website:[['Still waiting for a reply',['awaiting']],['Already replied',[]]],
    portal:[['Still waiting for a reply',['awaiting']],['Already replied',[]]],
    booking:[['Awaiting review',['review','open','unpaid']],['Already confirmed',['open']],['Cancelled',[]]],
    'booking-alteration':[['Awaiting client review',['alterationPending','open']],['Already acknowledged',['open']],['Booking cancelled',[]]],
    confirmed:[['Confirmed booking',['confirmed','open']],['Confirmed, deposit unpaid',['confirmed','open','unpaid']],['Cancelled',[]]],
    deposit:[['Deposit unpaid',['unpaid','open','confirmed']],['Deposit already paid',['open','confirmed']],['Booking cancelled',['unpaid']]],
    completed:[['Event completed',['complete','open']],['Not marked complete',['open']],['Cancelled',[]]],
    sale:[['Paid sale with customer email',['saleValid','email']],['Paid sale without customer email',['saleValid']],['Sale refunded before send',['email']]],
  };
  const addedEvents={
    'booking-message':['Booking message received','Message #218'],
    'account-created':['Client account created','Account #112'],
    'date-proposed':['Replacement date proposed','Booking #101'],
    'date-accepted':['Replacement date accepted','Booking #101'],
    'date-declined':['Replacement date declined','Booking #101'],
    cancelled:['Booking cancelled','Booking #101'],
    invoice:['Invoice created','Invoice #902'],
    'booking-payment':['Booking payment recorded','Payment #302'],
    'sale-refund':['Till refund recorded','Sale #205'],
    waiver:['Waiver submitted','Waiver #420'],
    form:['Customer form submitted','Submission #511'],
    'giveaway-entry':['Giveaway entry recorded','Entry #704'],
    voucher:['Winner’s voucher issued','Voucher #705'],
    loyalty:['Loyalty visit recorded','Visit #801'],
    reward:['Referral reward redeemed','Reward #803'],
    order:['Order placed','Order #733'],
    'order-paid':['Order paid','Order #733'],
    'order-shipped':['Order shipped','Order #733'],
    'order-collection':['Order ready for collection','Order #733'],
  };
  conditions.recordCurrent='The record is still current';
  for(const [id,[title]] of Object.entries(addedEvents)){
    defaultConditions[id]=available[id]=['recordCurrent'];
    testCases[id]=[[title,['recordCurrent','email']],['No customer email on file',['recordCurrent']],
      ['Record is no longer current',['email']]];
  }
  const container=document.getElementById('trigger-conditions');
  const scenario=document.getElementById('trigger-scenario');
  const preset=form.elements.timing;
  const customTiming=document.getElementById('custom-timing');
  const times={'now':['0','days'],'1-hour':['1','hours'],'1-day':['1','days'],'3-days':['3','days'],'1-week':['1','weeks'],'1-month':['1','months']};
  const currentTime=()=> {
    const [wait,unit]=times[preset.value]??[form.elements.wait.value,form.elements.unit.value];
    return {wait,unit};
  };
  const syncTiming=()=>{
    const custom=preset.value==='custom';
    customTiming.hidden=!custom;
    form.elements.wait.disabled=form.elements.unit.disabled=!custom;
  };
  const setTiming=({wait,unit})=>{
    const minutes=Number(wait)*({minutes:1,hours:60,days:1440,weeks:10080})[unit];
    const equivalent={0:'now',60:'1-hour',1440:'1-day',4320:'3-days',10080:'1-week'};
    preset.value=unit==='months'&&Number(wait)===1?'1-month':(equivalent[minutes]??'custom');syncTiming();
  };
  const currentConditions=()=>[...container.querySelectorAll('input:checked')].map(input=>input.value);
  const readableDelay=({wait,unit})=>wait===''?'choose a delay':Number(wait)===0?'straight away':Number(wait)===1?'1 '+unit.slice(0,-1)+' later':wait+' '+unit+' later';
  const testStart=document.getElementById('test-start'), testDelivery=document.getElementById('test-delivery');
  const verdict=document.getElementById('test-verdict'), warnings=document.getElementById('rule-overlap');
  const history=document.getElementById('test-history'), historyFilter=document.getElementById('test-history-filter');
  const states={accepted:'Accepted by provider',sent:'Sent',skipped:'Skipped',cancelled:'Cancelled',failed:'Failed',waiting:'Waiting'};
  let result=null;
  const dateParts=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/London',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  const clock=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/London',weekday:'long',day:'numeric',month:'long',year:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZoneName:'short'});
  testStart.value=londonInputInitial();
  function londonInputInitial(){const parts=Object.fromEntries(dateParts.formatToParts(Date.now()).filter(x=>x.type!=='literal').map(x=>[x.type,x.value]));return parts.year+'-'+parts.month+'-'+parts.day+'T'+parts.hour+':'+parts.minute;}
  const utcToInput=date=>date.toISOString().slice(0,16);
  const londonParts=ms=>Object.fromEntries(dateParts.formatToParts(ms).filter(x=>x.type!=='literal').map(x=>[x.type,x.value]));
  const londonInput=ms=>{const p=londonParts(ms);return p.year+'-'+p.month+'-'+p.day+'T'+p.hour+':'+p.minute;};
  const londonToUtc=(value,roll=false)=>{
    if(!/^\d{4}-\d\d-\d\dT\d\d:\d\d$/.test(value))return null;
    const nominal=Date.parse(value+'Z');
    if(!Number.isFinite(nominal)||utcToInput(new Date(nominal))!==value)return null;
    for(let shift=0;shift<=(roll?60:0);shift++){
      const local=nominal+shift*60000, want=utcToInput(new Date(local));
      for(const candidate of [local-3600000,local]){
        if(londonInput(candidate)===want)return candidate;
      }
    }
    return null;
  };
  const dueAt=(start,draft)=>{
    const n=Number(draft.wait), unit=draft.unit;
    if(unit==='minutes'||unit==='hours'||!n)return start+n*(unit==='hours'?3600000:60000);
    const calendar=new Date(londonInput(start)+'Z');
    if(unit==='months'){
      const original=calendar.getUTCDate();
      calendar.setUTCDate(1);calendar.setUTCMonth(calendar.getUTCMonth()+n);
      const last=new Date(calendar);last.setUTCMonth(last.getUTCMonth()+1,0);
      calendar.setUTCDate(Math.min(original,last.getUTCDate()));
    }else calendar.setUTCDate(calendar.getUTCDate()+n*(unit==='weeks'?7:1));
    return londonToUtc(utcToInput(calendar),true);
  };
  const normalText=s=>String(s??'').trim().replace(/\s+/g,' ').toLocaleLowerCase('en-GB');
  const compareRules=(draft)=>{
    const subject=normalText(draft.subject), body=normalText(draft.body);
    return state.rules.filter(rule=>rule.id!==editing&&(rule.triggers??[rule.trigger]).some(id=>draft.triggers.includes(id)))
      .map(rule=>({rule,same:subject!==''&&subject===normalText(rule.subject)&&body===normalText(rule.body),
        similar:subject!==''&&subject===normalText(rule.subject)}));
  };
  const warnOverlaps=()=>{
    const draft={triggers:selected(),subject:form.elements.subject.value,body:form.elements.body.value};
    const messages=compareRules(draft).map(({rule,same,similar})=>
      (same?'Same message and a shared trigger as ':similar?'Same subject and a shared trigger as ':'Shares a trigger with ')+
      '“'+rule.title+'” ('+(rule.enabled?'on':'paused')+'). '+(same?'These could send duplicates if both are enabled.':'Check whether both messages are needed.'));
    if(draft.triggers.includes('sale'))messages.push('The till already has a receipt email. Keep this rule separate from receipts so customers don’t receive two.');
    warnings.hidden=!messages.length;warnings.textContent=messages.join(' ');
  };
  const renderHistory=()=>{
    history.replaceChildren();
    const rows=[...state.history.map(x=>({...x,test:true})),...state.live].filter(row=>historyFilter.value==='all'||row.status===historyFilter.value);
    if(!rows.length){history.append(el('li','','No matching workflow runs yet.'));return;}
    for(const row of rows){
      const li=el('li','test-history-row');
      const title=el('strong','',row.rule+' · '+states[row.status]+(row.test?' (test)':''));
      li.dataset.state=row.status;
      li.append(title,el('p','',(row.test?row.trigger:label('trigger',row.trigger))+' · '+(row.due?(row.test?row.due:clock.format(new Date(row.due))+' (UK time)'):'Not scheduled')),el('p','',row.reason));
      history.append(li);
    }
  };
  historyFilter.addEventListener('change',renderHistory);
  const clearResult=()=>{result=null;verdict.hidden=true;};
  const trigger=form.elements.trigger;
  const extras=document.getElementById('extra-triggers');
  const checkTrigger=document.getElementById('check-trigger');
  const addTrigger=document.getElementById('add-trigger');
  const mode=document.getElementById('trigger-mode');
  const firstActions=document.getElementById('first-trigger-actions');
  const sampleEvents=document.getElementById('sample-events');
  const eventBoxes=document.getElementById('sample-event-boxes');
  const sameRecordGroups=[
    ['booking','confirmed','date-proposed','date-accepted','date-declined','cancelled','completed','deposit','invoice','booking-payment','booking-message','booking-alteration'],
    ['order','order-paid','order-shipped','order-collection']
  ];
  const canUseAnd=values=>sameRecordGroups.some(group=>values.every(id=>group.includes(id)))
    && ![['date-accepted','date-declined'],['order-shipped','order-collection']].some(pair=>pair.every(id=>values.includes(id)));
  const logic=()=>selected().length<2?'when':mode.value;
  const eventIds=[...trigger.options].map(option=>option.value);
  const selected=()=>[trigger.value,...[...extras.querySelectorAll('select')].map(select=>select.value)];
  let active=null, perTrigger={};
  const rememberChecks=()=>{if(active)perTrigger[active]=currentConditions();};
  const workflow=document.getElementById('workflow-steps');
  const canvas=document.getElementById('workflow-canvas');
  const svg=document.getElementById('workflow-wires');
  const ns='http://www.w3.org/2000/svg';
  let edges=[], wireFrame, layout={}, activeStep=null;
  const viewport=document.getElementById('workflow-viewport');
  const resetLayout=document.getElementById('workflow-reset-layout');
  const undoLayout=document.getElementById('workflow-undo');
  const redoLayout=document.getElementById('workflow-redo');
  const previousLayouts=[], nextLayouts=[];
  const layoutStatus=document.getElementById('workflow-layout-status');
  const offsets=new WeakMap();
  const paintWires=()=>{
    cancelAnimationFrame(wireFrame);
    wireFrame=requestAnimationFrame(()=>{
      const base=canvas.getBoundingClientRect();
      svg.setAttribute('viewBox','0 0 '+base.width+' '+base.height);
      svg.replaceChildren();
      for(const [from,to,kind] of edges){
        const first=from.getBoundingClientRect(), second=to.getBoundingClientRect();
        const ax=first.left+first.width/2-base.left, bx=second.left+second.width/2-base.left;
        const ay=first.top+first.height/2-base.top, by=second.top+second.height/2-base.top;
        let line, tip;
        if(first.bottom+6<=second.top || second.bottom+6<=first.top || (first.right>second.left&&second.right>first.left)){
          const dir=by>=ay?1:-1;
          const y1=(dir===1?first.bottom:first.top)-base.top, y2=(dir===1?second.top:second.bottom)-base.top;
          const mid=(y1+y2)/2;
          line='M '+ax+' '+y1+' V '+mid+' H '+bx+' V '+(y2-dir*5);
          tip='M '+(bx-4)+' '+(y2-dir*7)+' L '+bx+' '+(y2-dir)+' L '+(bx+4)+' '+(y2-dir*7);
        } else {
          const dir=bx>=ax?1:-1;
          const x1=(dir===1?first.right:first.left)-base.left,x2=(dir===1?second.left:second.right)-base.left;
          const mid=(x1+x2)/2;
          line='M '+x1+' '+ay+' H '+mid+' V '+by+' H '+(x2-dir*5);
          tip='M '+(x2-dir*7)+' '+(by-4)+' L '+(x2-dir)+' '+by+' L '+(x2-dir*7)+' '+(by+4);
        }
        for(const d of [line,tip]){
          const path=document.createElementNS(ns,'path');path.setAttribute('d',d);
          if(kind)path.dataset.kind=kind;
          if(result && (!from.dataset.nodeKey?.startsWith('trigger-')||logic()!=='or'||from.dataset.nodeKey==='trigger-'+active) && (kind==='yes'?['sent','failed'].includes(result.status)
            :kind==='no'?['skipped','cancelled'].includes(result.status)
            :result.status!=='waiting'||to.dataset.kind==='join'))path.dataset.path=result.status;
          svg.append(path);
        }
      }
    });
  };
  const snap=v=>Math.round(v/8)*8;
  const clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));
  const locate=(box,key,x,y,write)=>{
    const bounds=canvas.getBoundingClientRect(), current=box.getBoundingClientRect();
    const [oldX,oldY]=offsets.get(box)??[0,0];
    x=clamp(snap(x),Math.ceil(bounds.left-current.left+oldX+4),Math.floor(bounds.right-current.right+oldX-4));
    y=clamp(snap(y),Math.ceil(bounds.top-current.top+oldY+4),Math.floor(bounds.bottom-current.bottom+oldY-4));
    offsets.set(box,[x,y]);box.style.transform='translate('+x+'px,'+y+'px)';
    if(write){if(x||y)layout[key]=[x,y];else delete layout[key];refreshLayoutControls();}
  };
  const refreshLayoutControls=()=>{
    resetLayout.hidden=Object.keys(layout).length===0;
    resetLayout.disabled=Object.keys(layout).length===0;
    undoLayout.disabled=previousLayouts.length===0;
    redoLayout.disabled=nextLayouts.length===0;
  };
  const rememberLayout=before=>{
    if(JSON.stringify(before)===JSON.stringify(layout))return;
    previousLayouts.push(before);
    if(previousLayouts.length>50)previousLayouts.shift();
    nextLayouts.length=0;
    refreshLayoutControls();
    markUnsaved();
  };
  const positionLayout=()=>{
    workflow.querySelectorAll('[data-node-key]').forEach(box=>{
      const key=box.dataset.nodeKey;const [x,y]=layout[key]??[0,0];
      locate(box,key,x,y,false);
    });
    paintWires();
  };
  const restoreLayout=(source,destination,message)=>{
    if(!source.length)return;
    destination.push(layout);
    layout=source.pop();
    refreshLayoutControls();positionLayout();layoutStatus.textContent=message;
    markUnsaved();
  };
  undoLayout.addEventListener('click',()=>restoreLayout(previousLayouts,nextLayouts,'Layout change undone.'));
  redoLayout.addEventListener('click',()=>restoreLayout(nextLayouts,previousLayouts,'Layout change redone.'));
  resetLayout.addEventListener('click',()=>{
    const before=layout;
    layout={};rememberLayout(before);positionLayout();viewport.scrollLeft=0;
    layoutStatus.textContent='Default layout restored.';workflow.querySelector('.workflow-move')?.focus();
  });
  new ResizeObserver(positionLayout).observe(canvas);
  const makeMovable=(box,key,name)=>{
    box.dataset.nodeKey=key;
    const handle=el('button','workflow-move','⠿ Move');handle.type='button';
    handle.setAttribute('aria-label','Move '+name);
    handle.setAttribute('aria-describedby','workflow-arrange-help');
    const controls=el('div','workflow-node-controls');
    controls.append(handle);
    box.prepend(controls);
    let gesture=null;
    handle.addEventListener('pointerdown',event=>{
      if(event.button!==0||!event.isPrimary)return;
      const [x,y]=offsets.get(box)??[0,0];
      gesture={id:event.pointerId,x,y,before:{...layout},startX:event.clientX+viewport.scrollLeft,startY:event.clientY+window.scrollY};
      handle.setPointerCapture(event.pointerId);box.classList.add('is-dragged');
    });
    handle.addEventListener('pointermove',event=>{
      if(!gesture||gesture.id!==event.pointerId)return;
      locate(box,key,gesture.x+event.clientX+viewport.scrollLeft-gesture.startX,
        gesture.y+event.clientY+window.scrollY-gesture.startY,true);
      paintWires();
    });
    const finish=event=>{
      if(!gesture||gesture.id!==event.pointerId)return;
      rememberLayout(gesture.before);
      gesture=null;box.classList.remove('is-dragged');layoutStatus.textContent=name+' moved.';paintWires();
    };
    for(const name of ['pointerup','pointercancel','lostpointercapture'])handle.addEventListener(name,finish);
    handle.addEventListener('keydown',event=>{
      const delta={ArrowLeft:[-8,0],ArrowRight:[8,0],ArrowUp:[0,-8],ArrowDown:[0,8]}[event.key];
      if(!delta&&event.key!=='Home')return;
      event.preventDefault();const [x,y]=offsets.get(box)??[0,0];
      const before={...layout};
      locate(box,key,delta?x+delta[0]:0,delta?y+delta[1]:0,true);
      rememberLayout(before);
      layoutStatus.textContent=name+(delta?' moved.':' reset.');paintWires();
    });
  };
  const deleteStepButton=(name,message,remove)=>{
    const button=el('button','workflow-step-delete','Delete');
    button.type='button';
    button.setAttribute('aria-label','Delete '+name);
    button.addEventListener('click',()=>{if(window.confirm(message))remove();});
    return button;
  };
  const selectStep=(key,target)=>{
    activeStep=key;
    workflow.querySelector('[aria-current="true"]')?.removeAttribute('aria-current');
    workflow.querySelector('[data-node-key="'+key+'"] .workflow-step-edit')?.setAttribute('aria-current','true');
    const settings=target.closest('.workflow-settings');
    if(settings)settings.open=true;
    (target.disabled?settings?.querySelector('summary'):target)?.focus();
  };
  let reportingInvalid=false;
  form.addEventListener('invalid',event=>{
    if(reportingInvalid)return;
    reportingInvalid=true;
    queueMicrotask(()=>{reportingInvalid=false;});
    const settings=event.target.closest('.workflow-settings');
    if(settings)settings.open=true;
  },true);
  const drawWorkflow=()=>{
    const ids=selected(), relation=logic(), {wait,unit}=currentTime();
    const noDelay=wait!==''&&Number(wait)===0, hasDelay=Number(wait)>0;
    const time=hasDelay?wait+' '+(Number(wait)===1?unit.slice(0,-1):unit):'';
    const dateStart=relation==='and'?'the last selected event':relation==='or'?'each matching event':'the trigger';
    workflow.replaceChildren();edges=[];
    const node=(tag,name,detail,target,kind,key=kind,deleteButton=null)=>{
      const box=el('div','workflow-node');
      box.dataset.kind=kind;
      if(result){
        const chosen=(kind==='start'&&(relation!=='or'||key==='start'||key==='trigger-'+active))||kind==='join'||(result.status!=='waiting'&&(kind==='time'||kind==='check'))
          ||((result.status==='sent'||result.status==='failed')&&kind==='send')||((result.status==='skipped'||result.status==='cancelled')&&kind==='skip');
        if(chosen)box.dataset.path=result.status;
      }
      const heading=el('button','workflow-step-edit',name);
      heading.type='button';
      if(target){
        heading.title='Edit '+tag.toLowerCase();
        if(key===activeStep)heading.setAttribute('aria-current','true');
        heading.addEventListener('click',()=>selectStep(key,target));
      }
      box.append(el('span','workflow-kicker',tag),heading);
      if(detail)box.append(el('p','workflow-detail',detail));
      makeMovable(box,key,name);
      if(deleteButton)box.querySelector('.workflow-node-controls').append(deleteButton);
      return box;
    };
    const triggers=el('div','workflow-trigger-row');
    const triggerInputs=[trigger,...extras.querySelectorAll('select')];
    const deleteTriggerButton=(id,index)=>{
      const name=label('trigger',id);
      const control=index===0?document.getElementById('delete-first-trigger'):
        triggerInputs[index].closest('.extra-trigger-row').querySelector('button');
      return deleteStepButton(name,'Delete the trigger “'+name+'” from this rule?',()=>{
        trigger.closest('.workflow-settings').open=true;
        control.click();
      });
    };
    let eventNodes;
    if(ids.length>3){
      const grouped=node('Triggers',ids.length+' selected events','',trigger,'start');
      const labels=el('ul','workflow-checks');
      ids.forEach((id,index)=>{
        const item=el('li','',label('trigger',id));
        item.append(deleteTriggerButton(id,index));
        labels.append(item);
      });
      grouped.append(labels);eventNodes=[grouped];
    } else {
      eventNodes=ids.map((id,i)=>node('Trigger '+(ids.length>1?i+1:''),label('trigger',id),'',triggerInputs[i],
        'start','trigger-'+id,ids.length>1?deleteTriggerButton(id,i):null));
    }
    triggers.append(...eventNodes);
    workflow.append(triggers);
    let previous=eventNodes;
    if(relation!=='when'){
      const join=node('Match',relation==='and'?'AND · All events':'OR · Any event',
        relation==='and'?'Wait for all events on the same record.':'Each matching event starts a run on its own.',mode,'join');
      workflow.append(join);
      previous.forEach(box=>edges.push([box,join]));previous=[join];
    }
    const timing=node('Timing',noDelay?'Instant (no delay)':hasDelay?'Wait '+time:'Set a delay',
      noDelay?'Run the checks as soon as '+dateStart+' happens.'
      :hasDelay?'The wait starts when '+dateStart+' happens.':'Choose when the checks should run.',preset,'time','time',
      hasDelay?deleteStepButton('delay','Remove the delay? The rule will run its checks immediately.',()=>{
        preset.value='now';preset.dispatchEvent(new Event('change'));selectStep('time',preset);
      }):null);
    if(hasDelay&&unit==='weeks')timing.append(el('small','workflow-timing-note','1 week = 7 days.'));
    if(hasDelay&&unit==='months')timing.append(el('small','workflow-timing-note','Calendar months, not blocks of 30 days.'));
    workflow.append(timing);previous.forEach(box=>edges.push([box,timing]));
    const checks=node('Decision','Are the send conditions met?','Check that a customer email address is available.',
      ids.length>1?checkTrigger:document.querySelector('#workflow-condition-settings summary'),'check');
    const checksList=el('ul','workflow-checks');
    for(const id of ids){
      const names=(id===active?currentConditions():perTrigger[id]??defaultConditions[id]).map(key=>conditions[key]);
      if(names.length)checksList.append(el('li','',(ids.length>1?label('trigger',id)+': ':'')+names.join(' · ')));
    }
    if(checksList.childNodes.length)checks.append(checksList);
    workflow.append(checks);edges.push([timing,checks]);
    const branches=el('div','workflow-branches');
    const send=node('Yes','Send email','All checks pass.',form.elements.subject,'send');
    const skip=node('No','Skip email','A check fails or there’s no email address.',
      ids.length>1?checkTrigger:document.querySelector('#workflow-condition-settings summary'),'skip');
    branches.append(send,skip);workflow.append(branches);
    edges.push([checks,send,'yes'],[checks,skip,'no']);
    refreshLayoutControls();positionLayout();
  };
  const refreshSummary=()=>{
    const events=selected().map(id=>label('trigger',id));
    const checks=currentConditions().map(id=>conditions[id]);
    document.getElementById('trigger-summary').textContent=(events.length===1?'When ':'')+events.join(logic()==='and'?' AND ':' OR ')+' → '+readableDelay(currentTime())+
      (events.length>1?' · Checks shown for: '+label('trigger',active)+'.':'')+
      (checks.length?' Send only if '+checks.join(' and ')+'.':' No extra checks.');
    warnOverlaps();drawWorkflow();
  };
  const showOptions=()=>{
    clearResult();
    document.querySelector('.email-rule-preview')?.remove();
    container.replaceChildren();scenario.replaceChildren();
    document.getElementById('sale-note').hidden=!selected().includes('sale');
    document.getElementById('alteration-note').hidden=!selected().includes('booking-alteration');
    for(const id of available[active]){
      const wrapper=el('label','email-switch'), box=el('input');
      box.type='checkbox';box.value=id;
      const mandatory=(defaultConditions[active]??[]).includes(id);
      box.checked=mandatory||(perTrigger[active]??[]).includes(id);box.disabled=mandatory;
      if(mandatory)wrapper.title='Required to prevent an inappropriate email';
      wrapper.append(box,el('span','',conditions[id]));container.append(wrapper);
    }
    testCases[active].forEach(([name],i)=>{
      const option=el('option','',name);option.value=String(i);scenario.append(option);
    });
    refreshSummary();
  };
  const syncTriggers=(desired)=>{
    const controls=[trigger,...extras.querySelectorAll('select')], values=selected();
    for(const select of controls)for(const option of select.options){
      option.disabled=option.value!==select.value&&values.includes(option.value);
    }
    addTrigger.disabled=values.length>=eventIds.length;
    const multiple=values.length>1, andAvailable=multiple&&canUseAnd(values);
    firstActions.hidden=!multiple;
    document.getElementById('trigger-mode-label').hidden=!multiple;
    mode.options[1].disabled=!andAvailable;
    if(!andAvailable)mode.value='or';
    const note=document.getElementById('multiple-note');
    note.hidden=!multiple;
    note.textContent=logic()==='and'
      ?'Send once for the same record. The wait starts after the last selected event happens.'
      :'Any selected event can start this rule. More than one event could send more than one email.'
        +(andAvailable?'':' AND is only available for events that can happen on the same record.');
    sampleEvents.hidden=logic()!=='and';
    const prior=new Set([...eventBoxes.querySelectorAll('input:checked')].map(x=>x.value));
    eventBoxes.replaceChildren();
    if(!sampleEvents.hidden)for(const id of values){
      const wrapper=el('label','email-switch'), box=el('input');
      box.type='checkbox';box.value=id;box.checked=prior.has(id);
      box.addEventListener('change',()=>{clearResult();drawWorkflow();document.querySelector('.email-rule-preview')?.remove();});
      wrapper.append(box,el('span','',label('trigger',id)));eventBoxes.append(wrapper);
    }
    document.getElementById('check-trigger-label').hidden=!multiple;
    checkTrigger.replaceChildren();
    for(const id of values){
      const option=el('option','',label('trigger',id));option.value=id;checkTrigger.append(option);
    }
    active=values.includes(desired)?desired:values.includes(active)?active:values[0];
    checkTrigger.value=active;
    showOptions();
  };
  const addRow=(id)=>{
    const row=el('div','extra-trigger-row'), wrapper=el('label','','Also start when'), select=trigger.cloneNode(true);
    select.removeAttribute('name');
    for(const option of select.options)option.disabled=false;
    select.value=id;
    const remove=el('button','btn','Delete trigger');remove.type='button';
    wrapper.append(select);row.append(wrapper,remove);extras.append(row);
    select.addEventListener('change',()=>{rememberChecks();syncTriggers(select.value);});
    remove.addEventListener('click',()=>{rememberChecks();row.remove();syncTriggers();markUnsaved();addTrigger.focus();});
    return select;
  };
  document.getElementById('delete-first-trigger').addEventListener('click',()=>{
    const next=extras.querySelector('.extra-trigger-row');if(!next)return;
    rememberChecks();const promoted=next.querySelector('select').value;
    next.remove();trigger.value=promoted;syncTriggers(promoted);markUnsaved();trigger.focus();
  });
  mode.addEventListener('change',()=>{rememberChecks();syncTriggers();});
  addTrigger.addEventListener('click',()=>{
    const next=eventIds.find(id=>!selected().includes(id));
    if(!next)return;
    rememberChecks();const select=addRow(next);syncTriggers(next);markUnsaved();select.focus();
  });
  document.getElementById('workflow-add-trigger').addEventListener('click',()=>{
    trigger.closest('.workflow-settings').open=true;
    if(addTrigger.disabled)trigger.focus();else addTrigger.click();
  });
  checkTrigger.addEventListener('change',()=>{rememberChecks();active=checkTrigger.value;showOptions();});
  const normalise=rule=>{
    if(!rule)return null;
    if('wait' in rule)return rule;
    const amount=Number(rule.delay)||0;
    const divisor=amount && amount%1440===0?1440:amount && amount%60===0?60:1;
    return Object.assign(rule,{wait:String(amount/divisor),unit:({1440:'days',60:'hours',1:'minutes'})[divisor],
      conditions:defaultConditions[rule.trigger]});
  };
  let editing=null;
  const fill=(rule)=>{
    rule=normalise(rule);
    editing=rule?.id??null;
    activeStep=null;
    trigger.closest('.workflow-settings').open=true;
    layout=structuredClone(rule?.layout??{});
    previousLayouts.length=0;
    nextLayouts.length=0;
    for(const field of fields)form.elements[field].value=(rule??defaults)[field];
    if(rule)setTiming(rule);else {preset.value='now';syncTiming();}
    form.querySelector('h3').textContent=rule?'Edit rule':'Add a rule';
    form.querySelector('button[value="save"]').textContent=rule?'Save changes':'Save paused rule';
    document.querySelector('.email-rule-preview')?.remove();
    extras.replaceChildren();active=null;eventBoxes.replaceChildren();mode.value=rule?.logic==='and'?'and':'or';
    for(const id of (rule?.triggers??[]).slice(1))addRow(id);
    perTrigger=rule?.checks?structuredClone(rule.checks):rule?{[rule.trigger]:rule.conditions??defaultConditions[rule.trigger]}:{};
    syncTriggers(rule?.trigger);
    saveStatus.textContent=rule?(rule.enabled?'Active email rule':'Paused email rule'):'New workflow draft';
  };
  trigger.addEventListener('change',()=>{rememberChecks();syncTriggers(trigger.value);});
  preset.addEventListener('change',()=>{clearResult();syncTiming();refreshSummary();document.querySelector('.email-rule-preview')?.remove();});
  for(const control of [scenario,testStart,testDelivery])control.addEventListener('change',()=>{
    clearResult();drawWorkflow();document.querySelector('.email-rule-preview')?.remove();
  });
  for(const control of [form.elements.wait,form.elements.unit,container,form.elements.subject,form.elements.body])
    control.addEventListener('input',()=>{clearResult();refreshSummary();});
  document.getElementById('deposit-example').addEventListener('click',()=>{
    fill(null);form.elements.title.value='Deposit reminder';
    form.elements.trigger.value='deposit';preset.value='3-days';syncTiming();
    form.elements.subject.value='A reminder about your CL Paints deposit';
    form.elements.body.value='Hello {name},\n\nA quick reminder that the deposit for {reference} is still due. Please get in touch if you need help.\n\nCL Paints';
    perTrigger.deposit=['unpaid','open'];syncTriggers('deposit');
  });
  document.getElementById('sale-example').addEventListener('click',()=>{
    fill(null);form.elements.title.value='Till sale thank-you';form.elements.trigger.value='sale';
    form.elements.subject.value='Thank you from CL Paints';
    form.elements.body.value='Hello {name},\n\nThank you for visiting CL Paints. If you have any questions about your purchase ({reference}), just reply to this email.\n\nCL Paints';
    syncTriggers('sale');
  });
  document.getElementById('multi-example').addEventListener('click',()=>{
    fill(null);form.elements.title.value='Enquiry follow-up';
    trigger.value='website';addRow('portal');preset.value='1-week';syncTiming();
    form.elements.subject.value='Following up on your CL Paints enquiry';
    form.elements.body.value='Hello {name},\n\nWe’re following up on your enquiry ({reference}). We’ll be in touch soon.\n\nCL Paints';
    syncTriggers('website');
  });
  document.getElementById('and-example').addEventListener('click',()=>{
    fill(null);form.elements.title.value='Order payment follow-up';
    trigger.value='order';addRow('order-paid');mode.value='and';preset.value='1-day';syncTiming();
    form.elements.subject.value='An update on your CL Creates order';
    form.elements.body.value='Hello {name},\n\nThanks for placing and paying for your order ({reference}). We’ll keep you updated.\n\nCL Paints';
    syncTriggers('order-paid');
  });
  const draw=()=>{
    list.replaceChildren();
    if(!state.rules.length)list.append(el('p','','No custom rules yet. New rules start paused.'));
    for(const rule of state.rules){
      const card=el('article','email-rule'), intro=el('div');
      intro.append(el('h3','',rule.title),el('p','',(rule.triggers??[rule.trigger]).map(id=>label('trigger',id)).join(rule.logic==='and'?' AND ':' OR ')+' · '+readableDelay(normalise(rule))));
      const badge=el('span','email-rule-state',rule.enabled?'On':'Paused');
      badge.dataset.active=rule.enabled?'yes':'no';
      const controls=el('div','email-rule-actions');
      const button=(text,action)=>{
        const item=el('button','btn',text);item.type='button';item.addEventListener('click',action);controls.append(item);
      };
      button('Edit',()=>{fill(rule);form.scrollIntoView({block:'start'});form.elements.title.focus({preventScroll:true})});
      button(rule.enabled?'Pause':'Enable',()=>{
        if(!rule.enabled && !confirm('Enable this rule for new customer activity? It may send real emails.'))return;
        save({id:rule.id,action:rule.enabled?'pause':'enable'},()=>{
          draw();warnOverlaps();feedback(rule.enabled?'Rule paused.':'Rule enabled for new activity.');
          if(editing===rule.id)saveStatus.textContent=rule.enabled?'Paused email rule':'Active email rule';
        });
      });
      button('Delete rule',()=>{
        if(!confirm('Delete this rule and cancel its unsent emails? Sending history will stay.'))return;
        save({id:rule.id,action:'delete'},()=>{
          if(editing===rule.id)fill(null);
          draw();warnOverlaps();feedback('Rule deleted.');
          const restore=el('button','btn','Undo delete');restore.type='button';
          restore.addEventListener('click',()=>save({id:rule.id,action:'restore'},()=>{
            draw();warnOverlaps();feedback('Rule restored, paused.');
          }));
          document.getElementById('demo-feedback').append(' ',restore);restore.focus();
        });
      });
      card.append(intro,badge,controls);list.append(card);
    }
  };
  document.querySelector('.email-section-heading a[href$="#rule-editor"]')?.addEventListener('click',()=>fill(null));
  const draftRule=()=>{
    const draft=Object.fromEntries(fields.map(field=>[field,form.elements[field].value.trim()]));
    Object.assign(draft,currentTime());
    rememberChecks();
    draft.triggers=selected();draft.logic=logic();
    draft.layout=Object.fromEntries(Object.entries(layout).filter(([key])=>workflow.querySelector('[data-node-key="'+key+'"]')));
    draft.checks=Object.fromEntries(draft.triggers.map(id=>[id,perTrigger[id]??defaultConditions[id]]));
    draft.conditions=draft.checks[draft.trigger];return draft;
  };
  const runTest=()=>{
    const draft=draftRule();
    if(preset.value==='custom'&&!form.elements.wait.reportValidity())return;
    const start=londonToUtc(testStart.value);
    if(start===null){
      clearResult();verdict.hidden=false;verdict.dataset.state='failed';
      verdict.textContent='Choose a valid UK date and time. Some times don’t exist when the clocks go forward.';
      drawWorkflow();return;
    }
    const [scenarioName,facts]=testCases[active][Number(scenario.value)];
    const happened=[...eventBoxes.querySelectorAll('input:checked')].map(x=>x.value);
    const waiting=draft.logic==='and'?draft.triggers.filter(id=>!happened.includes(id)):[];
    const candidates=draft.logic==='and'?draft.triggers:[active];
    const noEmail=(active==='sale'||active in addedEvents)&&!facts.includes('email');
    const missing=[...new Set(candidates.flatMap(id=>draft.checks[id].filter(check=>
      !(id===active?facts:testCases[id][0][1]).includes(check))))];
    let status='sent',reason='The final checks pass. The email would be sent.';
    if(waiting.length){
      status='waiting';reason='Still waiting for: '+waiting.map(id=>label('trigger',id)).join('; ')+'.';
    }else if(testDelivery.value==='cancelled'){
      status='cancelled';reason='The queued email was cancelled before sending.';
    }else if(['booking','confirmed','deposit','completed'].includes(active)&&/cancelled/i.test(scenarioName)){
      status='cancelled';reason='The booking was cancelled before sending.';
    }else if(noEmail){
      status='skipped';reason='No customer email is available for this record.';
    }else if(active==='deposit'&&scenarioName==='Deposit already paid'){
      status='skipped';reason='The deposit was paid before the scheduled send.';
    }else if(missing.length){
      status='skipped';reason='Final checks failed: '+missing.map(id=>conditions[id]).join('; ')+'.';
    }else if(testDelivery.value==='duplicate'){
      status='skipped';reason='The same message was already sent for this record. No duplicate would be sent.';
    }else if(testDelivery.value==='failed'){
      status='failed';reason='The test email provider rejected the message. This run would need review.';
    }
    const due=status==='waiting'?null:clock.format(dueAt(start,draft))+' (UK time)';
    result={status,reason,due,trigger:draft.logic==='and'
      ?draft.triggers.map(id=>label('trigger',id)).join(' AND '):label('trigger',active),
      rule:draft.title||'Unsaved rule'};
    state.history=[result,...(state.history??[])].slice(0,50);renderHistory();drawWorkflow();
    verdict.dataset.state=status;verdict.hidden=false;
    verdict.textContent=states[status]+' (test)'+(due?' · '+due:'')+' · '+reason;
  };
  document.getElementById('run-rule-test').addEventListener('click',event=>{
    const settings=event.currentTarget.closest('.workflow-settings');
    if(settings)settings.open=true;
    runTest();
    verdict.scrollIntoView({block:'nearest'});
  });
  form.addEventListener('submit',(e)=>{
    e.preventDefault();
    const draft=draftRule();
    if(e.submitter?.value==='preview'){
      document.querySelector('.email-rule-preview')?.remove();
      const expand=(x)=>x.replace(/\{(name|reference)\}/g,(_,k)=>k==='name'?'Sample customer':
        active==='sale'?'Sample till sale #205':addedEvents[active]?.[1]??'Sample request #101');
      const preview=el('section','email-rule-preview');preview.setAttribute('aria-label','Sample automated email');
      preview.append(el('h4','','Sample email (not sent)'),el('strong','',expand(draft.subject)),el('p','',expand(draft.body)));
      form.append(preview);preview.scrollIntoView({block:'nearest'});return;
    }
    if(state.rules.some(rule=>rule.id===editing&&rule.enabled)&&!confirm('Save changes to this active rule? They apply to future customer activity.'))return;
    save({...draft,action:'save',id:editing},({saved_id})=>{
      const saved=state.rules.find(rule=>rule.id===saved_id);
      draw();fill(saved??null);feedback('Workflow saved. A new rule remains paused until you enable it.');
    });
  });
  const requestedRule=state.rules.find(rule=>String(rule.id)===new URLSearchParams(location.search).get('edit'));
  if(requestedRule)fill(requestedRule);else syncTriggers();
  draw();renderHistory();
})();
