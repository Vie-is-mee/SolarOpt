import {test} from 'node:test'
import assert from 'node:assert/strict'
import {loadTs} from './tsload.mjs'

const T=await loadTs('editor/sunTimeline')
const S=await loadTs('solarPosition')
const near=(a,b,tol,msg)=>assert.ok(Math.abs(a-b)<=tol,`${msg?msg+': ':''}${a} ≠ ${b} (±${tol})`)

const HCMC={lat:10.7769,lon:106.7009}
const HANOI={lat:21.0285,lon:105.8542}

const baseConfig=(rot=0,roofZ=8,poly=[])=>({
 project_name:'Test',latitude:HCMC.lat,longitude:HCMC.lon,
 roof_width_m:10,roof_height_m:10,roof_azimuth_deg:180,roof_tilt_deg:0,
 north_rotation_deg:rot,roof_elevation_m:roofZ,roof_polygon:poly,
 geometry_confirmed:true,setback_m:.5,panel_gap_m:.02,roof_faces:[],roof_openings:[],
 obstacle_clearance_m:.25,annual_irradiance_kwh_m2:1600,performance_ratio:.8,budget_vnd:0,
})
const rectObs=(id,x,y,w,d,h,extra={})=>({
 id,label:id,x,y,width_m:w,depth_m:d,height_m:h,scope:'roof',source:'manual',
 confidence:1,confirmed:true,shape:'rect',rotation_deg:0,...extra,
})
const inPoly=(poly,p)=>{
 let c=false
 for(let i=0,j=poly.length-1;i<poly.length;j=i++){
  const a=poly[i],b=poly[j]
  if((a.y>p.y)!==(b.y>p.y)&&p.x<(b.x-a.x)*(p.y-a.y)/(b.y-a.y)+a.x)c=!c
 }
 return c
}

test('daylight matches Ho Chi Minh City astronomical sunrise/sunset within ±5 min on solstices and agrees with solarPosition',()=>{
 // Astronomical references for HCMC (10.78°N, 106.70°E, UTC+7):
 // 21/6: sunrise ~05:32, sunset ~18:18; 21/12: sunrise ~06:06, sunset ~17:36.
 const jun=T.daylight('2026-06-21',HCMC.lat,HCMC.lon)
 near(jun.rise,5+32/60,5/60,'21/6 sunrise')
 near(jun.set,18+18/60,5/60,'21/6 sunset')
 assert.ok(jun.rise<jun.noon&&jun.noon<jun.set)

 const dec=T.daylight('2026-12-21',HCMC.lat,HCMC.lon)
 near(dec.rise,6+6/60,5/60,'21/12 sunrise')
 near(dec.set,17+36/60,5/60,'21/12 sunset')
 assert.ok(dec.rise<dec.noon&&dec.noon<dec.set)

 // Consistency with solarPosition (< 2 min error at the −0.833° horizon).
 for(const [date,d] of [['2026-06-21',jun],['2026-12-21',dec]]){
  near(S.solarPosition(HCMC.lat,HCMC.lon,date,d.rise,7).alt,-0.833,.25,`${date} rise alt`)
  near(S.solarPosition(HCMC.lat,HCMC.lon,date,d.set,7).alt,-0.833,.25,`${date} set alt`)
  const noonAlt=S.solarPosition(HCMC.lat,HCMC.lon,date,d.noon,7).alt
  assert.ok(noonAlt>=S.solarPosition(HCMC.lat,HCMC.lon,date,d.noon-2/60,7).alt-1e-4)
  assert.ok(noonAlt>=S.solarPosition(HCMC.lat,HCMC.lon,date,d.noon+2/60,7).alt-1e-4)
 }
})

