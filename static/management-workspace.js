/* A local convenience action only; no record or customer contact changes. */
(() => {
  document.querySelectorAll('[data-copy-waiver]').forEach(button=>{
    button.addEventListener('click',async()=>{
      const link=button.dataset.copyWaiver;
      try {
        await navigator.clipboard.writeText(link);
        button.textContent='Link copied';
        setTimeout(()=>{button.textContent='Copy waiver link';},2500);
      } catch (_) {
        let field=button.parentElement.querySelector('[data-copy-fallback]');
        if(!field){field=document.createElement('input');field.readOnly=true;field.dataset.copyFallback='yes';field.setAttribute('aria-label','Waiver link to copy');button.after(field);}
        field.value=link;field.focus();field.select();
        button.textContent='Select & copy link';
      }
    });
  });
})();
