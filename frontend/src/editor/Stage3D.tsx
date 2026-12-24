// The 3D model standing on the map. Its camera copies the map's, so tilting or turning the map turns the house.
import {useEffect,useRef,useState,type MutableRefObject} from 'react'
import * as THREE from 'three'
import type {Config,Design,Obstacle,Point,Scene} from '../studioTypes'
import {buildModel,modelAssets,outdoorEnvironment,type ModelAssets} from '../components/roofModel'
import {compass,skyPoint,sunModel,sunPath} from '../components/scenery3d'
import {centreOf,metresPerDegree,toEN} from './geo'
import type {GeoMap,Grab} from './MapStage'
import type {SunPaint} from './sunPaint'
import type {Layers} from './tools'

const D=Math.PI/180
type World={renderer:THREE.WebGLRenderer;scene:THREE.Scene;camera:THREE.PerspectiveCamera;house:THREE.Group;model:THREE.Group;decor:THREE.Group;mark:THREE.Group;sun:THREE.DirectionalLight;sky:THREE.HemisphereLight;ground:THREE.Mesh;assets:ModelAssets;glass:THREE.Mesh[];photo:{src:string;tex:THREE.Texture}|null;heat:{src:HTMLCanvasElement;tex:THREE.Texture}|null;around:{src:string;tex:THREE.Texture}|null;box:THREE.Box3|null;handle:THREE.Mesh|null;draw:()=>void}
/** Dragging a selected object: along the ground, or its top up and down. */
type Hold={id:string;kind:'move'|'height';plane:THREE.Plane;from:THREE.Vector3;dx:number;dy:number;height:number;base:number;first:number;moved:boolean}
const empty=(g:THREE.Object3D)=>{g.traverse(o=>{if(o instanceof THREE.Mesh||o instanceof THREE.Line)o.geometry.dispose()});g.clear()}

