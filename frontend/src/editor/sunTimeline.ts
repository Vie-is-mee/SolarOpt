// Sun timeline engine: solar clock scrubbing across a day, month or year, frame-rate independent playback,
// sky-dome arcs, a simple clear-sky daily energy curve, and fast 2-D shadow outlines for live animation.
// Exact shadows still come from the server whenever playback pauses.
import type {Config,Obstacle,Point,Scene} from '../studioTypes'
import {solarPosition} from '../solarPosition'
import {outerRoof} from '../editorGeometry'

export type SunSpan='day'|'month'|'year'
export type SunMoment={date:string;hour:number}
export type SunState=SunMoment&{altitude:number;azimuth:number;up:boolean}
export type SunTick={t:number;label:string;strong?:boolean}
export type PlayerOptions={
 seconds:number
 onFrame:(t:number)=>void
 onEnd?:()=>void
 raf?:(cb:(ts:number)=>void)=>number
 cancelRaf?:(id:number)=>void
 now?:()=>number
 loop?:boolean
}
export type Player={
 play(from?:number):void
 pause():void
 seek(t:number):void
 setSpeed(x:number):void
 readonly playing:boolean
}
export type QuickShadow={id:string;polygon:Point[];on:'roof'|'ground'}

const D=Math.PI/180
/** Standard solar depression for sunrise/sunset: upper limb (16') plus atmospheric refraction (34'). */
const HORIZON=-0.833
/** Cap shadow reach so grazing sunlight near sunrise/sunset does not stretch polygons to infinity. */
const MAX_SHADOW_M=60
/** Months are swept across six evenly spaced sample days so playback stays brisk without dark night frames. */
const MONTH_SAMPLES=6
/** Reference non-leap year for the 12 monthly sky-dome arcs (solar declination on the 21st varies < 0.2° across years). */
const DOME_YEAR=2026
const INV_PHI=(Math.sqrt(5)-1)/2

const clamp01=(v:number)=>v<=0||Number.isNaN(v)?0:v>=1?1:v

function parseDate(date:string):[number,number,number]{
 const p=date.split('-')
 return [Number(p[0])||DOME_YEAR,Number(p[1])||1,Number(p[2])||1]
}
function fmtDate(y:number,m:number,d:number):string{
 const dt=new Date(Date.UTC(y,m-1,d))
 return `${dt.getUTCFullYear()}-${String(dt.getUTCMonth()+1).padStart(2,'0')}-${String(dt.getUTCDate()).padStart(2,'0')}`
}
function daysInMonth(y:number,m:number):number{
 return new Date(Date.UTC(y,m,0)).getUTCDate()
}
function daysInYear(y:number):number{
 return y%4===0&&(y%100!==0||y%400===0)?366:365
}
function dayOfYear(date:string):number{
 const [y,m,d]=parseDate(date)
 return Math.round((Date.UTC(y,m-1,d)-Date.UTC(y,0,1))/86400000)
}
function monthSampleDays(y:number,m:number):number[]{
 const n=daysInMonth(y,m),out:number[]=[]
 for(let i=0;i<MONTH_SAMPLES;i++)out.push(1+Math.round(i*(n-1)/(MONTH_SAMPLES-1)))
 return out
}

/** Sun position at a local UTC+7 moment. */
export function sunAt(m:SunMoment,lat:number,lon:number):SunState{
 const p=solarPosition(lat,lon,m.date,m.hour,7)
 return {date:m.date,hour:m.hour,altitude:p.alt,azimuth:p.az,up:p.alt>HORIZON}
}

const daylightCache=new Map<string,{rise:number;set:number;noon:number}>()

/** Sunrise, sunset (upper limb + refraction, −0.833°) and solar noon in local UTC+7 decimal hours.
 * Coarse half-hour scan refined by bisection / golden-section search (< 0.1 min error vs solarPosition). */
