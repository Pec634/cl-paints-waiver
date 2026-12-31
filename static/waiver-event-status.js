(() => {
    const root=document.getElementById('waiverApp'), initial=document.getElementById('waiver-live-state');
    if(!root||!initial||!root.dataset.waiverLiveUrl)return;
    let state=JSON.parse(initial.textContent), received=performance.now(), online=true, pending=false;
    const tag=document.getElementById('waiver-event-status'), message=document.getElementById('waiver-event-message');
    const countdown=document.getElementById('waiver-countdown'), times=document.getElementById('waiver-session-times');
    const eventDate=document.getElementById('waiver-session-date');
    const duration=ms=>{
        const minutes=Math.max(0,Math.ceil(ms/60000));
        const days=Math.floor(minutes/1440),hours=Math.floor(minutes%1440/60);
        return [days ? `${days}d` : '',hours||days ? `${hours}h` : '',`${minutes%60}m`].filter(Boolean).join(' ');
    };
    const set=(node,value)=>{if(node.textContent!==value)node.textContent=value};
    function render(){
        const elapsed=performance.now()-received,t=Date.parse(state.server_time)+elapsed;
        const start=Date.parse(state.start||''),finish=Date.parse(state.finish||'');
        const stale=!online||elapsed>16000;
        let status=stale?'Unavailable':state.status;
        // This is information only. Signing is never gated by the countdown or manual status.
        if(!stale&&state.mode==='automatic'&&state.schedule_valid){
            status=t>=start&&t<finish?(finish-t<=state.closing_soon_minutes*60000?'Closing Soon':'Open')
                :t<start&&state.starting_soon_minutes>0&&start-t<=state.starting_soon_minutes*60000?'Starting Soon':'Closed';
        }
        tag.className=({'Open':'open','Closing Soon':'closing-soon','Starting Soon':'closing-soon','Closed':'closed','Unavailable':'closed'})[status];
        set(tag,status==='Open'?'Event is Open':status==='Closed'?'Event is Closed':status);
        const messages={'Open':'Face painting is open. Complete your waiver before being painted.',
            'Starting Soon':'Face painting is starting soon. You can complete your waiver now.',
            'Closing Soon':"Face painting is nearing the end of today's event. Completing this waiver does not guarantee that you will be painted.",
            'Closed':'Face painting is currently closed. You can still complete your waiver.',
            'Unavailable':'Live event status is unavailable. You can still complete your waiver.'};
        set(message,state.accepting===false?'This event waiver is no longer available.':messages[status]);
        times.hidden=!(state.start_label&&state.finish_label);set(times,'Session: '+state.start_label+' – '+state.finish_label);
        if(eventDate)set(eventDate,state.date||'');
        let count='';
        if(!stale&&Number.isFinite(start)&&t<start)count='Scheduled start in '+duration(start-t);
        else if(!stale&&Number.isFinite(finish)&&t<finish)count='Scheduled finish in '+duration(finish-t);
        else if(!stale&&Number.isFinite(finish)&&t>=finish)count='Scheduled session ended';
        countdown.hidden=!count;set(countdown,count);
    }
    async function refresh(){
        if(pending)return;pending=true;
        const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),5000);
        try{
            const response=await fetch(root.dataset.waiverLiveUrl,{cache:'no-store',signal:controller.signal,headers:{Accept:'application/json'}});
            if(response.status===410){state.accepting=false;state.status='Closed';state.mode='closed';received=performance.now();online=true;return}
            if(!response.ok)throw Error();
            const next=await response.json();
            if(typeof next.accepting!=='boolean'||!Number.isFinite(Date.parse(next.server_time)))throw Error();
            state=next;received=performance.now();online=true;
        }catch(_){online=false}
        finally{clearTimeout(timeout);pending=false;render()}
    }
    render();setInterval(render,1000);setInterval(refresh,5000);
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
})();
