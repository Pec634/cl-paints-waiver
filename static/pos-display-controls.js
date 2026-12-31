(() => {
 const selector=document.getElementById('pos-trading-event'),open=document.getElementById('pos-display-controls-open'),dialog=document.getElementById('pos-display-controls'),quick=document.getElementById('pos-display-quick');
 if(!selector||!open||!dialog||!quick)return;
 const get=id=>document.getElementById(id),prefsForm=get('display-preferences-form'),feedback=get('pos-display-feedback'),qstatus=get('pos-display-quick-status'),qbuttons=[...quick.querySelectorAll('[data-quick-mode]')];
 let path='',busy=false,ready=false,generation=0;
 function selected(){return selector.selectedOptions[0]?.dataset.displayControlsUrl||'';}
 function showStatus(status){qstatus.textContent=status;qstatus.dataset.tone=status;}
 function setBusy(value){busy=value;open.disabled=value;qbuttons.forEach(btn=>btn.disabled=value||!ready);[prefsForm].forEach(form=>{form.setAttribute('aria-busy',String(value));form.querySelectorAll('button,input,textarea').forEach(el=>{if(el.type!=='hidden')el.disabled=value;});});}
 function fill(data,fillFields){
  get('pos-display-event-name').textContent=data.state.name;showStatus(data.state.status);get('display-designs-availability').hidden=!!data.state.has_designs;
  qbuttons.forEach(btn=>btn.setAttribute('aria-pressed',String(btn.dataset.quickMode===data.settings.mode)));
  if(fillFields){if(get('display-waiver-mode'))get('display-waiver-mode').value=data.settings.waiver_mode||'automatic';prefsForm.querySelectorAll('input[type=checkbox]').forEach(field=>field.checked=!!data.settings[field.name]);get('display-announcement').value=data.settings.announcement||'';prefsForm.querySelectorAll('input[name=layout]').forEach(field=>field.checked=field.value===(data.settings.layout||'balanced'));prefsForm.querySelectorAll('[data-status-message]').forEach(field=>field.value=data.settings.status_messages?.[field.dataset.statusMessage]||'');get('display-reset-feedback').textContent='';get('display-starting-soon').value=data.settings.starting_soon_minutes??15;get('display-closing-soon').value=data.settings.closing_soon_minutes??15;}
 }
 async function request(body=null,fillFields=false,quiet=false){
  if(busy||!path)return;const target=path,seq=generation;
  setBusy(true);if(!quiet)feedback.textContent=body?'Saving…':'Loading display settings…';
  try{const res=await fetch(target,{method:body?'POST':'GET',body,credentials:'same-origin',cache:'no-store',headers:{Accept:'application/json'}});if(!res.ok||res.redirected)throw Error();const data=await res.json();if(seq!==generation)return;ready=true;fill(data,fillFields);if(!quiet)feedback.textContent=body?'Display updated.':'Ready';if(body?.get('action')==='preferences'&&dialog.open)dialog.close();}
  catch(_){if(seq===generation){ready=false;showStatus('Unavailable - retry');feedback.textContent='Could not '+(body?'save':'load')+' display settings. Please retry.';}}
  finally{if(seq===generation)setBusy(false);}
 }
 function sync(){const next=selected();if(next===path)return;generation++;path=next;busy=false;ready=false;quick.hidden=!path;setBusy(false);if(path){showStatus('Loading…');request(null,true);}if(dialog.open)dialog.close();}
 open.addEventListener('click',()=>{if(!path)return;dialog.showModal();request(null,true);});get('pos-display-close').addEventListener('click',()=>dialog.close());
 [prefsForm].forEach(form=>form.addEventListener('submit',ev=>{ev.preventDefault();const body=new FormData(form);if(ev.submitter?.name)body.set(ev.submitter.name,ev.submitter.value);request(body,true);}));
 qbuttons.forEach(btn=>btn.addEventListener('click',()=>{const body=new FormData();body.set('csrf_token',prefsForm.elements.csrf_token.value);body.set('action','mode');body.set('mode',btn.dataset.quickMode);request(body,false);}));
 selector.addEventListener('change',sync);sync();setInterval(()=>{if(path&&!dialog.open&&!document.hidden)request(null,false,true);},5000);
})();
