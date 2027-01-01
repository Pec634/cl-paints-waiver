const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
function build(path,title) {
 const holder={dataset:{src:path,title},items:[],querySelector(){return this.items[0]},append(x){this.items.push(x)}};
 const closer={events:{},addEventListener(k,v){this.events[k]=v}};
 const summary={focus(){this.focused=true}};
 return {open:false,events:{},holder,closer,summary,addEventListener(k,v){this.events[k]=v},querySelector(q){return {'[data-client-booking-frame]':holder,'[data-close-client-booking-panel]':closer,'summary':summary}[q]}};
}
const timeline=build('/admin/bookings/1/activity','Timeline'),share=build('/admin/bookings/1/share','Share'),conv=build('/admin/bookings/1/messages','Conversation'),bad=build('https://outside.invalid/admin/bookings/1/messages','Bad');
const panels=[timeline,share,conv,bad];
const document={querySelectorAll(){return panels},createElement(tag){assert.equal(tag,'iframe');return {style:{},setAttribute(){},addEventListener(){}}}};
vm.runInNewContext(fs.readFileSync('static/client-profile-booking-panels.js','utf8'),{document,URL,window:{location:{origin:'https://example.invalid'}}});
assert.ok(panels.every(p=>p.holder.items.length===0));
timeline.open=true;timeline.events.toggle();assert.equal(timeline.holder.items.length,1);
assert.equal(timeline.holder.items[0].src,'https://example.invalid/admin/bookings/1/activity');
share.open=true;share.events.toggle();assert.equal(timeline.open,false);assert.equal(share.holder.items.length,1);
share.closer.events.click();assert.equal(share.open,false);assert.equal(share.summary.focused,true);
share.open=true;share.events.toggle();assert.equal(share.holder.items.length,1,'preserve previously opened forms');
conv.open=true;conv.events.toggle();assert.equal(share.open,false);assert.equal(conv.holder.items.length,1);
bad.open=true;bad.events.toggle();assert.equal(bad.holder.items.length,0,'do not embed arbitrary origins');
console.log('Client booking panel checks passed: lazy loading, one open panel, explicit close, preserved form, origin restriction.');
