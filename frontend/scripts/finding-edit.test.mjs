import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {findingHeight,applyFindings,fittedFindings}=await loadTs('editor/detect')
const {fromEN,lngLatToFrame}=await loadTs('editor/geo')
const origin=[106.7,10.78],ring=points=>points.map(([x,y])=>fromEN(origin,{x,y}))
const config={latitude:10.78,longitude:106.7,north_rotation_deg:0,roof_width_m:20,roof_height_m:20,roof_elevation_m:6,roof_azimuth_deg:180,roof_polygon:[],roof_faces:[],roof_openings:[]}
test('object height accepts unknown and exact user figures; rejects invalid figures',()=>{
 assert.equal(findingHeight(''),null);assert.equal(findingHeight('  '),null)
 assert.equal(findingHeight('1,234'),1.234);assert.equal(findingHeight('20'),20)
 for(const raw of ['NaN','Infinity','-Infinity','0','-1','20.01','abc'])assert.throws(()=>findingHeight(raw),/Chiều cao/)
})
test('edited kind, footprint and exact user height survive accepting and refitting the roof',()=>{
 const object={id:'o',kind:'object',kind_guess:'tank',label:'Bồn nước',ring:ring([[1,1],[3,1],[2.7,2],[1,2.2]]),height_m:1.234,height_from:'user',score:.8,picked:true,shape_edited:true}
 const roof={id:'r',kind:'roof',label:'Mái',ring:ring([[-8,-8],[8,-8],[8,8],[-8,8]]),height_m:6,height_from:'model',picked:true,score:1}
 const list=fittedFindings([roof,object],roof,[{polygon:[{x:0,y:0},{x:16,y:0},{x:16,y:16},{x:0,y:16}],height_above_eave_m:0,tilt_deg:0,downhill_deg:180}],'flat','Mái bằng')
 assert.equal(list.find(f=>f.id==='o'),object)
 const result=applyFindings(config,[],list),out=result.obstacles[0]
 assert.equal(out.kind,'tank');assert.equal(out.shape,'polygon');assert.equal(out.height_m,1.234);assert.equal(out.height_assumed,false)
 const expected=object.ring.map(p=>lngLatToFrame(result.config,p))
 assert.equal(out.points.length,4)
 for(let i=0;i<4;i++){assert.ok(Math.abs(out.x+out.points[i].x-expected[i].x)<.002);assert.ok(Math.abs(out.y+out.points[i].y-expected[i].y)<.002)}
 const unknown=applyFindings(config,[],[{...object,height_m:null,height_from:'guess'}]).obstacles[0]
 assert.equal(unknown.height_assumed,true)
})

test('one metre placeholder follows the roof direction and existing objects win the click',async()=>{
 const {placeholderFinding,findingObjectAt,ringDims}=await loadTs('editor/detect')
 const a=17*Math.PI/180,c=Math.cos(a),s=Math.sin(a)
 const roof=ring([[-5*c,-5*s],[5*c,5*s],[5*c-4*s,5*s+4*c],[-5*c-4*s,-5*s+4*c]])
 const object=placeholderFinding(origin,roof)
 assert.ok(Math.abs(ringDims(object.ring).area_m2-1)<.001)
 const {toEN}=await loadTs('editor/geo'),edge=toEN(object.ring[0],object.ring[1])
 assert.ok(Math.abs(Math.atan2(edge.y,edge.x)-a)<1e-6)
 assert.equal(object.height_m,null);assert.equal(object.placeholder,true)
 assert.equal(findingObjectAt([object],origin),object)
 assert.equal(findingObjectAt([object],fromEN(origin,{x:3,y:3})),undefined)
})

test('a corner drag resizes a turned box and never flips it',async()=>{
 const {stretchedBox}=await loadTs('editor/detect')
 const a=.4,turn=([x,y])=>({x:x*Math.cos(a)-y*Math.sin(a),y:x*Math.sin(a)+y*Math.cos(a)}),box=[[0,0],[1,0],[1,1],[0,1]].map(turn)
 const side=(r,i)=>Math.hypot(r[(i+1)%4].x-r[i].x,r[(i+1)%4].y-r[i].y)
 const big=stretchedBox(box,2,turn([3,2]));assert.ok(Math.abs(side(big,0)-3)<1e-9&&Math.abs(side(big,1)-2)<1e-9);assert.deepEqual(big[0],box[0])
 const small=stretchedBox(box,2,turn([-4,-4]));assert.ok(Math.abs(side(small,0)-.1)<1e-9)
 assert.equal(stretchedBox([...box.slice(0,3),{x:-1,y:3}],1,{x:2,y:2}),null);assert.equal(stretchedBox(box.slice(0,3),1,{x:2,y:2}),null)
})
