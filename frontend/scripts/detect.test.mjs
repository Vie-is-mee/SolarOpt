import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const {findingsFrom,applyFindings,regionBounds,circleRing}=await loadTs('editor/detect')
const {frameToLngLat,fromEN,toEN}=await loadTs('editor/geo')

const centre=[106.7,10.78]
const frame={centre,side_m:100}
const boxEN=(x0,y0,x1,y1)=>[[x0,y0],[x1,y0],[x1,y1],[x0,y1]].map(([x,y])=>fromEN(centre,{x,y}))
const rectPct=(x0,y0,x1,y1)=>[{x:x0,y:y0},{x:x1,y:y0},{x:x1,y:y1},{x:x0,y:y1}]
const region=boxEN(-25,-25,25,25)
const allWanted={roof:true,objects:true,trees:true,houses:true}

const baseConfig={
 project_name:'Test',latitude:10.78,longitude:106.7,north_rotation_deg:0,
 roof_width_m:12,roof_height_m:10,roof_azimuth_deg:180,roof_tilt_deg:0,roof_elevation_m:6,
 roof_polygon:[],roof_faces:[],roof_openings:[],geometry_confirmed:false,dimensions_source:'assumed',
 setback_m:.35,panel_gap_m:.08,obstacle_clearance_m:.25,annual_irradiance_kwh_m2:1581,performance_ratio:.82,budget_vnd:1e8,
}

test('findingsFrom keeps only items inside region, clamps score, sets default picked, and deduplicates objects',()=>{
 const reading={
  outline:rectPct(44,44,56,56),
  roof_height_m:7.2,
  roof_seen:.85,
  faces:[
   {polygon:rectPct(44,44,56,50),tilt_deg:18,downhill_deg:180,height_above_eave_m:1.5},
   {polygon:rectPct(2,2,10,10),tilt_deg:15,downhill_deg:90,height_above_eave_m:1},
  ],
  objects:[
   // Overlaps the RoofThing tank below -> should be deduplicated.
   {x_pct:48,y_pct:48,width_pct:2,depth_pct:2,rotation_deg:0,height_m:1.2,confidence:.8},
   // Separate rooftop object inside region -> kept.
   {x_pct:45,y_pct:52,width_pct:2,depth_pct:2,rotation_deg:0,height_m:1.1,confidence:.7},
  ],
  trees:[
   {x_pct:65,y_pct:50,crown_diameter_m:4,height_m:6},
   {x_pct:5,y_pct:5,crown_diameter_m:5,height_m:8},
  ],
  houses:[
   // Same centre as outline -> skipped so roof is not listed twice.
   {id:'h0',ring:rectPct(45,45,55,55),height_m:7,seen:.9},
   // Neighbour inside region with high score.
   {id:'h1',ring:rectPct(27,46,33,54),height_m:9.9,seen:.8},
   // Neighbour inside region with low score -> picked=false.
   {id:'h2',ring:rectPct(65,62,71,68),height_m:6.6,seen:.35},
   // Outside region -> skipped.
   {id:'h3',ring:rectPct(2,88,8,94),height_m:6.6,seen:.9},
  ],
  shift_m:{right:0,down:0},
  notes:[],
 }
 const things=[
  {ring:rectPct(48,48,50,50),kind_guess:'tank',height_m:1.4,height_from:'shadow',score:1.2,seen_by:['s1']},
  {ring:rectPct(52,52,53,53),kind_guess:'ac',height_m:null,height_from:'guess',score:.3,seen_by:[]},
  {ring:rectPct(2,2,4,4),kind_guess:'stair',height_m:2.5,height_from:'shadow',score:.9,seen_by:[]},
 ]
 const found=findingsFrom(reading,things,frame,region,allWanted)
 assert.equal(found.filter(f=>f.kind==='roof').length,1)
 assert.equal(found.filter(f=>f.kind==='face').length,1)
 assert.equal(found.filter(f=>f.kind==='object').length,3)
 assert.equal(found.filter(f=>f.kind==='tree').length,1)
 assert.equal(found.filter(f=>f.kind==='house').length,2)
 const tank=found.find(f=>f.kind_guess==='tank')
 assert.equal(tank.score,1);assert.equal(tank.picked,true);assert.equal(tank.height_from,'shadow')
 const ac=found.find(f=>f.kind_guess==='ac')
 assert.equal(ac.score,.3);assert.equal(ac.picked,false)
 const lowHouse=found.find(f=>f.kind==='house'&&f.score<.5)
 assert.equal(lowHouse.picked,false)
 assert.ok(found.every(f=>f.score>=0&&f.score<=1))
})

