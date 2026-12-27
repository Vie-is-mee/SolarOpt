import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const {insertNode,removeNode,setEdgeLength,moveNode,nearestEdge,edgeLength,ringIsSimple,insideRing,pasteObjects,dropRoof,dropShape,stepBack}=await loadTs('roofEdit')

const square=[{x:0,y:0},{x:10,y:0},{x:10,y:10},{x:0,y:10}],frame={width:20,height:20}

test('a new node joins the ring on the nearest edge, between its two ends',()=>{
 const r=insertNode(square,{x:5,y:.4})
 assert.ok(r.ok);assert.deepEqual(r.ring[1],{x:5,y:.4});assert.equal(r.ring.length,5);assert.ok(ringIsSimple(r.ring))
 assert.equal(nearestEdge(square,{x:9.8,y:5}),1)})
test('a node on top of another or one that would cross the outline is refused',()=>{
 assert.equal(insertNode(square,{x:10,y:0}).ok,false)
 const notch=[{x:0,y:0},{x:10,y:0},{x:10,y:10},{x:6,y:10},{x:6,y:2},{x:4,y:2},{x:4,y:10},{x:0,y:10}]
 const r=insertNode(notch,{x:8,y:3});if(r.ok)assert.ok(ringIsSimple(r.ring))})
test('deleting a node joins its neighbours and the roof keeps at least 3 nodes',()=>{
 const r=removeNode([...square,{x:-1,y:5}],4)
 assert.ok(r.ok);assert.deepEqual(r.ring,square)
 assert.equal(removeNode(square.slice(0,3),0).ok,false)})
test('deleting a node that makes the outline cross itself is refused',()=>{
 const spike=[{x:0,y:0},{x:10,y:0},{x:10,y:10},{x:0,y:10},{x:0,y:6},{x:8,y:5},{x:0,y:4}]
 assert.equal(ringIsSimple(spike),true)
 assert.equal(removeNode(spike,2).ok,false)})
test('typing an edge length moves the far node along the edge and keeps the selected one',()=>{
 const r=setEdgeLength(square,0,1,6,frame)
 assert.ok(r.ok);assert.deepEqual(r.ring[0],square[0]);assert.deepEqual(r.ring[1],{x:6,y:0});assert.equal(edgeLength(r.ring,0,1),6)
 assert.equal(setEdgeLength(square,0,1,25,frame).ok,false)
 assert.equal(setEdgeLength(square,0,1,0,frame).ok,false)})
test('a node cannot be moved outside the frame or across the outline',()=>{
 assert.equal(moveNode(square,0,{x:-1,y:0},frame).ok,false)
 assert.equal(moveNode(square,0,{x:5,y:12},frame).ok,false)
 assert.ok(moveNode(square,0,{x:1,y:1},frame).ok)})
test('points inside and outside a ring',()=>{assert.ok(insideRing(square,{x:5,y:5}));assert.equal(insideRing(square,{x:15,y:5}),false)})

const tank={id:'a',label:'Bồn nước',x:2,y:5,width_m:1,depth_m:1,height_m:1.2,scope:'roof',source:'gemini',confidence:.8,confirmed:true,ai_ref:'o1',ai_edited:true}
let n=0;const id=()=>'new'+(++n)
test('a pasted object is a new, unconfirmed object with the next free name and no link to the AI box',()=>{
 const [c]=pasteObjects([tank],[tank],1,frame,id)
 assert.notEqual(c.id,'a');assert.equal(c.label,'Bồn nước 2');assert.equal(c.confirmed,false);assert.equal(c.ai_ref,null);assert.equal(c.height_m,1.2)
 assert.deepEqual([c.x,c.y],[2.5,4.5])
 const [d]=pasteObjects([tank],[tank,c],2,frame,id)
 assert.equal(d.label,'Bồn nước 3');assert.deepEqual([d.x,d.y],[3,4])})
