import type {Config,Obstacle} from '../studioTypes'
import {carryConfig,carryObstacles,frameFromRing,fromEN,ringAreaEN,toEN,type LngLat} from './geo'
import {captureGround,mapApi,OFFLINE,type MapLayer,type Building,type OutlineBody} from './mapImagery'
import {outlineAnywhere} from './localOutline'
import {housesInPicture,lngLatToPct,pctToLngLat,squareFrame} from './readPlace'

export const edgeSource='Khớp theo mép mái trên ảnh vệ tinh'
/** A community centre in Hồ Chí Minh City, traced by hand on the satellite picture. */
export const sampleRing:LngLat[]=[[106.6973936,10.7777536],[106.6974663,10.7776849],[106.6973717,10.7775852],[106.6973031,10.7776526]]

export function reframeRoof(config:Config,items:Obstacle[],ring:LngLat[]){
 const {frame,polygon}=frameFromRing(ring,config.north_rotation_deg)
 const next={...carryConfig(config,frame),roof_polygon:polygon,geometry_confirmed:false,dimensions_verified:false,
  measurement_image_width_px:frame.roof_width_m*100,measurement_image_height_px:frame.roof_height_m*100}
 return {next,moved:carryObstacles(config,frame,items)}
}

export function picture(points:LngLat[]){
 const x=points.map(p=>p[0]),y=points.map(p=>p[1])
 const centre:LngLat=[(Math.min(...x)+Math.max(...x))/2,(Math.min(...y)+Math.max(...y))/2]
 const half=toEN(centre,[Math.max(...x),Math.max(...y)])
 const side=Math.min(320,Math.max(64,Math.ceil(Math.max(half.x,half.y)*3.2)))
 const f=squareFrame(centre,side)
 return {centre,side,pct:(p:LngLat)=>lngLatToPct(f,side,p),ll:(p:{x:number;y:number})=>pctToLngLat(f,side,p)}
}
async function request(layer:MapLayer,points:LngLat[],kind:'at'|'box'|'hint',plus:LngLat[]=[],minus:LngLat[]=[]){
 try{
  const {centre,side,pct,ll}=picture(points)
  const ground=await captureGround(layer,centre,side,side,0,Math.min(1200,side*10))
  const body:OutlineBody={image_data_url:ground.dataUrl,width_m:side,plus:plus.map(pct),minus:minus.map(pct)}
  if(kind==='at')body.at=pct(centre)
  if(kind==='hint')body.hint=points.map(pct)
  if(kind==='box'){const ps=points.map(pct),xs=ps.map(p=>p.x),ys=ps.map(p=>p.y)
   body.box=[{x:Math.min(...xs),y:Math.min(...ys)},{x:Math.max(...xs),y:Math.max(...ys)}]}
  const r=await outlineAnywhere(body)
  return r.ring&&r.ring.length>=3?{...r,ring:r.ring.map(ll)}:null
 }catch(e){if((e as Error)?.message===OFFLINE)throw e;return null}
}
const turn=(a:number,step:number)=>a-Math.round(a/step)*step
/** Turns nearly square corners into square ones and drops nodes that sit on a straight side. Null when nothing sensible comes out. */
export const squareRing=(ring:LngLat[]):LngLat[]|null=>square(ring,.45)??square(ring,.8)??square(ring,1.2)
function square(ring:LngLat[],slack:number):LngLat[]|null{
 const o=ring[0],P=ring.map(p=>toEN(o,p)),n=P.length,Q=Math.PI/2,D=Math.PI/180
 const keep=corners(P,slack)
 const S=keep.map((i,k)=>{const j=keep[(k+1)%keep.length],p=P[i],q=P[j];let w=0,x=0,y=0
  for(let m=i;m!==j;m=(m+1)%n){const u=P[m],v=P[(m+1)%n],l=Math.hypot(v.x-u.x,v.y-u.y);w+=l;x+=l*(u.x+v.x)/2;y+=l*(u.y+v.y)/2}
  return {a:Math.atan2(q.y-p.y,q.x-p.x),len:Math.hypot(q.x-p.x,q.y-p.y),x:w?x/w:p.x,y:w?y/w:p.y}}).filter(s=>s.len>.05)
 if(S.length<3)return null
 const cost=(t:number)=>S.reduce((v,s)=>v+s.len*Math.min(Math.abs(turn(s.a-t,Q)),20*D),0)
 let main=S.reduce((best,s)=>cost(s.a)<cost(best)-1e-9?s.a:best,S[0].a)
 const near=S.filter(s=>Math.abs(turn(s.a-main,Q))<12*D)
 main+=near.reduce((v,s)=>v+s.len*turn(s.a-main,Q),0)/near.reduce((v,s)=>v+s.len,0)
 for(const s of S){const square=turn(s.a-main,Q),slant=turn(s.a-main,Q/2)
  if(Math.abs(square)<20*D)s.a-=square;else if(Math.abs(slant)<8*D)s.a-=slant}
 const gap=(s:typeof S[0],t:typeof S[0])=>Math.abs((t.x-s.x)*Math.sin(s.a)-(t.y-s.y)*Math.cos(s.a))
 // Sides running the same way become one, then teeth and steps under .9 m go, shortest first.
 for(;;){
  const i=S.findIndex((s,i)=>{const t=S[(i+1)%S.length];return S.length>3&&Math.abs(turn(s.a-t.a,2*Math.PI))<D&&gap(s,t)<.9})
  if(i>=0){const s=S[i],j=(i+1)%S.length,t=S[j],w=s.len+t.len
   s.x=(s.x*s.len+t.x*t.len)/w;s.y=(s.y*s.len+t.y*t.len)/w;s.len=w;S.splice(j,1);continue}
  const small=S.reduce((m,s,k)=>s.len<S[m].len?k:m,0)
  if(S.length<5||S[small].len>=.9)break
  S.splice(small,1)
 }
 const out:{x:number;y:number}[]=[]
 S.forEach((s,i)=>{const t=S[(i+1)%S.length],det=Math.sin(t.a-s.a)
  if(Math.abs(det)>.17){const k=((t.x-s.x)*Math.sin(t.a)-(t.y-s.y)*Math.cos(t.a))/det;out.push({x:s.x+k*Math.cos(s.a),y:s.y+k*Math.sin(s.a)})}
  else for(const [u,e] of [[s,1],[t,-1]] as const)out.push({x:u.x+e*u.len/2*Math.cos(u.a),y:u.y+e*u.len/2*Math.sin(u.a)})})
 const was=ringAreaEN(P)
 if(out.length<3||Math.abs(ringAreaEN(out)-was)>was*.12||out.some(p=>Math.min(...P.map((a,i)=>away(p,a,P[(i+1)%n])))>1.5)||crossed(out))return null
 return out.map(p=>fromEN(o,p))
}
type XY={x:number;y:number}
/** Indices of the nodes that matter: everything else lies within `slack` metres of the line between them. */
function corners(P:XY[],slack:number){
 const n=P.length,far=(o:XY)=>P.reduce((b,p,i)=>Math.hypot(p.x-o.x,p.y-o.y)>Math.hypot(P[b].x-o.x,P[b].y-o.y)?i:b,0)
 const first=far({x:P.reduce((v,p)=>v+p.x,0)/n,y:P.reduce((v,p)=>v+p.y,0)/n}),second=far(P[first]),keep=new Set([first,second])
 const split=(i:number,j:number)=>{let top=slack,at=-1
  for(let m=(i+1)%n;m!==j;m=(m+1)%n){const d=away(P[m],P[i],P[j]);if(d>top){top=d;at=m}}
  if(at>=0){keep.add(at);split(i,at);split(at,j)}}
 if(first!==second){split(first,second);split(second,first)}
 return [...keep].sort((a,b)=>a-b)
}
function away(p:XY,a:XY,b:XY){const dx=b.x-a.x,dy=b.y-a.y,k=Math.max(0,Math.min(1,((p.x-a.x)*dx+(p.y-a.y)*dy)/(dx*dx+dy*dy||1)));return Math.hypot(p.x-a.x-k*dx,p.y-a.y-k*dy)}
function crossed(r:XY[]){const side=(a:XY,b:XY,c:XY)=>Math.sign((b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x)),n=r.length
 for(let i=0;i<n;i++)for(let j=i+2;j<n;j++){if(!i&&j===n-1)continue
  const a=r[i],b=r[i+1],c=r[j],d=r[(j+1)%n];if(side(a,b,c)!==side(a,b,d)&&side(c,d,a)!==side(c,d,b))return true}
 return false}
export const outlineAt=(layer:MapLayer,p:LngLat,plus:LngLat[]=[],minus:LngLat[]=[])=>request(layer,[p],'at',plus,minus)
export const outlineBox=(layer:MapLayer,box:LngLat[])=>request(layer,box,'box')
export const snapRing=(layer:MapLayer,ring:LngLat[],plus:LngLat[]=[],minus:LngLat[]=[])=>request(layer,ring,'hint',plus,minus)

export async function snapBuildings(layer:MapLayer,at:LngLat,list:Building[]){
 try{
  const side=112,f=squareFrame(at,side),houses=housesInPicture(f,side,list).slice(0,24)
  if(!houses.length)return null
  const ground=await captureGround(layer,at,side,side,0,side*10)
  const results=await mapApi.outlines({image_data_url:ground.dataUrl,width_m:side,houses})
  const rings=new Map<string,LngLat[]>()
  for(const r of results)if(r.ring&&r.source==='sam')rings.set(r.id,r.ring.map(p=>pctToLngLat(f,side,p)))
  return rings.size?rings:null
 }catch{return null}
}