test('Ho Chi Minh City midday sun stands in the NORTH in June and SOUTH in December, flipping shadow direction',()=>{
 const junNoon=T.daylight('2026-06-21',HCMC.lat,HCMC.lon).noon
 const sJun=T.sunAt({date:'2026-06-21',hour:junNoon},HCMC.lat,HCMC.lon)
 assert.equal(sJun.up,true)
 // Near due North: cos(az) > 0.9 (azimuth near 0° or 360°).
 assert.ok(Math.cos(sJun.azimuth*Math.PI/180)>.9,`June noon should be North, got az=${sJun.azimuth}`)

 const decNoon=T.daylight('2026-12-21',HCMC.lat,HCMC.lon).noon
 const sDec=T.sunAt({date:'2026-12-21',hour:decNoon},HCMC.lat,HCMC.lon)
 assert.ok(Math.cos(sDec.azimuth*Math.PI/180)<-.9,`Dec noon should be South, got az=${sDec.azimuth}`)

 // With north_rotation_deg = 0 (+Y = North), a June midday shadow falls South (−Y), December falls North (+Y).
 const cfg=baseConfig(0,6),box=rectObs('b',4,4,2,2,4)
 const shJun=T.quickShadows(cfg,[box],sJun).find(s=>s.id==='b'&&s.on==='roof')
 const shDec=T.quickShadows(cfg,[box],sDec).find(s=>s.id==='b'&&s.on==='roof')
 assert.ok(shJun&&shDec)
 assert.ok(Math.min(...shJun.polygon.map(p=>p.y))<4-.5,'June HCMC shadow must fall South (−Y)')
 assert.ok(Math.max(...shDec.polygon.map(p=>p.y))>6+.5,'Dec HCMC shadow must fall North (+Y)')
})

test('momentAt and progressOf round-trip cleanly across day, month and year spans',()=>{
 const base={date:'2026-06-15',hour:10.5}
 assert.ok(T.spanLength('day')>0&&T.spanLength('month')>0&&T.spanLength('year')>0)

 for(const t of [0,.05,.2,.37,.5,.73,.95,1]){
  const mDay=T.momentAt('day',t,base,HCMC.lat,HCMC.lon)
  assert.equal(mDay.date,base.date)
  near(T.progressOf('day',mDay,HCMC.lat,HCMC.lon),t,1e-9,`day t=${t}`)

  const mMonth=T.momentAt('month',t,base,HCMC.lat,HCMC.lon)
  assert.ok(mMonth.date.startsWith('2026-06-'))
  assert.ok(T.sunAt(mMonth,HCMC.lat,HCMC.lon).altitude>0,`month sweep stays in daylight at t=${t}`)
  near(T.progressOf('month',mMonth,HCMC.lat,HCMC.lon),t,1e-9,`month t=${t}`)

  const mYear=T.momentAt('year',t,base,HCMC.lat,HCMC.lon)
  assert.equal(mYear.hour,base.hour)
  // Integer calendar day rounding gives at most half a day error (< 0.0015).
  near(T.progressOf('year',mYear,HCMC.lat,HCMC.lon),t,.002,`year t=${t}`)
 }
 assert.equal(T.momentAt('year',0,base,HCMC.lat,HCMC.lon).date,'2026-01-01')
 assert.equal(T.momentAt('year',1,base,HCMC.lat,HCMC.lon).date,'2026-12-31')
})

test('ticks produce Vietnamese labels including equinoxes and solstices',()=>{
 const base={date:'2026-06-15',hour:12}
 const dTicks=T.ticks('day',base,HCMC.lat,HCMC.lon)
 assert.ok(dTicks.some(k=>k.label==='6 giờ'))
 assert.ok(dTicks.some(k=>k.label==='12 giờ'&&k.strong))

 const mTicks=T.ticks('month',base,HCMC.lat,HCMC.lon)
 assert.equal(mTicks.length,6)
 assert.ok(mTicks.every(k=>/^Ngày \d+$/.test(k.label)&&k.t>=0&&k.t<=1))

 const yTicks=T.ticks('year',base,HCMC.lat,HCMC.lon)
 assert.ok(yTicks.some(k=>k.label==='Thg 6'))
 for(const name of ['Xuân phân','Hạ chí','Thu phân','Đông chí']){
  assert.ok(yTicks.some(k=>k.label===name&&k.strong),`missing seasonal tick ${name}`)
 }
 for(let i=1;i<yTicks.length;i++)assert.ok(yTicks[i].t>=yTicks[i-1].t,'year ticks sorted')
})