test('a group keeps its spacing and is pushed back as one at the frame edge',()=>{
 const left={...tank,x:18.8,y:.2},right={...tank,id:'b',x:17,y:3}
 const [a,b]=pasteObjects([left,right],[left,right],1,frame,id)
 assert.ok(a.x+a.width_m<=20&&a.y>=0);assert.equal(+(a.x-b.x).toFixed(3),1.8);assert.equal(+(b.y-a.y).toFixed(3),2.8)})

test('removing a node from a 3-point ring signals dropping the whole shape',()=>{
 const r=removeNode(square.slice(0,3),1)
 assert.equal(r.ok,false);assert.equal(r.drop,true)})

test('dropRoof clears roof geometry and rooftop objects while keeping coordinates and surroundings',()=>{
 const cfg={latitude:10.78,longitude:106.7,north_rotation_deg:15,roof_width_m:12,roof_height_m:9,roof_polygon:square,roof_faces:[{id:'f1',label:'Mái 1',polygon:square,elevation_m:7,tilt_deg:15,azimuth_deg:180,installable:true}],roof_openings:[[{x:2,y:2},{x:4,y:2},{x:4,y:4}]],dimensions_source:'reference',dimensions_verified:true,calibration_reference_m:10,measurement_image_width_px:1200,measurement_image_height_px:900,geometry_confirmed:true}
 const tree={...tank,id:'t1',label:'Cây 1',scope:'neighbor',kind:'tree_round'}
 const house={...tank,id:'h1',label:'Nhà bên',scope:'neighbor',kind:'house'}
 const res=dropRoof(cfg,[tank,tree,house])
 assert.deepEqual(res.config.roof_polygon,[])
 assert.deepEqual(res.config.roof_faces,[])
 assert.deepEqual(res.config.roof_openings,[])
 assert.equal(res.config.dimensions_source,'assumed')
 assert.equal(res.config.measurement_image_width_px,null)
 assert.equal(res.config.measurement_image_height_px,null)
 assert.equal(res.config.geometry_confirmed,false)
 assert.equal(res.config.latitude,10.78);assert.equal(res.config.longitude,106.7)
 assert.deepEqual(res.obstacles.map(o=>o.id),['t1','h1'])
 assert.equal(cfg.roof_polygon.length,4)})

test('dropShape removes a face, an opening, or the roof without mutating config',()=>{
 const f1={id:'f1',label:'Mặt 1',polygon:square,elevation_m:7,tilt_deg:10,azimuth_deg:180,installable:true}
 const f2={id:'f2',label:'Mặt 2',polygon:square,elevation_m:8,tilt_deg:10,azimuth_deg:0,installable:true}
 const h0=[{x:1,y:1},{x:2,y:1},{x:2,y:2}],h1=[{x:5,y:5},{x:6,y:5},{x:6,y:6}]
 const cfg={roof_polygon:square,roof_faces:[f1,f2],roof_openings:[h0,h1],dimensions_source:'reference',geometry_confirmed:true}
 const noFace=dropShape(cfg,'face:f1')
 assert.deepEqual(noFace.roof_faces.map(f=>f.id),['f2']);assert.equal(noFace.geometry_confirmed,false)
 const noHole=dropShape(cfg,'opening:0')
 assert.equal(noHole.roof_openings.length,1);assert.deepEqual(noHole.roof_openings[0],h1);assert.equal(noHole.geometry_confirmed,false)
 assert.equal(dropShape(cfg,'face:missing'),cfg)
 assert.equal(dropShape(cfg,'opening:9'),cfg)
 assert.deepEqual(dropShape(cfg,'roof').roof_polygon,[])})

test('stepBack drops the last point and handles empty lists',()=>{
 assert.deepEqual(stepBack(square),square.slice(0,3))
 assert.deepEqual(stepBack([{x:1,y:2}]),[])
 assert.deepEqual(stepBack([]),[])})
