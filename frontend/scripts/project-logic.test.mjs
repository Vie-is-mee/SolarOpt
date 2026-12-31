import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const {saveQueue}=await loadTs('saveQueue')
const {limitPanels,startOnce,evaluatePanelEdit}=await loadTs('projectActions')
const {designKey,readDraft,writeDraft,readRoof}=await loadTs('projectDraft')
const {DEFAULT_CONFIG:config,DEFAULT_PANEL:panel}=await loadTs('defaults')
const settle=()=>new Promise(resolve=>setImmediate(resolve))

function setup(t,fail=0){
 t.mock.timers.enable({apis:['setTimeout']})
 const calls=[],status=[]
 const queue=saveQueue(0,async v=>{calls.push(v);if(fail-->0)throw Error('Hết dung lượng')},s=>status.push(s))
 return {queue,calls,status,tick:async ms=>{t.mock.timers.tick(ms);await settle()}}
}
test('open and hydrate without edits, even on exit',async t=>{
 const {queue,calls,tick}=setup(t)
 queue.update(0);queue.reset(1);queue.update(1);await tick(20000);await queue.flush()
 assert.deepEqual(calls,[])
})
test('only the last change after 800 ms quiet',async t=>{
 const {queue,calls,tick}=setup(t)
 queue.update(1);await tick(750);queue.update(2);await tick(799);assert.deepEqual(calls,[])
 await tick(1);await queue.flush();assert.deepEqual(calls,[2])
})
test('drag suspends a pending save until release',async t=>{
 const {queue,calls,tick}=setup(t)
 queue.update(1);queue.update(2,true);await tick(16000);assert.deepEqual(calls,[])
 queue.update(2);await tick(800);assert.deepEqual(calls,[2])
})
test('leaving during drag flushes once immediately',async t=>{
 const {queue,calls,tick}=setup(t)
 queue.update(1,true);await Promise.all([queue.flush(),queue.flush()]);await tick(2000)
 assert.deepEqual(calls,[1])
})
test('failure keeps reason and retries after 15 seconds',async t=>{
 const {queue,calls,status,tick}=setup(t,1)
 queue.update(1);await tick(800);assert.match(status.at(-1),/Hết dung lượng/)
 await tick(14999);assert.deepEqual(calls,[1]);await tick(1);assert.deepEqual(calls,[1,1])
})
test('exit reports a failed local write and keeps the change available to retry',async t=>{
 const {queue,calls}=setup(t,1)
 queue.update(1)
 assert.equal(await queue.flush(),false)
 assert.equal(await queue.flush(),true)
 assert.deepEqual(calls,[1,1])
})
test('exit also waits for edits that arrive during its own write',async t=>{
 t.mock.timers.enable({apis:['setTimeout']})
 let release
 const calls=[],pending=new Promise(resolve=>{release=resolve})
 const queue=saveQueue(0,async value=>{calls.push(value);if(value===1)await pending},()=>{})
 queue.update(1)
 const leaving=queue.flush()
 queue.update(2);release()
 assert.equal(await leaving,true)
 assert.deepEqual(calls,[1,2])
})
test('editing retries sooner and cancels old retry',async t=>{
 const {queue,calls,tick}=setup(t,1)
 queue.update(1);await tick(800);queue.update(2);await tick(800);await tick(15000)
 assert.deepEqual(calls,[1,2])
})
test('200 obstacle moves with five hourly series',t=>{
 const weather=Object.fromEntries(['ghi','dni','dhi','temp_air','wind'].map(k=>[k,Array.from({length:8760},(_,i)=>i/3)]))
 const c={...config,weather},key=x=>designKey(c,[{x}],panel,'balanced')
 const first=key(0),start=performance.now()
 for(let i=1;i<=200;i++)assert.ok(key(i)!==first)
 const ms=performance.now()-start
 t.diagnostic(ms.toFixed(2)+' ms');assert.ok(ms<100)
 assert.equal(key(0),designKey(structuredClone(c),[{x:0}],panel,'balanced'))
})
test('a failed or superseded panel edit cannot publish provisional metrics or alter undo history',async()=>{
 const before={design:{panels:[{id:'a',x:1}],metrics:{panel_count:1,annual_energy_kwh:360}},verification:{valid:true,checks:[]},edits:0}
 const history={past:[],future:[before]},saved=structuredClone({before,history}),panels=[{id:'a',x:5}]
 const response={design:{panels,metrics:{panel_count:1,annual_energy_kwh:300}},verification:{valid:false,checks:[{id:'edge',status:'FAIL'}]}}
 let reject
 const pending=evaluatePanelEdit(before,panels,history,proposal=>{
  assert.deepEqual(proposal.panels,panels)
  return new Promise((_,fail)=>{reject=fail})
 },()=>true)
 assert.deepEqual({before,history},saved)
 reject(Error('offline'))
 await assert.rejects(pending,/offline/)
 await assert.rejects(evaluatePanelEdit(before,panels,history,async()=>({...response,verification:null}),()=>true),/chưa trả đủ/)
 assert.equal(await evaluatePanelEdit(before,panels,history,async()=>response,()=>false),null)
 assert.deepEqual({before,history},saved)
 const edited=await evaluatePanelEdit(before,panels,history,async()=>response,()=>true)
 assert.deepEqual(edited,{...response,edits:1,history:{past:[before],future:[]}})
})