test('quickShadows casts exact h/tan(alt) length and correct compass direction for north_rotation_deg = 0, 90, 215',()=>{
 const alt=30,h=3,expectedLen=h/Math.tan(alt*Math.PI/180)
 const sun={altitude:alt,azimuth:110}
 const box=rectObs('t',5,5,1,1,h) // footprint [5,6] x [5,6]

 for(const rot of [0,90,215]){
  const cfg=baseConfig(rot,8)
  const shadows=T.quickShadows(cfg,[box],sun)
  const roofSh=shadows.find(s=>s.id==='t'&&s.on==='roof')
  const groundSh=shadows.find(s=>s.id==='t'&&s.on==='ground')
  const houseSh=shadows.find(s=>s.id==='house'&&s.on==='ground')
  assert.ok(roofSh&&groundSh&&houseSh,`rot=${rot}`)

  // Expected unit shadow vector in drawing coordinates: opposite to compass azimuth relative to north_rotation_deg.
  const b=(sun.azimuth-rot)*Math.PI/180,ux=-Math.sin(b),uy=-Math.cos(b)
  // Projection of footprint [5,6]x[5,6] + shadow along (ux, uy): max projection increases by exactly expectedLen.
  const basePts=[{x:5,y:5},{x:6,y:5},{x:6,y:6},{x:5,y:6}]
  const maxBase=Math.max(...basePts.map(p=>p.x*ux+p.y*uy))
  const maxShadow=Math.max(...roofSh.polygon.map(p=>p.x*ux+p.y*uy))
  near(maxShadow-maxBase,expectedLen,1e-6,`rot=${rot} shadow length`)

  // Perpendicular width of the shadow must match the footprint (shadow moves strictly along (ux, uy)).
  const px=-uy,py=ux
  const spanBase=Math.max(...basePts.map(p=>p.x*px+p.y*py))-Math.min(...basePts.map(p=>p.x*px+p.y*py))
  const spanShadow=Math.max(...roofSh.polygon.map(p=>p.x*px+p.y*py))-Math.min(...roofSh.polygon.map(p=>p.x*px+p.y*py))
  near(spanShadow,spanBase,1e-6,`rot=${rot} shadow direction`)
 }
})

