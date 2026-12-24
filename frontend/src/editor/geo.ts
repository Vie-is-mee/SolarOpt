// Map geometry: the roof drawing (metres, +Y pointing to compass azimuth north_rotation_deg) tied to the earth.
// The centre of the drawing frame is the project's latitude/longitude; nothing else has to be stored.
import type {Config,Obstacle,PlacedPanel,Point} from '../studioTypes'

export type LngLat=[number,number]
export type FrameRef=Pick<Config,'latitude'|'longitude'|'north_rotation_deg'|'roof_width_m'|'roof_height_m'>
const D=Math.PI/180
const norm360=(a:number)=>((a%360)+360)%360
const r3=(v:number)=>Math.round(v*1000)/1000,r7=(v:number)=>Math.round(v*1e7)/1e7

/** Metres per degree on the WGS84 ellipsoid (a sphere is 0,7 % off north-south in Việt Nam). */
export function metresPerDegree(lat:number){const p=lat*D
 return {lon:111412.84*Math.cos(p)-93.5*Math.cos(3*p)+.118*Math.cos(5*p),lat:111132.954-559.822*Math.cos(2*p)+1.175*Math.cos(4*p)}}
/** East/north metres from an origin. */
export function toEN(origin:LngLat,p:LngLat):Point{const m=metresPerDegree(origin[1]);return {x:(p[0]-origin[0])*m.lon,y:(p[1]-origin[1])*m.lat}}
export function fromEN(origin:LngLat,p:Point):LngLat{const m=metresPerDegree(origin[1]);return [origin[0]+p.x/m.lon,origin[1]+p.y/m.lat]}

/** Drawing metres → east/north metres from the frame centre, and back. */
export function frameToEN(f:FrameRef,p:Point):Point{const a=f.north_rotation_deg*D,x=p.x-f.roof_width_m/2,y=p.y-f.roof_height_m/2
 return {x:x*Math.cos(a)+y*Math.sin(a),y:-x*Math.sin(a)+y*Math.cos(a)}}
export function enToFrame(f:FrameRef,p:Point):Point{const a=f.north_rotation_deg*D
 return {x:p.x*Math.cos(a)-p.y*Math.sin(a)+f.roof_width_m/2,y:p.x*Math.sin(a)+p.y*Math.cos(a)+f.roof_height_m/2}}
export const centreOf=(f:FrameRef):LngLat=>[f.longitude,f.latitude]
export const frameToLngLat=(f:FrameRef,p:Point):LngLat=>fromEN(centreOf(f),frameToEN(f,p))
export const lngLatToFrame=(f:FrameRef,p:LngLat):Point=>enToFrame(f,toEN(centreOf(f),p))

export const sameFrame=(a:FrameRef,b:FrameRef)=>a.latitude===b.latitude&&a.longitude===b.longitude&&a.north_rotation_deg===b.north_rotation_deg&&a.roof_width_m===b.roof_width_m&&a.roof_height_m===b.roof_height_m
/** Moves drawing coordinates from one frame to another so every point keeps its place on the ground. */
export function carryPoint(from:FrameRef,to:FrameRef){return (p:Point):Point=>{const q=lngLatToFrame(to,frameToLngLat(from,p));return {x:r3(q.x),y:r3(q.y)}}}
const turned=(deg:number|undefined,delta:number)=>{const a=(((deg||0)+delta+180)%360+360)%360-180;return Math.round(a*100)/100||0}
export function carryObstacles(from:FrameRef,to:FrameRef,list:Obstacle[]):Obstacle[]{if(sameFrame(from,to))return list
 // Turning the frame clockwise turns everything drawn in it counter-clockwise, and the other way round.
 const at=carryPoint(from,to),delta=to.north_rotation_deg-from.north_rotation_deg
 return list.map(o=>{const c=at({x:o.x+o.width_m/2,y:o.y+o.depth_m/2});return {...o,x:r3(c.x-o.width_m/2),y:r3(c.y-o.depth_m/2),rotation_deg:turned(o.rotation_deg,delta)}})}
