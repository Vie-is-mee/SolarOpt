import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const {packMasks,cubicTile}=await loadTs('editor/outlineTile')
const {canRunLocally,createLocalOutline}=await loadTs('editor/localOutline')
const {OFFLINE}=await loadTs('editor/mapImagery')

test('four signed masks in row order, including tiny logits and saturation',()=>{
 const low=new Float32Array(4*256*256)
 low.set([0,-0,1e-20,-1e-20,.049,-.049,1.18,-1.18,12.7,-12.7,1000,-1000])
 low[65536]=.3
 low[low.length-1]=-.8
 const b=Buffer.from(packMasks(low),'base64'),bytes=Int16Array.from({length:b.length/2},(_,i)=>b.readInt16LE(i*2))
 assert.equal(bytes.length,low.length)
 assert.deepEqual([...bytes.slice(0,12)],[0,0,1,-1,49,-49,1180,-1180,12700,-12700,32767,-32767])
 assert.equal(bytes[65536],300)
 assert.equal(bytes.at(-1),-800)
 for(let i=0;i<low.length;i++)assert.ok(Math.sign(bytes[i])===Math.sign(low[i]))
})

function image(n,pixel){
 const rgba=new Uint8ClampedArray(n*n*4)
 for(let y=0;y<n;y++)for(let x=0;x<n;x++)rgba.set(pixel(x,y),4*(y*n+x))
 return rgba
}
test('constant crop repeats its own edges and ignores alpha',()=>{
 const rgba=image(12,(x,y)=>x>=2&&x<9&&y>=4&&y<11?[13,255,91,0]:[255,0,0,255])
 const rgb=cubicTile(rgba,12,[2,4,7])
 assert.ok(rgb instanceof Float32Array)
 assert.equal(rgb.length,1024*1024*3)
 const expected=[13,255,91]
 assert.ok(rgb.every((v,i)=>v===expected[i%3]))
})
test('linear ramps use pixel centres on both axes',()=>{
 const rgba=image(130,(x,y)=>[2*(x-1),2*(y-2),x+y-3,255])
 const rgb=cubicTile(rgba,130,[1,2,128])
 for(let y=0;y<1024;y+=17)for(let x=0;x<1024;x+=11){
  const u=(x+.5)/8-.5,v=(y+.5)/8-.5,i=(y*1024+x)*3
  assert.ok(Math.abs(rgb[i]-2*u)<=1&&Math.abs(rgb[i+1]-2*v)<=1&&Math.abs(rgb[i+2]-u-v)<=1)
 }
})
test('1024 crop copies original RGB even with offset and a wider input stride',()=>{
 const n=1029,rgba=image(n,(x,y)=>[x%256,y%256,(x*y)%256,33])
 const rgb=cubicTile(rgba,n,[4,2,1024])
 for(let y=0,i=0;y<1024;y++)for(let x=0;x<1024;x++){
  const j=4*((y+2)*n+x+4)
  for(let c=0;c<3;c++)assert.equal(rgb[i++],rgba[j+c])
 }
})
test('shrinking a sharp edge keeps cubic overshoot until the final clamp',()=>{
 const rgba=image(1280,x=>x<640?[0,80,255,255]:[255,160,0,255])
 const rgb=cubicTile(rgba,1280,[0,0,1280])
 assert.deepEqual([...rgb.slice(511*3,513*3)],[0,74,255,255,166,0])
})

const body={image_data_url:'data:image/jpeg;base64,AA==',width_m:64,at:{x:50,y:50}}
const plan={image_px:640,crop:[0,0,640],prompts:[{points:[[512,512],[0,0]],labels:[1,-1]}]}
const answers=[{scores:[1,.2,.1,0],masks:'packed'}]
const local={ring:null,notes:['local']},remote={ring:null,notes:['server']}
const http=status=>Object.assign(new Error('HTTP '+status),{status})

test('device limits, data saver and coarse pointer on small screens',t=>{
 const nav={connection:{}},screen={width:599,height:900}
 let coarse=false
 for(const [name,value] of Object.entries({Worker:class{},OffscreenCanvas:class{},navigator:nav,screen,matchMedia:()=>({matches:coarse})})){
  const old=Object.getOwnPropertyDescriptor(globalThis,name)
  t.after(()=>{if(old)Object.defineProperty(globalThis,name,old);else delete globalThis[name]})
  Object.defineProperty(globalThis,name,{configurable:true,value})
 }
 assert.equal(canRunLocally(),true)
 nav.deviceMemory=2
 assert.equal(canRunLocally(),false)
 nav.deviceMemory=4
 nav.connection.saveData=true
 assert.equal(canRunLocally(),false)
 nav.connection.saveData=false
 coarse=true
 assert.equal(canRunLocally(),false)
 screen.width=600
 assert.equal(canRunLocally(),true)
})
test('ineligible devices go straight to the original endpoint',async()=>{
 const client=createLocalOutline({available:()=>false,api:{outline:async()=>remote,outlinePlan:()=>assert.fail()}})
 assert.equal(await client.outlineAnywhere(body),remote)
})

