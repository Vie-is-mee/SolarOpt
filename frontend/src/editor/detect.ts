// Pure conversion between region-detection outputs (mapApi.read / mapApi.objects) and reviewable findings.
// Nothing touches the drawing until the engineer accepts picked findings through applyFindings().
import {PRESETS} from '../assets'
import {footprint,polygonObstacle} from '../editorGeometry'
import {insideRing,ringArea} from '../roofEdit'
import type {Config,Obstacle,Point,RoofFace} from '../studioTypes'
import {carryObstacles,centreOf,frameFromRing,frameToLngLat,fromEN,lngLatToFrame,ringAreaEN,ringContains,toEN} from './geo'
import type {LngLat} from './geo'
import type {Building,RoofThing} from './mapImagery'
import {besideRoof,lngLatToPct,pctToLngLat,readObjects,squareFrame,treeTop,unsureSides} from './readPlace'
import type {Reading,FittedFace,RoofFitKind,RoofFitOptions} from './readPlace'

export type FindingKind='roof'|'face'|'object'|'tree'|'house'
export type Finding={fit_incomplete?:string;fit_options?:RoofFitOptions;fit_manual?:boolean;fit_lines?:LngLat[][];fit_tilt?:number;user_made?:boolean;roof_kind?:Reading['roof_kind'];face_count?:number;id:string;kind:FindingKind;label:string;ring:LngLat[];height_m:number|null;height_from:'model'|'shadow'|'map'|'guess'|'user';shape_edited?:boolean;placeholder?:boolean;score:number;picked:boolean;tilt_deg?:number;downhill_deg?:number;diameter_m?:number;kind_guess?:string;/** Sides the picture shows poorly, as pairs of corners. */unsure?:[LngLat,LngLat][]}
export type Wanted={roof:boolean;objects:boolean;trees:boolean;houses:boolean}

const r1=(v:number)=>Math.round(v*10)/10
const r2=(v:number)=>Math.round(v*100)/100
const r3=(v:number)=>Math.round(v*1000)/1000
const clamp=(v:number,a:number,b:number)=>Math.max(a,Math.min(b,v))
const score01=(v:number)=>Number.isFinite(v)?r2(clamp(v,0,1)):0

const THING_LABELS:Record<string,string>={tank:'Bồn nước',ac:'Cục nóng máy lạnh',stair:'Tum thang',skylight:'Giếng trời',solar_heater:'Máy nước nóng mặt trời',box:'Vật trên mái',unknown:'Vật trên mái'}
const THING_HEIGHTS:Record<string,number>={tank:1.5,ac:.7,stair:2.7,skylight:.4,solar_heater:1.4,box:1,unknown:1}
const VALID_KINDS=new Set<string>(PRESETS.filter(p=>p.group==='roof').map(p=>p.kind))

export function findingHeight(raw:string):number|null{
 if(!raw.trim())return null
 const value=Number(raw.trim().replace(',','.'))
 if(!Number.isFinite(value)||value<=0||value>20)throw new Error('Chiều cao phải lớn hơn 0 và không quá 20 m; để trống nếu chưa biết.')
 return value
}


/** Approximates a circular crown on the ground as a closed LngLat ring. */
export function circleRing(centre:LngLat,diameter_m:number,steps=16):LngLat[]{
 const r=Math.max(.25,diameter_m/2)
 return Array.from({length:steps},(_,i)=>{const a=i*2*Math.PI/steps;return fromEN(centre,{x:Math.cos(a)*r,y:Math.sin(a)*r})})
}

