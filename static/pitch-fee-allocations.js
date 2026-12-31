document.querySelectorAll('.pitch-allocations').forEach(section=>{
 const form=section.closest('form'), fields=[...section.querySelectorAll('[data-fee-amount]')];
 const update=()=>{
   const total=fields.reduce((sum,f)=>sum+Math.round((Number(f.value)||0)*100),0);
   section.querySelector('[data-fee-total]').textContent=new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'}).format(total/100);
   if(form.elements.amount && form.elements.source && form.elements.source.value!=='till') form.elements.amount.value=(total/100).toFixed(2);
 };
 section.addEventListener('input',update);
 section.querySelector('[data-fee-fill]')?.addEventListener('click',()=>{fields.forEach(f=>f.value=Number(f.max).toFixed(2));update()});
 if(form.elements.source) form.elements.source.addEventListener('change',update);
 update();
});