export function daylight(date:string,lat:number,lon:number):{rise:number;set:number;noon:number}{
 const key=`${date}|${lat}|${lon}`,hit=daylightCache.get(key)
 if(hit)return {rise:hit.rise,set:hit.set,noon:hit.noon}
 const altAt=(h:number)=>solarPosition(lat,lon,date,h,7).alt
 let bestH=12,bestAlt=-90,riseLo=-1,setLo=-1,prevAlt=altAt(0)
 if(prevAlt>bestAlt){bestAlt=prevAlt;bestH=0}
 for(let i=1;i<=48;i++){
  const h=i*.5,a=altAt(h)
  if(a>bestAlt){bestAlt=a;bestH=h}
  if(riseLo<0&&prevAlt<=HORIZON&&a>HORIZON)riseLo=h-.5
  if(prevAlt>HORIZON&&a<=HORIZON)setLo=h-.5
  prevAlt=a
 }
 // Golden-section search around the coarse peak for solar noon.
 let lo=Math.max(0,bestH-.5),hi=Math.min(24,bestH+.5)
 let x1=hi-INV_PHI*(hi-lo),x2=lo+INV_PHI*(hi-lo),f1=altAt(x1),f2=altAt(x2)
 for(let k=0;k<16;k++){
  if(f1<f2){lo=x1;x1=x2;f1=f2;x2=lo+INV_PHI*(hi-lo);f2=altAt(x2)}
  else{hi=x2;x2=x1;f2=f1;x1=hi-INV_PHI*(hi-lo);f1=altAt(x1)}
 }
 const noon=(lo+hi)*.5
 const bisect=(start:number,rising:boolean)=>{
  let a=start,b=start+.5
  for(let k=0;k<14;k++){
   const mid=(a+b)*.5,above=altAt(mid)>HORIZON
   if(rising?above:!above)b=mid;else a=mid
  }
  return (a+b)*.5
 }
 const rise=riseLo>=0?bisect(riseLo,true):bestAlt>HORIZON?0:noon
 const set=setLo>=0?bisect(setLo,false):bestAlt>HORIZON?24:noon
 const res={rise,set,noon}
 if(daylightCache.size>=512)daylightCache.clear()
 daylightCache.set(key,res)
 return {rise:res.rise,set:res.set,noon:res.noon}
}

/** Nominal step count of the normalized 0..1 timeline axis, used to size slider precision per span. */
export function spanLength(span:SunSpan):number{
 switch(span){
  case 'day':return 144
  case 'month':return 360
  case 'year':return 365
 }
}

function dayWindow(date:string,lat:number,lon:number):[number,number]{
 const {rise,set}=daylight(date,lat,lon)
 const start=Math.max(0,rise-.25),end=Math.min(24,set+.25)
 return end>start?[start,end]:[5.75,18.25]
}

/** Daylight sub-window for a sampled day inside the month sweep: trimmed 15 min inside rise/set so the
 * sun stays above the horizon across day transitions and never flashes a dark night frame. */
function monthDayWindow(date:string,lat:number,lon:number):[number,number]{
 const {rise,set}=daylight(date,lat,lon),len=set-rise
 if(len<=0)return [rise,set]
 const margin=Math.min(.25,len*.1)
 return [rise+margin,set-margin]
}

/** Map normalized progress t in [0, 1] to a local UTC+7 moment within the chosen span. */
export function momentAt(span:SunSpan,t:number,base:SunMoment,lat:number,lon:number):SunMoment{
 const u=clamp01(t)
 switch(span){
  case 'day':{
   const [start,end]=dayWindow(base.date,lat,lon)
   return {date:base.date,hour:start+u*(end-start)}
  }
  case 'month':{
   const [y,m]=parseDate(base.date),days=monthSampleDays(y,m)
   const s=u*days.length,idx=Math.min(days.length-1,Math.floor(s)),frac=s-idx
   const date=fmtDate(y,m,days[idx]),[start,end]=monthDayWindow(date,lat,lon)
   return {date,hour:start+frac*(end-start)}
  }
  case 'year':{
   const [y]=parseDate(base.date),total=daysInYear(y)
   const doy=Math.round(u*(total-1))
   return {date:fmtDate(y,1,1+doy),hour:base.hour}
  }
 }
}

