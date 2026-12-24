// Empty places where one more panel would fit next to the layout, so panels are added by clicking a ghost.
import type {Config,Design,Obstacle,PlacedPanel,Point,Scene} from '../studioTypes'
import {panelCorners} from '../layoutMeasurements'
import {footprint} from '../editorGeometry'

export type Slot=Pick<PlacedPanel,'x'|'y'|'width_m'|'height_m'|'rotation_deg'|'face_id'>
const D=Math.PI/180
/** Rounding slack. The server refuses gaps even a millimetre short, so slots are stepped a hair wider than the gap. */
const TOUCH=5e-5,STEP=1e-4
const inside=(ring:number[][],p:Point)=>{let c=false;for(let i=0,j=ring.length-1;i<ring.length;j=i++){const [xi,yi]=ring[i],[xj,yj]=ring[j];if((yi>p.y)!==(yj>p.y)&&p.x<(xj-xi)*(p.y-yi)/(yj-yi)+xi)c=!c}return c}
/** Convex polygons apart by at least `gap` along some edge normal (separating axis). */
export function apart(a:Point[],b:Point[],gap:number){
 for(const ring of [a,b])for(let i=0;i<ring.length;i++){const p=ring[i],q=ring[(i+1)%ring.length],len=Math.hypot(q.x-p.x,q.y-p.y);if(len<1e-9)continue
  const nx=(q.y-p.y)/len,ny=-(q.x-p.x)/len,on=(r:Point[])=>r.map(v=>v.x*nx+v.y*ny),A=on(a),B=on(b)
  if(Math.min(...B)-Math.max(...A)>=gap-TOUCH||Math.min(...A)-Math.max(...B)>=gap-TOUCH)return true}
 return false}
export function ghostSlots(design:Design|null,scene:Scene|null,config:Config,obstacles:Obstacle[],limit=160):Slot[]{
 if(!design?.panels.length||!scene?.usable_polygons.length)return []
 const gap=Math.max(.02,config.panel_gap_m||.02),taken=design.panels.map(p=>panelCorners(p) as Point[]),blocks=obstacles.filter(o=>o.scope==='roof'&&!o.top_installable).map(footprint)
 const out:Slot[]=[],seen=new Set<string>(),queue:Slot[]=[...design.panels]
 for(let i=0;i<queue.length&&i<4000&&out.length<limit;i++){const p=queue[i],a=(p.rotation_deg||0)*D,ux={x:Math.cos(a),y:Math.sin(a)},uy={x:-Math.sin(a),y:Math.cos(a)}
  for(const [sx,sy] of [[1,0],[-1,0],[0,1],[0,-1]]){const dx=sx*(p.width_m+gap+STEP),dy=sy*(p.height_m+gap+STEP)
   const s:Slot={x:Math.round((p.x+ux.x*dx+uy.x*dy)*1e5)/1e5,y:Math.round((p.y+ux.y*dx+uy.y*dy)*1e5)/1e5,width_m:p.width_m,height_m:p.height_m,rotation_deg:p.rotation_deg||0,face_id:p.face_id}
   const key=`${Math.round(s.x*5)},${Math.round(s.y*5)},${Math.round(s.rotation_deg!)}`;if(seen.has(key))continue;seen.add(key)
   const c=panelCorners(s as PlacedPanel) as Point[]
   // Checked just inside the corners: a module flush with the setback line is allowed.
   const cx=(c[0].x+c[2].x)/2,cy=(c[0].y+c[2].y)/2,near=c.map(q=>({x:q.x+(cx-q.x)*.01,y:q.y+(cy-q.y)*.01}))
   if(!scene.usable_polygons.some(r=>near.every(q=>inside(r,q))))continue
   if(blocks.some(b=>!apart(c,hull(b),config.obstacle_clearance_m||0)))continue
   if(taken.some(t=>!apart(c,t,gap)))continue
   out.push(s);taken.push(c);queue.push(s)}}
 return out}
/** Convex hull, so the separating-axis test stays valid for drawn (possibly concave) objects. */
function hull(points:Point[]){const p=[...points].sort((a,b)=>a.x-b.x||a.y-b.y),cross=(o:Point,a:Point,b:Point)=>(a.x-o.x)*(b.y-o.y)-(a.y-o.y)*(b.x-o.x)
 const half=(list:Point[])=>{const h:Point[]=[];for(const q of list){while(h.length>1&&cross(h[h.length-2],h[h.length-1],q)<=0)h.pop();h.push(q)}h.pop();return h}
 return [...half(p),...half([...p].reverse())]}