test('findingsFrom promotes largest central house to main roof when outline is null',()=>{
 const reading={
  outline:null,roof_height_m:null,roof_seen:null,faces:[],objects:[],trees:[],
  houses:[
   {id:'small',ring:rectPct(28,28,34,34),height_m:6,seen:.8},
   {id:'main',ring:rectPct(44,44,56,56),height_m:8,seen:.9},
  ],
  shift_m:{right:0,down:0},notes:[],
 }
 const found=findingsFrom(reading,[],frame,region,allWanted)
 const roofs=found.filter(f=>f.kind==='roof'),houses=found.filter(f=>f.kind==='house')
 assert.equal(roofs.length,1);assert.equal(houses.length,1)
 assert.equal(roofs[0].height_m,8);assert.equal(houses[0].height_m,6)
})

test('findingsFrom respects wanted flags',()=>{
 const reading={
  outline:rectPct(44,44,56,56),roof_height_m:6,roof_seen:.8,faces:[],objects:[],
  trees:[{x_pct:60,y_pct:50,crown_diameter_m:4,height_m:5}],
  houses:[{id:'h1',ring:rectPct(27,46,33,54),height_m:7,seen:.8}],
  shift_m:{right:0,down:0},notes:[],
 }
 const onlyTrees=findingsFrom(reading,[],frame,region,{roof:false,objects:false,trees:true,houses:false})
 assert.equal(onlyTrees.length,1);assert.equal(onlyTrees[0].kind,'tree')
})

test('applyFindings ignores unpicked items, builds frame, carries existing obstacles, avoids duplicates, and flags estimates',()=>{
 const oldTree={id:'old-t',label:'Cây cũ',kind:'tree_round',x:20,y:5,width_m:4,depth_m:4,height_m:6,scope:'neighbor',shape:'ellipse',source:'manual',confidence:1,confirmed:true}
 const oldGround=frameToLngLat(baseConfig,{x:oldTree.x+oldTree.width_m/2,y:oldTree.y+oldTree.depth_m/2})
 const roofRing=boxEN(-6,-5,6,5)
 const findings=[
  {id:'r',kind:'roof',label:'Mái nhà',ring:roofRing,height_m:7.5,height_from:'model',score:.85,picked:true},
  {id:'f',kind:'face',label:'Mặt mái 1',ring:boxEN(-6,0,6,5),height_m:8.5,height_from:'model',score:.8,picked:true,tilt_deg:15,downhill_deg:180},
  {id:'o1',kind:'object',label:'Bồn nước',ring:boxEN(1,1,2.2,2.2),height_m:1.5,height_from:'shadow',score:.8,picked:true,kind_guess:'tank'},
  {id:'o2',kind:'object',label:'Bỏ chọn',ring:boxEN(-3,-3,-2,-2),height_m:1,height_from:'guess',score:.3,picked:false,kind_guess:'ac'},
  {id:'t1',kind:'tree',label:'Cây 1',ring:circleRing(fromEN(centre,{x:-15,y:0}),4),height_m:6,height_from:'model',score:.65,picked:true,diameter_m:4},
  {id:'h1',kind:'house',label:'Nhà bên 1',ring:boxEN(-22,-4,-14,4),height_m:9.9,height_from:'map',score:.75,picked:true},
 ]

 const none=applyFindings(baseConfig,[oldTree],findings.map(f=>({...f,picked:false})))
 assert.equal(none.added,0);assert.equal(none.config,baseConfig);assert.equal(none.obstacles.length,1)

 const res=applyFindings(baseConfig,[oldTree],findings)
 assert.equal(res.added,5)
 assert.equal(res.config.roof_polygon.length,4)
 assert.equal(res.config.roof_faces.length,1)
 assert.equal(res.config.roof_elevation_m,7.5)
 assert.equal(res.config.dimensions_source,'reference')
 assert.equal(res.config.geometry_confirmed,false)
 // Carried old tree stays at the same spot on the ground.
 const carried=res.obstacles.find(o=>o.id==='old-t')
 assert.ok(carried)
 const newGround=frameToLngLat(res.config,{x:carried.x+carried.width_m/2,y:carried.y+carried.depth_m/2})
 const drift=toEN(oldGround,newGround)
 assert.ok(Math.hypot(drift.x,drift.y)<.05)
 // Every newly added obstacle is unconfirmed and height_assumed=true.
 const fresh=res.obstacles.filter(o=>o.id!=='old-t')
 assert.equal(fresh.length,3)
 assert.ok(fresh.every(o=>o.confirmed===false&&o.height_assumed===true))
 // Applying the same non-roof findings again adds no duplicates.
 const again=applyFindings(res.config,res.obstacles,findings.filter(f=>f.kind!=='roof'))
 assert.equal(again.added,0);assert.equal(again.obstacles.length,res.obstacles.length)
})

