const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
let now=Date.parse('2026-12-24T09:58:00Z'), tick;
const start='2026-12-24T12:00:00Z', end='2026-12-24T14:00:00Z';
const card={dataset:{eventCountdown:start}}, missing={dataset:{eventCountdown:''}};
const till={hidden:true,dataset:{}}, extension={hidden:true}, panel={hidden:true,dataset:{}};
const day={value:'',dataset:{}}, event={value:'1',dataset:{eventStart:start,eventFinish:end,eventLocalFinish:'14:00'}};
const selection={selectedOptions:[event],addEventListener(type,cb){if(type==='change')this.change=cb;}};
const nodes={'pos-trading-event':selection,'pos-event-countdown':till,'pos-event-extension':extension,'pos-event-timing':panel};
vm.runInNewContext(fs.readFileSync('static/event-countdown.js','utf8'),{
  Date:{now:()=>now,parse:Date.parse},
  document:{querySelectorAll:()=>[card,missing],getElementById:id=>nodes[id],addEventListener(){}},
  window:{addEventListener(){}},setInterval(fn){tick=fn;}
});
assert.equal(card.textContent,'Starts in 2h 2m');assert.equal(till.textContent,card.textContent);
assert.equal(missing.textContent,'Start time not set');
function at(time){now=Date.parse('2026-12-24T'+time+'Z');tick();}
at('12:00:00');assert.equal(till.textContent,'Time left: 2h');assert.equal(till.dataset.timeTone,'green');
at('13:44:59');assert.equal(till.dataset.timeTone,'green');
at('13:45:00');assert.equal(till.textContent,'Time left: 15m');assert.equal(till.dataset.timeTone,'amber');
at('13:55:00');assert.equal(till.textContent,'Time left: 5:00');assert.equal(till.dataset.timeTone,'amber');
at('13:59:59');assert.equal(till.textContent,'Time left: 0:01');assert.equal(till.dataset.timeTone,'amber');
at('14:00:00');assert.equal(till.textContent,'Event time ended');assert.equal(till.dataset.timeTone,'red');
Object.assign(event.dataset,{eventFinish:'2026-12-24T14:30:00Z',eventLocalFinish:'14:30',eventExtra:'30'});tick();
assert.equal(till.textContent,'Time left: 30m');assert.equal(till.dataset.timeTone,'green');
assert.equal(extension.textContent,'Finish 14:30 UK · +30 min paid extra time');
at('14:14:59');assert.equal(till.dataset.timeTone,'green');
at('14:15:00');assert.equal(till.dataset.timeTone,'amber');
at('14:29:59');assert.equal(till.dataset.timeTone,'amber');
at('14:30:00');assert.equal(till.dataset.timeTone,'red');
at('14:31:00');assert.equal(till.dataset.timeTone,'red');
selection.selectedOptions=[{value:'2',dataset:{eventStart:start}}];selection.change();
assert.equal(till.textContent,'Start time passed · Finish time not set');
assert.equal(extension.hidden,true);
selection.selectedOptions=[day];selection.change();assert.equal(till.hidden,true);
console.log('Starts, green/amber/red milestones, paid extension, no invented finish, and daily reset passed.');
