import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const G=await loadTs('editor/geo'),S=await loadTs('editor/liveSun'),P=await loadTs('editor/panelGrid')
const near=(a,b,tol)=>assert.ok(Math.abs(a-b)<=tol,`${a} ≠ ${b} (±${tol})`)
const F={latitude:10.8041,longitude:106.7362,north_rotation_deg:30,roof_width_m:12,roof_height_m:9}

test('drawing metres and coordinates convert both ways, with +Y pointing to the north rotation',()=>{
 const p={x:3.2,y:8.1},back=G.lngLatToFrame(F,G.frameToLngLat(F,p));near(back.x,p.x,1e-6);near(back.y,p.y,1e-6)
 const up=G.frameToEN(F,{x:6,y:4.5+10});near(up.x,10*Math.sin(Math.PI/6),1e-9);near(up.y,10*Math.cos(Math.PI/6),1e-9)
 const m=G.metresPerDegree(10.8);near(m.lat,110610,40);near(m.lon,109360,60)
})
test('a rectangle drawn on the map gives back its size and direction',()=>{
 for(const rot of [0,17.3,-38,44]){
  const f={...F,north_rotation_deg:(rot+360)%360},ring=[{x:0,y:0},{x:12,y:0},{x:12,y:9},{x:0,y:9}].map(p=>G.frameToLngLat(f,p)),{frame,polygon}=G.frameFromRing(ring)
  near(((frame.north_rotation_deg-rot+45)%90+90)%90-45,0,.11);const sides=[frame.roof_width_m,frame.roof_height_m].sort((a,b)=>a-b);near(sides[0],9,.05);near(sides[1],12,.05)
  near(frame.latitude,F.latitude,1e-6);near(frame.longitude,F.longitude,1e-6);assert.ok(!G.outsideFrame(frame,polygon))
  polygon.forEach((p,i)=>{const q=G.lngLatToFrame(f,G.frameToLngLat(frame,p)),w=[[0,0],[12,0],[12,9],[0,9]][i];near(q.x,w[0],.03);near(q.y,w[1],.03)})}
})
test('objects and panels stay on the same spot of the ground when the frame changes',()=>{
 const to={...F,latitude:F.latitude+2e-5,north_rotation_deg:75,roof_width_m:20,roof_height_m:14}
 const o={id:'a',x:1,y:2,width_m:2,depth_m:1,rotation_deg:10},[n]=G.carryObstacles(F,to,[o])
 const a=G.frameToLngLat(F,{x:2,y:2.5}),b=G.frameToLngLat(to,{x:n.x+1,y:n.y+.5}),d=G.toEN(a,b);near(Math.hypot(d.x,d.y),0,.003);assert.equal(n.rotation_deg,55)
 // The long side keeps its compass direction: azimuth = frame rotation − drawing rotation.
 near(F.north_rotation_deg-o.rotation_deg,to.north_rotation_deg-n.rotation_deg,1e-9)
 const list=[o];assert.equal(G.carryObstacles(F,{...F},list),list)
})
test('pasted coordinates are understood, words are not',()=>{
 for(const t of ['10.8041, 106.7362','10.8041 106.7362','(10.8041;106.7362)','10,8041 106,7362','10,8041; 106,7362','106.7362, 10.8041','https://www.google.com/maps/@10.8041,106.7362,19z','https://www.google.com/maps/place/X/@1,2,17z/data=!3d10.8041!4d106.7362','10°48\'14.76"N 106°44\'10.32"E']){
  const r=G.parseLocation(t);assert.ok(r,t);near(r.latitude,10.8041,1e-4);near(r.longitude,106.7362,1e-4)}
 for(const t of ['12 Nguyễn Huệ','','10.8','200, 300','quận 1, 2'])assert.equal(G.parseLocation(t),null,t)
 assert.deepEqual(G.parseLocation('-33.9, 151.2'),{latitude:-33.9,longitude:151.2})
})
test('screen affine inverts',()=>{const m=G.affineFrom({x:400,y:300},{x:480,y:320},{x:380,y:220},10),p={x:3,y:7},q=G.invert(m,G.apply(m,p));near(q.x,3,1e-9);near(q.y,7,1e-9);near(G.scaleOf(m),Math.sqrt(60),1e-9)})
test('the site clock is UTC+7 and daylight matches Hồ Chí Minh City in late December',()=>{
 assert.deepEqual(S.localClock(new Date('2026-12-23T18:30:00Z')),{date:'2026-12-24',hour:1.5})
 const {rise,set}=S.daylight(10.78,106.7,'2026-12-24');near(rise,6+7/60,.06);near(set,17+36/60,.06)
 assert.equal(S.hourText(9.999),'10:00');assert.equal(S.hourText(23.999),'00:00')
})
const cfg={panel_gap_m:.05,obstacle_clearance_m:.25,performance_ratio:.8}
const panel=(id,x,y)=>({id,x,y,width_m:1,height_m:2,rotation_deg:0,face_id:'f',shading_loss_pct:0,annual_energy_kwh:1})
test('ghost panels fill the free grid without touching panels, edges or objects',()=>{
 const scene={usable_polygons:[[[0,0],[5.3,0],[5.3,4.1],[0,4.1]]]},design={panels:[panel('a',0,0)]}
 assert.equal(P.ghostSlots(design,scene,cfg,[]).length,9)
 const tank={scope:'roof',x:3.4,y:0,width_m:.5,depth_m:.5,shape:'rect'},slots=P.ghostSlots(design,scene,cfg,[tank]);assert.equal(slots.length,8)
 assert.equal(P.ghostSlots(null,scene,cfg,[]).length,0)
})
test('power now follows the sun and drops under a shadow',()=>{
 const scene={sun:{altitude_deg:50},plane_irradiance_w_m2:800,shadows:[],faces:[{id:'f',irradiance_w_m2:800}]},design={panels:[panel('a',0,0),panel('b',3,0)]}
 const clear=S.powerNow(design,scene,cfg,500);near(clear.kw,.64,1e-9)
 const half=S.powerNow(design,{...scene,shadows:[{id:'s',polygons:[[[-1,-1],[2,-1],[2,3],[-1,3]]]}]},cfg,500);near(half.kw,.64*.6,1e-9);near(half.shadedPct,50,1e-9)
 assert.equal(S.powerNow(design,{...scene,sun:{altitude_deg:-3}},cfg,500),null)
})