/** Bounding centre and metric spans of a LngLat ring; side_m adds context margin capped at 220 m. */
export function regionBounds(region:LngLat[]):{centre:LngLat;width_m:number;height_m:number;side_m:number}{
 const lons=region.map(p=>p[0]),lats=region.map(p=>p[1])
 const centre:LngLat=[(Math.min(...lons)+Math.max(...lons))/2,(Math.min(...lats)+Math.max(...lats))/2]
 const en=region.map(p=>toEN(centre,p))
 const width_m=Math.max(...en.map(p=>p.x))-Math.min(...en.map(p=>p.x))
 const height_m=Math.max(...en.map(p=>p.y))-Math.min(...en.map(p=>p.y))
 const span=Math.max(width_m,height_m),margin=Math.max(12,span*.25)
 const side_m=Math.min(220,Math.max(32,Math.ceil(span+margin)))
 return {centre,width_m:r2(width_m),height_m:r2(height_m),side_m}
}

/** Width, height and area in metres of a LngLat ring. */
export function ringDims(ring:LngLat[]):{width_m:number;height_m:number;area_m2:number}{
 if(ring.length<3)return {width_m:0,height_m:0,area_m2:0}
 const en=ring.map(p=>toEN(ring[0],p))
 const width_m=Math.max(...en.map(p=>p.x))-Math.min(...en.map(p=>p.x))
 const height_m=Math.max(...en.map(p=>p.y))-Math.min(...en.map(p=>p.y))
 return {width_m:r2(width_m),height_m:r2(height_m),area_m2:r2(ringAreaEN(en))}
}

function ringCentre(ring:LngLat[]):LngLat{
 if(!ring.length)return [0,0]
 const o=ring[0],en=ring.map(p=>toEN(o,p))
 let a=0,cx=0,cy=0
 for(let i=0;i<en.length;i++){const p=en[i],q=en[(i+1)%en.length],k=p.x*q.y-q.x*p.y;a+=k;cx+=(p.x+q.x)*k;cy+=(p.y+q.y)*k}
 if(Math.abs(a)>1e-4)return fromEN(o,{x:cx/(3*a),y:cy/(3*a)})
 return [ring.reduce((s,p)=>s+p[0],0)/ring.length,ring.reduce((s,p)=>s+p[1],0)/ring.length]
}

const distM=(a:LngLat,b:LngLat)=>{const d=toEN(a,b);return Math.hypot(d.x,d.y)}