export function carryPanels(from:FrameRef,to:FrameRef,list:PlacedPanel[]):PlacedPanel[]{if(sameFrame(from,to))return list
 const at=carryPoint(from,to),delta=to.north_rotation_deg-from.north_rotation_deg
 return list.map(p=>{const c=at({x:p.x+p.width_m/2,y:p.y+p.height_m/2});return {...p,x:r3(c.x-p.width_m/2),y:r3(c.y-p.height_m/2),rotation_deg:turned(p.rotation_deg,delta)}})}
/** The same roof written in another frame (used to compare an old layout with the edited roof). */
export function carryConfig(from:Config,to:FrameRef):Config{if(sameFrame(from,to))return from
 const at=carryPoint(from,to)
 return {...from,latitude:to.latitude,longitude:to.longitude,north_rotation_deg:to.north_rotation_deg,roof_width_m:to.roof_width_m,roof_height_m:to.roof_height_m,roof_polygon:from.roof_polygon.map(at),roof_faces:(from.roof_faces||[]).map(f=>({...f,polygon:f.polygon.map(at)})),roof_openings:(from.roof_openings||[]).map(h=>h.map(at))}}

const areaOf=(ring:Point[])=>ring.reduce((s,p,i)=>{const q=ring[(i+1)%ring.length];return s+p.x*q.y-q.x*p.y},0)/2
export const ringAreaEN=(ring:Point[])=>Math.abs(areaOf(ring))
/** Direction of the house: rotation (−45…45°) whose bounding box around the ring is smallest. */
export function houseAngle(ring:Point[]):number{let best=0,least=Infinity
 for(let i=0;i<ring.length;i++){const a=ring[i],b=ring[(i+1)%ring.length],len=Math.hypot(b.x-a.x,b.y-a.y);if(len<.3)continue
  // Azimuth of the edge, folded to the nearest quarter turn: walls meet at right angles.
  let az=Math.atan2(b.x-a.x,b.y-a.y)/D;az=((az+45)%90+90)%90-45
  const c=Math.cos(az*D),s=Math.sin(az*D),xs=ring.map(p=>p.x*c-p.y*s),ys=ring.map(p=>p.x*s+p.y*c),area=(Math.max(...xs)-Math.min(...xs))*(Math.max(...ys)-Math.min(...ys))
  if(area<least-1e-6){least=area;best=az}}
 return Math.round(best*10)/10}

/** Frame that fits a ring drawn on the map, aligned with the house, and the ring inside it. */
export function frameFromRing(ring:LngLat[],angle?:number):{frame:FrameRef;polygon:Point[]}{
 const origin=ring[0],en=ring.map(p=>toEN(origin,p)),rot=angle??houseAngle(en),a=rot*D
 const local=en.map(p=>({x:p.x*Math.cos(a)-p.y*Math.sin(a),y:p.x*Math.sin(a)+p.y*Math.cos(a)}))
 const x0=Math.min(...local.map(p=>p.x)),x1=Math.max(...local.map(p=>p.x)),y0=Math.min(...local.map(p=>p.y)),y1=Math.max(...local.map(p=>p.y))
 const w=Math.max(.5,r3(x1-x0)),h=Math.max(.5,r3(y1-y0)),cx=(x0+x1)/2,cy=(y0+y1)/2
 const centre=fromEN(origin,{x:cx*Math.cos(a)+cy*Math.sin(a),y:-cx*Math.sin(a)+cy*Math.cos(a)})
 const frame={longitude:r7(centre[0]),latitude:r7(centre[1]),north_rotation_deg:norm360(rot),roof_width_m:w,roof_height_m:h}
 return {frame,polygon:local.map(p=>({x:clamp(r3(p.x-x0),0,w),y:clamp(r3(p.y-y0),0,h)}))}}
const clamp=(v:number,a:number,b:number)=>Math.max(a,Math.min(b,v))
export const outsideFrame=(f:FrameRef,ring:Point[])=>ring.some(p=>p.x<-.0005||p.y<-.0005||p.x>f.roof_width_m+.0005||p.y>f.roof_height_m+.0005)