test('regionBounds pads and caps at 220 m',()=>{
 const small=regionBounds(boxEN(-5,-5,5,5))
 assert.ok(small.side_m>=32&&small.side_m<=220)
 const huge=regionBounds(boxEN(-150,-150,150,150))
 assert.equal(huge.side_m,220)
})

test('a neighbour is cut back to the wall of the designed roof, whatever its shape or direction',async()=>{
 const {besideRoof,treeTop}=await loadTs('editor/readPlace')
 const sq=(x,y,w,h)=>[{x,y},{x:x+w,y},{x:x+w,y:y+h},{x,y:y+h}],roof=sq(40,40,20,20)
 const area=r=>Math.abs(r.reduce((s,p,i)=>{const q=r[(i+1)%r.length];return s+p.x*q.y-q.x*p.y},0)/2)
 for(const house of [sq(25,42,20,14),sq(25,42,20,14).reverse()]){const cut=besideRoof(house,roof);assert.ok(Math.abs(area(cut)-15*14)<1e-6);assert.ok(cut.every(p=>p.x<=40+1e-9))}
 const apart=sq(70,70,10,10);assert.equal(besideRoof(apart,roof),apart)
 assert.equal(besideRoof(sq(42,42,10,10),roof),null)
 // An L-shaped house around the corner keeps its larger wing.
 const l=[{x:20,y:20},{x:70,y:20},{x:70,y:45},{x:38,y:45},{x:38,y:60},{x:20,y:60}],cut=besideRoof(l,roof)
 assert.ok(cut&&area(cut)>=.5*area(l)&&!cut.some(p=>p.x>40.001&&p.x<59.999&&p.y>40.001&&p.y<59.999))
 assert.equal(treeTop(16,4.9),8.8);assert.equal(treeTop(4,6),6);assert.equal(treeTop(60,3),18)
})


test('roof shape and safe object kind pass through findings without accepting proposals',()=>{
 const reading={outline:rectPct(44,44,56,56),roof_kind:{id:'gable',label:'Mái chữ A',sure:false},roof_height_m:7,roof_seen:.9,
 faces:[{polygon:rectPct(44,44,50,56),tilt_deg:21,downhill_deg:33,height_above_eave_m:1.3}],
 objects:[{x_pct:48,y_pct:48,width_pct:2,depth_pct:2,rotation_deg:0,height_m:1.6,confidence:.9,kind:'tank'}],trees:[],houses:[],shift_m:{right:0,down:0},notes:[]}
 const found=findingsFrom(reading,[],frame,region,allWanted)
 assert.equal(found.find(f=>f.kind==='roof').roof_kind.id,'gable')
 assert.equal(found.find(f=>f.kind==='roof').roof_kind.sure,false)
 assert.equal(found.find(f=>f.kind==='object').kind_guess,'tank')
 const applied=applyFindings(baseConfig,[],found)
 assert.equal(applied.obstacles[0].kind,'tank');assert.equal(applied.obstacles[0].confirmed,false)
 assert.equal(applied.config.geometry_confirmed,false)
})