/** Filters and normalises raw map readings into reviewable Finding items inside `region`. */
export function findingsFrom(
 reading:Reading,
 things:RoofThing[],
 frame:{centre:LngLat;side_m:number},
 region:LngLat[],
 wanted:Wanted,
 opts?:{thingsFrame?:{centre:LngLat;side_m:number};buildings?:Building[]},
):Finding[]{
 if(region.length<3)return []
 const f=squareFrame(frame.centre,frame.side_m),toLL=(p:Point)=>pctToLngLat(f,frame.side_m,p)
 const tfSpec=opts?.thingsFrame??frame,tf=squareFrame(tfSpec.centre,tfSpec.side_m),thingLL=(p:Point)=>pctToLngLat(tf,tfSpec.side_m,p)
 const known=opts?.buildings??[],regionMid=ringCentre(region)
 const out:Finding[]=[]

 // 1. Main roof: prefer reading.outline if inside region, otherwise pick the largest/most-central house inside region.
 let mainRoofRing:LngLat[]|null=null,promotedHouseIdx=-1
 if(wanted.roof){
  const outlineRing=reading.outline&&reading.outline.length>=3?reading.outline.map(toLL):null
  if(outlineRing&&ringContains(region,ringCentre(outlineRing))){
   mainRoofRing=outlineRing
   const s=score01(reading.roof_seen??.75)
   const h=reading.roof_height_m!=null&&reading.roof_height_m>0?r1(reading.roof_height_m):null
   out.push({id:'roof-0',kind:'roof',roof_kind:reading.roof_kind,face_count:reading.faces.length,label:'Mái nhà',ring:outlineRing,height_m:h,height_from:h!=null?'model':'guess',score:s,picked:s>=.5,unsure:unsureSides(outlineRing,reading.outline_edges)})
  }else{
   let bestIdx=-1,bestRank=-1,bestRing:LngLat[]|null=null
   reading.houses.forEach((h,i)=>{
    if(h.ring.length<3)return
    const ring=h.ring.map(toLL),c=ringCentre(ring)
    if(!ringContains(region,c))return
    const area=ringAreaEN(ring.map(p=>toEN(c,p))),d=distM(c,regionMid)
    const rank=area/(1+d/10)
    if(rank>bestRank){bestRank=rank;bestIdx=i;bestRing=ring}
   })
   if(bestIdx>=0&&bestRing){
    promotedHouseIdx=bestIdx;mainRoofRing=bestRing
    const h=reading.houses[bestIdx],b=known.find(k=>k.id===h.id)
    const s=score01(h.seen),ht=b?.height_m??(h.height_m>0?r1(h.height_m):null)
    out.push({id:'roof-0',kind:'roof',label:b?.name?`Mái ${b.name}`:'Mái nhà',ring:bestRing,height_m:ht,height_from:b?.height_m!=null?'map':ht!=null?'model':'guess',score:s,picked:s>=.5})
   }
  }

  // Roof faces inside the region.
  const baseEave=reading.roof_height_m!=null&&reading.roof_height_m>0?reading.roof_height_m:null
  reading.faces.forEach((v,i)=>{
   if(v.polygon.length<3)return
   const ring=v.polygon.map(toLL)
   if(!ringContains(region,ringCentre(ring)))return
   const s=score01(reading.roof_seen??.7)
   const hm=baseEave!=null?r1(baseEave+v.height_above_eave_m):v.height_above_eave_m>0?r1(v.height_above_eave_m):null
   out.push({id:`face-${i}`,kind:'face',roof_kind:reading.roof_kind,face_count:reading.faces.length,label:`Mặt mái ${i+1}`,ring,height_m:hm,height_from:baseEave!=null?'model':'guess',score:s,picked:s>=.5,tilt_deg:r1(clamp(v.tilt_deg,0,60)),downhill_deg:r1(((v.downhill_deg%360)+360)%360)})
  })
 }

 // 2. Rooftop objects: higher-resolution `things` first, then non-overlapping boxes from `reading.objects`.
 if(wanted.objects){
  const seenCenters:{c:LngLat;span:number}[]=[]
  const counts=new Map<string,number>()
  const nextLabel=(base:string)=>{const n=(counts.get(base)||0)+1;counts.set(base,n);return n>1?`${base} ${n}`:base}

  things.forEach((t,i)=>{
   if(t.ring.length<3)return
   const ring=t.ring.map(thingLL),c=ringCentre(ring)
   if(!ringContains(region,c))return
   const dims=ringDims(ring),s=score01(t.score)
   const hm=t.height_m!=null&&t.height_m>0?r1(t.height_m):null
   seenCenters.push({c,span:Math.max(dims.width_m,dims.height_m)})
   out.push({id:`thing-${i}`,kind:'object',label:nextLabel(THING_LABELS[t.kind_guess]||'Vật trên mái'),ring,height_m:hm,height_from:t.height_from,score:s,picked:s>=.5,kind_guess:t.kind_guess})
  })

  // Reuse readPlace.readObjects + editorGeometry.footprint to turn rotated percent boxes into ground polygons.
  readObjects(reading,f,frame.side_m).forEach((o,i)=>{
   const ring=footprint(o).map(p=>frameToLngLat(f,p)),c=ringCentre(ring)
   if(!ringContains(region,c))return
   const span=Math.max(o.width_m,o.depth_m)
   if(seenCenters.some(v=>distM(v.c,c)<Math.max(1,Math.min(v.span,span)*.6)))return
   const s=score01(o.confidence),hm=o.height_m>0?r1(o.height_m):null
   seenCenters.push({c,span})
   out.push({id:`obj-${i}`,kind:'object',label:nextLabel(o.label),ring,height_m:hm,height_from:'guess',score:s,picked:s>=.5,kind_guess:o.kind??undefined})
  })
 }

 // 3. Trees inside the region.
 if(wanted.trees){
  let treeNum=0
  reading.trees.forEach((t,i)=>{
   const c=toLL({x:t.x_pct,y:t.y_pct})
   if(!ringContains(region,c))return
   const d=r1(Math.max(.5,t.crown_diameter_m)),s=.65
   const hm=t.height_m>0?r1(treeTop(d,t.height_m)):null
   treeNum++
   out.push({id:`tree-${i}`,kind:'tree',label:`Cây ${treeNum}`,ring:circleRing(c,d),height_m:hm,height_from:hm!=null?'model':'guess',score:s,picked:s>=.5&&d>=3,diameter_m:d})
  })
 }

 // 4. Neighbouring houses inside the region (skipping whichever outline became the main roof).
 if(wanted.houses){
  let houseNum=0
  reading.houses.forEach((h,i)=>{
   if(i===promotedHouseIdx||h.ring.length<3)return
   const own=mainRoofRing?besideRoof(h.ring,mainRoofRing.map(q=>lngLatToPct(f,frame.side_m,q))):h.ring
   if(!own)return
   const ring=own.map(toLL),c=ringCentre(ring)
   if(ringAreaEN(ring.map((p:LngLat)=>toEN(c,p)))<10)return
   if(!ringContains(region,c))return
   if(mainRoofRing&&(ringContains(mainRoofRing,c)||distM(c,ringCentre(mainRoofRing))<2))return
   const b=known.find(k=>k.id===h.id),s=score01(h.seen)
   const hm=b?.height_m??(h.height_m>0?r1(h.height_m):null)
   houseNum++
   out.push({id:`house-${i}`,kind:'house',label:(b?.name||`Nhà bên ${houseNum}`).slice(0,60),ring,height_m:hm,height_from:b?.height_m!=null?'map':hm!=null?'model':'guess',score:s,picked:s>=.5})
  })
 }

 return out
}