/** Inverse of momentAt: normalized progress in [0, 1] for a given moment. */
export function progressOf(span:SunSpan,m:SunMoment,lat:number,lon:number):number{
 switch(span){
  case 'day':{
   const [start,end]=dayWindow(m.date,lat,lon)
   return clamp01((m.hour-start)/(end-start||1))
  }
  case 'month':{
   const [y,mo,d]=parseDate(m.date),days=monthSampleDays(y,mo)
   let idx=days.indexOf(d)
   if(idx<0)idx=Math.min(days.length-1,Math.max(0,Math.floor((d-1)*days.length/daysInMonth(y,mo))))
   const [start,end]=monthDayWindow(m.date,lat,lon)
   const frac=end>start?clamp01((m.hour-start)/(end-start)):.5
   return clamp01((idx+frac)/days.length)
  }
  case 'year':{
   const [y]=parseDate(m.date),total=daysInYear(y)
   return clamp01(dayOfYear(m.date)/(total-1))
  }
 }
}

/** Vietnamese ruler ticks along the 0..1 axis, highlighting noon, key days and equinoxes/solstices. */
export function ticks(span:SunSpan,base:SunMoment,lat:number,lon:number):SunTick[]{
 switch(span){
  case 'day':{
   const [start,end]=dayWindow(base.date,lat,lon),out:SunTick[]=[]
   const first=Math.ceil(start),last=Math.floor(end)
   for(let h=first;h<=last;h++){
    if(h%2!==0)continue
    const t=progressOf('day',{date:base.date,hour:h},lat,lon)
    out.push(h%6===0?{t,label:`${h} giờ`,strong:true}:{t,label:`${h} giờ`})
   }
   return out
  }
  case 'month':{
   const [y,m]=parseDate(base.date),days=monthSampleDays(y,m),mid=Math.floor(days.length/2)
   return days.map((d,i)=>{
    const t=(i+.5)/days.length,strong=i===0||i===mid||i===days.length-1
    return strong?{t,label:`Ngày ${d}`,strong:true}:{t,label:`Ngày ${d}`}
   })
  }
  case 'year':{
   const [y]=parseDate(base.date),out:SunTick[]=[]
   for(let m=1;m<=12;m++){
    const t=progressOf('year',{date:fmtDate(y,m,1),hour:base.hour},lat,lon)
    out.push({t,label:`Thg ${m}`})
   }
   const seasons:[number,number,string][]=[[3,20,'Xuân phân'],[6,21,'Hạ chí'],[9,23,'Thu phân'],[12,21,'Đông chí']]
   for(const [m,d,label] of seasons){
    const t=progressOf('year',{date:fmtDate(y,m,d),hour:base.hour},lat,lon)
    out.push({t,label,strong:true})
   }
   out.sort((a,b)=>a.t-b.t)
   return out
  }
 }
}

/** Wall-clock timeline player: advances by real elapsed time regardless of frame rate, and pauses
 * automatically when the browser tab becomes hidden so animation does not burn battery off-screen. */
