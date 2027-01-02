import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {detectProgressively}=await loadTs('editor/detectFlow')
const deferred=()=>{let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve}}
const flush=async()=>{for(let i=0;i<12;i++)await Promise.resolve()}

test('reader and objects publish before the delayed outline; refinement follows once',async t=>{
 t.mock.timers.enable({apis:['setTimeout']})
 const events=[]
 const flow=detectProgressively({
  read:()=>{events.push('read');return new Promise(done=>setTimeout(()=>done('reader outline'),30))},
  outline:()=>{events.push('outline');return new Promise(done=>setTimeout(()=>done('fine outline'),32000))},
  objects:async reading=>{events.push(reading);return ['tank']},
  show:(r,o)=>events.push([r,o]),refine:async fine=>events.push(fine),live:()=>true,status:s=>events.push(s),
 })
 await flush();assert.ok(events.includes('read')&&events.includes('outline'))
 t.mock.timers.tick(30);await flow.first
 assert.ok(events.some(e=>Array.isArray(e)&&e[0]==='reader outline'))
 assert.ok(events.includes('Đang làm nét viền mái…'));assert.ok(!events.includes('fine outline'))
 t.mock.timers.tick(32000);await flow.settled
 assert.equal(events.filter(e=>e==='fine outline').length,1)
})
for(const change of ['user edit','accepted','dropped','another region'])test('late outline ignores '+change,async()=>{
 const fine=deferred();let live=true,refined=0,shown=0
 const flow=detectProgressively({read:async()=>({outline:'reader'}),objects:async()=>[],outline:()=>fine.promise,
  show:()=>shown++,refine:async()=>{refined++},live:()=>live,status:()=>{}})
 await flow.first;assert.equal(shown,1);live=false;fine.resolve('fine');await flow.settled;assert.equal(refined,0)
})
test('an edit followed by undo still invalidates the original revision',async()=>{
 const fine=deferred(),snapshot={};let current=snapshot,revision=4,refined=0
 const startRevision=revision
 const flow=detectProgressively({read:async()=>1,objects:async()=>[],outline:()=>fine.promise,show:()=>{},
  refine:async()=>{refined++},live:()=>current===snapshot&&revision===startRevision,status:()=>{}})
 await flow.first;current={};revision++;current=snapshot;revision++;fine.resolve('fine');await flow.settled
 assert.equal(refined,0)
})
test('an earlier region cannot publish its first result after replacement',async()=>{
 const read=deferred();let live=true,shown=0
 const flow=detectProgressively({read:()=>read.promise,objects:async()=>[],outline:async()=>null,show:()=>shown++,refine:async()=>assert.fail(),live:()=>live,status:()=>{}})
 live=false;read.resolve({});await flow.settled;assert.equal(shown,0)
})
test('an early outline still waits for reader and objects before refining',async()=>{
 const objects=deferred(),events=[]
 const flow=detectProgressively({read:async()=>1,objects:()=>objects.promise,outline:async()=>2,show:()=>events.push('show'),refine:async()=>events.push('refine'),live:()=>true,status:()=>{}})
 await flush();assert.deepEqual(events,[]);objects.resolve([]);await flow.settled;assert.deepEqual(events,['show','refine'])
})
test('failed outline keeps first findings usable',async()=>{
 let shown=0
 const flow=detectProgressively({read:async()=>1,objects:async()=>[],outline:async()=>{throw new Error('503')},show:()=>shown++,refine:async()=>assert.fail(),live:()=>true,status:()=>{}})
 await flow.settled;assert.equal(shown,1)
})