function sameObstacle(a:Obstacle,b:Obstacle):boolean{
 if(a.scope!==b.scope)return false
 const dx=(a.x+a.width_m/2)-(b.x+b.width_m/2),dy=(a.y+a.depth_m/2)-(b.y+b.depth_m/2)
 const tol=a.scope==='roof'?Math.max(.6,Math.min(a.width_m,b.width_m)*.5):Math.max(1.5,Math.min(a.width_m,b.width_m)*.5)
 return Math.hypot(dx,dy)<tol
}

function sameFace(a:RoofFace,b:RoofFace):boolean{
 if(!a.polygon.length||!b.polygon.length)return false
 const ca={x:a.polygon.reduce((s,p)=>s+p.x,0)/a.polygon.length,y:a.polygon.reduce((s,p)=>s+p.y,0)/a.polygon.length}
 const cb={x:b.polygon.reduce((s,p)=>s+p.x,0)/b.polygon.length,y:b.polygon.reduce((s,p)=>s+p.y,0)/b.polygon.length}
 return Math.hypot(ca.x-cb.x,ca.y-cb.y)<1&&Math.abs(ringArea(a.polygon)-ringArea(b.polygon))<=Math.max(1,Math.min(ringArea(a.polygon),ringArea(b.polygon))*.5)
}