export default function Stage3D(props:{around:{url:string;side:number}|null;map:GeoMap;editable:boolean;heat:SunPaint|null;grab:MutableRefObject<Grab|null>;probe:MutableRefObject<((x:number,y:number)=>Point|null)|null>;onEditStart:()=>void;onPatch:(id:string,p:Partial<Obstacle>)=>void;onEditEnd:()=>void;config:Config;obstacles:Obstacle[];scene:Scene|null;design:Design|null;photo:string|null;layers:Layers;date:string;selected:string|null;hasRoof:boolean;onSelect:(id:string|null)=>void;onSnapshot:(fn:(()=>void)|null)=>void}){
 const {map,config,obstacles,scene,design,photo,layers,date,selected,hasRoof,heat,onSnapshot}=props
 const latest=useRef(props);latest.current=props;const tag=useRef<HTMLDivElement>(null)
 const host=useRef<HTMLDivElement>(null),world=useRef<World|null>(null),[error,setError]=useState(''),[epoch,setEpoch]=useState(0),[loaded,setLoaded]=useState('')
 const site=useRef(config);site.current=config
 useEffect(()=>{const el=host.current!;let renderer:THREE.WebGLRenderer
  try{renderer=new THREE.WebGLRenderer({antialias:true,alpha:true,preserveDrawingBuffer:true})}catch{setError('Trình duyệt chưa tạo được đồ họa 3D. Đóng bớt tab đồ họa rồi thử lại.');return}
  setError('');renderer.setClearColor(0,0);renderer.setPixelRatio(Math.min(2,window.devicePixelRatio));renderer.shadowMap.enabled=true;renderer.shadowMap.type=THREE.PCFSoftShadowMap;renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1.05
  el.appendChild(renderer.domElement)
  const assets=modelAssets(),s=new THREE.Scene();s.environment=outdoorEnvironment(renderer,assets.sky);s.environmentIntensity=.55
  const camera=new THREE.PerspectiveCamera(36,1,.1,5000),sky=new THREE.HemisphereLight(0xe6f1ff,0x8d9b74,.5),sun=new THREE.DirectionalLight(0xfff1d6,3)
  sun.castShadow=true;sun.shadow.mapSize.set(4096,4096);sun.shadow.bias=-.0002;sun.shadow.normalBias=.04;sun.shadow.radius=3
  // The satellite picture is the ground; this plane only receives the shadows.
  const ground=new THREE.Mesh(new THREE.PlaneGeometry(600,600),new THREE.ShadowMaterial({opacity:.38}));ground.rotation.x=-Math.PI/2;ground.receiveShadow=true
  const house=new THREE.Group(),model=new THREE.Group(),decor=new THREE.Group(),mark=new THREE.Group();house.add(model,decor,mark,sun,sun.target);s.add(house,sky,ground)
  const draw=()=>{const box=map.getContainer(),w=box.clientWidth,h=box.clientHeight,c=map.getCenter(),fov=map.getVerticalFieldOfView(),pitch=map.getPitch()*D,bearing=map.getBearing()*D
   if(!w||!h)return
   const size=renderer.getSize(new THREE.Vector2());if(size.x!==w||size.y!==h)renderer.setSize(w,h)
   const at=toEN(centreOf(site.current),[c.lng,c.lat]),pxPerM=512*2**map.getZoom()/360/metresPerDegree(c.lat).lon,far=.5/Math.tan(fov*D/2)*h/pxPerM
   camera.fov=fov;camera.aspect=w/h;camera.near=Math.max(.1,far*.02);camera.far=far*12+1500;camera.updateProjectionMatrix()
   camera.position.set(at.x-far*Math.sin(pitch)*Math.sin(bearing),far*Math.cos(pitch),-(at.y-far*Math.sin(pitch)*Math.cos(bearing)))
   camera.up.set(Math.sin(bearing)*Math.cos(pitch),Math.sin(pitch),-Math.cos(bearing)*Math.cos(pitch));camera.lookAt(at.x,0,-at.y);camera.updateMatrixWorld()
   // The height arrow keeps its size on screen; its label is ordinary text above it.
   const arrow=world.current?.handle,label=tag.current
   if(arrow){house.updateMatrixWorld(true);const p=arrow.getWorldPosition(new THREE.Vector3()),d=p.distanceTo(camera.position);arrow.scale.setScalar(d*Math.tan(fov*D/2)*2/h*11);p.project(camera);if(label){label.style.display=p.z<1?'':'none';label.style.transform=`translate(${(p.x+1)/2*w}px,${(1-p.y)/2*h}px)`}}
   else if(label)label.style.display='none'
   renderer.render(s,camera)}
  world.current={renderer,scene:s,camera,house,model,decor,mark,sun,sky,ground,assets,glass:[],photo:null,heat:null,around:null,box:null,handle:null,draw}
  const lost=(e:Event)=>{e.preventDefault();setError('Mất kết nối đồ họa 3D (trình duyệt đã thu hồi WebGL).')};renderer.domElement.addEventListener('webglcontextlost',lost)
  const ray=new THREE.Raycaster(),aim=(x:number,y:number)=>{const b=map.getContainer();ray.setFromCamera(new THREE.Vector2(x/b.clientWidth*2-1,-(y/b.clientHeight)*2+1),camera)}
  const owner=(hit?:THREE.Intersection)=>{let o:THREE.Object3D|null=hit?.object??null;while(o&&o.userData.panelId===undefined&&o.userData.obstacle===undefined)o=o.parent;return o}
  const inHouse=(v:THREE.Vector3)=>house.worldToLocal(v.clone())
  /** What a press at this spot would take hold of: the height arrow, the selected object itself, or nothing. */
  const target=(x:number,y:number):{kind:'move'|'height';at:THREE.Vector3}|null=>{const P=latest.current,w=world.current,o=P.obstacles.find(v=>v.id===P.selected);if(!P.editable||!o||!w)return null
   if(w.handle){const p=w.handle.getWorldPosition(new THREE.Vector3()),b=map.getContainer(),s=p.clone().project(camera);if(Math.hypot((s.x+1)/2*b.clientWidth-x,(1-s.y)/2*b.clientHeight-y)<18)return {kind:'height',at:p}}
   aim(x,y);const hit=ray.intersectObject(model,true)[0];if(owner(hit)?.userData.obstacle===o.id)return {kind:'move',at:hit!.point}
   // Leaves have gaps and small boxes are hard to hit: the frame drawn around the object counts too.
   if(w.box){const inv=house.matrixWorld.clone().invert(),p=ray.ray.clone().applyMatrix4(inv).intersectBox(w.box,new THREE.Vector3());if(p){const q=house.localToWorld(p);if(!hit||q.distanceTo(camera.position)<hit.distance)return {kind:'move',at:q}}}
   return null}
  let hold:Hold|null=null
  const group=()=>model.children.find(c=>c.userData.obstacle===hold?.id)
  props.grab.current={
   down:(x,y)=>{const t=target(x,y),P=latest.current,o=P.obstacles.find(v=>v.id===P.selected),w=world.current;if(!t||!o)return false
    const view=camera.getWorldDirection(new THREE.Vector3()).setY(0).normalize(),top=w?.box?.max.y??0
    hold={id:o.id,kind:t.kind,from:t.at,plane:new THREE.Plane().setFromNormalAndCoplanarPoint(t.kind==='move'?new THREE.Vector3(0,1,0):view,t.at),dx:0,dy:0,height:o.height_m,first:o.height_m,base:top-o.height_m,moved:false};return true},
   move:(x,y)=>{const g=group(),w=world.current;if(!hold||!w)return;aim(x,y);const p=ray.ray.intersectPlane(hold.plane,new THREE.Vector3());if(!p)return;hold.moved=true
    if(hold.kind==='move'){const a=inHouse(hold.from),b=inHouse(p);if(Math.hypot(b.x-a.x,b.z-a.z)>400)return;hold.dx=b.x-a.x;hold.dy=a.z-b.z;g?.position.set(hold.dx,0,-hold.dy);mark.position.set(hold.dx,0,-hold.dy)}
    else{hold.height=Math.max(.1,Math.round((hold.first+p.y-hold.from.y)*10)/10);const k=hold.height/hold.first;for(const m of [g,mark]){m?.scale.setY(k);m?.position.setY(hold.base*(1-k))}
     if(tag.current)tag.current.textContent=`cao ${hold.height.toLocaleString('vi-VN')} m`}
    draw()},
   up:()=>{const h=hold,P=latest.current,o=P.obstacles.find(v=>v.id===h?.id);hold=null;if(!h?.moved||!o)return
    const cm=(v:number)=>Math.round(v*100)/100;P.onEditStart();P.onPatch(o.id,h.kind==='move'?{x:cm(o.x+h.dx),y:cm(o.y+h.dy)}:{height_m:h.height})
    // The check reads the project as it is after this change has been drawn.
    setTimeout(()=>latest.current.onEditEnd(),60)},
   click:(x,y)=>{aim(x,y);const hit=ray.intersectObject(model,true)[0],o=owner(hit);latest.current.onSelect(!hit?null:o?.userData.panelId?'panel:'+o.userData.panelId:o?.userData.obstacle??'roof')},
   hover:(x,y)=>{const t=target(x,y);if(t)return t.kind==='move'?'grab':'ns-resize';return ray.intersectObject(model,true).length?'pointer':''},
  }
  props.probe.current=(x,y)=>{aim(x,y);const hit=ray.intersectObject(model,true)[0];if(!hit||owner(hit)?.userData.obstacle!==undefined)return null;const p=inHouse(hit.point),c=site.current;return {x:p.x+c.roof_width_m/2,y:c.roof_height_m/2-p.z}}
  map.on('move',draw);map.on('resize',draw)
  onSnapshot(()=>{map.once('render',()=>{draw();const a=map.getCanvas(),out=document.createElement('canvas');out.width=a.width;out.height=a.height;const g=out.getContext('2d')!;g.drawImage(a,0,0);g.drawImage(renderer.domElement,0,0,a.width,a.height)
   const link=document.createElement('a');link.href=out.toDataURL('image/png');link.download='SolarOpt-phoi-canh.png';link.click()});map.triggerRepaint()})
  return()=>{onSnapshot(null);props.grab.current=null;props.probe.current=null;map.off('move',draw);map.off('resize',draw);renderer.domElement.removeEventListener('webglcontextlost',lost);empty(model);empty(decor);empty(mark);Object.values(assets).forEach(t=>t.dispose());world.current?.photo?.tex.dispose();world.current?.heat?.tex.dispose();world.current?.around?.tex.dispose();s.environment?.dispose();renderer.dispose();renderer.forceContextLoss();renderer.domElement.remove();world.current=null}},[map,epoch])
 useEffect(()=>{const w=world.current;if(!w)return
  if(photo&&w.photo?.src!==photo){w.photo?.tex.dispose();const tex=new THREE.TextureLoader().load(photo,()=>{if(world.current?.photo?.tex===tex)setLoaded(photo);else tex.dispose()});tex.colorSpace=THREE.SRGBColorSpace;tex.anisotropy=8;w.photo={src:photo,tex}}
  // A picture still loading would paint the roof black: use the plain roof until it is here.
  const ready=w.photo?.src===photo&&w.photo?.tex.image?w.photo.tex:null
  const wide=props.around
  if(w.around&&w.around.src!==wide?.url){w.around.tex.dispose();w.around=null}
  if(wide&&!w.around){const tex=new THREE.TextureLoader().load(wide.url,()=>{if(world.current?.around?.tex===tex)setLoaded(wide.url);else tex.dispose()});tex.colorSpace=THREE.SRGBColorSpace;tex.anisotropy=8;w.around={src:wide.url,tex}}
  if(w.heat&&w.heat.src!==heat?.canvas){w.heat.tex.dispose();w.heat=null}
  if(heat&&!w.heat){const tex=new THREE.CanvasTexture(heat.canvas);tex.colorSpace=THREE.SRGBColorSpace;tex.anisotropy=8;w.heat={src:heat.canvas,tex}}
  empty(w.model);w.house.rotation.y=-config.north_rotation_deg*D
  // The model is built with the drawing's corner at the origin; the frame centre sits on the project's coordinates.
  w.model.position.set(-config.roof_width_m/2,0,config.roof_height_m/2)
  w.glass=buildModel(w.model,w.assets,{config,obstacles,scene:hasRoof?scene:null,design,photo:ready,loss:layers.loss,heat:hasRoof?w.heat?.tex??null:null,around:wide&&w.around?.tex.image?{tex:w.around.tex,side:wide.side,x0:(config.roof_width_m-wide.side)/2,y0:(config.roof_height_m-wide.side)/2}:null})
  design?.panels.forEach((p,i)=>{if(w.glass[i])w.glass[i].userData.panelId=p.id})
  w.draw()},[config,obstacles,scene?.faces,scene?.roof_polygons,scene?.obstacle_elevations,design,photo,props.around,loaded,layers.loss,heat,hasRoof,epoch])
 useEffect(()=>{const w=world.current;if(!w)return
  const alt=scene?.sun.altitude_deg??50,az=scene?.sun.azimuth_deg??150,rot=config.north_rotation_deg,day=alt>0&&layers.shadows
  const reach=Math.max(30,...obstacles.map(o=>Math.hypot(o.x+o.width_m/2-config.roof_width_m/2,o.y+o.depth_m/2-config.roof_height_m/2)+o.height_m+4),Math.hypot(config.roof_width_m,config.roof_height_m)+config.roof_elevation_m)
  const a=((day?az:150)-rot)*D,up=(day?Math.max(2,alt):55)*D
  w.sun.position.set(Math.sin(a)*Math.cos(up)*reach*2,Math.sin(up)*reach*2,-Math.cos(a)*Math.cos(up)*reach*2);w.sun.target.position.set(0,0,0);w.sun.intensity=day?3:1.6;w.sun.castShadow=day;w.sky.intensity=day?.5:.9
  const cam=w.sun.shadow.camera;cam.left=cam.bottom=-reach;cam.right=cam.top=reach;cam.near=.1;cam.far=reach*5;cam.updateProjectionMatrix()
  empty(w.decor)
  if(layers.sunPath){const o=new THREE.Vector3(),R=Math.max(26,Math.hypot(config.roof_width_m,config.roof_height_m)*1.4);w.decor.add(sunPath(o,R,config.latitude,config.longitude,date,rot),compass(o,R,rot))
   if(alt>0){const disc=sunModel(R*.04);disc.position.copy(skyPoint(o,R,az,alt,rot));w.decor.add(disc)}}
  w.draw()},[config,obstacles,scene?.sun,layers.shadows,layers.sunPath,date,epoch])
 useEffect(()=>{const w=world.current;if(!w)return;empty(w.mark);w.box=null;w.handle=null;w.mark.scale.set(1,1,1)
  const cyan=new THREE.LineBasicMaterial({color:0x22d3ee,depthTest:false})
  const i=selected?.startsWith('panel:')?design?.panels.findIndex(p=>'panel:'+p.id===selected)??-1:-1,glass=i>=0?w.glass[i]:null,object=selected?w.model.children.find(o=>o.userData.obstacle===selected):null
  if(glass){const e=new THREE.LineSegments(new THREE.EdgesGeometry(glass.geometry),cyan);e.renderOrder=6;w.mark.add(e);w.mark.position.copy(w.model.position)}
  else if(object){w.house.updateMatrixWorld(true);const inv=w.house.matrixWorld.clone().invert(),box=new THREE.Box3(),v=new THREE.Vector3()
   object.traverse(o=>{if(o instanceof THREE.Mesh){const p=o.geometry.attributes.position;for(let k=0;k<p.count;k++)box.expandByPoint(v.fromBufferAttribute(p,k).applyMatrix4(o.matrixWorld).applyMatrix4(inv))}})
   const h=new THREE.Box3Helper(box,new THREE.Color(0x22d3ee));w.mark.position.set(0,0,0);w.mark.add(h);w.box=box
   const o=obstacles.find(v=>v.id===selected)
   if(props.editable&&o){const arrow=new THREE.Mesh(new THREE.ConeGeometry(.62,1.5,20).translate(0,1.6,0),new THREE.MeshBasicMaterial({color:0x22d3ee,depthTest:false,toneMapped:false}));arrow.renderOrder=7
    arrow.position.set((box.min.x+box.max.x)/2,box.max.y,(box.min.z+box.max.z)/2);w.mark.add(arrow);w.handle=arrow;if(tag.current)tag.current.textContent=`cao ${o.height_m.toLocaleString('vi-VN')} m${o.height_assumed?' ?':''}`}}
  w.draw()},[selected,design,obstacles,config,scene?.faces,scene?.obstacle_elevations,photo,loaded,layers.loss,heat,hasRoof,props.editable,epoch])
 return <><div ref={host} className="ed-stage3d" role="img" aria-label="Mô hình 3D ngôi nhà trên bản đồ"/><div ref={tag} className="ed-3dtag" style={{display:'none'}}/>{error&&<div className="ed-map-failed" role="alert">{error}<button type="button" className="ed-btn" onClick={()=>setEpoch(v=>v+1)}>Thử lại</button></div>}</>
}
