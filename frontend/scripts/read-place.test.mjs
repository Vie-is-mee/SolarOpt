import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'
const P=await loadTs('editor/readPlace'),G=await loadTs('editor/geo')
const frame={latitude:10.804,longitude:106.74,north_rotation_deg:30,roof_width_m:12,roof_height_m:20}
const near=(a,b,e=.02)=>assert(Math.abs(a-b)<e,`${a} is not ${b}`)
const reading=x=>({faces:[],objects:[],trees:[],houses:[],outline:null,roof_height_m:null,roof_seen:null,shift_m:{right:0,down:0},notes:[],...x})

test('picture percent and drawing metres are the same place, on a turned roof too',()=>{
 for(const p of [{x:0,y:0},{x:12,y:20},{x:-15,y:33}]){const q=P.fromPct(frame,96)(P.toPct(frame,96)(p));near(q.x,p.x);near(q.y,p.y)}
 // The top edge of the drawing is the top of the picture.
 assert(P.toPct(frame,96)({x:6,y:20}).y<P.toPct(frame,96)({x:6,y:0}).y)
 const f=P.squareFrame([106.74,10.804],96),at=[106.7402,10.8042],back=P.pctToLngLat(f,96,P.lngLatToPct(f,96,at));near(back[0],at[0],1e-7);near(back[1],at[1],1e-7)})

test('a face falls to the compass side seen in the picture',()=>{
 const [f]=P.readFaces(reading({faces:[{polygon:[{x:50,y:50},{x:60,y:50},{x:60,y:70}],tilt_deg:20,downhill_deg:350,height_above_eave_m:.8}]}),frame,96,6)
 near(f.azimuth_deg,20);near(f.elevation_m,6.8)
 assert(f.polygon.every(p=>p.x>=0&&p.x<=12&&p.y>=0&&p.y<=20),'faces stay inside the roof frame')})

test('objects keep their centre and size, and arrive as unconfirmed estimates',()=>{
 const c=P.toPct(frame,96)({x:4,y:15}),w=2/96*100,d=1/96*100
 const [o]=P.readObjects(reading({objects:[{x_pct:c.x-w/2,y_pct:c.y-d/2,width_pct:w,depth_pct:d,rotation_deg:0,height_m:1.1,confidence:.8}]}),frame,96)
 near(o.x+o.width_m/2,4);near(o.y+o.depth_m/2,15);near(o.width_m,2);near(o.depth_m,1)
 assert.equal(o.confirmed,false);assert.equal(o.height_assumed,true);assert.equal(o.scope,'roof')})

test('mapped heights win over estimated ones; poorly seen houses are left out',()=>{
 const ring=[{x:70,y:20},{x:80,y:20},{x:80,y:30},{x:70,y:30}],r=reading({houses:[{id:'a',ring,height_m:5,seen:.9},{id:'b',ring,height_m:5,seen:.2},{id:null,ring,height_m:7.2,seen:.8}]})
 const list=P.readHouses(r,frame,96,[{id:'a',height_m:13.2,name:'Trường học'}])
 assert.deepEqual(list.map(o=>[o.height_m,o.height_assumed]),[[13.2,false],[7.2,true]])
 near(list[0].width_m,9.6);assert.equal(list[0].label,'Trường học')})

test('only outlines wholly inside the picture are sent, and the picture has room for shade',()=>{
 const at=(x,y)=>G.frameToLngLat(frame,{x,y}),b=(id,x)=>({id,ring:[at(x,0),at(x+8,0),at(x+8,8)]})
 assert.deepEqual(P.housesInPicture(frame,96,[b('in',16),b('out',50)]).map(h=>h.id),['in'])
 assert.equal(P.pictureSide(frame),96);assert.equal(P.pictureSide({...frame,roof_width_m:80}),140)})


test('typed close-up objects keep supported kinds and unknowns stay generic',()=>{
 const c=P.toPct(frame,96)({x:4,y:15}),base={x_pct:c.x-1,y_pct:c.y-1,width_pct:2,depth_pct:2,rotation_deg:17,height_m:1.6,confidence:.9}
 const [tank,other]=P.readObjects(reading({objects:[{...base,kind:'tank',shape:'ellipse'},{...base,kind:'invented',height_m:null}]}),frame,96)
 assert.equal(tank.kind,'tank');assert.equal(tank.shape,'ellipse');assert.equal(tank.height_assumed,true)
 assert.equal(other.kind,null);assert.equal(other.height_m,0)
})

test('arbitrary face directions and rounded shared vertices survive into RoofFace',()=>{
 const a=[{x:45,y:45},{x:50,y:45},{x:50,y:55},{x:45,y:55}],b=[{x:50,y:45},{x:55,y:45},{x:55,y:55},{x:50,y:55}]
 const out=P.readFaces(reading({faces:[a,b].map((polygon,i)=>({polygon,tilt_deg:17+i*3,downhill_deg:33+i*180,height_above_eave_m:1.27+i*.3}))}),frame,96,6)
 near(out[0].azimuth_deg,63);near(out[0].elevation_m,7.27)
 assert.deepEqual(out[0].polygon[1],out[1].polygon[0]);assert.deepEqual(out[0].polygon[2],out[1].polygon[3])
})