test('quickShadows handles below-horizon sun, 60 m cap, floating clear_height_m, 20-pt ellipse, concave polygons and levels',()=>{
 const cfg=baseConfig(0,8)
 const box=rectObs('b',2,2,1,1,4)
 assert.deepEqual(T.quickShadows(cfg,[box],{altitude:0,azimuth:90}),[])
 assert.deepEqual(T.quickShadows(cfg,[box],{altitude:-12,azimuth:270}),[])

 // Grazing sun: length capped at 60 m.
 const low=T.quickShadows(cfg,[box],{altitude:.5,azimuth:90}).find(s=>s.id==='b'&&s.on==='roof')
 near(2-Math.min(...low.polygon.map(p=>p.x)),60,1e-6,'60 m cap')

 // Tree with clear_height_m: canopy floats above ground, so shadow starts at clear_height_m / tan(alt).
 const tree=rectObs('tree',5,5,2,2,10,{scope:'neighbor',shape:'ellipse',clear_height_m:4})
 const treeGround=T.quickShadows(cfg,[tree],{altitude:45,azimuth:90}).find(s=>s.id==='tree'&&s.on==='ground')
 assert.ok(treeGround)
 // At alt=45° from East, canopy [5,7] shifts West by 4..10 m -> X spans [-5, 3]; trunk at x=6 is in sunlight!
 near(Math.min(...treeGround.polygon.map(p=>p.x)),5-10,1e-6,'floating tree far edge')
 near(Math.max(...treeGround.polygon.map(p=>p.x)),7-4,1e-6,'floating tree near edge')
 assert.ok(treeGround.polygon.length>=20&&treeGround.polygon.length<=24,'20-pt ellipse shadow hull')

 // Concave L-shape obstacle: shadow must NOT fill the unshaded concave notch.
 const lPts=[{x:0,y:0},{x:4,y:0},{x:4,y:1},{x:1,y:1},{x:1,y:4},{x:0,y:4}]
 const lObs=rectObs('L',0,0,4,4,2,{shape:'polygon',points:lPts})
 // Sun in NE (az=45°) casts shadow SW (−x, −y): point (3, 3) inside the NE notch must stay sunlit.
 const lShadows=T.quickShadows(cfg,[lObs],{altitude:45,azimuth:45}).filter(s=>s.id==='L'&&s.on==='roof')
 assert.ok(lShadows.length>1,'concave footprint returns multiple polygons with same id')
 assert.ok(!lShadows.some(s=>inPoly(s.polygon,{x:3,y:3})),'concave notch must not be falsely shaded')
 // Points cleanly inside each SW-swept side quad must be covered.
 assert.ok(lShadows.some(s=>inPoly(s.polygon,{x:-.3,y:-.7})),'actual SW shadow south of bottom edge must be covered')
 assert.ok(lShadows.some(s=>inPoly(s.polygon,{x:-.7,y:1.5})),'actual SW shadow west of left edge must be covered')

 // Sun in SW (az=225°) casts shadow NE into the L-notch: points inside each swept arm quad are shaded, far corner (3.5, 3.5) stays sunlit.
 const lNE=T.quickShadows(cfg,[lObs],{altitude:45,azimuth:225}).filter(s=>s.id==='L'&&s.on==='roof')
 assert.ok(lNE.some(s=>inPoly(s.polygon,{x:2,y:1.5})),'inner concave shadow north of horizontal arm must be covered')
 assert.ok(lNE.some(s=>inPoly(s.polygon,{x:1.5,y:2.5})),'inner concave shadow east of vertical arm must be covered')
 assert.ok(!lNE.some(s=>inPoly(s.polygon,{x:3.5,y:3.5})),'far side of concave notch must stay sunlit')

 // Explicit levels override obstacle base/top elevation.
 const levels=[{id:'b',label:'b',base_source:'explicit',source_label:'',base_min_m:8,base_max_m:8,top_min_m:14,top_max_m:14,height_m:6,warnings:[]}]
 const withLv=T.quickShadows(cfg,[box],{altitude:45,azimuth:90},levels).find(s=>s.id==='b'&&s.on==='roof')
 near(2-Math.min(...withLv.polygon.map(p=>p.x)),6,1e-6,'levels height override')
})

test('quickShadows stays under 2 ms for 60 mixed obstacles',()=>{
 const cfg=baseConfig(27,9)
 const obs=Array.from({length:60},(_,i)=>rectObs(
  `o${i}`,(i%10)*3,Math.floor(i/10)*3,1.8,1.5,2+(i%5),
  {scope:i%3===0?'neighbor':'roof',shape:i%4===0?'ellipse':'rect',rotation_deg:(i*13)%90,clear_height_m:i%4===0?1.5:0}
 ))
 const sun={altitude:38,azimuth:135}
 // Warm up V8 JIT before measuring.
 for(let k=0;k<5;k++)T.quickShadows(cfg,obs,sun)
 const t0=performance.now()
 const res=T.quickShadows(cfg,obs,sun)
 const ms=performance.now()-t0
 assert.ok(res.length>60)
 assert.ok(ms<2,`quickShadows(60 obstacles) took ${ms.toFixed(2)} ms (>= 2 ms)`)
})