// Check entire edges because a concave outline can exclude the space between two inside vertices.
function faceFits(face:Point[],roof:Point[]):boolean{
 const cross=(a:Point,b:Point)=>a.x*b.y-a.y*b.x,sub=(a:Point,b:Point)=>({x:a.x-b.x,y:a.y-b.y})
 const contains=(p:Point)=>insideRing(roof,p)||roof.some((a,i)=>{const b=roof[(i+1)%roof.length],d=sub(b,a),t=Math.max(0,Math.min(1,((p.x-a.x)*d.x+(p.y-a.y)*d.y)/(d.x*d.x+d.y*d.y||1)));return Math.hypot(p.x-a.x-t*d.x,p.y-a.y-t*d.y)<.005})
 return face.every((a,i)=>{if(!contains(a))return false;const b=face[(i+1)%face.length],r=sub(b,a),cuts=[0,1];roof.forEach((c,j)=>{const s=sub(roof[(j+1)%roof.length],c),den=cross(r,s);if(Math.abs(den)<1e-10)return;const q=sub(c,a),t=cross(q,s)/den,u=cross(q,r)/den;if(t>0&&t<1&&u>=0&&u<=1)cuts.push(t)});cuts.sort((x,y)=>x-y);return cuts.slice(1).every((t,j)=>contains({x:a.x+r.x*(t+cuts[j])/2,y:a.y+r.y*(t+cuts[j])/2}))})
}

export function followFindingOutline(before:LngLat[],after:LngLat[],lines:LngLat[][]):LngLat[][]{
 if(before.length<3||after.length<3)return lines
 const origin=before[0],old=before.map(p=>toEN(origin,p)),next=after.map(p=>toEN(origin,p))
 const project=(p:Point,ring:Point[])=>{let best={distance:Infinity,index:0,t:0,point:p};ring.forEach((a,i)=>{const b=ring[(i+1)%ring.length],dx=b.x-a.x,dy=b.y-a.y,t=clamp(((p.x-a.x)*dx+(p.y-a.y)*dy)/(dx*dx+dy*dy||1),0,1),point={x:a.x+t*dx,y:a.y+t*dy},distance=Math.hypot(p.x-point.x,p.y-point.y);if(distance<best.distance)best={distance,index:i,t,point}});return best}
 return lines.map(line=>line.map(q=>{const p=toEN(origin,q),at=project(p,old);if(at.distance>.15)return q
  if(old.length!==next.length)return fromEN(origin,project(p,next).point)
  const a=next[at.index],b=next[(at.index+1)%next.length];return fromEN(origin,{x:a.x+(b.x-a.x)*at.t,y:a.y+(b.y-a.y)*at.t})}))
}

/** The outline is stored rounded, so a face corner that belongs on it is put back on it: the server allows 1 mm. */
function ontoOutline(p:Point,roof:Point[]):Point{
 let best=.03,out=p
 for(const q of roof)if(Math.hypot(p.x-q.x,p.y-q.y)<best){best=Math.hypot(p.x-q.x,p.y-q.y);out=q}
 if(out!==p)return out
 roof.forEach((a,i)=>{const b=roof[(i+1)%roof.length],dx=b.x-a.x,dy=b.y-a.y,t=clamp(((p.x-a.x)*dx+(p.y-a.y)*dy)/(dx*dx+dy*dy||1),0,1),q={x:a.x+t*dx,y:a.y+t*dy},d=Math.hypot(p.x-q.x,p.y-q.y);if(d<best){best=d;out=q}})
 return {x:Math.round(out.x*1e5)/1e5,y:Math.round(out.y*1e5)/1e5}
}

export function findingFolds(list:Finding[]):LngLat[][]{
 const faces=list.filter(f=>f.kind==='face'),lines:LngLat[][]=[],near=(a:LngLat,b:LngLat)=>distM(a,b)<.03
 faces.forEach((face,i)=>face.ring.forEach((a,k)=>{const b=face.ring[(k+1)%face.ring.length];if(faces.slice(0,i).some(other=>other.ring.some((p,n)=>{const q=other.ring[(n+1)%other.ring.length];return near(a,p)&&near(b,q)||near(a,q)&&near(b,p)}))&&!lines.some(([p,q])=>near(a,p)&&near(b,q)||near(a,q)&&near(b,p)))lines.push([a,b])}))
 return lines
}