test('limit removes highest risk first, lowest yield on ties, preserving order',()=>{
 const panels=[80,100,60,20].map((annual_energy_kwh,id)=>({id,annual_energy_kwh}))
 const risks=[.3,.9,.3,.1].map((ratio,id)=>({id,ratio}))
 assert.deepEqual(limitPanels(panels,2,risks),[panels[0],panels[3]])
 assert.deepEqual(limitPanels(panels,0,risks),[])
 assert.equal(limitPanels(panels,5,risks),panels)
 assert.deepEqual(limitPanels(panels,3,[]),panels.slice(0,3))
})
test('roof survives draft round trip and corrupt fields are discarded',()=>{
 const state=readDraft(null,{config,panel})
 assert.deepEqual(state.extras.roof,{measured:{},panelMass:null})
 const roof={measured:{purlin_shape:'wood',leak:false,sag_mm:0,roof_type:'tile_wood'},panelMass:24}
 state.extras.roof=roof
 assert.deepEqual(readDraft(JSON.parse(JSON.stringify(writeDraft(state))),{config,panel}).extras.roof,roof)
 assert.deepEqual(readRoof({measured:{unknown:1,leak:'false',roof_type:'bad',sag_mm:-1,slab_year:2000.2},panelMass:101}),{measured:{},panelMass:null})
})
test('start runs once after readiness under repeated effects',()=>{
 for(const kind of ['mau','tep','anh']){
  const done={current:false},calls=[],file={},actions={mau:()=>calls.push('mau'),tep:f=>calls.push(['tep',f]),anh:f=>calls.push(['anh',f])}
  for(const ready of [false,true,true])startOnce(done,{kind,file},ready,actions)
  assert.deepEqual(calls,[kind==='mau'?kind:[kind,file]])
 }
})

test('exit waits for an in-flight draft then writes the last drag position',async t=>{
 t.mock.timers.enable({apis:['setTimeout']})
 let release
 const calls=[],pending=new Promise(resolve=>{release=resolve})
 const queue=saveQueue(0,async value=>{calls.push(value);if(value===1)await pending},()=>{})
 queue.update(1);t.mock.timers.tick(800);queue.update(2,true)
 const leaving=queue.flush()
 assert.deepEqual(calls,[1])
 release();await leaving
 assert.deepEqual(calls,[1,2])
})
test('strength posts the documented payload and explains 422 without leaking server errors',async t=>{
 const {roofStrength}=await loadTs('api')
 const inputs={config,panel,design:null,survey:null,measured:{leak:false},panelMass:26}
 const controller=new AbortController()
 t.mock.method(globalThis,'fetch',async(path,init)=>{
  assert.equal(path,'/api/site/strength')
  assert.equal(init.method,'POST')
  const {panelMass,...rest}=inputs
  assert.deepEqual(JSON.parse(init.body),{...rest,panel_mass_kg:panelMass})
  return new Response('bad geometry',{status:422})
 })
 await assert.rejects(roofStrength(inputs,controller.signal),/Kiểm tra lại/)
})