test('createPlayer tracks wall clock independently of frame rate, supports seek, speed, pause and loop',()=>{
 let clk=0,cb=null,ended=0
 const frames=[]
 const p=T.createPlayer({
  seconds:10,
  onFrame:v=>frames.push(v),
  onEnd:()=>{ended++},
  now:()=>clk,
  raf:fn=>{cb=fn;return 1},
  cancelRaf:()=>{cb=null},
 })
 assert.equal(p.playing,false)
 p.play(0)
 assert.equal(p.playing,true)

 // Two 1 s ticks vs one 2 s jump produce identical wall-clock progress.
 clk=1000;cb(clk);near(frames[frames.length-1],.1,1e-9)
 clk=3000;cb(clk);near(frames[frames.length-1],.3,1e-9)

 // Speed 2x doubles progress rate.
 p.setSpeed(2)
 clk=4000;cb(clk);near(frames[frames.length-1],.5,1e-9)

 // Pause stops playback and ignores stale callbacks.
 const stale=cb
 p.pause()
 assert.equal(p.playing,false)
 const countAtPause=frames.length
 clk=6000;if(stale)stale(clk)
 assert.equal(frames.length,countAtPause)

 // Seek emits immediately even while paused.
 p.seek(.8)
 near(frames[frames.length-1],.8,1e-9)

 // Resume to completion: at 2x speed, remaining 0.2 of 10 s takes 1000 ms.
 p.play()
 clk=7500;cb(clk)
 near(frames[frames.length-1],1,1e-9)
 assert.equal(p.playing,false)
 assert.equal(ended,1)

 // Looping wraps around [0, 1) without calling onEnd.
 let lClk=0,lCb=null,lEnded=0
 const lFrames=[]
 const lp=T.createPlayer({
  seconds:4,loop:true,
  onFrame:v=>lFrames.push(v),
  onEnd:()=>{lEnded++},
  now:()=>lClk,
  raf:fn=>{lCb=fn;return 1},
 })
 lp.play(.75)
 lClk=2000;lCb(lClk) // +0.5 -> wraps to 0.25
 near(lFrames[lFrames.length-1],.25,1e-9)
 assert.equal(lp.playing,true)
 assert.equal(lEnded,0)
 lp.pause()

 // Browser tab becoming hidden automatically pauses playback.
 const prevDoc=globalThis.document
 let visHandler=null
 const fakeDoc={
  hidden:false,
  addEventListener:(ev,fn)=>{if(ev==='visibilitychange')visHandler=fn},
  removeEventListener:(ev,fn)=>{if(ev==='visibilitychange'&&visHandler===fn)visHandler=null},
 }
 try{
  globalThis.document=fakeDoc
  let vClk=0
  const vp=T.createPlayer({seconds:5,onFrame:()=>{},now:()=>vClk,raf:()=>1})
  vp.play(0)
  assert.equal(vp.playing,true)
  assert.ok(visHandler,'visibilitychange listener attached while playing')
  fakeDoc.hidden=true
  visHandler()
  assert.equal(vp.playing,false)
  assert.equal(visHandler,null,'visibilitychange listener detached after pause')
 }finally{
  if(prevDoc===undefined)delete globalThis.document
  else globalThis.document=prevDoc
 }
})

test('yearDots returns 12 monthly arcs and sunShare produces a bounded seasonal clear-sky curve',()=>{
 const arcs=T.yearDots(HCMC.lat,HCMC.lon)
 assert.equal(arcs.length,12)
 for(let i=0;i<12;i++){
  assert.equal(arcs[i].month,i+1)
  assert.ok(arcs[i].points.length>=20&&arcs[i].points.every(p=>p.up))
 }
 const custom=T.yearDots(HCMC.lat,HCMC.lon,[6,12,18])
 assert.equal(custom[5].points.length,3)
 assert.ok(Math.cos(custom[5].points[1].azimuth*Math.PI/180)>.9,'June 21 arc noon is North in HCMC')

 // Clear-sky share in Hanoi is noticeably higher near summer solstice than winter solstice.
 const hanoiJun=T.sunShare('2026-06-21',HANOI.lat,HANOI.lon)
 const hanoiDec=T.sunShare('2026-12-21',HANOI.lat,HANOI.lon)
 assert.ok(hanoiJun>.95&&hanoiJun<=1,`Hanoi June share=${hanoiJun}`)
 assert.ok(hanoiDec>.4&&hanoiDec<hanoiJun-.2,`Hanoi Dec share=${hanoiDec} < June ${hanoiJun}`)
})
