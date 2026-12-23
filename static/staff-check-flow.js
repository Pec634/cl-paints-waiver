(() => {
  const flow = document.querySelector('[data-staff-flow]');
  if (!flow) return;
  const canvas = flow.querySelector('.staff-flow-canvas');
  const svg = flow.querySelector('.staff-flow-wires');
  const boxes = Object.fromEntries([...flow.querySelectorAll('[data-box]')].map(box => [box.dataset.box, box]));
  const wires = [['when','before'],['before','check'],['check','send'],['check','skip']];
  const schema = 'cl-paints-staff-flow-v1';
  const clamp = (value, max) => Math.max(0, Math.min(Math.round(value), Math.max(0, max)));
  function set(box,x,y) {
    box.style.left = clamp(x,canvas.clientWidth-box.offsetWidth) + 'px';
    box.style.top = clamp(y,canvas.clientHeight-box.offsetHeight) + 'px';
  }
  function draw() {
    svg.replaceChildren(...wires.map(([origin,target]) => {
      const a=boxes[origin], b=boxes[target];
      const x=a.offsetLeft+a.offsetWidth, y=a.offsetTop+a.offsetHeight/2;
      const ex=b.offsetLeft, ey=b.offsetTop+b.offsetHeight/2;
      const middle=(x+ex)/2;
      const line=document.createElementNS('http://www.w3.org/2000/svg','path');
      line.setAttribute('d',`M ${x} ${y} H ${middle} V ${ey} H ${ex}`);
      line.setAttribute('stroke','#7487a9'); line.setAttribute('stroke-width','2'); line.setAttribute('fill','none');
      return line;
    }));
  }
  function save() {
    try { localStorage.setItem(schema,JSON.stringify(Object.fromEntries(Object.entries(boxes)
      .map(([name,box])=>[name,[box.offsetLeft,box.offsetTop]])))); } catch (_) {}
  }
  try {
    const saved=JSON.parse(localStorage.getItem(schema)||'{}');
    for(const [name, box] of Object.entries(boxes)) {
      const point=saved[name];
      if(Array.isArray(point)&&point.length===2&&point.every(Number.isFinite)) set(box,...point);
    }
  } catch (_) {}
  for (const box of Object.values(boxes)) {
    let drag=null;
    box.addEventListener('pointerdown',event=>{
      if (event.button!==0) return;
      box.setPointerCapture(event.pointerId);
      drag=[event.pointerId,event.clientX,event.clientY,box.offsetLeft,box.offsetTop];
    });
    box.addEventListener('pointermove',event=>{
      if(drag?.[0]!==event.pointerId) return;
      set(box,drag[3]+event.clientX-drag[1],drag[4]+event.clientY-drag[2]); draw();
    });
    box.addEventListener('lostpointercapture',()=>{if(drag){drag=null;save();}});
    box.addEventListener('keydown',event=>{
      const delta={ArrowUp:[0,-8],ArrowDown:[0,8],ArrowLeft:[-8,0],ArrowRight:[8,0]}[event.key];
      if (!delta) return;
      event.preventDefault();set(box,box.offsetLeft+delta[0],box.offsetTop+delta[1]);draw();save();
    });
  }
  flow.querySelector('[data-flow-reset]').addEventListener('click',()=>{
    for(const box of Object.values(boxes)) {box.style.left='';box.style.top='';}
    try {localStorage.removeItem(schema);} catch (_) {}
    draw();
  });
  const amount=document.getElementById('staff-flow-amount');
  const unit=document.getElementById('staff-flow-unit');
  const timing=document.getElementById('staff-flow-offset');
  function updateTiming() {
    timing.textContent=amount.value?`${amount.value} ${amount.value==='1'?unit.value.slice(0,-1):unit.value} before`:'Choose a lead time';
    draw();
  }
  amount.addEventListener('input',updateTiming);
  unit.addEventListener('change',updateTiming);
  flow.addEventListener('toggle',()=>{if(flow.open) draw();});
  if (typeof ResizeObserver === 'function') new ResizeObserver(draw).observe(canvas);
  updateTiming();
})();
