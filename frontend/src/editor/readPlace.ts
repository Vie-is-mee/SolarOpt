// Turns one reading of the satellite picture (our own network, server side) into drawing objects.
// Everything it adds is a proposal: unconfirmed, with heights marked as estimates.
import {PRESETS} from '../assets'
import {polygonObstacle} from '../editorGeometry'
import type {Config,Obstacle,Point,RoofFace} from '../studioTypes'
import type {FrameRef,LngLat} from './geo'
import {centreOf,enToFrame,frameToEN,fromEN,lngLatToFrame,toEN} from './geo'
import type {Building} from './mapImagery'

export type RoofKind={id:string;label:string;sure:boolean;alternatives?:string[]}
export type RoofFitKind='flat'|'shed'|'gable'|'hip'|'l_or_t'|'thai'|'sawtooth'|'vault'|'pyramid'
export type RoofFitOptions={kind:RoofFitKind;ridge_deg?:number;tilt_deg?:number;params?:{count?:number;ends?:'hip'|'gable'};lines?:Point[][]}
export type FittedFace={polygon:Point[];tilt_deg:number;downhill_deg:number;height_above_eave_m:number;tilt_from:'assumed'|'measured';plane:number[]}
export async function fitRoof(outline:Point[],options:RoofFitOptions):Promise<{faces:FittedFace[];lines?:Point[][];tilt_from:'assumed'|'measured';notes:string[]}>{
 const response=await fetch((import.meta.env?.VITE_API_BASE||'')+'/api/map/roof-fit',{method:'POST',credentials:'include',headers:{'Content-Type':'application/json','X-SolarOpt-Request':'1'},body:JSON.stringify({outline,...options})})
 const result=await response.json();if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'Chưa dựng được dạng mái này.');return result
}
export type Reading={
 roof_kind?:RoofKind|null
 faces:{polygon:Point[];tilt_deg:number;downhill_deg:number;height_above_eave_m:number}[]
 objects:{x_pct:number;y_pct:number;width_pct:number;depth_pct:number;rotation_deg:number;height_m:number|null;confidence:number;kind?:string;kind_sure?:boolean;kind_margin?:number;polygon?:Point[];height_from?:string;observation?:string;decision_score?:number;label?:string;shape?:'rect'|'ellipse'|'polygon';height_assumed?:boolean}[]
 trees:{x_pct:number;y_pct:number;crown_diameter_m:number;height_m:number}[]
 houses:{id:string|null;ring:Point[];height_m:number;seen:number}[]
 outline:Point[]|null;/** How clearly the picture shows each side of the outline, 0…1. */outline_edges?:number[];roof_height_m:number|null;roof_seen:number|null;shift_m:{right:number;down:number};notes:string[]}
export type ReadBody={image_data_url:string;width_m:number;roof?:Point[];houses?:{id:string;ring:Point[]}[];at?:Point}

/** Sides an engineer should look at: the picture shows no clear edge there. */
export const unsureSides=(ring:LngLat[],edges?:number[]):[LngLat,LngLat][]=>edges?.length===ring.length?ring.flatMap((a,i)=>edges[i]<.4?[[a,ring[(i+1)%ring.length]] as [LngLat,LngLat]]:[]):[]
const cross=(a:Point,b:Point,p:Point)=>(b.x-a.x)*(p.y-a.y)-(b.y-a.y)*(p.x-a.x)
const size=(r:Point[])=>Math.abs(r.reduce((s,p,i)=>{const q=r[(i+1)%r.length];return s+p.x*q.y-q.x*p.y},0)/2)
function hull(points:Point[]){const ps=[...points].sort((a,b)=>a.x-b.x||a.y-b.y),half=(list:Point[])=>{const h:Point[]=[];for(const p of list){while(h.length>1&&cross(h[h.length-2],h[h.length-1],p)<=0)h.pop();h.push(p)}return h.slice(0,-1)};return [...half(ps),...half(ps.reverse())]}
/** A neighbour never stands on the roof being designed: it would throw a shadow that is not there. The outline is cut
 *  along the one roof side that keeps most of it; null when little is left. Any unit, both rings in the same one. */
export function besideRoof(ring:Point[],roof:Point[]):Point[]|null{
 const h=hull(roof),all=size(ring);if(h.length<3||!all)return ring
 let best:Point[]=[],most=-1
 for(let i=0;i<h.length;i++){const a=h[i],b=h[(i+1)%h.length],cut:Point[]=[]
  ring.forEach((p,k)=>{const q=ring[(k+1)%ring.length],u=cross(a,b,p),v=cross(a,b,q);if(u<=0)cut.push(p);if(u<0&&v>0||u>0&&v<0){const t=u/(u-v);cut.push({x:p.x+(q.x-p.x)*t,y:p.y+(q.y-p.y)*t})}})
  const left=cut.length>2?size(cut):0;if(left>most){most=left;best=cut}}
 return most<all*.3?null:most>all*.999?ring:best}
/** Tall crowns do not sit on short trunks: a reading below half the crown width is raised, which is the safe side for shade. */
export const treeTop=(crown:number,read:number)=>Math.max(read,Math.min(18,crown*.55))

const round=(v:number,k=1000)=>Math.round(v*k)/k
/** Side of the square picture: the roof with enough ground around it for whatever can shade it. */
export const pictureSide=(f:FrameRef)=>Math.min(220,Math.max(96,Math.ceil(Math.max(f.roof_width_m,f.roof_height_m)+60)))

