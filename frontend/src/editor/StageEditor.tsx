// The flat drawing laid over the map: roof, objects, panels, shadows and every editing gesture.
// Geometry stays in drawing metres; `view` (measured from the map) turns metres into pixels.
import {memo,useEffect,useMemo,useRef,useState,type CSSProperties} from 'react'
import type {Config,Design,Obstacle,Point,Scene} from '../studioTypes'
import {footprint,outerRoof,pathOf,polygonObstacle} from '../editorGeometry'
import {panelCorners,panelLabel} from '../layoutMeasurements'
import {edgeLength,removeNode} from '../roofEdit'
import {simplify,smoothStroke,strokeLength} from '../freehand'
import {lossColor} from '../reportData'
import {PRESETS,type Preset} from '../assets'
import {solarPosition} from '../solarPosition'
import {affineFrom,apply,centreOf,frameToLngLat,fromEN,invert,scaleOf,type Affine,type LngLat} from './geo'
import {useMapMoves,type GeoMap} from './MapStage'
import type {Building} from './mapImagery'
import type {Layers,Tool} from './tools'
import type {Slot} from './panelGrid'

type Move={id:string;x:number;y:number}
export type StageProps={map:GeoMap;config:Config;obstacles:Obstacle[];scene:Scene|null;design:Design|null;stale:boolean;selected:string|null;tool:Tool;layers:Layers;hasRoof:boolean
 heat:string|null;editable:boolean;panelsEditable:boolean;photo:string|null;buildings:Building[];pin:LngLat|null;slots:Slot[];highlight:string[];clock:{date:string;hour:number}
 onSelect:(id:string|null)=>void;onTool:(t:Tool)=>void;onNotice:(t:string)=>void;onBuilding:(b:Building)=>void;onBox:(ring:LngLat[])=>void;onRoof:(ring:Point[])=>void;onEdge:(index:number,length:number)=>void
 onGeometry:(p:Partial<Config>)=>void;onAddPolygon:(p:Point[])=>void;onPlace:(p:Preset,at:Point,size?:number)=>void;onPatch:(id:string,p:Partial<Obstacle>)=>void;onMoveMany:(m:Move[])=>void;onDeleteMany:(ids:string[])=>void;onPaste:(o:Obstacle[],n:number)=>string[]
 onEditStart:()=>void;onEditEnd:()=>void;onPanelsMove:(m:Move[])=>void;onPanelsDelete:(ids:string[])=>void;onAddPanel:(s:Slot)=>void;onMoveHouse:(dx:number,dy:number,turn:number)=>void}
type Drag={kind:'object'|'many'|'resize'|'rotate'|'vertex'|'roof'|'face'|'opening'|'panel'|'box'|'house'|'house-turn'|'place'|'stroke'|'marquee';start:Point;at:Point;screen:Point;moved:boolean;object?:Obstacle;index:number;id:string;points?:Point[];hole?:number;originals?:Move[]}
const cm=(v:number)=>Math.round(v*100)/100
const metres=(v:number)=>v.toLocaleString('vi-VN',{minimumFractionDigits:2,maximumFractionDigits:2})
const line=(p:Point[])=>p.map(v=>`${v.x},${v.y}`).join(' ')
let copied:Obstacle[]=[],pasteCount=0

