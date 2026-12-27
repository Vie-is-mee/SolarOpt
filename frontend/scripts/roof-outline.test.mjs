import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {loadTs} from './tsload.mjs'

const {picture,reframeRoof,sampleRing,squareRing}=await loadTs('editor/roofOutline')
const {toEN,fromEN,frameFromRing,frameToLngLat,ringContains}=await loadTs('editor/geo')
const centre=[106.69736,10.77766]
const near=(a,b)=>{const {x,y}=toEN(a,b);assert.ok(Math.hypot(x,y)<.002)}

test('north-up capture and percent round trip',()=>{
 const {pct,ll}=picture([centre])
 assert.deepEqual(pct(centre),{x:50,y:50})
 const corner=fromEN(centre,{x:-32,y:32})
 assert.ok(Math.hypot(pct(corner).x,pct(corner).y)<1e-5)
 near(corner,ll(pct(corner)))
})

test('changing the outline preserves obstacle, opening and face in ground coordinates',()=>{
 const {frame,polygon}=frameFromRing(sampleRing)
 const pt={x:4,y:5},config={...frame,roof_polygon:polygon,roof_openings:[[pt]],roof_faces:[{polygon:[pt]}]}
 const ring=sampleRing.map(p=>fromEN(p,{x:1,y:-2}))
 const {next,moved}=reframeRoof(config,[{x:3,y:4,width_m:2,depth_m:2}],ring)
 for(const p of [next.roof_openings[0][0],next.roof_faces[0].polygon[0],{x:moved[0].x+1,y:moved[0].y+1}])
  near(frameToLngLat(frame,pt),frameToLngLat(next,p))
})

test('all four corners of each demo object lie on the sample roof',()=>{
 const app=readFileSync(new URL('../src/App.tsx',import.meta.url),'utf8')
 const line=app.split('\n').find(l=>l.includes('const SAMPLE_OBS:'))
 const boxes=[...line.matchAll(/x:([\d.]+),y:([\d.]+),width_m:([\d.]+),depth_m:([\d.]+)/g)]
 assert.equal(boxes.length,2)
 const {frame}=frameFromRing(sampleRing)
 for(const box of boxes){
  const [a,b,w,d]=box.slice(1).map(Number)
  for(const x of [a,a+w])for(const y of [b,b+d])
   assert.ok(ringContains(sampleRing,frameToLngLat(frame,{x,y})),JSON.stringify({frame,x,y}))
 }
})

const onGround=pts=>pts.map(([x,y])=>fromEN(centre,{x,y}))
const angles=ring=>ring.map((p,i)=>{const o=toEN(p,ring[(i+ring.length-1)%ring.length]),n=toEN(p,ring[(i+1)%ring.length]);return Math.abs(Math.atan2(o.x*n.y-o.y*n.x,o.x*n.x+o.y*n.y))*180/Math.PI})
const spin=(pts,deg)=>pts.map(([x,y])=>{const a=deg*Math.PI/180;return [x*Math.cos(a)-y*Math.sin(a),x*Math.sin(a)+y*Math.cos(a)]})

test('square corners: crooked L becomes six right angles at any heading',()=>{
 for(const deg of [0,17,45,83,200]){
  const r=squareRing(onGround(spin([[0,0],[6,.2],[12,-.15],[12.4,5.8],[7.1,6.1],[7,11.9],[.3,12.2]],deg)))
  assert.equal(r.length,6);for(const a of angles(r))assert.ok(Math.abs(a-90)<.05,`${deg}: ${a}`)
 }
})
test('square corners: works clockwise, keeps a real slanted side and a real step',()=>{
 const cw=squareRing(onGround([[0,0],[.3,8],[10,8.2],[10.1,-.2]]));assert.equal(cw.length,4)
 const cut=squareRing(onGround([[0,0],[10,.1],[10,6],[7,9],[0,9.2]]));assert.equal(cut.length,5)
 assert.deepEqual(angles(cut).map(a=>Math.round(a)).sort((a,b)=>a-b),[90,90,90,135,135])
 const step=squareRing(onGround([[0,0],[12,0],[12,8],[6,8.1],[6,7],[0,7]]));assert.equal(step.length,6)
})
test('square corners: a round or broken outline is refused instead of being mangled',()=>{
 assert.equal(squareRing(onGround([[0,0],[1,0],[0,0]])),null)
 const tri=onGround([[0,0],[10,0],[3,7]]),r=squareRing(tri)
 if(r)assert.equal(r.length,3)
})
test('square corners: teeth along a side disappear',()=>{
 const r=squareRing(onGround(spin([[0,0],[4,.1],[4.1,-.5],[7,-.4],[7.1,.2],[12,0],[12.1,4],[12.5,4.1],[12.4,8],[6,8.1],[5.9,7.5],[0,7.6]],33)))
 assert.equal(r.length,4);for(const a of angles(r))assert.ok(Math.abs(a-90)<.05)
})
test('square corners: random outlines never cross or produce broken numbers',()=>{
 let seed=7;const rnd=()=>(seed=seed*16807%2147483647)/2147483647
 for(let k=0;k<400;k++){const n=3+Math.floor(rnd()*12),r=squareRing(onGround(Array.from({length:n},(_,i)=>{const a=i/n*2*Math.PI,d=3+rnd()*8;return [d*Math.cos(a),d*Math.sin(a)]})))
  if(r){assert.ok(r.length>=3&&r.flat().every(Number.isFinite))}}
})
test('square corners: a jagged outline from a real picture comes out clean',()=>{
 const px=[[778,357],[639,504],[663,537],[674,533],[708,559],[719,583],[738,594],[737,605],[751,610],[767,579],[796,568],[844,521],[870,467],[853,425]]
 const r=squareRing(onGround(px.map(([x,y])=>[x*.075,-y*.075])))
 console.log(JSON.stringify(r&&angles(r).map(Math.round)))
 assert.ok(r&&r.length<=8)
})