/** A fold can meet another fold halfway along it, including at a T junction. */
export function looseFoldEnds(outline:LngLat[],lines:LngLat[][]):{line:number;end:number}[]{
 if(!outline.length)return []
 const origin=outline[0],ring=outline.map(p=>toEN(origin,p)),folds=lines.map(line=>line.map(p=>toEN(origin,p))),loose:{line:number;end:number}[]=[]
 const touches=(p:Point,a:Point,b:Point)=>{const dx=b.x-a.x,dy=b.y-a.y,t=Math.max(0,Math.min(1,((p.x-a.x)*dx+(p.y-a.y)*dy)/(dx*dx+dy*dy||1)));return Math.hypot(p.x-a.x-t*dx,p.y-a.y-t*dy)<.03}
 folds.forEach((line,i)=>line.forEach((p,end)=>{if(!ring.some((a,k)=>touches(p,a,ring[(k+1)%ring.length]))&&!folds.some((other,j)=>i!==j&&other.length===2&&touches(p,other[0],other[1])))loose.push({line:i,end})}))
 return loose
}

export function applyFindings(config:Config,obstacles:Obstacle[],findings:Finding[]):{config:Config;obstacles:Obstacle[];added:number}{
 const picked=findings.filter(f=>f.picked)
 if(!picked.length)return {config,obstacles,added:0}

 const readingFaces=picked.some(f=>f.kind==='face'),made=picked.some(f=>f.kind==='face'&&f.user_made),manual=(config.roof_faces||[]).filter(f=>!made&&!f.id.startsWith('detected:'))
 let nextConfig:Config={...config,roof_faces:[...(readingFaces?manual:config.roof_faces||[])],roof_openings:[...(config.roof_openings||[])]}
 let nextObs:Obstacle[]=obstacles.slice()
 let added=0

 const roofFinding=picked.find(f=>f.kind==='roof'&&f.ring.length>=3)
 if(roofFinding){
  const {frame,polygon}=frameFromRing(roofFinding.ring)
  const shift=toEN(centreOf(config),centreOf(frame)),far=Math.hypot(shift.x,shift.y)>=60
  const oldHasRoof=config.roof_polygon.length>=3||!!config.roof_faces?.length||['measured','reference'].includes(config.dimensions_source||'')
  nextObs=far?[]:carryObstacles(config,frame,obstacles).map(o=>({...o,confirmed:false}))
  const eave=roofFinding.height_m!=null&&roofFinding.height_m>0?r1(roofFinding.height_m):config.roof_elevation_m
  nextConfig={
   ...config,
   ...frame,
   roof_polygon:polygon,
   roof_faces:far?[]:nextConfig.roof_faces.map(face=>({...face,polygon:face.polygon.map(p=>lngLatToFrame(frame,frameToLngLat(config,p)))})).filter(face=>faceFits(face.polygon,polygon)),
   roof_openings:[],
   roof_tilt_deg:0,
   roof_elevation_m:eave,
   dimensions_source:'reference',
   dimensions_verified:false,
   calibration_reference_m:null,
   measurement_image_width_px:frame.roof_width_m*100,
   measurement_image_height_px:frame.roof_height_m*100,
   geometry_confirmed:false,
   ...(far||!oldHasRoof?{weather:null}:{}),
  }
  added++
 }

 // Existing manual faces keep priority over a fresh reading; a shape the user just chose replaces them.
 const hasManual=nextConfig.roof_faces.some(face=>!face.id.startsWith('detected:'))
 for(const f of picked){
  if(f.kind!=='face'||f.ring.length<3||hasManual)continue
  const poly=f.ring.map(p=>lngLatToFrame(nextConfig,p)).map(p=>({x:r3(clamp(p.x,0,nextConfig.roof_width_m)),y:r3(clamp(p.y,0,nextConfig.roof_height_m))})).map(p=>nextConfig.roof_polygon.length>=3?ontoOutline(p,nextConfig.roof_polygon):p)
  if(ringArea(poly)<.5||nextConfig.roof_polygon.length>=3&&!faceFits(poly,nextConfig.roof_polygon))continue
  const face:RoofFace={
   id:(f.user_made?'':'detected:')+crypto.randomUUID(),
   label:(f.label||`Mặt mái ${nextConfig.roof_faces.length+1}`).slice(0,60),
   polygon:poly,
   elevation_m:f.height_m!=null&&f.height_m>0?r2(f.height_m):nextConfig.roof_elevation_m,
   tilt_deg:r1(clamp(f.tilt_deg??0,0,60)),
   azimuth_deg:f.downhill_deg!=null?r1(((f.downhill_deg%360)+360)%360):nextConfig.roof_azimuth_deg,
   installable:true,
  }
  if(!nextConfig.roof_faces.some(existing=>sameFace(existing,face))){
   nextConfig.roof_faces.push(face);nextConfig.geometry_confirmed=false;if(!config.roof_faces.some(existing=>sameFace(existing,face)))added++
  }
 }

 // Rooftop objects, trees and neighbouring houses.
 for(const f of picked){
  if(nextObs.length>=100)break
  if(f.kind==='object'&&f.ring.length>=3){
   const pts=f.ring.map(p=>lngLatToFrame(nextConfig,p))
   const kind=f.kind_guess&&VALID_KINDS.has(f.kind_guess)?f.kind_guess:null
   const h=f.height_m!=null&&f.height_m>0?(f.height_from==='user'?f.height_m:r1(f.height_m)):(THING_HEIGHTS[f.kind_guess||'']??1)
   const poly=polygonObstacle(pts)
   const roundTank=kind==='tank'&&poly.width_m!=null&&poly.depth_m!=null&&Math.abs(poly.width_m-poly.depth_m)/Math.max(poly.width_m,poly.depth_m)<.35
   const obs:Obstacle={
    id:crypto.randomUUID(),
    label:f.label.slice(0,60),
    kind,
    height_m:h,
    scope:'roof',
    source:'manual',
    confidence:score01(f.score),
    confirmed:false,
    height_assumed:f.height_from!=='user'||f.height_m==null,
    ...poly,
    ...(roundTank&&!f.shape_edited?{shape:'ellipse' as const,points:[]}:{}),
   } as Obstacle
   if(!nextObs.some(e=>sameObstacle(e,obs))){nextObs.push(obs);added++}
  }else if(f.kind==='tree'&&f.ring.length>=3){
   const c=lngLatToFrame(nextConfig,ringCentre(f.ring))
   const pts=f.ring.map(p=>lngLatToFrame(nextConfig,p))
   const span=Math.max(Math.max(...pts.map(p=>p.x))-Math.min(...pts.map(p=>p.x)),Math.max(...pts.map(p=>p.y))-Math.min(...pts.map(p=>p.y)))
   const d=r2(Math.max(.5,f.diameter_m??span))
   const h=f.height_m!=null&&f.height_m>0?r1(f.height_m):r1(clamp(d*.9+2.5,3,16))
   const obs:Obstacle={id:crypto.randomUUID(),label:f.label.slice(0,60),kind:'tree_round',x:r3(c.x-d/2),y:r3(c.y-d/2),width_m:d,depth_m:d,height_m:h,scope:'neighbor',shape:'ellipse',source:'manual',confidence:score01(f.score),confirmed:false,height_assumed:true}
   if(!nextObs.some(e=>sameObstacle(e,obs))){nextObs.push(obs);added++}
  }else if(f.kind==='house'&&f.ring.length>=3){
   const pts=f.ring.map(p=>lngLatToFrame(nextConfig,p))
   const h=f.height_m!=null&&f.height_m>0?r1(f.height_m):6.6
   const obs:Obstacle={id:crypto.randomUUID(),label:f.label.slice(0,60),height_m:h,floors:Math.max(1,Math.round(h/3.3)),scope:'neighbor',source:'manual',confidence:score01(f.score),confirmed:false,height_assumed:true,...polygonObstacle(pts)} as Obstacle
   if(!nextObs.some(e=>sameObstacle(e,obs))){nextObs.push(obs);added++}
  }
 }

 if(readingFaces&&config.roof_faces.some(old=>old.id.startsWith('detected:')&&!nextConfig.roof_faces.some(face=>sameFace(old,face))))added++
 if(added>0)nextConfig.geometry_confirmed=false
 return {config:nextConfig,obstacles:nextObs,added}
}

