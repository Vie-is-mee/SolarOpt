import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import ts from 'typescript'
import {loadTs} from './tsload.mjs'
const {applyFindings,fittedFindings,followFindingOutline,looseFoldEnds}=await loadTs('editor/detect')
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
const transaction=ts.transpileModule(app.slice(app.indexOf(' function setFindingRing('),app.indexOf(' function changeFolds(')),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText
function harness(){
 const ring=config.roof_polygon.map(p=>frameToLngLat(config,p)),roof={...finding,id:'roof',kind:'roof',ring,fit_lines:[[ring[0],ring[2]]]},state={current:[roof]},findingLive=state,fitRevision={current:0},fitPending={current:false},findingSteps={current:{past:[],future:[]}},notices=[]
 const setFindings=list=>{state.current=list;fitRevision.current++;fitPending.current=false}
 const functions=new Function('findingLive','fitRevision','fitPending','findingSteps','setFindings','setNotice','fromEN','toEN','fitRoof','fittedFindings','followFindingOutline','looseFoldEnds','reviseFindings',transaction+';return {fitFinding,setFindingRing}')(findingLive,fitRevision,fitPending,findingSteps,setFindings,v=>notices.push(v),fromEN,toEN,fitRoof,fittedFindings,followFindingOutline,looseFoldEnds,change=>setFindings(state.current.map(change)))
 return {run:functions.fitFinding,setRing:functions.setFindingRing,state,fitRevision,findingSteps,notices,setFindings,roof}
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

test('outline attachments follow their edge fraction and leave interior fold junctions fixed',()=>{
 const before=[[0,0],[12,0],[12,10],[0,10]].map(([x,y])=>fromEN([106.7,10.78],{x,y})),after=before.map((p,i)=>i===1?fromEN(p,{x:2,y:-1}):p)
 const middle=fromEN(before[0],{x:6,y:0}),inside=fromEN(before[0],{x:6,y:5}),lines=[[middle,inside],[inside,before[1]]],moved=followFindingOutline(before,after,lines)
 assert(Math.hypot(toEN(fromEN(before[0],{x:7,y:-.5}),moved[0][0]).x,toEN(fromEN(before[0],{x:7,y:-.5}),moved[0][0]).y)<.001)
 assert.equal(moved[0][1],inside);assert.equal(moved[1][0],inside);assert.deepEqual(moved[1][1],after[1]);assert.equal(lines[0][0],middle)
})
test('outline rebuild keeps the chosen kind, direction and count with one undo for the drag',async()=>{
 const original=globalThis.fetch,requests=[];globalThis.fetch=(_url,body)=>new Promise(resolve=>requests.push({resolve,body:JSON.parse(body.body)}))
 try{const h=harness(),first=h.run({kind:'hip',tilt_deg:25,ridge_deg:90,params:{count:6}},'Bốn dốc');requests[0].resolve({ok:true,json:async()=>answer});await first
 const before=h.state.current,ring=before[0].ring.map((p,i)=>i===1?fromEN(p,{x:1,y:0}):p),edit=h.setRing('roof',ring)
 assert.equal(h.findingSteps.current.past.length,2);assert.equal(h.findingSteps.current.past.at(-1),before)
 assert.equal(requests[1].body.kind,'hip');assert.equal(requests[1].body.ridge_deg,90);assert.deepEqual(requests[1].body.params,{count:6});assert.equal(requests[1].body.lines,undefined)
 assert.deepEqual(h.state.current[0].ring,ring);assert(!h.state.current.some(f=>f.kind==='face'),'old faces disappear while rebuilding')
 requests[1].resolve({ok:true,json:async()=>answer});await edit;assert(h.state.current.some(f=>f.kind==='face'));assert.deepEqual(h.state.current[0].ring,ring)
 }finally{globalThis.fetch=original}
})
test('hand-edited folds survive pitch and outline changes but rotation replaces them',async()=>{
 const original=globalThis.fetch,bodies=[];globalThis.fetch=async(_url,body)=>{bodies.push(JSON.parse(body.body));return {ok:true,json:async()=>answer}}
 try{const h=harness(),lines=[[{x:0,y:4},{x:12,y:4}]];await h.run({kind:'gable',tilt_deg:20,lines},'Tự chỉnh')
 await h.run({kind:'gable',tilt_deg:30},'Đổi độ dốc',{keepFolds:true});for(let i=0;i<2;i++)for(const axis of ['x','y'])assert(Math.abs(bodies[1].lines[0][i][axis]-lines[0][i][axis])<1e-6);assert.equal(bodies[1].tilt_deg,30)
 const roof=h.state.current[0],ring=roof.ring.map((p,i)=>i===1||i===2?fromEN(p,{x:2,y:0}):p);await h.setRing('roof',ring)
 assert(Math.abs(bodies[2].lines[0][1].x-14)<.002);assert(Math.abs(bodies[2].lines[0][0].x)<.002)
 await h.run({kind:'gable',tilt_deg:30,ridge_deg:90},'Xoay');assert.equal(bodies[3].lines,undefined);assert.equal(h.state.current[0].fit_manual,false)
 }finally{globalThis.fetch=original}
})
test('failed outline refit restores the whole outline, folds, faces and history',async()=>{
 const original=globalThis.fetch;globalThis.fetch=async()=>({ok:true,json:async()=>answer})
 try{const h=harness();await h.run({kind:'gable',tilt_deg:20,lines:[[{x:0,y:4},{x:12,y:4}]]},'Tự chỉnh');const before=h.state.current,n=h.findingSteps.current.past.length
 globalThis.fetch=async()=>({ok:false,json:async()=>({detail:'Nếp mái không hợp lệ.'})});await h.setRing('roof',before[0].ring.map((p,i)=>i===0?fromEN(p,{x:1,y:1}):p))
 assert.equal(h.state.current,before);assert.equal(h.findingSteps.current.past.length,n);assert.equal(h.notices.at(-1),'Nếp mái không hợp lệ.')
 }finally{globalThis.fetch=original}
})
const stage=await readFile(new URL('../src/editor/StageEditor.tsx',import.meta.url),'utf8'),tree=ts.createSourceFile('StageEditor.tsx',stage,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX)
function definition(name){let found;function visit(n){if(ts.isFunctionDeclaration(n)&&n.name?.text===name)found=n;ts.forEachChild(n,visit)}visit(tree);assert(found,name);return ts.transpileModule(found.getText(tree),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText}
test('two picked fold points share outline snapping and only the second click submits',()=>{
 const roof={kind:'roof',ring:[[0,0],[12,0],[12,10],[0,10]],fit_lines:[]},live={current:{findings:[roof],onFindingLines:lines=>calls.push(lines),onFindingFoldDone:()=>ended++,onNotice:assert.fail}},calls=[];let start=null,ended=0
 const map={project:([x,y])=>({x:x*10,y:y*10})},toEN=(a,b)=>({x:b[0]-a[0],y:b[1]-a[1]})
 const pick=p=>new Function('map','live','toEN','foldStart','setFoldStart',definition('snappedFold')+definition('foldPoint')+';foldPoint(arguments[5])')(map,live,toEN,start,v=>start=v,p)
 pick([.5,3]);assert.deepEqual(start,[0,3]);assert.equal(calls.length,0);pick([11.7,7]);assert.deepEqual(calls,[[[[0,3],[12,7]]]]);assert.equal(ended,1)
})
test('fold drawing Escape cancels without submitting and outline handles are keyboard reachable',()=>{
 let block;function visit(n){if(ts.isIfStatement(n)&&n.expression.getText(tree)==='P.drawingFindingFold'&&n.thenStatement.getText(tree).includes("k==='Escape'"))block=n.thenStatement;ts.forEachChild(n,visit)}visit(tree);assert(block)
 let cancelled=0,start=[1,2],prevented=0
 new Function('P','k','foldCursor','setFoldStart','done',block.getText(tree))({onFindingFoldDone:()=>cancelled++},'Escape',null,v=>start=v,()=>prevented++)
 assert.equal(cancelled,1);assert.equal(start,null);assert.equal(prevented,1)
 assert.match(stage,/aria-label={mid\?'Thêm đỉnh/);assert(stage.includes('tabIndex={0} role="button" aria-label={mid'))
})

test('clearing the pitch keeps the empty text and sends no fit; typed zero remains valid',()=>{
 const tree=ts.createSourceFile('FindingsPanel.tsx',findings,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);let handler
 function visit(n){if(ts.isJsxSelfClosingElement(n)&&n.tagName.getText(tree)==='input'&&n.attributes.properties.some(a=>ts.isJsxAttribute(a)&&a.name.getText(tree)==='aria-label'&&a.initializer?.text==='Độ dốc mái'))handler=n.attributes.properties.find(a=>ts.isJsxAttribute(a)&&a.name.getText(tree)==='onChange').initializer.expression;ts.forEachChild(n,visit)}visit(tree);assert(handler)
 const js=ts.transpileModule('const handle='+handler.getText(tree),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText,calls=[],values=[]
 const handle=new Function('setTilt','onFit','kind','ridge','count','ROOF_KINDS',js+';return handle')(v=>values.push(v),v=>calls.push(v),'gable',0,4,[{id:'gable',label:'Mái chữ A'}])
 handle({target:{value:''}});assert.equal(values.at(-1),'');assert.equal(calls.length,0)
 handle({target:{value:'0'}});assert.equal(calls.at(-1).tilt_deg,0)
 handle({target:{value:'25.5'}});assert.equal(calls.at(-1).tilt_deg,25.5)
 for(const value of ['','-1','61','NaN'])handle({target:{value}})
 assert.equal(calls.length,2)
})
test('drawing folds on an unclassified reading uses a supported request kind',()=>{
 const tree=ts.createSourceFile('App.tsx',app,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);let fn
 function visit(n){if(ts.isFunctionDeclaration(n)&&n.name?.text==='changeFolds')fn=n;ts.forEachChild(n,visit)}visit(tree)
 const js=ts.transpileModule(fn.getText(tree),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText,roof={kind:'roof',ring:[[106.7,10.78]],roof_kind:{id:'odd',label:'Mái dạng tự do'}},calls=[]
 new Function('findingLive','toEN','fitFinding',js+';changeFolds([[[106.7,10.78],[106.7001,10.78]]])')({current:[roof]},toEN,o=>calls.push(o))
 assert.equal(calls[0].kind,'gable');assert.equal(calls[0].lines.length,1)
})

test('faces of a slanted outline land on the stored outline within the millimetre the server allows',()=>{
 const edge=(p,a,b)=>{const dx=b.x-a.x,dy=b.y-a.y,t=Math.max(0,Math.min(1,((p.x-a.x)*dx+(p.y-a.y)*dy)/(dx*dx+dy*dy)));return Math.hypot(p.x-a.x-t*dx,p.y-a.y-t*dy)}
 for(let n=0;n<60;n++){
  const w=v=>Math.sin(n*12.9898+v*78.233)*1.5,corners=[{x:1+w(1),y:1+w(2)},{x:16+w(3),y:1+w(4)},{x:16+w(5),y:17+w(6)},{x:1+w(7),y:17+w(8)}],mix=(a,b,t)=>({x:a.x+(b.x-a.x)*t,y:a.y+(b.y-a.y)*t})
  const left=mix(corners[3],corners[0],.37),right=mix(corners[1],corners[2],.61),ll=p=>frameToLngLat(config,p)
  const face=(id,ring)=>({...finding,id,user_made:true,ring:ring.map(ll)}),roof={...finding,id:'roof',kind:'roof',ring:corners.map(ll)}
  const out=applyFindings(config,[],[roof,face('a',[corners[0],corners[1],right,left]),face('b',[left,right,corners[2],corners[3]])]).config
  assert.equal(out.roof_faces.length,2)
  for(const f of out.roof_faces){let on=0;for(const p of f.polygon)on+=Math.min(...out.roof_polygon.map((a,i)=>edge(p,a,out.roof_polygon[(i+1)%4])))<1e-4;assert.equal(on,4)}
 }
})


test('five new folds survive incomplete surfaces and keep the last valid faces until the fifth',async()=>{
 const original=globalThis.fetch;let count=0
 globalThis.fetch=async()=>++count===1||count===6?{ok:true,json:async()=>answer}:{ok:false,json:async()=>({detail:'Còn đầu nếp chưa nối.'})}
 try{const h=harness();await h.run({kind:'gable',tilt_deg:20},'A');const valid=h.state.current.filter(f=>f.kind==='face');h.state.current[0].fit_lines=[]
 const lines=[],ends=[{x:0,y:0},{x:12,y:0},{x:12,y:10},{x:0,y:10},{x:6,y:10}]
 for(let i=0;i<5;i++){lines.push([ends[i],{x:6,y:5}]);await h.run({kind:'gable',tilt_deg:20,lines:structuredClone(lines)},'Nếp');assert.equal(h.state.current[0].fit_lines.length,i+1)
  if(i<4){assert.deepEqual(h.state.current.filter(f=>f.kind==='face'),valid);assert(h.state.current[0].fit_incomplete);const used=applyFindings(config,[],h.state.current);assert.equal(used.config.roof_faces.length,valid.length)}
 }
 assert.equal(h.state.current[0].fit_incomplete,undefined);assert.equal(h.findingSteps.current.past.length,6)
 for(let count=4;count>=0;count--){const previous=h.findingSteps.current.past.pop();h.setFindings(previous);assert.equal(h.state.current[0].fit_lines.length,count)}
 }finally{globalThis.fetch=original}
})

test('a partial server surface cannot hide a loose new line',async()=>{
 const original=globalThis.fetch;globalThis.fetch=async()=>({ok:true,json:async()=>answer})
 try{const h=harness();await h.run({kind:'gable'},'A');const faces=h.state.current.filter(f=>f.kind==='face'),roof=h.state.current[0],origin=roof.ring[0]
 const lines=roof.fit_lines.map(line=>line.map(p=>toEN(origin,p)));lines.push([{x:2,y:2},{x:3,y:3}]);await h.run({kind:'gable',lines},'Nếp')
 assert.deepEqual(h.state.current.filter(f=>f.kind==='face'),faces);assert.match(h.state.current[0].fit_incomplete,/Còn đầu nếp chưa nối/)
 assert(findings.includes('“Đưa vào bản vẽ” sẽ dùng các mặt này.'));assert(app.includes('các nếp đang vẽ chưa được áp dụng'))
 }finally{globalThis.fetch=original}
})

test('each rapid added line has an undo and an old answer cannot erase it',async()=>{
 const original=globalThis.fetch,requests=[];globalThis.fetch=()=>new Promise(resolve=>requests.push(resolve))
 try{const h=harness();h.roof.fit_lines=[];const lines=[],pending=[]
 for(let i=0;i<3;i++){lines.push([{x:i+1,y:0},{x:6,y:5}]);pending.push(h.run({kind:'gable',lines:structuredClone(lines)},'Nếp'))}
 assert.equal(h.findingSteps.current.past.length,3);assert.equal(h.state.current[0].fit_lines.length,3)
 h.setFindings(h.findingSteps.current.past.pop());assert.equal(h.state.current[0].fit_lines.length,2)
 for(const resolve of requests)resolve({ok:true,json:async()=>answer});await Promise.all(pending);assert.equal(h.state.current[0].fit_lines.length,2)
 }finally{globalThis.fetch=original}
})

test('loose ends recognise eaves, shared ends and the middle of another fold',()=>{
 const origin=[106.7,10.78],p=(x,y)=>fromEN(origin,{x,y}),ring=[p(0,0),p(12,0),p(12,10),p(0,10)]
 assert.deepEqual(looseFoldEnds(ring,[[p(2,2),p(3,3)]]),[{line:0,end:0},{line:0,end:1}])
 assert.deepEqual(looseFoldEnds(ring,[[p(0,5),p(12,5)],[p(6,0),p(6,5)]]),[])
 assert.deepEqual(looseFoldEnds(ring,[[p(0,0),p(6,5)],[p(6,5),p(12,10)]]),[])
 assert(stage.includes('data-loose='));assert(stage.includes("', chưa nối'"))
})

test('fold snapping reaches ends and segments while a shared dragged end avoids its own lines',()=>{
 const roof={kind:'roof',ring:[[0,0],[20,0],[20,20],[0,20]],fit_lines:[[[4,4],[12,4]],[[4,4],[4,12]]]},live={current:{findings:[roof]}},map={project:([x,y])=>({x:x*10,y:y*10})},metric=(a,b)=>({x:b[0]-a[0],y:b[1]-a[1]})
 const snap=new Function('map','live','toEN',definition('snappedFold')+';return snappedFold')(map,live,metric)
 assert.deepEqual(snap([4.5,4.2]),[4,4]);assert.deepEqual(snap([8,4.4]),[8,4]);assert.deepEqual(snap([4.5,4.2],[4,4]),[4.5,4.2])
 const move=new Function('map','live','toEN',definition('snappedFold')+definition('movedFolds')+';return movedFolds')(map,live,metric)
 const moved=move(roof.fit_lines,[4,4],[7,4.5]);assert.deepEqual(moved[0][0],[7,4.5]);assert.deepEqual(moved[1][0],[7,4.5])
})


test('corrected server folds replace the drawing and survive later edits with undo',async()=>{
 const original=globalThis.fetch,corrected=[[{x:0,y:4.1},{x:12,y:4.1}]],bodies=[]
 globalThis.fetch=async(_url,body)=>{bodies.push(JSON.parse(body.body));return {ok:true,json:async()=>({...answer,lines:corrected,notes:['Đã nắn nhẹ các nếp để các mặt khớp nhau']})}}
 try{const h=harness();await h.run({kind:'gable',tilt_deg:20,lines:[[{x:0,y:4},{x:12,y:4}]]},'Nếp');const roof=h.state.current[0],origin=roof.ring[0]
 const actual=roof.fit_lines.map(line=>line.map(p=>toEN(origin,p)));for(let i=0;i<2;i++)assert(Math.abs(actual[0][i].y-4.1)<1e-6)
 await h.run({kind:'gable',tilt_deg:25},'Độ dốc',{keepFolds:true});assert(Math.abs(bodies[1].lines[0][0].y-4.1)<1e-6);assert.equal(h.findingSteps.current.past.length,2)
 }finally{globalThis.fetch=original}
})


test('L and T end buttons send both choices and pitch changes preserve the stored choice',()=>{
 const tree=ts.createSourceFile('FindingsPanel.tsx',findings,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);let choose,pitch
 function visit(n){if(ts.isJsxAttribute(n)&&n.name.getText(tree)==='onClick'&&n.initializer?.expression?.getText(tree).includes('ends:end.id'))choose=n.initializer.expression
 if(ts.isJsxSelfClosingElement(n)&&n.tagName.getText(tree)==='input'&&n.attributes.properties.some(a=>ts.isJsxAttribute(a)&&a.name.getText(tree)==='aria-label'&&a.initializer?.text==='Độ dốc mái'))pitch=n.attributes.properties.find(a=>ts.isJsxAttribute(a)&&a.name.getText(tree)==='onChange').initializer.expression
 ts.forEachChild(n,visit)}visit(tree);assert(choose);assert(pitch)
 const calls=[],kinds=[{id:'l_or_t',label:'Mái chữ L hoặc T'}],compile=n=>ts.transpileModule('const handle='+n.getText(tree),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText
 for(const id of ['hip','gable'])new Function('end','onFit','kind','tilt','ridge','count','ROOF_KINDS',compile(choose)+';handle()')({id},v=>calls.push(v),'l_or_t','23',90,4,kinds)
 assert.deepEqual(calls.map(v=>v.params.ends),['hip','gable']);assert(calls.every(v=>v.kind==='l_or_t'&&v.tilt_deg===23))
 new Function('setTilt','onFit','kind','ridge','count','ROOF_KINDS','ends',compile(pitch)+';handle({target:{value:"26"}})')(()=>{},v=>calls.push(v),'l_or_t',90,4,kinds,'gable')
 assert.equal(calls.at(-1).params.ends,'gable');assert.equal(calls.at(-1).tilt_deg,26)
 assert(findings.includes('Đầu bốn dốc'));assert(findings.includes('Đầu hồi'));assert(findings.includes('aria-pressed={ends===end.id}'))
})

test('the selected gable ends survive outline rebuilding and undo',async()=>{
 const original=globalThis.fetch,bodies=[];globalThis.fetch=async(_url,body)=>{bodies.push(JSON.parse(body.body));return {ok:true,json:async()=>answer}}
 try{const h=harness();await h.run({kind:'l_or_t',tilt_deg:23,params:{ends:'gable'}},'L/T');const before=h.state.current,ring=before[0].ring.map((p,i)=>i===1?fromEN(p,{x:1,y:0}):p)
 await h.setRing('roof',ring);assert.equal(bodies.at(-1).params.ends,'gable');assert.equal(h.state.current[0].fit_options.params.ends,'gable')
 h.setFindings(h.findingSteps.current.past.pop());assert.equal(h.state.current,before);assert.equal(h.state.current[0].fit_options.params.ends,'gable')
 }finally{globalThis.fetch=original}
})
