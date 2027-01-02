/* Opt-in true tabs for existing sections. No extra forms or record copies. */
(() => {
  const collator = new Intl.Collator('en-GB', {sensitivity:'base', numeric:true});
  const getTarget = value => {
    try { return document.getElementById(decodeURIComponent(value.replace(/^#/,''))); } catch { return null; }
  };
  for (const nav of document.querySelectorAll('[data-section-tabs]')) {
    const candidates = [...nav.querySelectorAll(':scope > a[href^="#"]')];
    const pairs = candidates.map(link=>({link, panel:getTarget(link.hash)}));
    if (pairs.length < 2 || pairs.some(x=>!x.panel) || new Set(pairs.map(x=>x.panel)).size !== pairs.length) continue;
    pairs.sort((a,b)=>collator.compare(a.link.textContent.trim(),b.link.textContent.trim()));
    let selected;
    const key='cl-workspace-section:'+location.pathname+':'+(nav.getAttribute('aria-label')||'');
    const saved=()=>{try{return sessionStorage.getItem(key)}catch{return null}};
    const find=value=>pairs.find(x=>x.panel.id===value);
    const containing=target=>pairs.find(x=>x.panel===target||x.panel.contains(target));
    nav.setAttribute('role','tablist');
    const select=(pair, persist=true, changeUrl=false)=>{
      if (!pair) return;
      selected=pair;
      pairs.forEach(({link,panel})=>{
        const active=pair.panel===panel;
        link.setAttribute('aria-selected',String(active));
        link.tabIndex=active?0:-1;
        panel.hidden=!active;
        if(active&&panel.tagName==='DETAILS') panel.open=true;
      });
      if(persist)try{sessionStorage.setItem(key,pair.panel.id)}catch{}
      if(changeUrl) {
        try {
          const url=new URL(location.href);url.hash=pair.panel.id;
          if(location.pathname==='/admin/settings')url.searchParams.set('section',pair.panel.id);
          history.replaceState(history.state,'',url);
        } catch {}
      }
      // Suppress an empty wrapper where all child panels are hidden.
      document.querySelectorAll('.workspace-split-tabs').forEach(wrapper=>{
        wrapper.hidden=![...wrapper.querySelectorAll('[data-workspace-tab-panel]')].some(panel=>!panel.hidden);
      });
      nav.dispatchEvent(new CustomEvent('workspace-section-change',{bubbles:true,detail:{section:pair.panel.id}}));
    };
    pairs.forEach(({link,panel})=>{
      nav.append(link);
      link.id=link.id||'workspace-tab-'+panel.id;
      link.setAttribute('role','tab');
      link.setAttribute('aria-controls',panel.id);
      panel.setAttribute('data-workspace-tab-panel','');
      panel.setAttribute('role','tabpanel');
      panel.setAttribute('aria-labelledby',link.id);
      link.addEventListener('click',event=>{
        if(event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||event.button!==0)return;
        event.preventDefault();select(containing(panel),true,true);
      });
      link.addEventListener('keydown',event=>{
        const current=pairs.findIndex(x=>x.link===link);
        let next=event.key==='ArrowRight'?(current+1)%pairs.length:event.key==='ArrowLeft'?(current+pairs.length-1)%pairs.length:event.key==='Home'?0:event.key==='End'?pairs.length-1:-1;
        if(next<0)return;
        event.preventDefault();select(pairs[next],true,true);pairs[next].link.focus();
      });
      panel.addEventListener('invalid',()=>select(containing(panel)),true);
    });
    const activeFromHash=()=>containing(getTarget(location.hash));
    // Explicit deep links, submitted form section, and query choices win over remembered tabs.
    const requested = new URLSearchParams(location.search).get('section');
    select(activeFromHash()||find(requested)||find(nav.dataset.defaultSection)||find(saved())||pairs[0],false);
    window.addEventListener('hashchange',()=>{const pair=activeFromHash();if(pair)select(pair)});
    // Preserve existing in-page links to nested controls while revealing the containing tab.
    document.addEventListener('click',event=>{
      const link=event.target.closest('a[href^="#"]');
      if(!link||nav.contains(link))return;
      const pair=containing(getTarget(link.hash));
      if(pair&&pair!==selected)select(pair);
    });
  }
})();