export function fittedFindings(list:Finding[],roof:Finding,faces:FittedFace[],kind:RoofFitKind,label:string):Finding[]{
 const origin=roof.ring[0],kindInfo={id:kind,label,sure:true},folds:LngLat[][]=[]
 for(let i=0;i<faces.length;i++)for(let j=0;j<i;j++)for(let k=0;k<faces[i].polygon.length;k++){const a=faces[i].polygon[k],b=faces[i].polygon[(k+1)%faces[i].polygon.length],near=(p:Point,q:Point)=>Math.hypot(p.x-q.x,p.y-q.y)<1e-5;if(faces[j].polygon.some((p,n)=>near(p,b)&&near(faces[j].polygon[(n+1)%faces[j].polygon.length],a)))folds.push([fromEN(origin,a),fromEN(origin,b)])}
 return [...list.filter(f=>f.kind!=='face').map(f=>f.id===roof.id?{...f,roof_kind:kindInfo,face_count:faces.length,fit_lines:folds}:f),...faces.map((f,i)=>({id:'fit-'+i,kind:'face' as const,label:'Mặt mái '+(i+1),ring:f.polygon.map(p=>fromEN(origin,p)),height_m:(roof.height_m??0)+f.height_above_eave_m,height_from:'guess' as const,score:1,picked:true,tilt_deg:f.tilt_deg,downhill_deg:f.downhill_deg,user_made:true}))]
}