function setup(...steps){
 const calls=[],timers=[],workers=[],sent=[],events=[]
 let count=0
 const api={
  async outlinePlan(arg){
   calls.push('plan')
   assert.deepEqual(arg,body)
   if(steps[0] instanceof Error)throw steps.shift()
   if(steps[0]==='empty'){steps.shift();return {...plan,crop:null,prompts:[]}}
   return plan
  },
  async outlineFinish(arg){
   calls.push('finish')
   assert.deepEqual(arg,{...body,answers})
   if(steps[0] instanceof Error)throw steps.shift()
   return local
  },
  async outline(arg){calls.push('server');assert.deepEqual(arg,body);return remote}
 }
 const client=createLocalOutline({
  api,available:()=>true,gpu:async()=>true,
  bitmap:async()=>({close(){}}),
  schedule(fn,ms){
   const t={fn,ms,active:true}
   timers.push(t)
   return ()=>{t.active=false}
  },
  makeWorker(){
   const worker={
    terminate(){count++},
    postMessage(job,transfer){
     sent.push({job,transfer})
     calls.push('worker')
     const step=steps.shift()
     const send=data=>worker.onmessage({data})
     if(step==='timeout'){timers.at(-1).fn();return}
     if(step==='crash'){worker.onerror();return}
     if(step==='error'){send({id:job.id,error:'model'});return}
     send({status:{phase:'tai',loaded:8,total:12}})
     send({status:{phase:'chay',loaded:12,total:12}})
     send({id:job.id+1,error:'wrong request'})
     send({id:job.id,answers})
    }
   }
   workers.push(worker)
   return worker
  }
 })
 const unsubscribe=client.onOutlineStatus(s=>events.push(s))
 return {run:()=>client.outlineAnywhere(body),calls,timers,workers,sent,events,unsubscribe,terminated:()=>count}
}

test('plan, transfer bitmap, ordered answers, progress and unsubscribe',async()=>{
 const s=setup()
 assert.equal(await s.run(),local)
 assert.deepEqual(s.calls,['plan','worker','finish'])
 const {job,transfer}=s.sent[0]
 assert.deepEqual(job,{id:1,n:640,crop:plan.crop,prompts:plan.prompts,bitmap:transfer[0],gpu:true})
 assert.deepEqual(s.events,[{phase:'tai',loaded:8,total:12},{phase:'chay',loaded:12,total:12},{phase:'xong',loaded:12,total:12}])
 s.unsubscribe()
 assert.equal(await s.run(),local)
 assert.equal(s.events.length,3)
 assert.equal(s.workers.length,1)
 assert.deepEqual(s.timers.map(t=>t.ms),[180000,60000])
 assert.ok(s.timers.every(t=>!t.active))
})
test('null crop skips image decoding, worker and finish',async()=>{
 const s=setup('empty')
 assert.deepEqual(await s.run(),{ring:null,notes:[]})
 assert.deepEqual(s.calls,['plan'])
 assert.equal(s.workers.length,0)
})
test('plan 404 immediately switches queued requests to legacy outline',async()=>{
 const s=setup(http(404))
 assert.deepEqual(await Promise.all([s.run(),s.run()]),[remote,remote])
 assert.deepEqual(s.calls,['plan','server','server'])
})
test('concurrent calls use one worker in sequence',async()=>{
 const s=setup()
 assert.deepEqual(await Promise.all([s.run(),s.run()]),[local,local])
 assert.deepEqual(s.calls,['plan','worker','finish','plan','worker','finish'])
 assert.equal(s.workers.length,1)
})
test('two consecutive browser failures disable local attempts, success resets the count',async()=>{
 const s=setup('error','ok','crash','error')
 for(const expected of [remote,local,remote,remote,remote])assert.equal(await s.run(),expected)
 assert.equal(s.sent.length,4)
 assert.equal(s.terminated(),2)
 assert.deepEqual(s.calls.slice(-4),['plan','worker','server','server'])
})
test('finish 404 and plan 500 do not disable the worker',async()=>{
 const s=setup('ok',http(404),http(500))
 for(const expected of [remote,remote,local])assert.equal(await s.run(),expected)
 assert.equal(s.sent.length,2)
})
for(const error of [new Error(OFFLINE),http(422)])for(const phase of ['plan','finish']){
 test(phase+' propagates '+error.message+' without a second server call',async()=>{
  const s=phase==='plan'?setup(error):setup('ok',error)
  await assert.rejects(s.run(),e=>e===error)
  assert.ok(!s.calls.includes('server'))
  assert.equal(await s.run(),local)
 })
}
test('timeout terminates the stuck worker and the next request gets a new one',async()=>{
 const s=setup('timeout','ok','timeout','ok')
 for(const expected of [remote,local,remote,local])assert.equal(await s.run(),expected)
 assert.equal(s.terminated(),2)
 assert.equal(s.workers.length,3)
 assert.equal(s.timers[0].ms,180000)
 assert.equal(s.timers[2].ms,60000)
 assert.equal(s.timers[3].ms,60000)
 assert.ok(s.timers.every(t=>!t.active))
})