/** Coordinates the way people paste them: "10.80, 106.73", "10,80 106,73", 10°48'14"N 106°44'10"E or a Google Maps link. */
export function parseLocation(text:string):{latitude:number;longitude:number}|null{
 const t=text.trim();if(!t)return null
 const ok=(lat:number,lon:number)=>Number.isFinite(lat)&&Number.isFinite(lon)&&Math.abs(lat)<=89&&Math.abs(lon)<=180?{latitude:lat,longitude:lon}:null
 if(/^https?:/i.test(t)){let u=t;try{u=decodeURIComponent(t)}catch{}
  const m=u.match(/!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)/)||u.match(/[?&](?:q|ll|query|center|destination)=(?:loc:)?(-?\d+\.\d+),\s*\+?(-?\d+\.\d+)/)||u.match(/@(-?\d+\.\d+),(-?\d+\.\d+)/)||u.match(/\/(-?\d+\.\d+),\+?(-?\d+\.\d+)/)
  return m?ok(Number(m[1]),Number(m[2])):null}
 const dms=[...t.matchAll(/(\d+(?:[.,]\d+)?)\s*°\s*(?:(\d+(?:[.,]\d+)?)\s*['’′]\s*)?(?:(\d+(?:[.,]\d+)?)\s*(?:["”″]|''))?\s*([NSEWBĐTnsewbđt])?/g)]
 if(dms.length===2){const v=dms.map(m=>{const n=(s?:string)=>s?Number(s.replace(',','.')):0,deg=n(m[1])+n(m[2])/60+n(m[3])/3600,h=(m[4]||'').toUpperCase();return {deg:h==='S'||h==='W'||h==='T'?-deg:deg,lon:['E','W','Đ','T'].includes(h)}})
  const [a,b]=v[0].lon?[v[1],v[0]]:v;return ok(a.deg,b.deg)}
 let m=t.match(/^\(?\s*(-?\d{1,3}(?:\.\d+)?)\s*°?\s*[,; ]\s*(-?\d{1,3}(?:\.\d+)?)\s*°?\s*\)?$/)||t.match(/^\(?\s*(-?\d{1,3}(?:,\d+)?)\s*[;\s]\s*(-?\d{1,3}(?:,\d+)?)\s*\)?$/)
 if(!m)return null
 const [a,b]=[m[1],m[2]].map(s=>Number(s.replace(',','.')))
 // Longitude first (as GIS tools copy it) is unmistakable in Việt Nam: no latitude is above 90.
 return Math.abs(a)>89&&Math.abs(b)<=89?ok(b,a):ok(a,b)}

/** Web-Mercator pixel of a point at a zoom level (256 px tiles). */
export function tilePixel([lon,lat]:LngLat,z:number):Point{const n=256*2**z;return {x:(lon+180)/360*n,y:(1-Math.asinh(Math.tan(lat*D))/Math.PI)/2*n}}
export const metresPerPixel=(lat:number,z:number)=>metresPerDegree(lat).lon*360/(256*2**z)
export function ringContains(ring:LngLat[],p:LngLat){let c=false;for(let i=0,j=ring.length-1;i<ring.length;j=i++){const a=ring[i],b=ring[j];if((a[1]>p[1])!==(b[1]>p[1])&&p[0]<(b[0]-a[0])*(p[1]-a[1])/(b[1]-a[1])+a[0])c=!c}return c}

/** 2-D affine from drawing metres to screen pixels, measured from where the map puts three points. */
export type Affine={a:number;b:number;c:number;d:number;e:number;f:number}
export function affineFrom(o:Point,x:Point,y:Point,span:number):Affine{return {a:(x.x-o.x)/span,b:(x.y-o.y)/span,c:(y.x-o.x)/span,d:(y.y-o.y)/span,e:o.x,f:o.y}}
export const apply=(m:Affine,p:Point):Point=>({x:m.a*p.x+m.c*p.y+m.e,y:m.b*p.x+m.d*p.y+m.f})
export function invert(m:Affine,p:Point):Point{const det=m.a*m.d-m.b*m.c||1e-9,x=p.x-m.e,y=p.y-m.f;return {x:(m.d*x-m.c*y)/det,y:(m.a*y-m.b*x)/det}}
/** Screen pixels per metre. */
export const scaleOf=(m:Affine)=>Math.sqrt(Math.abs(m.a*m.d-m.b*m.c))