/** Dragging one corner of a right-angled box resizes it about the opposite corner; null for any other shape. */
export function stretchedBox(ring:Point[],index:number,to:Point):Point[]|null{
 if(ring.length!==4)return null
 const at=(i:number)=>ring[(index+i)%4],far=at(2),axis=(q:Point)=>{const l=Math.hypot(q.x-far.x,q.y-far.y);return {x:(q.x-far.x)/l,y:(q.y-far.y)/l}},u=axis(at(1)),v=axis(at(3))
 if(!(Math.abs(u.x*v.x+u.y*v.y)<.02)||Math.hypot(at(0).x+far.x-at(1).x-at(3).x,at(0).y+far.y-at(1).y-at(3).y)>.02)return null
 const reach=(w:Point)=>Math.max(.1,(to.x-far.x)*w.x+(to.y-far.y)*w.y),a=reach(u),b=reach(v),out=[...ring]
 out[index]={x:far.x+u.x*a+v.x*b,y:far.y+u.y*a+v.y*b};out[(index+1)%4]={x:far.x+u.x*a,y:far.y+u.y*a};out[(index+3)%4]={x:far.x+v.x*b,y:far.y+v.y*b}
 return out
}

export function findingObjectAt(list:Finding[],point:LngLat):Finding|undefined{return list.find(f=>f.kind==='object'&&ringContains(f.ring,point))}

export function placeholderFinding(point:LngLat,roof:LngLat[]):Finding{
 let angle=0,longest=0
 roof.forEach((p,i)=>{const q=toEN(p,roof[(i+1)%roof.length]),length=Math.hypot(q.x,q.y);if(length>longest){longest=length;angle=Math.atan2(q.y,q.x)}})
 const c=Math.cos(angle),s=Math.sin(angle),ring=([[-.5,-.5],[.5,-.5],[.5,.5],[-.5,.5]] as const).map(([x,y])=>fromEN(point,{x:x*c-y*s,y:x*s+y*c}))
 return {id:'missed-'+crypto.randomUUID(),kind:'object',label:'Vật cần chỉnh',ring,height_m:null,height_from:'guess',score:0,picked:true,placeholder:true,shape_edited:true}
}