export function createPlayer(o:PlayerOptions):Player{
 const durationMs=Math.max(1,o.seconds*1000)
 const readNow=o.now??(()=>typeof performance!=='undefined'?performance.now():Date.now())
 const hasNativeRaf=typeof requestAnimationFrame!=='undefined'
 const useCustomRaf=typeof o.raf==='function'
 let t=0,speed=1,playing=false,lastMs=0,runId=0
 let rafId:number|null=null,timerId:ReturnType<typeof setTimeout>|null=null
 let listening=false

 const onVis=()=>{if(typeof document!=='undefined'&&document.hidden)pause()}
 const bindVis=()=>{
  if(listening||typeof document==='undefined'||typeof document.addEventListener!=='function')return
  document.addEventListener('visibilitychange',onVis);listening=true
 }
 const unbindVis=()=>{
  if(!listening||typeof document==='undefined'||typeof document.removeEventListener!=='function')return
  document.removeEventListener('visibilitychange',onVis);listening=false
 }
 const clearPending=()=>{
  if(rafId!==null){
   if(useCustomRaf)o.cancelRaf?.(rafId)
   else if(typeof cancelAnimationFrame!=='undefined')cancelAnimationFrame(rafId)
   rafId=null
  }
  if(timerId!==null){clearTimeout(timerId);timerId=null}
 }
 const schedule=()=>{
  const gen=runId
  const step=(ts:number)=>{
   rafId=null;timerId=null
   if(!playing||gen!==runId)return
   if(typeof document!=='undefined'&&document.hidden){pause();return}
   const cur=o.now?o.now():typeof ts==='number'?ts:readNow()
   const dt=Math.max(0,cur-lastMs)
   lastMs=cur
   t+=dt*speed/durationMs
   if(o.loop){
    t=t>=1?t%1:t
    o.onFrame(t)
    if(playing&&gen===runId)schedule()
    return
   }
   if(t>=1){
    t=1;playing=false;unbindVis()
    o.onFrame(1)
    o.onEnd?.()
    return
   }
   o.onFrame(t)
   if(playing&&gen===runId)schedule()
  }
  if(useCustomRaf)rafId=o.raf!(step)
  else if(hasNativeRaf)rafId=requestAnimationFrame(step)
  else timerId=setTimeout(()=>step(readNow()),16)
 }
 function pause(){
  if(!playing)return
  playing=false;runId++;clearPending();unbindVis()
 }
 function play(from?:number){
  if(from!==undefined)t=clamp01(from)
  else if(!o.loop&&t>=1)t=0
  clearPending();runId++;playing=true;lastMs=readNow();bindVis();schedule()
 }
 function seek(next:number){
  t=clamp01(next);lastMs=readNow();o.onFrame(t)
 }
 function setSpeed(x:number){
  if(!(x>0)||!Number.isFinite(x))return
  if(playing){
   const cur=readNow(),dt=Math.max(0,cur-lastMs)
   if(dt>0){
    t+=dt*speed/durationMs
    t=o.loop?t%1:Math.min(1,t)
    lastMs=cur
   }
  }
  speed=x
 }
 return {play,pause,seek,setSpeed,get playing(){return playing}}
}

// Precomputed 20-point unit circle and reusable scratch buffers so quickShadows makes no per-obstacle temp arrays.
const ELLIPSE_N=20
const COS20=new Float64Array(ELLIPSE_N)
const SIN20=new Float64Array(ELLIPSE_N)
for(let i=0;i<ELLIPSE_N;i++){const a=i*Math.PI*2/ELLIPSE_N;COS20[i]=Math.cos(a);SIN20[i]=Math.sin(a)}
let scratchCap=64
let bx=new Float64Array(scratchCap),by=new Float64Array(scratchCap),edgeSign=new Int8Array(scratchCap)
function ensureScratch(n:number){
 if(n<=scratchCap)return
 while(scratchCap<n)scratchCap*=2
 bx=new Float64Array(scratchCap);by=new Float64Array(scratchCap);edgeSign=new Int8Array(scratchCap)
}

/** Ensure the polygon in (bx, by)[0..n-1] is CCW and report whether it is convex (no reflex corners). */
function prepareRing(n:number):{area:number;convex:boolean}{
 let area2=0
 for(let i=0,j=n-1;i<n;j=i++)area2+=bx[j]*by[i]-bx[i]*by[j]
 if(Math.abs(area2)<1e-9)return {area:0,convex:true}
 if(area2<0){
  for(let i=0,j=n-1;i<j;i++,j--){
   const tx=bx[i];bx[i]=bx[j];bx[j]=tx
   const ty=by[i];by[i]=by[j];by[j]=ty
  }
  area2=-area2
 }
 let convex=true
 for(let i=0;i<n;i++){
  const j=(i+1)%n,k=(i+2)%n
  const cross=(bx[j]-bx[i])*(by[k]-by[j])-(by[j]-by[i])*(bx[k]-bx[j])
  if(cross<-1e-7){convex=false;break}
 }
 return {area:area2*.5,convex}
}

