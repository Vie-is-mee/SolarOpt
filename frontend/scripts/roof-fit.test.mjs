import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import ts from 'typescript'
import {loadTs} from './tsload.mjs'
const {applyFindings,fittedFindings}=await loadTs('editor/detect')
const {frameToLngLat,fromEN,toEN}=await loadTs('editor/geo')
const {fitRoof}=await loadTs('editor/readPlace')
const findings=await readFile(new URL('../src/editor/FindingsPanel.tsx',import.meta.url),'utf8')
const config={latitude:10.78,longitude:106.7,north_rotation_deg:0,roof_width_m:12,roof_height_m:10,roof_azimuth_deg:180,roof_tilt_deg:0,roof_elevation_m:6,roof_polygon:[{x:0,y:0},{x:12,y:0},{x:12,y:10},{x:0,y:10}],roof_faces:[],roof_openings:[],dimensions_source:'reference'}
const face={id:'manual',label:'Mặt tự vẽ',polygon:[{x:1,y:1},{x:5,y:1},{x:5,y:4},{x:1,y:4}],elevation_m:6,tilt_deg:12,azimuth_deg:180,installable:true}
const finding={id:'face-0',kind:'face',label:'Mặt đọc lại',ring:face.polygon.map(p=>frameToLngLat(config,p)),height_m:6,height_from:'guess',score:1,picked:true,tilt_deg:22,downhill_deg:90}
test('refreshing a reading preserves manual faces and replaces earlier detected faces',()=>{
 const manual=applyFindings({...config,roof_faces:[face]},[],[finding]);assert.deepEqual(manual.config.roof_faces,[face]);const chosen=applyFindings({...config,roof_faces:[face]},[],[{...finding,user_made:true,tilt_deg:33}]).config.roof_faces;assert.equal(chosen.length,1);assert.equal(chosen[0].tilt_deg,33,'a shape the user just chose replaces the older one');assert(!chosen[0].id.startsWith('detected:'))
 const first=applyFindings(config,[],[finding]);assert(first.config.roof_faces[0].id.startsWith('detected:'))
 const next=applyFindings(first.config,[],[{...finding,tilt_deg:30}]);assert.equal(next.config.roof_faces.length,1);assert.equal(next.config.roof_faces[0].tilt_deg,30)
 const extra={...finding,id:'face-2',ring:face.polygon.map(p=>frameToLngLat(config,{x:p.x+6,y:p.y}))},two=applyFindings(config,[],[finding,extra]),one=applyFindings(two.config,[],[finding]);assert.equal(one.config.roof_faces.length,1);assert(one.added>0)
})
test('a changed concave outline drops a manual face whose edge crosses outside',()=>{
 const polygon=[{x:0,y:0},{x:12,y:0},{x:12,y:10},{x:8,y:10},{x:8,y:4},{x:4,y:4},{x:4,y:10},{x:0,y:10}]
 const bridge={...face,polygon:[{x:2,y:2},{x:10,y:2},{x:10,y:8},{x:2,y:8}]}
 const roof={...finding,id:'roof',kind:'roof',ring:polygon.map(p=>frameToLngLat(config,p))}
 assert.equal(applyFindings({...config,roof_faces:[bridge]},[],[roof]).config.roof_faces.length,0)
})

// Execute the production transaction with controlled HTTP completion order.
const app=await readFile(new URL('../src/App.tsx',import.meta.url),'utf8')
const transaction=ts.transpileModule(app.slice(app.indexOf(' async function fitFinding('),app.indexOf(' function changeFolds(')),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText
function harness(){
 const ring=config.roof_polygon.map(p=>frameToLngLat(config,p)),roof={...finding,id:'roof',kind:'roof',ring,fit_lines:[[ring[0],ring[2]]]},state={current:[roof]},findingLive=state,fitRevision={current:0},fitPending={current:false},findingSteps={current:{past:[],future:[]}},notices=[]
 const setFindings=list=>{state.current=list;fitRevision.current++;fitPending.current=false}
 const run=new Function('findingLive','fitRevision','fitPending','findingSteps','setFindings','setNotice','fromEN','toEN','fitRoof','fittedFindings',transaction+';return fitFinding')(findingLive,fitRevision,fitPending,findingSteps,setFindings,v=>notices.push(v),fromEN,toEN,fitRoof,fittedFindings)
 return {run,state,fitRevision,findingSteps,notices,setFindings,roof}
}
const answer={faces:[{polygon:[{x:0,y:0},{x:12,y:0},{x:12,y:10},{x:0,y:10}],tilt_deg:20,downhill_deg:180,height_above_eave_m:0}],notes:['Giả định']}
test('folds stay optimistic and stale HTTP answers cannot replace a newer drag or undo',async()=>{
 const original=globalThis.fetch,requests=[];globalThis.fetch=(_url,body)=>new Promise(resolve=>requests.push({resolve,body:JSON.parse(body.body)}))
 try{const h=harness(),a={kind:'gable',tilt_deg:20,lines:[[{x:0,y:4},{x:12,y:4}]]},b={...a,lines:[[{x:0,y:6},{x:12,y:6}]]}
 const first=h.run(a,'A');assert.deepEqual(requests[0].body.lines,a.lines);const second=h.run(b,'B'),optimistic=h.state.current
 requests[0].resolve({ok:true,json:async()=>answer});await first;assert.equal(h.state.current,optimistic)
 requests[1].resolve({ok:true,json:async()=>answer});await second;assert.equal(h.state.current[0].roof_kind.label,'B');assert.equal(h.findingSteps.current.past.length,1);assert.deepEqual(h.findingSteps.current.past[0],[h.roof])
 const third=h.run(a,'C'),undo=h.findingSteps.current.past.pop();h.setFindings(undo);requests[2].resolve({ok:true,json:async()=>answer});await third;assert.equal(h.state.current,undo)
 }finally{globalThis.fetch=original}
})
test('422 restores the previous folds and displays the server sentence',async()=>{
 const original=globalThis.fetch;globalThis.fetch=async()=>({ok:false,json:async()=>({detail:'Hãy nối hai đầu nếp vào biên mái.'})})
 try{const h=harness(),before=h.state.current;await h.run({kind:'gable',lines:[[{x:1,y:1},{x:2,y:2}]]},'A');assert.equal(h.state.current,before);assert.equal(h.notices.at(-1),'Hãy nối hai đầu nếp vào biên mái.');assert.equal(h.findingSteps.current.past.length,0)}finally{globalThis.fetch=original}
})

test('roof correction exposes shape choice, orientation and editable pitch',()=>{
 for(const label of ['Đổi dạng mái','Xoay nóc','Độ dốc'])assert(findings.includes(label),label)
 assert.match(findings,/<svg/)
})