/** Everything that does not change while the map moves; the parent <g> carries the transform. */
const Drawing=memo(function Drawing({config,obstacles,scene,design,stale,selected,picked,layers,hasRoof,photo,highlight,roof,draftPanel,live,heat}:{heat:string|null;config:Config;obstacles:Obstacle[];scene:Scene|null;design:Design|null;stale:boolean;selected:string|null;picked:string[];layers:Layers;hasRoof:boolean;photo:string|null;highlight:string[];roof:Point[];draftPanel:Move|null;live:boolean}){
 const holes=config.roof_openings||[],roofPath=pathOf(roof)+holes.map(pathOf).join(''),usable=scene?.usable_polygons.map(p=>'M'+p.map(v=>v.join(',')).join('L')+'Z').join('')||''
 return <>
  <defs><clipPath id="ed-roof-clip"><path d={roofPath} clipRule="evenodd"/></clipPath>
   <pattern id="ed-hatch" width=".5" height=".5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width=".5" height=".5" fill="#ffb02e" fillOpacity=".14"/><path d="M0 0V.5" stroke="#ffc65c" strokeWidth=".1"/></pattern>
   <pattern id="ed-cells" width={1/6} height={1/10} patternUnits="objectBoundingBox" patternContentUnits="objectBoundingBox"><path d="M0 0H1M0 0V1" stroke="#8fb4d6" strokeOpacity=".35" strokeWidth=".006"/></pattern></defs>
  {hasRoof&&<g>
   {photo&&layers.photo&&<image href={photo} x="0" y={-config.roof_height_m} width={config.roof_width_m} height={config.roof_height_m} transform="scale(1,-1)" preserveAspectRatio="none" clipPath="none"/>}
   <path data-hit="roof" d={roofPath} fillRule="evenodd" className={`ed-roof${selected==='roof'?' on':''}`}/>
   {layers.setbacks&&usable&&<path d={roofPath+usable} fillRule="evenodd" fill="url(#ed-hatch)" pointerEvents="none"/>}
   {(config.roof_faces||[]).map(f=><path key={f.id} data-hit={'face:'+f.id} d={pathOf(f.polygon)} className={`ed-face${selected==='face:'+f.id?' on':''}`}/>)}
   {holes.map((h,i)=><path key={i} d={pathOf(h)} className="ed-hole" pointerEvents="none"/>)}
   <g clipPath="url(#ed-roof-clip)" pointerEvents="none">
    {heat&&<image href={heat} x="0" y={-config.roof_height_m} width={config.roof_width_m} height={config.roof_height_m} transform="scale(1,-1)" preserveAspectRatio="none" opacity=".9"/>}
    {layers.shadows&&!heat&&live&&scene?.shadows.flatMap(s=>(s.regions||s.polygons.map(boundary=>({boundary,openings:[] as number[][][]}))).map((r,i)=><path key={s.id+i} d={[r.boundary,...r.openings].map(q=>'M'+q.map(v=>v.join(',')).join('L')+'Z').join('')} fillRule="evenodd" fill={selected===s.id?'#7a3d00':'#04121c'} fillOpacity=".46"/>))}
   </g></g>}
  {design?.panels.map((p0,i)=>{const p=draftPanel?.id===p0.id?{...p0,...draftPanel}:p0,bad=highlight.includes(p.id);return <g key={p.id} data-hit={'panel:'+p.id} className={`ed-panel${selected==='panel:'+p.id?' on':''}${bad?' bad':''}${p.preserved?' kept':''}${stale?' stale':''}`} transform={`rotate(${p.rotation_deg||0} ${p.x+p.width_m/2} ${p.y+p.height_m/2})`}>
   <title>{panelLabel(i)}</title><rect x={p.x} y={p.y} width={p.width_m} height={p.height_m} style={heat?{fill:'none'}:layers.loss?{fill:lossColor(p.shading_loss_pct)}:undefined}/>{!layers.loss&&!heat&&<rect x={p.x} y={p.y} width={p.width_m} height={p.height_m} fill="url(#ed-cells)" stroke="none" pointerEvents="none"/>}</g>})}
  {obstacles.map(o=>{const tree=o.kind?.startsWith('tree');return <g key={o.id} data-hit={o.id} className={`ed-object ${tree?'tree':o.scope}${picked.includes(o.id)?' on':''}${o.confirmed?'':' draft'}`} role="button" aria-label={o.label}>
   <title>{`${o.label} · cao ${o.height_m} m`}</title><polygon points={line(footprint(o))}/>{tree&&<circle cx={o.x+o.width_m/2} cy={o.y+o.depth_m/2} r={Math.min(.3,o.width_m/6)} className="trunk"/>}</g>})}
 </>})