/** Load an obstacle's footprint directly into (bx, by) in drawing metres, returning vertex count and known convexity. */
function loadFootprint(o:Obstacle):{n:number;convex:boolean}{
 const cx=o.width_m*.5,cy=o.depth_m*.5,ox=o.x+cx,oy=o.y+cy
 const rot=(o.rotation_deg||0)*D,co=rot?Math.cos(rot):1,si=rot?Math.sin(rot):0
 if(o.shape==='polygon'&&o.points&&o.points.length>=3){
  const pts=o.points
  ensureScratch(pts.length)
  let n=0
  for(let i=0;i<pts.length;i++){
   const dx=pts[i].x-cx,dy=pts[i].y-cy
   const px=ox+dx*co-dy*si,py=oy+dx*si+dy*co
   if(n>0&&Math.abs(px-bx[n-1])<1e-9&&Math.abs(py-by[n-1])<1e-9)continue
   bx[n]=px;by[n]=py;n++
  }
  if(n>1&&Math.abs(bx[n-1]-bx[0])<1e-9&&Math.abs(by[n-1]-by[0])<1e-9)n--
  if(n>=3){const r=prepareRing(n);return r.area>0?{n,convex:r.convex}:{n:0,convex:true}}
 }
 if(!(o.width_m>0&&o.depth_m>0))return {n:0,convex:true}
 if(o.shape==='ellipse'){
  ensureScratch(ELLIPSE_N)
  for(let i=0;i<ELLIPSE_N;i++){
   const dx=cx*COS20[i],dy=cy*SIN20[i]
   bx[i]=ox+dx*co-dy*si;by[i]=oy+dx*si+dy*co
  }
  return {n:ELLIPSE_N,convex:true}
 }
 // Rectangle (CCW: bottom-left -> bottom-right -> top-right -> top-left).
 ensureScratch(4)
 const x0=-cx,y0=-cy,x1=cx,y1=cy
 bx[0]=ox+x0*co-y0*si;by[0]=oy+x0*si+y0*co
 bx[1]=ox+x1*co-y0*si;by[1]=oy+x1*si+y0*co
 bx[2]=ox+x1*co-y1*si;by[2]=oy+x1*si+y1*co
 bx[3]=ox+x0*co-y1*si;by[3]=oy+x0*si+y1*co
 return {n:4,convex:true}
}

/** Sweep the CCW polygon in (bx, by)[0..n-1] from offset lo to hi and append shadow polygon(s) to out.
 * Convex footprints take the O(n) silhouette hull of P_lo U P_hi (no sorting).
 * Concave footprints cannot use a convex hull without falsely shading inside notches; instead we emit
 * P_lo plus one CCW quad for each sun-opposite (front-facing) edge, all sharing the same id, whose
 * union equals the exact swept prism shadow. */
