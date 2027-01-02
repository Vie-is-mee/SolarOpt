import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {createLocalOutline,canPreloadOutline}=await loadTs('editor/localOutline')
const {hasGPU}=await loadTs('editor/outlineGPU')
const flush=async()=>{for(let i=0;i<20;i++)await Promise.resolve()}
const body={image_data_url:'data:image/jpeg;base64,AA==',width_m:64,at:{x:50,y:50}}
const plan={image_px:640,crop:[0,0,640],prompts:[{points:[[512,512]],labels:[1]}]}
const remote={ring:null,notes:['server']},local={ring:null,notes:['browser']}
function setup(t,{gpu=false,server=async()=>remote}={}){
 const calls=[];let signal,terminated=0,probes=0
 const client=createLocalOutline({available:()=>true,gpu:async()=>{probes++;return gpu},bitmap:async()=>({close(){}}),
  api:{outline:async(b,s)=>{calls.push('server');signal=s;return server(s)},outlinePlan:async()=>{calls.push('plan');return plan},outlineFinish:async()=>{calls.push('finish');return local}},
  makeWorker:()=>{const worker={terminate(){terminated++},postMessage(job){calls.push('browser');worker.onmessage({data:{id:job.id,answers:[{scores:[1],masks:'packed'}]}})}};return worker},
 })
 return {client,calls,signal:()=>signal,terminated:()=>terminated,probes:()=>probes}
}
test('no-card requests use server first and probe hardware once',async t=>{
 const s=setup(t);assert.equal(await s.client.outlineAnywhere(body),remote);assert.equal(await s.client.outlineAnywhere(body),remote)
 assert.deepEqual(s.calls,['server','server']);assert.equal(s.probes(),1)
})
test('server refusal falls back to the browser exactly once',async t=>{
 const s=setup(t,{server:async()=>{throw Object.assign(new Error('503'),{status:503})}})
 assert.equal(await s.client.outlineAnywhere(body),local);assert.deepEqual(s.calls,['server','plan','browser','finish'])
})
test('20 seconds aborts the server before starting the browser',async t=>{
 t.mock.timers.enable({apis:['setTimeout']})
 const s=setup(t,{server:()=>new Promise(()=>{})}),result=s.client.outlineAnywhere(body)
 await flush();assert.deepEqual(s.calls,['server']);t.mock.timers.tick(19999);await flush();assert.deepEqual(s.calls,['server'])
 t.mock.timers.tick(1);assert.equal(await result,local);assert.equal(s.signal().aborted,true);assert.deepEqual(s.calls,['server','plan','browser','finish'])
})
test('a real card keeps browser first',async t=>{const s=setup(t,{gpu:true});assert.equal(await s.client.outlineAnywhere(body),local);assert.deepEqual(s.calls,['plan','browser','finish'])})
test('cancelled server request never starts a fallback',async t=>{
 const s=setup(t,{server:signal=>new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(new DOMException('cancelled','AbortError'))))})
 const stop=new AbortController(),result=s.client.outlineAnywhere(body,stop.signal);await flush();stop.abort();await assert.rejects(result,{name:'AbortError'});assert.deepEqual(s.calls,['server'])
})
test('cancelling browser inference terminates it without disabling later requests',async()=>{
 let active,terminated=0,plans=0,finishes=0
 const client=createLocalOutline({available:()=>true,gpu:async()=>true,bitmap:async()=>({close(){}}),
  api:{outline:async()=>assert.fail('cancelled browser must not start the server'),outlinePlan:async()=>{plans++;return plan},outlineFinish:async()=>{finishes++;return local}},
  makeWorker:()=>{const worker={terminate(){terminated++},postMessage(job){active={worker,job}}};return worker},
 })
 for(let i=0;i<2;i++){const stop=new AbortController(),result=client.outlineAnywhere(body,stop.signal);await flush();stop.abort();await assert.rejects(result,{name:'AbortError'})}
 const result=client.outlineAnywhere(body);await flush();active.worker.onmessage({data:{id:active.job.id,answers:[{scores:[1],masks:'packed'}]}})
 assert.equal(await result,local);assert.equal(terminated,2);assert.equal(plans,3);assert.equal(finishes,1)
})
function navigatorValue(t,value){const old=Object.getOwnPropertyDescriptor(globalThis,'navigator');Object.defineProperty(globalThis,'navigator',{configurable:true,value});t.after(()=>{if(old)Object.defineProperty(globalThis,'navigator',old);else delete globalThis.navigator})}
test('software and fallback adapters are rejected',async t=>{
 const nav={gpu:{requestAdapter:async()=>({isFallbackAdapter:true})}};navigatorValue(t,nav);assert.equal(await hasGPU(),false)
 nav.gpu.requestAdapter=async()=>({info:{isFallbackAdapter:true}});assert.equal(await hasGPU(),false)
 nav.gpu.requestAdapter=async()=>({});assert.equal(await hasGPU(),true)
})
test('prefetch is once on wifi with a real card; never cellular or saveData',async t=>{
 navigatorValue(t,{connection:{type:'wifi'}})
 for(const [name,value] of Object.entries({Worker:class{},OffscreenCanvas:class{},screen:{width:1200,height:800}})){const old=Object.getOwnPropertyDescriptor(globalThis,name);Object.defineProperty(globalThis,name,{configurable:true,value});t.after(()=>{if(old)Object.defineProperty(globalThis,name,old);else delete globalThis[name]})}
 let downloads=0;const client=createLocalOutline({gpu:async()=>true,download:async()=>{downloads++}})
 await Promise.all([client.preloadOutline(),client.preloadOutline()]);assert.equal(downloads,1)
 navigator.connection.type='cellular';assert.equal(canPreloadOutline(),false);await client.preloadOutline();assert.equal(downloads,1)
 navigator.connection.type='wifi';navigator.connection.saveData=true;assert.equal(canPreloadOutline(),false)
 navigator.connection.saveData=false;delete navigator.connection.type;assert.equal(canPreloadOutline(),false)
})