export function StageEditor(props:StageProps){
 const {map,config,obstacles,scene,design,stale,selected,tool,layers,hasRoof,editable,panelsEditable,photo,buildings,pin,slots,highlight,clock,heat}=props
 const moves=useMapMoves(map),svg=useRef<SVGSVGElement>(null),live=useRef(props);live.current=props
 const [draft,setDraft]=useState<Partial<Config>|null>(null),[panelDraft,setPanelDraft]=useState<Move|null>(null),[multi,setMulti]=useState<string[]>([]),[node,setNode]=useState<number|null>(null)
 const [points,setPoints]=useState<Point[]>([]),[hover,setHover]=useState<Point|null>(null),[stroke,setStroke]=useState<Point[]|null>(null),[gesture,setGesture]=useState<{a:Point;b:Point}|null>(null),[house,setHouse]=useState<{dx:number;dy:number;turn:number}|null>(null),[edge,setEdge]=useState<number|null>(null)
 const drag=useRef<Drag|null>(null),size=map.getContainer()
 // Two far-apart points give the transform without rounding error; it also absorbs map rotation.
 const view=useMemo<Affine>(()=>{const at=(x:number,y:number)=>map.project(frameToLngLat(config,{x,y})),o=at(0,0);return affineFrom(o,at(100,0),at(0,100),100)},[moves,config.latitude,config.longitude,config.north_rotation_deg,config.roof_width_m,config.roof_height_m,map])
 const viewRef=useRef(view);viewRef.current=view
 const shaped={...config,...draft},roof=outerRoof(shaped),faces=shaped.roof_faces||[],holes=shaped.roof_openings||[],px=scaleOf(view)
 const picked=useMemo(()=>multi.length>1?multi:selected&&obstacles.some(o=>o.id===selected)?[selected]:[],[multi,selected,obstacles])
 const drawing=['roof','face','opening','object'].includes(tool),catching=drawing||tool==='box'||tool==='measure'||tool==='move-house'||tool.startsWith('place:')
 useEffect(()=>{setPoints([]);setHover(null);setStroke(null);setGesture(null);setEdge(null);drag.current=null},[tool])
 useEffect(()=>{setNode(null);setEdge(null);if(!selected||!multi.includes(selected))setMulti([])},[selected])
 const S=(p:Point)=>apply(view,p)
 const cursor=(e:{clientX:number;clientY:number}):Point=>{const r=svg.current!.getBoundingClientRect();return invert(viewRef.current,{x:e.clientX-r.left,y:e.clientY-r.top})}
 /** Straight walls: near a multiple of 90° to the previous edge (or the house) the new edge snaps to it. */
 function snap(p:Point,free:boolean):Point{const last=points[points.length-1];if(free||!last)return p
  const before=points[points.length-2],ref=before?Math.atan2(last.y-before.y,last.x-before.x):0,angle=Math.atan2(p.y-last.y,p.x-last.x),len=Math.hypot(p.x-last.x,p.y-last.y),q=Math.PI/2
  const near=ref+Math.round((angle-ref)/q)*q;return Math.abs(angle-near)<.11?{x:last.x+Math.cos(near)*len*Math.cos(angle-near),y:last.y+Math.sin(near)*len*Math.cos(angle-near)}:p}
 function finish(list:Point[]){const P=live.current,ring=list.map(p=>({x:cm(p.x),y:cm(p.y)}));if(ring.length<3)return
  if(tool==='roof')P.onRoof(ring)
  else if(tool==='face')P.onGeometry({roof_faces:[...(P.config.roof_faces||[]),{id:crypto.randomUUID(),label:`Phần mái ${(P.config.roof_faces||[]).length+1}`,polygon:ring,elevation_m:P.config.roof_elevation_m+2,tilt_deg:0,azimuth_deg:180,installable:true}]})
  else if(tool==='opening')P.onGeometry({roof_openings:[...(P.config.roof_openings||[]),ring]})
  else if(tool==='object')P.onAddPolygon(ring)
  setPoints([]);P.onTool('select')}
 function commitStroke(s:Point[]){const limit=tool==='roof'?48:78,m=1/scaleOf(viewRef.current)
  let all=[...points,...smoothStroke(s,m,limit)];for(let tol=m*1.5;all.length>limit;tol*=1.5)all=simplify(all,tol)
  if(all.length>=4&&Math.hypot(all[0].x-all[all.length-1].x,all[0].y-all[all.length-1].y)/m<16)finish(all.slice(0,-1));else setPoints(all)}

 function down(e:React.PointerEvent<SVGSVGElement>){const P=live.current;if(e.button!==0||drag.current)return
  const p=cursor(e),target=e.target as Element,screen={x:e.clientX,y:e.clientY},begin=(d:Partial<Drag>&{kind:Drag['kind']})=>{drag.current={start:p,at:p,screen,moved:false,index:-1,id:'',...d}}
  if(tool==='box'||tool==='measure'&&!gesture){begin({kind:'box'});setGesture({a:p,b:p});return}
  if(tool==='measure'){setGesture(null);return}
  if(drawing){begin({kind:'stroke',points:[p]});return}
  if(tool.startsWith('place:')){begin({kind:'place'});setGesture({a:p,b:p});return}
  const handle=target.closest<SVGElement>('[data-handle]')
  if(tool==='move-house'){begin({kind:handle?'house-turn':'house'});setHouse({dx:0,dy:0,turn:0});return}
  if(handle){const kind=handle.dataset.handle as Drag['kind'],index=Number(handle.dataset.index),o=P.obstacles.find(v=>v.id===selected)
   P.onEditStart()
   if(kind==='roof'){let list=outerRoof(P.config).map(q=>({...q})),i=index;if(handle.dataset.mid){list.splice(i+1,0,{x:cm(p.x),y:cm(p.y)});i++}setNode(i);begin({kind,index:i,points:list})}
   else if(kind==='face'){const f=P.config.roof_faces.find(v=>'face:'+v.id===selected)!;begin({kind,index,id:f.id,points:f.polygon})}
   else if(kind==='opening')begin({kind,index,hole:Number(handle.dataset.hole),points:P.config.roof_openings[Number(handle.dataset.hole)]})
   else if(o)begin({kind,index,id:o.id,object:structuredClone(o),points:footprint(o)})
   return}
  const hit=target.closest<SVGElement>('[data-hit]')?.dataset.hit
  if(hit?.startsWith('slot:')){P.onAddPanel(P.slots[Number(hit.slice(5))]);return}
  if(hit?.startsWith('building:')){const b=P.buildings.find(v=>v.id===hit.slice(9));if(b)P.onBuilding(b);return}
  if(hit?.startsWith('panel:')){const id=hit.slice(6);if(tool==='panel'){P.onPanelsDelete([id]);return}P.onSelect(hit);const q=P.panelsEditable&&P.design?.panels.find(v=>v.id===id);if(q)begin({kind:'panel',id,originals:[{id,x:q.x,y:q.y}]});return}
  if(hit==='roof'||hit?.startsWith('face:')){if(e.shiftKey&&P.editable){begin({kind:'marquee'});setGesture({a:p,b:p});return}P.onSelect(hit);return}
  const o=P.obstacles.find(v=>v.id===hit)
  if(o){if(e.shiftKey||e.ctrlKey||e.metaKey){const next=picked.includes(o.id)?picked.filter(v=>v!==o.id):[...picked,o.id];setMulti(next);P.onSelect(next[next.length-1]??null);return}
   const group=picked.length>1&&picked.includes(o.id)?picked:null;if(!group){setMulti([]);P.onSelect(o.id)}
   if(P.editable){P.onEditStart();begin(group?{kind:'many',originals:group.flatMap(g=>{const v=P.obstacles.find(x=>x.id===g);return v?[{id:g,x:v.x,y:v.y}]:[]})}:{kind:'object',id:o.id,object:structuredClone(o)})}}
 }
 useEffect(()=>{
  const move=(e:PointerEvent)=>{const d=drag.current;if(!d)return;const P=live.current,p=cursor(e)
   if(!d.moved&&Math.hypot(e.clientX-d.screen.x,e.clientY-d.screen.y)<4)return
   d.moved=true;d.at=p;const dx=p.x-d.start.x,dy=p.y-d.start.y,o=d.object
   if(d.kind==='box'||d.kind==='place'||d.kind==='marquee')setGesture({a:d.start,b:p})
   else if(d.kind==='stroke'){const last=d.points![d.points!.length-1];if(Math.hypot(p.x-last.x,p.y-last.y)*scaleOf(viewRef.current)>2){d.points!.push(p);setStroke([...d.points!])}}
   else if(d.kind==='house')setHouse({dx,dy,turn:0})
   else if(d.kind==='house-turn'){const c={x:P.config.roof_width_m/2,y:P.config.roof_height_m/2};setHouse({dx:0,dy:0,turn:Math.round((Math.atan2(p.x-c.x,p.y-c.y)-Math.atan2(d.start.x-c.x,d.start.y-c.y))*1800/Math.PI)/10})}
   else if(d.kind==='panel')setPanelDraft({id:d.id,x:cm(d.originals![0].x+dx),y:cm(d.originals![0].y+dy)})
   else if(d.kind==='many')P.onMoveMany(d.originals!.map(v=>({id:v.id,x:cm(v.x+dx),y:cm(v.y+dy)})))
   else if(d.kind==='roof'||d.kind==='face'||d.kind==='opening'){let q={x:cm(p.x),y:cm(p.y)}
    if(d.kind!=='roof')q={x:Math.max(0,Math.min(P.config.roof_width_m,q.x)),y:Math.max(0,Math.min(P.config.roof_height_m,q.y))}
    const n=d.points!.length,list=d.points!.map((v,i)=>i===d.index?alignCorner(q,d.points![(i+n-1)%n],d.points![(i+1)%n],e.shiftKey?0:5/scaleOf(viewRef.current)):v)
    setDraft(d.kind==='roof'?{roof_polygon:list}:d.kind==='face'?{roof_faces:P.config.roof_faces.map(f=>f.id===d.id?{...f,polygon:list}:f)}:{roof_openings:P.config.roof_openings.map((h,i)=>i===d.hole?list:h)});d.points=list}
   else if(o){
    if(d.kind==='object')P.onPatch(o.id,{x:cm(o.x+dx),y:cm(o.y+dy)})
    else if(d.kind==='rotate')P.onPatch(o.id,{rotation_deg:cm(Math.atan2(p.y-o.y-o.depth_m/2,p.x-o.x-o.width_m/2)*180/Math.PI-90)})
    else if(d.kind==='vertex')P.onPatch(o.id,polygonObstacle(d.points!.map((v,i)=>i===d.index?{x:cm(p.x),y:cm(p.y)}:v)))
    else if(o.shape==='ellipse'){const r=Math.max(.1,Math.hypot(p.x-o.x-o.width_m/2,p.y-o.y-o.depth_m/2)),k=r/Math.max(.05,o.width_m/2),w=cm(o.width_m*k),h=cm(o.depth_m*k);P.onPatch(o.id,{x:cm(o.x+o.width_m/2-w/2),y:cm(o.y+o.depth_m/2-h/2),width_m:w,depth_m:h})}
    else{const corners=footprint({...o,shape:'rect'}),opp=corners[(d.index+2)%4],a=(o.rotation_deg||0)*Math.PI/180,u={x:Math.cos(a),y:Math.sin(a)},v={x:-Math.sin(a),y:Math.cos(a)},ex=p.x-opp.x,ey=p.y-opp.y
     const sx=d.index===1||d.index===2?1:-1,sy=d.index===2||d.index===3?1:-1,w=Math.max(.1,(ex*u.x+ey*u.y)*sx),h=Math.max(.1,(ex*v.x+ey*v.y)*sy),cx=opp.x+u.x*sx*w/2+v.x*sy*h/2,cy=opp.y+u.y*sx*w/2+v.y*sy*h/2
     P.onPatch(o.id,{x:cm(cx-w/2),y:cm(cy-h/2),width_m:cm(w),depth_m:cm(h),points:o.points?.map(q=>({x:q.x*w/o.width_m,y:q.y*h/o.depth_m}))})}}}
  const up=(e:PointerEvent)=>{const d=drag.current;if(!d)return;drag.current=null;const P=live.current,p=d.at
   if(d.kind==='box'){if(P.tool==='measure'){if(!d.moved)setGesture(null);return}setGesture(null)
    if(!d.moved||Math.hypot(p.x-d.start.x,p.y-d.start.y)<2){P.onNotice('Khung quá nhỏ. Kéo một khung quanh cả mái nhà.');return}
    const r=svg.current!.getBoundingClientRect(),x0=d.screen.x-r.left,y0=d.screen.y-r.top,x1=e.clientX-r.left,y1=e.clientY-r.top
    P.onBox([[x0,y0],[x1,y0],[x1,y1],[x0,y1]].map(([x,y])=>{const g=map.unproject([x,y]);return [g.lng,g.lat] as LngLat}));return}
   if(d.kind==='place'){setGesture(null);const preset=PRESETS.find(v=>'place:'+v.kind===P.tool);if(preset){const r=Math.hypot(p.x-d.start.x,p.y-d.start.y);P.onPlace(preset,d.start,d.moved&&r>.25?Math.min(60,r*2):undefined)}return}
   if(d.kind==='stroke'){setStroke(null);const s=d.points!
    if(!d.moved||strokeLength(s)*scaleOf(viewRef.current)<8)clickPoint.current(d.start,e.shiftKey);else commit.current(s);return}
   if(d.kind==='marquee'){setGesture(null);const x0=Math.min(d.start.x,p.x),x1=Math.max(d.start.x,p.x),y0=Math.min(d.start.y,p.y),y1=Math.max(d.start.y,p.y),ids=P.obstacles.filter(o=>{const cx=o.x+o.width_m/2,cy=o.y+o.depth_m/2;return cx>=x0&&cx<=x1&&cy>=y0&&cy<=y1}).map(o=>o.id);setMulti(ids);P.onSelect(ids[ids.length-1]??null);return}
   if(d.kind==='house'||d.kind==='house-turn'){setHouse(null);if(d.moved){const c={x:P.config.roof_width_m/2,y:P.config.roof_height_m/2};if(d.kind==='house')P.onMoveHouse(p.x-d.start.x,p.y-d.start.y,0);else P.onMoveHouse(0,0,Math.round((Math.atan2(p.x-c.x,p.y-c.y)-Math.atan2(d.start.x-c.x,d.start.y-c.y))*1800/Math.PI)/10)}return}
   if(d.kind==='panel'){setPanelDraft(null);if(d.moved)P.onPanelsMove([{id:d.id,x:cm(d.originals![0].x+p.x-d.start.x),y:cm(d.originals![0].y+p.y-d.start.y)}]);return}
   setDraft(null)
   if(d.moved){if(d.kind==='roof')P.onRoof(d.points!);else if(d.kind==='face')P.onGeometry({roof_faces:P.config.roof_faces.map(f=>f.id===d.id?{...f,polygon:d.points!}:f)});else if(d.kind==='opening')P.onGeometry({roof_openings:P.config.roof_openings.map((h,i)=>i===d.hole?d.points!:h)})}
   if(d.moved&&!['roof','face','opening'].includes(d.kind))P.onEditEnd()}
  window.addEventListener('pointermove',move);window.addEventListener('pointerup',up);window.addEventListener('pointercancel',up)
  return()=>{window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',up);window.removeEventListener('pointercancel',up)}},[map])
 const clickPoint=useRef<(p:Point,free:boolean)=>void>(()=>{}),commit=useRef(commitStroke);commit.current=commitStroke
 clickPoint.current=(raw,free)=>{const p=snap(raw,free),first=points[0];if(first&&points.length>2&&Math.hypot(first.x-raw.x,first.y-raw.y)*px<14){finish(points);return}
  if(points.length<48)setPoints(a=>[...a,p])}
 // Map panning and tilting must not start from a shape or while a drawing tool is active.
 useEffect(()=>{const el=svg.current!,stop=(e:Event)=>{if((e as MouseEvent).button>0)return;if(catchRef.current||(e.target as Element).closest('[data-hit],[data-handle]'))e.stopPropagation()}
  el.addEventListener('mousedown',stop);el.addEventListener('touchstart',stop,{passive:true})
  const click=(e:{originalEvent:MouseEvent})=>{if(!(e.originalEvent.target as Element).closest?.('.ed-svg [data-hit],.ed-svg [data-handle]')&&!catchRef.current)live.current.onSelect(null)}
  map.on('click',click);return()=>{el.removeEventListener('mousedown',stop);el.removeEventListener('touchstart',stop);map.off('click',click)}},[map])
 const catchRef=useRef(catching);catchRef.current=catching
 function deleteNode(i:number){const r=removeNode(outerRoof(config),i);if(r.ok){props.onRoof(r.ring);setNode(null)}else props.onNotice(r.reason)}
 useEffect(()=>{const key=(e:KeyboardEvent)=>{const t=e.target as HTMLElement;if(['INPUT','TEXTAREA','SELECT'].includes(t.tagName)||t.isContentEditable||document.querySelector('[aria-modal=true]'))return
  const P=live.current,k=e.key,low=k.toLowerCase(),mod=e.ctrlKey||e.metaKey,done=()=>{e.preventDefault();e.stopImmediatePropagation()}
  if(tool!=='select'){
   if(k==='Escape'){if(points.length)setPoints([]);else if(gesture)setGesture(null);else P.onTool('select');done()}
   else if(k==='Enter'&&points.length>2){finish(points);done()}
   else if((k==='Backspace'||k==='Delete'||mod&&low==='z')&&points.length){setPoints(a=>a.slice(0,-1));done()}
   if(tool!=='panel')return}
  const panel=selected?.startsWith('panel:')?P.design?.panels.find(p=>'panel:'+p.id===selected):null
  const arrow=(small:number,big:number)=>{const s=e.shiftKey?big:small;return {dx:k==='ArrowRight'?s:k==='ArrowLeft'?-s:0,dy:k==='ArrowUp'?s:k==='ArrowDown'?-s:0}}
  if(panel&&P.panelsEditable){if(k.startsWith('Arrow')&&!mod){const {dx,dy}=arrow(.05,.5);P.onPanelsMove([{id:panel.id,x:cm(panel.x+dx),y:cm(panel.y+dy)}]);done()}else if(k==='Delete'||k==='Backspace'){P.onPanelsDelete([panel.id]);P.onSelect(null);done()}return}
  if(!P.editable)return
  if(node!=null&&(k==='Delete'||k==='Backspace')){deleteNode(node);done();return}
  if(k==='Escape'&&(node!=null||multi.length)){setNode(null);setMulti([]);if(multi.length)done();return}
  if(mod&&low==='c'&&picked.length){copied=P.obstacles.filter(o=>picked.includes(o.id));pasteCount=0;P.onNotice(`Đã sao chép ${copied.length} vật. Nhấn Ctrl V để dán.`);done()}
  else if(mod&&low==='v'&&copied.length){const ids=P.onPaste(copied,++pasteCount);setMulti(ids.length>1?ids:[]);done()}
  else if(mod&&low==='a'&&P.obstacles.length){setMulti(P.obstacles.map(o=>o.id));P.onSelect(P.obstacles[P.obstacles.length-1].id);done()}
  else if((k==='Delete'||k==='Backspace')&&picked.length>1){P.onDeleteMany(picked);setMulti([]);done()}
  else if((k==='Delete'||k==='Backspace')&&selected?.startsWith('face:')){P.onGeometry({roof_faces:P.config.roof_faces.filter(f=>'face:'+f.id!==selected)});P.onSelect(null);done()}
  else if(k.startsWith('Arrow')&&picked.length&&!mod){const {dx,dy}=arrow(.1,1);P.onEditStart();P.onMoveMany(P.obstacles.filter(o=>picked.includes(o.id)).map(o=>({id:o.id,x:cm(o.x+dx),y:cm(o.y+dy)})));done()}}
  window.addEventListener('keydown',key,true);return()=>window.removeEventListener('keydown',key,true)})

 const centre={x:config.roof_width_m/2,y:config.roof_height_m/2},obj=picked.length===1?obstacles.find(o=>o.id===picked[0]):null,face=faces.find(f=>'face:'+f.id===selected)
 const showRoof=hasRoof&&editable&&tool==='select'&&selected==='roof',matrix=`matrix(${view.a} ${view.b} ${view.c} ${view.d} ${view.e} ${view.f})`
 const houseShift=house?`translate(${house.dx} ${house.dy}) rotate(${-house.turn} ${centre.x} ${centre.y})`:undefined
 const handleAt=(p:Point,kind:string,index:number,extra:Record<string,unknown>={},cls='')=>{const s=S(p);return <circle key={`${kind}${extra['data-hole']??''}-${extra['data-mid']?'m':''}${index}`} data-handle={kind} data-index={index} {...extra} cx={s.x} cy={s.y} r={extra['data-mid']?4.5:6.5} className={'ed-handle '+cls}/>}
 const preset=tool.startsWith('place:')?PRESETS.find(p=>'place:'+p.kind===tool):null
 const live2=!!scene&&scene.sun.altitude_deg>0
 const drawn=draft?.roof_polygon??null
 const measure=tool==='measure'&&gesture?Math.hypot(gesture.b.x-gesture.a.x,gesture.b.y-gesture.a.y):0
 const next=points.length&&hover?snap(hover,false):null
 return <svg ref={svg} className={`ed-svg${catching?' catching':''}${tool==='panel'?' panel-tool':''}`} width={size.clientWidth} height={size.clientHeight} aria-label="Bản vẽ mái trên bản đồ" onPointerDown={down} onPointerMove={e=>{if(drawing||preset)setHover(cursor(e))}} onPointerLeave={()=>setHover(null)}>
  {layers.outlines&&!catching&&editable&&buildings.map(b=>{const pts=b.ring.map(p=>{const q=map.project(p);return `${q.x},${q.y}`}).join(' ');return <polygon key={b.id} data-hit={'building:'+b.id} points={pts} className={`ed-building${b.contains&&!hasRoof?' here':''}`}><title>{`${b.name||'Nền nhà từ bản đồ'} · ${Math.round(b.area_m2)} m²`}</title></polygon>})}
  {layers.sunPath&&<SunDial map={map} config={config} clock={clock} moves={moves}/>}
  <g transform={matrix} style={{'--u':1/px} as CSSProperties}>
   <g transform={houseShift}><Drawing config={draft?shaped:config} obstacles={obstacles} scene={scene} design={design} stale={stale} selected={selected} picked={picked} layers={layers} hasRoof={hasRoof} photo={photo} highlight={highlight} roof={roof} draftPanel={panelDraft} live={live2} heat={heat}/></g>
   {tool==='panel'&&slots.map((s,i)=><rect key={`${s.x},${s.y}`} data-hit={'slot:'+i} x={s.x} y={s.y} width={s.width_m} height={s.height_m} transform={`rotate(${s.rotation_deg||0} ${s.x+s.width_m/2} ${s.y+s.height_m/2})`} className="ed-slot"/>)}
   {gesture&&(tool==='select'||tool==='box')&&tool==='select'&&<rect x={Math.min(gesture.a.x,gesture.b.x)} y={Math.min(gesture.a.y,gesture.b.y)} width={Math.abs(gesture.b.x-gesture.a.x)} height={Math.abs(gesture.b.y-gesture.a.y)} className="ed-box"/>}
   {gesture&&preset&&Math.hypot(gesture.b.x-gesture.a.x,gesture.b.y-gesture.a.y)>.25&&<circle cx={gesture.a.x} cy={gesture.a.y} r={Math.hypot(gesture.b.x-gesture.a.x,gesture.b.y-gesture.a.y)} className="ed-box"/>}
   {preset&&hover&&!gesture&&(preset.shape==='ellipse'?<ellipse cx={hover.x} cy={hover.y} rx={preset.w/2} ry={preset.d/2} className="ed-ghost"/>:<rect x={hover.x-preset.w/2} y={hover.y-preset.d/2} width={preset.w} height={preset.d} className="ed-ghost"/>)}
   {points.length>0&&<polyline points={line([...points,...(stroke??(next?[next]:[]))])} className="ed-draw"/>}{stroke&&!points.length&&<polyline points={line(stroke)} className="ed-draw"/>}
  </g>
  {tool==='box'&&gesture&&(()=>{const a=S(gesture.a),b=S(gesture.b);return <g pointerEvents="none"><rect x={Math.min(a.x,b.x)} y={Math.min(a.y,b.y)} width={Math.abs(a.x-b.x)} height={Math.abs(a.y-b.y)} className="ed-box"/><Tag x={(a.x+b.x)/2} y={Math.min(a.y,b.y)-14} text={`${(Math.abs(a.x-b.x)/px).toFixed(1).replace('.',',')} × ${(Math.abs(a.y-b.y)/px).toFixed(1).replace('.',',')} m`}/></g>})()}
  {tool==='measure'&&gesture&&(()=>{const a=S(gesture.a),b=S(gesture.b);return <g pointerEvents="none" className="ed-measure"><line x1={a.x} y1={a.y} x2={b.x} y2={b.y}/><circle cx={a.x} cy={a.y} r="4"/><circle cx={b.x} cy={b.y} r="4"/><Tag x={(a.x+b.x)/2} y={(a.y+b.y)/2-16} text={`${metres(measure)} m`}/></g>})()}
  {points.map((p,i)=>{const s=S(p);return <circle key={i} cx={s.x} cy={s.y} r={i?3.5:6} className="ed-handle draw" pointerEvents="none"/>})}
  {next&&(()=>{const a=S(points[points.length-1]),b=S(next);return <Tag x={(a.x+b.x)/2} y={(a.y+b.y)/2-14} text={`${metres(Math.hypot(next.x-points[points.length-1].x,next.y-points[points.length-1].y))} m`}/>})()}
  {hasRoof&&layers.dimensions&&!house&&(selected==='roof'||drawn||!design)&&roof.length<=24&&roof.map((p,i)=>{const q=roof[(i+1)%roof.length],a=S(p),b=S(q),len=Math.hypot(a.x-b.x,a.y-b.y);if(len<46)return null
   const c=S({x:roof.reduce((s,v)=>s+v.x,0)/roof.length,y:roof.reduce((s,v)=>s+v.y,0)/roof.length}),mx=(a.x+b.x)/2,my=(a.y+b.y)/2,nx=(a.y-b.y)/len,ny=(b.x-a.x)/len,out=(mx-c.x)*nx+(my-c.y)*ny>=0?1:-1
   const x=mx+nx*out*17,y=my+ny*out*17
   return edge===i&&showRoof?<foreignObject key={i} x={x-38} y={y-15} width="76" height="30" data-handle="edge-input"><input className="ed-edge-input" autoFocus type="number" step=".01" min=".1" aria-label="Chiều dài cạnh (m)" defaultValue={edgeLength(roof,i,1).toFixed(2)} onPointerDown={e=>e.stopPropagation()} onBlur={e=>{const v=Number(e.target.value);setEdge(null);if(v>.1&&Math.abs(v-edgeLength(roof,i,1))>.005)props.onEdge(i,v)}} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur();if(e.key==='Escape'){e.currentTarget.value='';e.currentTarget.blur()}}}/></foreignObject>
    :<Tag key={i} x={x} y={y} text={metres(edgeLength(roof,i,1))} onClick={showRoof?()=>setEdge(i):undefined}/>})}
  {showRoof&&roof.length<=48&&<>{roof.length<=16&&roof.map((p,i)=>{const q=roof[(i+1)%roof.length];return Math.hypot(p.x-q.x,p.y-q.y)*px>30?handleAt({x:(p.x+q.x)/2,y:(p.y+q.y)/2},'roof',i,{'data-mid':'1'},'mid'):null})}{roof.map((p,i)=>handleAt(p,'roof',i,{onDoubleClick:()=>deleteNode(i)},node===i?'on':''))}{holes.flatMap((h,j)=>h.map((p,i)=>handleAt(p,'opening',i,{'data-hole':j})))}</>}
  {face&&editable&&tool==='select'&&face.polygon.map((p,i)=>handleAt(p,'face',i))}
  {obj&&editable&&tool==='select'&&<>{obj.shape==='polygon'?footprint(obj).map((p,i)=>handleAt(p,'vertex',i)):obj.shape==='ellipse'?handleAt({x:obj.x+obj.width_m,y:obj.y+obj.depth_m/2},'resize',1):footprint({...obj,shape:'rect'}).map((p,i)=>handleAt(p,'resize',i))}
   {obj.shape!=='ellipse'&&(()=>{const a=(obj.rotation_deg||0)*Math.PI/180,r=obj.depth_m/2+22/px,c={x:obj.x+obj.width_m/2,y:obj.y+obj.depth_m/2};return handleAt({x:c.x-Math.sin(a)*r,y:c.y+Math.cos(a)*r},'rotate',0,{},'turn')})()}</>}
  {tool==='move-house'&&hasRoof&&(()=>{const a=-(house?.turn||0)*Math.PI/180,r=config.roof_height_m/2+34/px,c={x:centre.x+(house?.dx||0),y:centre.y+(house?.dy||0)};return <>{handleAt({x:c.x-Math.sin(a)*r,y:c.y+Math.cos(a)*r},'house-turn',0,{},'turn')}{house?.turn?<Tag x={S(c).x} y={S(c).y} text={`${house.turn>0?'+':''}${house.turn.toLocaleString('vi-VN')}°`}/>:null}</>})()}
  {(layers.labels?obstacles:obj?[obj]:[]).map(o=>{const s=S({x:o.x+o.width_m/2,y:o.y+o.depth_m/2}),r=Math.max(o.width_m,o.depth_m)/2*px;return <Tag key={o.id} x={s.x} y={s.y+Math.min(r,220)+16} text={`${o.label.slice(0,24)} · ${o.height_m.toLocaleString('vi-VN',{maximumFractionDigits:1})} m${o.height_assumed?' ?':''}`}/>})}
  {design&&layers.labels&&px>9&&design.panels.map((p,i)=>{const s=S({x:p.x+p.width_m/2,y:p.y+p.height_m/2});return <text key={p.id} x={s.x} y={s.y} className="ed-panel-code">{panelLabel(i)}</text>})}
  {pin&&(()=>{const s=map.project(pin);return <g transform={`translate(${s.x} ${s.y})`} className="ed-pin" pointerEvents="none"><path d="M0 0c-9-12-12-16-12-22a12 12 0 1 1 24 0c0 6-3 10-12 22Z"/><circle cy="-22" r="4.5"/></g>})()}
 </svg>
}
/** A dragged corner lines up with its neighbours when it is within a few pixels of level or plumb. */
function alignCorner(p:Point,a:Point,b:Point,tol:number):Point{const x=[a.x,b.x].find(v=>Math.abs(v-p.x)<tol),y=[a.y,b.y].find(v=>Math.abs(v-p.y)<tol);return {x:x??p.x,y:y??p.y}}
function Tag({x,y,text,onClick}:{x:number;y:number;text:string;onClick?:()=>void}){const w=text.length*6.6+14
 return <g transform={`translate(${x} ${y})`} className={'ed-tag'+(onClick?' click':'')} data-handle={onClick?'tag':undefined} onPointerDown={onClick?e=>e.stopPropagation():undefined} onClick={onClick}><rect x={-w/2} y="-10" width={w} height="20" rx="3"/><text y="4">{text}</text></g>}
/** Today's sun path as seen from above: rim = horizon, centre = overhead. */
function SunDial({map,config,clock,moves}:{map:GeoMap;config:Config;clock:{date:string;hour:number};moves:number}){
 const c=centreOf(config),R=Math.max(12,Math.hypot(config.roof_width_m,config.roof_height_m)*.85)
 const at=(az:number,alt:number)=>{const r=R*(90-Math.max(0,alt))/90,a=az*Math.PI/180;return map.project(fromEN(c,{x:Math.sin(a)*r,y:Math.cos(a)*r}))}
 const path=useMemo(()=>{const out:{h:number;alt:number;az:number}[]=[];for(let h=4.5;h<=19.5;h+=.25){const s=solarPosition(config.latitude,config.longitude,clock.date,h);if(s.alt>=0)out.push({h,...s})}return out},[config.latitude,config.longitude,clock.date]),now=solarPosition(config.latitude,config.longitude,clock.date,clock.hour)
 void moves
 const rim=Array.from({length:73},(_,i)=>at(i*5,0)),s=at(now.az,now.alt),o=map.project(c)
 return <g className="ed-dial" pointerEvents="none"><polyline points={rim.map(p=>`${p.x},${p.y}`).join(' ')}/>{path.length>1&&<polyline className="path" points={path.map(p=>{const q=at(p.az,p.alt);return `${q.x},${q.y}`}).join(' ')}/>}
  {path.filter(p=>p.h%3===0).map(p=>{const q=at(p.az,p.alt);return <g key={p.h}><circle cx={q.x} cy={q.y} r="2.5"/><text x={q.x} y={q.y-7}>{p.h}h</text></g>})}
  {([[0,'B'],[90,'Đ'],[180,'N'],[270,'T']] as const).map(([a,t])=>{const q=at(a,0);return <text key={t} className="dir" x={q.x} y={q.y+4}>{t}</text>})}
  {now.alt>0&&<><line x1={o.x} y1={o.y} x2={s.x} y2={s.y}/><circle className="sun" cx={s.x} cy={s.y} r="9"/></>}</g>}