function emitShadow(
 out:QuickShadow[],id:string,on:'roof'|'ground',n:number,convex:boolean,
 ux:number,uy:number,lenLo:number,lenHi:number
){
 const lox=ux*lenLo,loy=uy*lenLo,hix=ux*lenHi,hiy=uy*lenHi
 const dx=hix-lox,dy=hiy-loy
 // Overhead sun or capped zero-span sweep: shadow collapses to the shifted footprint.
 if(dx*dx+dy*dy<1e-12){
  const poly:Point[]=new Array(n)
  for(let i=0;i<n;i++)poly[i]={x:bx[i]+lox,y:by[i]+loy}
  out.push({id,polygon:poly,on})
  return
 }
 if(convex){
  // Outward normal of CCW edge i is (ey, -ex); its sign along the shadow direction separates back (lo) and front (hi) chains.
  for(let i=0;i<n;i++){
   const j=i+1===n?0:i+1,ex=bx[j]-bx[i],ey=by[j]-by[i]
   const s=ey*ux-ex*uy,tol=1e-9*(Math.abs(ex)+Math.abs(ey))
   edgeSign[i]=s>tol?1:s<-tol?-1:0
  }
  const poly:Point[]=[]
  for(let i=0;i<n;i++){
   const prev=edgeSign[i===0?n-1:i-1],curr=edgeSign[i],px=bx[i],py=by[i]
   if(prev===0&&curr===0)continue
   if(prev<0&&curr>0){poly.push({x:px+lox,y:py+loy},{x:px+hix,y:py+hiy})}
   else if(prev>0&&curr<0){poly.push({x:px+hix,y:py+hiy},{x:px+lox,y:py+loy})}
   else if(prev>0||curr>0)poly.push({x:px+hix,y:py+hiy})
   else poly.push({x:px+lox,y:py+loy})
  }
  if(poly.length>=3)out.push({id,polygon:poly,on})
  return
 }
 // Concave footprint: emit shifted base cap P_lo and one CCW quad per edge whose outward normal faces the shadow.
 const baseCap:Point[]=new Array(n)
 for(let i=0;i<n;i++)baseCap[i]={x:bx[i]+lox,y:by[i]+loy}
 out.push({id,polygon:baseCap,on})
 for(let i=0;i<n;i++){
  const j=i+1===n?0:i+1,ex=bx[j]-bx[i],ey=by[j]-by[i]
  const s=ey*ux-ex*uy,tol=1e-9*(Math.abs(ex)+Math.abs(ey))
  if(s<=tol)continue
  out.push({
   id,on,
   polygon:[
    {x:bx[i]+lox,y:by[i]+loy},
    {x:bx[i]+hix,y:by[i]+hiy},
    {x:bx[j]+hix,y:by[j]+hiy},
    {x:bx[j]+lox,y:by[j]+loy},
   ],
  })
 }
}

/** Shadow outlines on the drawing, quick enough for every animation frame (exact ones still come from the server when paused).
 * Projects each obstacle onto both the horizontal roof plane (on: 'roof') and ground (on: 'ground'), plus the house
 * itself onto ground (id: 'house'). Respects north_rotation_deg (drawing +Y = compass north_rotation_deg) and
 * clear_height_m (floating canopy base). Concave footprints emit multiple polygons sharing the same id (base cap +
 * front-facing edge quads) rather than an inaccurate convex hull. */
export function quickShadows(
 config:Config,obstacles:Obstacle[],sun:{altitude:number;azimuth:number},levels?:Scene['obstacle_elevations']
):QuickShadow[]{
 if(!(sun.altitude>0))return []
 // Unit vector opposite the sun in drawing coordinates (mirrors compassDir in scenery3d.ts).
 const bearing=(sun.azimuth-config.north_rotation_deg)*D
 const ux=-Math.sin(bearing),uy=-Math.cos(bearing)
 const invTan=sun.altitude>=89.999?0:1/Math.tan(sun.altitude*D)
 const roofZ=config.roof_elevation_m||0
 const out:QuickShadow[]=[]

 let levelMap:Map<string,{base_min_m:number;top_max_m:number}>|null=null
 if(levels&&levels.length){
  levelMap=new Map()
  for(let i=0;i<levels.length;i++)levelMap.set(levels[i].id,levels[i])
 }

 // Project the house itself onto the ground plane.
 if(roofZ>0){
  const roof=outerRoof(config)
  if(roof.length>=3){
   ensureScratch(roof.length)
   let n=0
   for(let i=0;i<roof.length;i++){
    const px=roof[i].x,py=roof[i].y
    if(n>0&&Math.abs(px-bx[n-1])<1e-9&&Math.abs(py-by[n-1])<1e-9)continue
    bx[n]=px;by[n]=py;n++
   }
   if(n>1&&Math.abs(bx[n-1]-bx[0])<1e-9&&Math.abs(by[n-1]-by[0])<1e-9)n--
   if(n>=3){
    const r=prepareRing(n)
    if(r.area>0)emitShadow(out,'house','ground',n,r.convex,ux,uy,0,Math.min(MAX_SHADOW_M,roofZ*invTan))
   }
  }
 }

 for(let i=0;i<obstacles.length;i++){
  const o=obstacles[i]
  const lv=levelMap?levelMap.get(o.id):undefined
  const baseZ=lv?lv.base_min_m:(o.base_elevation_m!=null?o.base_elevation_m:(o.scope==='roof'?roofZ:0))
  const topZ=lv?lv.top_max_m:baseZ+o.height_m
  const hTotal=topZ-baseZ
  if(!(hTotal>0))continue
  const rawClear=o.clear_height_m??0
  const clear=rawClear>0?Math.min(rawClear,hTotal):0
  const zLo=baseZ+clear,zHi=topZ
  if(!(zHi>zLo))continue

  const {n,convex}=loadFootprint(o)
  if(n<3)continue

  if(zHi>roofZ){
   const lenLo=zLo>roofZ?Math.min(MAX_SHADOW_M,(zLo-roofZ)*invTan):0
   const lenHi=Math.min(MAX_SHADOW_M,(zHi-roofZ)*invTan)
   emitShadow(out,o.id,'roof',n,convex,ux,uy,lenLo,lenHi)
  }
  if(zHi>0){
   const lenLo=zLo>0?Math.min(MAX_SHADOW_M,zLo*invTan):0
   const lenHi=Math.min(MAX_SHADOW_M,zHi*invTan)
   emitShadow(out,o.id,'ground',n,convex,ux,uy,lenLo,lenHi)
  }
 }
 return out
}

