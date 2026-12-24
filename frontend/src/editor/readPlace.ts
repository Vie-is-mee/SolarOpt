// Turns one reading of the satellite picture (our own network, server side) into drawing objects.
// Everything it adds is a proposal: unconfirmed, with heights marked as estimates.
import {polygonObstacle} from '../editorGeometry'
import type {Config,Obstacle,Point,RoofFace} from '../studioTypes'
import type {FrameRef,LngLat} from './geo'
import {centreOf,enToFrame,frameToEN,fromEN,lngLatToFrame,toEN} from './geo'
import type {Building} from './mapImagery'

export type Reading={
 faces:{polygon:Point[];tilt_deg:number;downhill_deg:number;height_above_eave_m:number}[]
 objects:{x_pct:number;y_pct:number;width_pct:number;depth_pct:number;rotation_deg:number;height_m:number;confidence:number}[]
 trees:{x_pct:number;y_pct:number;crown_diameter_m:number;height_m:number}[]
 houses:{id:string|null;ring:Point[];height_m:number;seen:number}[]
 outline:Point[]|null;roof_height_m:number|null;roof_seen:number|null;shift_m:{right:number;down:number};notes:string[]}
export type ReadBody={image_data_url:string;width_m:number;roof?:Point[];houses?:{id:string;ring:Point[]}[];at?:Point}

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
 return r.faces.map((v,i)=>({id:crypto.randomUUID(),label:`Mặt mái ${i+1}`,elevation_m:round(eave+v.height_above_eave_m,100),tilt_deg:Math.min(60,v.tilt_deg),azimuth_deg:round(((v.downhill_deg+f.north_rotation_deg)%360+360)%360,10),installable:true,
  polygon:v.polygon.map(at).map(p=>({x:clamp(p.x,f.roof_width_m),y:clamp(p.y,f.roof_height_m)}))}))}

const guess={source:'manual' as const,confirmed:false,height_assumed:true}
export function readObjects(r:Reading,f:FrameRef,side:number):Obstacle[]{const at=fromPct(f,side)
 return r.objects.map((o,i)=>{const w=round(o.width_pct/100*side,100),d=round(o.depth_pct/100*side,100),c=at({x:o.x_pct+o.width_pct/2,y:o.y_pct+o.depth_pct/2})
  return {id:crypto.randomUUID(),label:`Vật trên mái ${i+1}`,x:round(c.x-w/2),y:round(c.y-d/2),width_m:w,depth_m:d,height_m:o.height_m,rotation_deg:o.rotation_deg,scope:'roof' as const,shape:'rect' as const,confidence:o.confidence,...guess}})
  .filter(o=>o.x+o.width_m/2>0&&o.y+o.depth_m/2>0&&o.x+o.width_m/2<f.roof_width_m&&o.y+o.depth_m/2<f.roof_height_m)}
export function readTrees(r:Reading,f:FrameRef,side:number):Obstacle[]{const at=fromPct(f,side)
 return r.trees.map(t=>{const d=t.crown_diameter_m,c=at({x:t.x_pct,y:t.y_pct});return {id:crypto.randomUUID(),label:'Cây xanh',kind:'tree_round',x:round(c.x-d/2),y:round(c.y-d/2),width_m:d,depth_m:d,height_m:t.height_m,scope:'neighbor' as const,shape:'ellipse' as const,confidence:.6,...guess}})}
export function readHouses(r:Reading,f:FrameRef,side:number,known:Building[]):Obstacle[]{const at=fromPct(f,side)
 return r.houses.filter(h=>h.seen>.35).map(h=>{const b=known.find(k=>k.id===h.id),height=b?.height_m??h.height_m
  return {id:crypto.randomUUID(),label:(b?.name||'Nhà bên cạnh').slice(0,60),height_m:height,floors:Math.max(1,Math.round(height/3.3)),scope:'neighbor' as const,confidence:round(h.seen,100),...guess,height_assumed:b?.height_m==null,...polygonObstacle(h.ring.map(at))} as Obstacle})}

/** Free ground between an object and the frame of the roof, metres. */
export const gapTo=(f:Pick<Config,'roof_width_m'|'roof_height_m'>,o:Obstacle)=>{const cx=o.x+o.width_m/2,cy=o.y+o.depth_m/2,dx=Math.max(0,-cx,cx-f.roof_width_m),dy=Math.max(0,-cy,cy-f.roof_height_m);return Math.hypot(dx,dy)-Math.min(o.width_m,o.depth_m)/2}
/** What matters for shade: tall and near first. */
export const nearest=(f:FrameRef,list:Obstacle[],within:number,most:number)=>list.filter(o=>gapTo(f,o)<within).sort((a,b)=>b.height_m-gapTo(f,b)*.5-a.height_m+gapTo(f,a)*.5).slice(0,most)