/** Drawing metres ↔ percent of a square picture centred on the frame and turned with it (origin top left). */
export const toPct=(f:FrameRef,side:number)=>(p:Point):Point=>({x:round(((p.x-f.roof_width_m/2)/side+.5)*100,1e4),y:round((.5-(p.y-f.roof_height_m/2)/side)*100,1e4)})
export const fromPct=(f:FrameRef,side:number)=>(p:Point):Point=>({x:round((p.x/100-.5)*side+f.roof_width_m/2),y:round((.5-p.y/100)*side+f.roof_height_m/2)})

/** Mapped outlines that lie wholly inside the picture. */
export function housesInPicture(f:FrameRef,side:number,list:Building[]){const pct=toPct(f,side)
 return list.map(b=>({id:b.id,ring:b.ring.map(p=>pct(lngLatToFrame(f,p)))})).filter(h=>h.id.length<=60&&h.ring.length>=3&&h.ring.length<=200&&h.ring.every(p=>p.x>=0&&p.x<=100&&p.y>=0&&p.y<=100)).slice(0,120)}

/** A square frame looking straight north, for places that have no roof yet. */
export const squareFrame=(at:LngLat,side:number):FrameRef=>({longitude:at[0],latitude:at[1],north_rotation_deg:0,roof_width_m:side,roof_height_m:side})
export const pctToLngLat=(f:FrameRef,side:number,p:Point):LngLat=>fromEN(centreOf(f),frameToEN(f,fromPct(f,side)(p)))
export const lngLatToPct=(f:FrameRef,side:number,p:LngLat):Point=>toPct(f,side)(enToFrame(f,toEN(centreOf(f),p)))

export function readFaces(r:Reading,f:FrameRef,side:number,eave:number):RoofFace[]{const at=fromPct(f,side),clamp=(v:number,m:number)=>round(Math.max(0,Math.min(m,v)))
 return r.faces.map((v,i)=>({id:'detected:'+crypto.randomUUID(),label:`Mặt mái ${i+1}`,elevation_m:round(eave+v.height_above_eave_m,100),tilt_deg:Math.min(60,v.tilt_deg),azimuth_deg:round(((v.downhill_deg+f.north_rotation_deg)%360+360)%360,10),installable:true,
  polygon:v.polygon.map(at).map(p=>({x:clamp(p.x,f.roof_width_m),y:clamp(p.y,f.roof_height_m)}))}))}

const guess={source:'manual' as const,confirmed:false,height_assumed:true}
export function readObjects(r:Reading,f:FrameRef,side:number):Obstacle[]{const at=fromPct(f,side)
 return r.objects.map((o,i)=>{const w=round(o.width_pct/100*side,100),d=round(o.depth_pct/100*side,100),c=at({x:o.x_pct+o.width_pct/2,y:o.y_pct+o.depth_pct/2})
  return {id:crypto.randomUUID(),label:o.label||PRESETS.find(p=>p.kind===o.kind)?.label||`Vật trên mái ${i+1}`,kind:o.kind_sure===false?null:PRESETS.some(p=>p.group==='roof'&&p.kind===o.kind)?o.kind:null,x:round(c.x-w/2),y:round(c.y-d/2),width_m:w,depth_m:d,height_m:o.height_m??0,rotation_deg:o.rotation_deg,scope:'roof' as const,shape:o.shape==='ellipse'?'ellipse' as const:'rect' as const,confidence:o.confidence,...guess,height_assumed:o.height_assumed??true,...(o.shape==='polygon'&&o.polygon&&o.polygon.length>=3?polygonObstacle(o.polygon.map(at)):{})}})
  .filter(o=>o.x+o.width_m/2>0&&o.y+o.depth_m/2>0&&o.x+o.width_m/2<f.roof_width_m&&o.y+o.depth_m/2<f.roof_height_m)}
export function readTrees(r:Reading,f:FrameRef,side:number):Obstacle[]{const at=fromPct(f,side)
 return r.trees.map(t=>{const d=t.crown_diameter_m,c=at({x:t.x_pct,y:t.y_pct});return {id:crypto.randomUUID(),label:'Cây xanh',kind:'tree_round',x:round(c.x-d/2),y:round(c.y-d/2),width_m:d,depth_m:d,height_m:round(treeTop(d,t.height_m),10),scope:'neighbor' as const,shape:'ellipse' as const,confidence:.6,...guess}})}
export function readHouses(r:Reading,f:FrameRef,side:number,known:Building[]):Obstacle[]{const at=fromPct(f,side)
 return r.houses.filter(h=>h.seen>.35).map(h=>{const b=known.find(k=>k.id===h.id),height=b?.height_m??h.height_m
  return {id:crypto.randomUUID(),label:(b?.name||'Nhà bên cạnh').slice(0,60),height_m:height,floors:Math.max(1,Math.round(height/3.3)),scope:'neighbor' as const,confidence:round(h.seen,100),...guess,height_assumed:b?.height_m==null,...polygonObstacle(h.ring.map(at))} as Obstacle})}

/** Free ground between an object and the frame of the roof, metres. */
export const gapTo=(f:Pick<Config,'roof_width_m'|'roof_height_m'>,o:Obstacle)=>{const cx=o.x+o.width_m/2,cy=o.y+o.depth_m/2,dx=Math.max(0,-cx,cx-f.roof_width_m),dy=Math.max(0,-cy,cy-f.roof_height_m);return Math.hypot(dx,dy)-Math.min(o.width_m,o.depth_m)/2}
/** What matters for shade: tall and near first. */
export const nearest=(f:FrameRef,list:Obstacle[],within:number,most:number)=>list.filter(o=>gapTo(f,o)<within).sort((a,b)=>b.height_m-gapTo(f,b)*.5-a.height_m+gapTo(f,a)*.5).slice(0,most)