/** Twelve monthly sun arcs (21st of each month) for drawing a sky dome. When hours is omitted, samples
 * every half hour while the sun is above the horizon; when provided, evaluates those exact local hours. */
export function yearDots(lat:number,lon:number,hours?:number[]):{month:number;points:SunState[]}[]{
 const out:{month:number;points:SunState[]}[]=[]
 for(let month=1;month<=12;month++){
  const date=fmtDate(DOME_YEAR,month,21),points:SunState[]=[]
  if(hours){
   for(let i=0;i<hours.length;i++)points.push(sunAt({date,hour:hours[i]},lat,lon))
  }else{
   for(let k=0;k<=48;k++){
    const s=sunAt({date,hour:k*.5},lat,lon)
    if(s.up)points.push(s)
   }
  }
  out.push({month,points})
 }
 return out
}

const yearPeakCache=new Map<string,number>()

/** Relative clear-sky horizontal daily solar energy estimate (Meinel air-mass transmittance + Kasten-Young
 * air mass, no clouds or local shading). Returns an uncalibrated clear-sky integral proportional to kWh/m². */
function clearSkyDayEnergy(date:string,lat:number,lon:number):number{
 const {rise,set}=daylight(date,lat,lon),span=set-rise
 if(!(span>0))return 0
 const steps=24,dt=span/steps,doy=dayOfYear(date)
 const ecc=1+.033*Math.cos(2*Math.PI*(doy+1)/365)
 let sum=0
 for(let i=0;i<steps;i++){
  const h=rise+(i+.5)*dt,alt=solarPosition(lat,lon,date,h,7).alt
  if(alt<=0)continue
  const sinA=Math.sin(alt*D)
  const am=1/(sinA+.50572*Math.pow(alt+6.07995,-1.6364))
  sum+=Math.pow(.7,Math.pow(am,.678))*sinA
 }
 return sum*dt*ecc
}

/** Estimated clear-sky solar energy share of this date relative to the brightest day of the same year (0..1),
 * for drawing the small seasonal curve behind the timeline slider. Simple clear-sky model only (ignores clouds,
 * aerosol haze and local roof shading). */
export function sunShare(date:string,lat:number,lon:number):number{
 const [y]=parseDate(date),key=`${y}|${lat}|${lon}`
 let peak=yearPeakCache.get(key)
 if(peak===undefined){
  const total=daysInYear(y)
  peak=0
  // Sample 52 dates across the year so tropical latitudes capture both overhead zenith crossings.
  for(let i=0;i<52;i++){
   const d=fmtDate(y,1,1+Math.round(i*(total-1)/51))
   const e=clearSkyDayEnergy(d,lat,lon)
   if(e>peak)peak=e
  }
  if(yearPeakCache.size>=64)yearPeakCache.clear()
  yearPeakCache.set(key,peak)
 }
 if(!(peak>0))return 0
 return clamp01(clearSkyDayEnergy(date,lat,lon)/peak)
}
