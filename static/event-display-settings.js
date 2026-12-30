(() => {
 const form=document.getElementById('display-preferences-form'),reset=document.getElementById('display-reset-defaults');
 if (!form||!reset)return;
 reset.addEventListener('click',()=>{
  const defaults={show_waiver:true,show_social:true,show_designs:true,show_prices:true,show_times:true,show_countdown:true,show_prices_outside_session:true,show_designs_outside_session:true};
  Object.entries(defaults).forEach(([key,value])=>{if(form.elements[key])form.elements[key].checked=value;});
  form.elements.starting_soon_minutes.value='15';form.elements.closing_soon_minutes.value='15';form.elements.layout.value='balanced';form.elements.announcement.value='';
  form.querySelectorAll('[data-status-message]').forEach(el=>el.value='');
  document.getElementById('display-reset-feedback').textContent='Defaults restored in this form. Save settings to apply them to the display.';
 });
})();
