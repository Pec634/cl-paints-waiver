const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const handlers = {};
const element = id => ({id, dataset:{}, children:[], hidden:false, disabled:false, textContent:'',
  addEventListener(event, cb){ handlers[id+':'+event]=cb; },replaceChildren(...children){ this.children=children; }});
const els=Object.fromEntries(['inline-route','show-route','hide-route','route-status','route-frame'].map(id=>[id,element(id)]));
els['inline-route'].dataset={mapsKey:'fake-key',destination:'Synthetic Hall & Annex #2'};
const frames=[];
let attempts=0, ok, fail;
const window={isSecureContext:true,addEventListener(event, cb){handlers['window:'+event]=cb;}};
vm.runInNewContext(fs.readFileSync('static/staff-widget-map.js','utf8'),{
  URL,window,document:{getElementById:id=>els[id], createElement(tag){const frame={tag};frames.push(frame);return frame;}},
  navigator:{geolocation:{getCurrentPosition(success,error){attempts++;ok=success;fail=error;}}}
});
assert.equal(attempts,0);assert.equal(frames.length,0);
handlers['show-route:click']();assert.equal(attempts,1);assert.equal(frames.length,0);
ok({coords:{latitude:53.5,longitude:-1.2}});assert.equal(frames.length,1);
const url=new URL(frames[0].src);
assert.equal(url.origin,'https://www.google.com');
assert.equal(url.pathname,'/maps/embed/v1/directions');
assert.equal(url.searchParams.get('origin'),'53.500000,-1.200000');
assert.equal(url.searchParams.get('destination'),'Synthetic Hall & Annex #2');
assert.equal(url.searchParams.get('key'),'fake-key');
assert.equal(frames[0].referrerPolicy,'strict-origin-when-cross-origin');
handlers['hide-route:click']();assert.equal(els['route-frame'].children.length,0);
handlers['show-route:click']();fail();assert.match(els['route-status'].textContent,/Location unavailable/);assert.equal(frames.length,1);
handlers['show-route:click']();const stale=ok;handlers['window:pagehide']();stale({coords:{latitude:53.5,longitude:-1.2}});assert.equal(frames.length,1);
handlers['show-route:click']();ok({coords:{latitude:500,longitude:0}});assert.equal(frames.length,1);
console.log('Route preview is opt-in, validated, encoded and cleared; no network calls.');
