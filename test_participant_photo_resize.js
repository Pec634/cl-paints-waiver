const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
let captured, drew, blobFailure=false;
class MockFile {constructor(parts,name,options){this.size=parts.reduce((n,p)=>n+p.size,0);this.name=name;this.type=options.type;}}
const canvas={
  width:0,height:0,
  getContext(){return {fillRect(){},drawImage(_i,x,y,w,h){drew={x,y,w,h};}};},
  toBlob(resolve,type,quality){captured={type,quality,w:this.width,h:this.height};resolve(blobFailure?null:{size:350000});}
};
class FakeImage { constructor(){this.naturalWidth=0;this.naturalHeight=0;} async decode(){throw Error('not supported');} }
const context={document:{createElement:()=>canvas},File:MockFile,Image:FakeImage,
  URL:{createObjectURL:()=> 'blob:example',revokeObjectURL:()=>{}},console};
const source=fs.readFileSync('static/participant-photos.js','utf8');
vm.runInNewContext(source.replace('  initialize();\n  document.addEventListener', '  globalThis.prepareUpload = prepareUpload;\n  // initialize();\n  // document.addEventListener'),context);
const mock=(size,name='camera.jpg')=>({size,name,type:'image/jpeg'});
const image=(w,h)=>({complete:true,naturalWidth:w,naturalHeight:h});
(async()=>{
  let original=mock(2_000_000);
  assert.equal(await context.prepareUpload(original,15,image(4000,3000)),original);
  let reduced=await context.prepareUpload(original,15,image(8000,6250));
  assert.equal(reduced.name,'camera.jpg');assert.equal(reduced.type,'image/jpeg');
  assert.deepEqual(captured,{type:'image/jpeg',quality:0.88,w:1600,h:1250});
  assert.deepEqual(drew,{x:0,y:0,w:1600,h:1250});assert.equal(canvas.width,1);
  reduced=await context.prepareUpload(mock(20_000_000,'image.png'),15,image(3000,4000));
  assert.equal(reduced.name,'image.jpg');assert.equal(captured.h,1600);
  assert.equal(await context.prepareUpload(original,15,null),original);
  await assert.rejects(context.prepareUpload(mock(61_000_000),15,image(8000,8000)),/too large/);
  await assert.rejects(context.prepareUpload(mock(20_000_000,'image.heic'),15,null),/cannot be resized/);
  blobFailure=true;
  assert.equal(await context.prepareUpload(original,15,image(8000,6250)),original);
  console.log('8 automatic photograph resizing checks passed');
})().catch(err=>{console.error(err);process.exitCode=1;});
