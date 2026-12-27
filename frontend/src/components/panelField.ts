import * as THREE from 'three'
import type {PlacedPanel,Sun} from '../studioTypes'
import {panelCorners} from '../layoutMeasurements'

const D=Math.PI/180
export type Seat={p:PlacedPanel;face:string;roof:(x:number,y:number)=>number;mount?:string|null;tilt?:number;az?:number}
type Light=Pick<Sun,'azimuth_deg'|'altitude_deg'>
const axis=(a:number)=>[Math.sin(a*D),Math.cos(a*D)]

/** Keep the plan footprint, including skew on a slope. Only trackers shorten in plan. */
export function panelPose({p,roof,mount,tilt=15,az=180}:Seat,rot:number,sun?:Light,max=55){
 const cx=p.x+p.width_m/2,cy=p.y+p.height_m/2,base=roof(cx,cy)
 const offsets=panelCorners(p).map(v=>[v.x-cx,v.y-cy])
 const tracker=mount==='tracker',rack=mount==='tilted_rack',flush=!tracker&&!rack
 const [u,v]=axis((tracker?90:az)-rot)
 const angle=tracker?(sun&&sun.altitude_deg>0?Math.min(max*D,Math.max(-max*D,Math.atan(Math.tan((90-sun.altitude_deg)*D)*Math.sin((sun.azimuth_deg-180)*D)))):0):tilt*D
 const lift=tracker?1.1:.3+Math.max(...offsets.map(([x,y])=>(x*u+y*v)*Math.tan(angle)))
 const pts=offsets.map(([dx,dy])=>{
  const d=dx*u+dy*v,k=tracker?d*(1-Math.cos(angle)):0,x=cx+dx-u*k,y=cy+dy-v*k
  return new THREE.Vector3(x,flush?roof(x,y)+.005:base+lift+(tracker?d*Math.sin(angle):-d*Math.tan(angle)),-y)
 })
 const x=pts[1].clone().sub(pts[0]),y=pts[3].clone().sub(pts[0]),w=x.length(),h=y.length()
 x.normalize();y.normalize()
 const n=x.clone().cross(y).normalize(),centre=pts[0].clone().lerp(pts[2],.5)
 if(flush)centre.addScaledVector(n,.12)
 const at=(a:number,b:number,z:number)=>centre.clone().addScaledVector(x,a).addScaledVector(y,b).addScaledVector(n,z)
 const matrix=(a:number,b:number,z:number,width:number,height:number,depth:number,turn=false)=>
  new THREE.Matrix4().makeBasis(turn?y:x,turn?x.clone().negate():y,n).scale(new THREE.Vector3(turn?height:width,turn?width:height,depth)).setPosition(at(a,b,z))
 const corners=[at(-w/2,-h/2,0),at(w/2,-h/2,0),at(w/2,h/2,0),at(-w/2,h/2,0)] as const
 return {w,h,x,y,n,at,matrix,corners,flush,glass:matrix(0,0,-.0015,w-.022,h-.022,1,w>h)}
}

/** Sort along each module's local X. Never span a missing module or join independent pivots. */
export function panelRows(seats:Seat[],gap:number){
 const bins=new Map<string,{i:number;start:number;end:number}[]>(),rows:number[][]=[]
 seats.forEach(({p,face,mount},i)=>{
  if(mount==='tracker'){rows.push([i]);return}
  const a=(p.rotation_deg||0)*D,c=Math.cos(a),s=Math.sin(a),x=p.x+p.width_m/2,y=p.y+p.height_m/2,t=x*c+y*s
  const key=JSON.stringify([face,mount,a,p.height_m,Math.round((y*c-x*s)*1000)])
  let bin=bins.get(key);if(!bin)bins.set(key,bin=[])
  bin.push({i,start:t-p.width_m/2,end:t+p.width_m/2})
 })
 for(const bin of bins.values()){
  let row:number[]=[],last=-Infinity
  for(const {i,start,end} of bin.sort((a,b)=>a.start-b.start)){
   if(start-last>Math.max(.06,gap)+.002||start<last-.002)rows.push(row=[])
   row.push(i);last=end
  }
 }
 return rows
}

/** Endpoints include the exposed rail beyond the two outer clamps. */
export function railEnds(first:ReturnType<typeof panelPose>,last:ReturnType<typeof panelPose>,side:number){
 return [first.at(-first.w/2-.06,side*first.h*.28,-.05),last.at(last.w/2+.06,side*last.h*.28,-.05)] as const
}
