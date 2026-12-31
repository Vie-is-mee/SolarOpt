// The 3D model standing on the map. Its camera copies the map's, so tilting or turning the map turns the house.
import {useMemo,useLayoutEffect,useEffect,useRef,useState,type MutableRefObject} from 'react'
import * as THREE from 'three'
import type {Config,Design,Obstacle,Point,Scene} from '../studioTypes'
import {assetSteps,disposeAssets,buildModel,outdoorEnvironment,shapeKey,shadowSize,type ModelAssets,type PanelField} from '../components/roofModel'
import {empty,compass,skyPoint,sunModel,sunPath} from '../components/scenery3d'
import {centreOf,metresPerDegree,toEN} from './geo'
import type {GeoMap,Grab} from './MapStage'
import type {SunPaint} from './sunPaint'
import type {Layers} from './tools'
import {WORK_LIGHT,skyLight,type SkyLight} from './skyLight'

const D=Math.PI/180
type World={renderer:THREE.WebGLRenderer;scene:THREE.Scene;camera:THREE.PerspectiveCamera;house:THREE.Group;model:THREE.Group;decor:THREE.Group;mark:THREE.Group;sun:THREE.DirectionalLight;sky:THREE.HemisphereLight;ground:THREE.Mesh;assets:ModelAssets;field?:PanelField;activate:(on:boolean)=>void;compile:()=>void;invalidate:()=>void;light?:SkyLight;photo:{src:string;tex:THREE.Texture}|null;heat:{src:HTMLCanvasElement;tex:THREE.Texture}|null;around:{src:string;tex:THREE.Texture}|null;box:THREE.Box3|null;handle:THREE.Mesh|null;draw:()=>void}
/** Dragging a selected object: along the ground, or its top up and down. */
type Hold={id:string;kind:'move'|'height';plane:THREE.Plane;from:THREE.Vector3;dx:number;dy:number;height:number;base:number;first:number;moved:boolean}
/** The satellite picture takes the light of the moment too, so the model does not stand on a midday photo at dusk. */
function paintMap(map:GeoMap,{map:m}:SkyLight){
 try{for(const id of ['satellite','custom','satellite__s','custom__s'])if(map.getLayer(id)){const set=(k:'raster-brightness-max'|'raster-saturation'|'raster-contrast',v:number)=>{const old=(map.getPaintProperty(id,k) as number|undefined)??(k==='raster-brightness-max'?1:0);if(Math.abs(old-v)>.004)map.setPaintProperty(id,k,v)}
   set('raster-brightness-max',m.max);set('raster-saturation',m.saturation);set('raster-contrast',m.contrast)}
  if(!map.getLayer('wash')){if(!m.washOpacity||!map.isStyleLoaded())return;map.addLayer({id:'wash',type:'background',paint:{'background-color':m.wash,'background-opacity':0}})}
  map.setPaintProperty('wash','background-color',m.wash);map.setPaintProperty('wash','background-opacity',m.washOpacity)}catch{/* the map is being replaced */}}
const stats={create_ms:0,model_ms:0,frame_ms:0,draws:0}
export const timings=()=>({...stats})
function idle(fn:()=>void){
 let id=0,timeout=0
 const frame=requestAnimationFrame(()=>{
  if(typeof window.requestIdleCallback==='function')id=window.requestIdleCallback(fn,{timeout:100})
  else timeout=window.setTimeout(fn,0)
 })
 return ()=>{cancelAnimationFrame(frame);if(id)window.cancelIdleCallback(id);clearTimeout(timeout)}
}

export default function Stage3D(props:{active?:boolean;/** Share of sunlight not lost to clouds while a moment is being looked at; null = even working light. */clear?:number|null;around:{url:string;side:number}|null;map:GeoMap;editable:boolean;heat:SunPaint|null;grab:MutableRefObject<Grab|null>;probe:MutableRefObject<((x:number,y:number)=>Point|null)|null>;onEditStart:()=>void;onPatch:(id:string,p:Partial<Obstacle>)=>void;onEditEnd:()=>void;config:Config;obstacles:Obstacle[];scene:Scene|null;design:Design|null;photo:string|null;layers:Layers;date:string;selected:string|null;hasRoof:boolean;onSelect:(id:string|null)=>void;onSnapshot:(fn:(()=>void)|null)=>void}){
 const {active=true,clear=null,map,config,obstacles,scene,design,photo,layers,date,selected,hasRoof,heat}=props
 const latest=useRef(props);latest.current=props;const tag=useRef<HTMLDivElement>(null)
 const host=useRef<HTMLDivElement>(null),world=useRef<World|null>(null),[error,setError]=useState(''),[epoch,setEpoch]=useState(0),[ready,setReady]=useState(0)
 const shape=useMemo(()=>shapeKey(hasRoof?scene:null),[hasRoof,scene])
 const site=useRef(config);site.current=config
 useEffect(()=>{const el=host.current!;let renderer:THREE.WebGLRenderer
  let cancel=()=>{},release=()=>{},dead=false
  const assets={} as ModelAssets
  let pmrem:THREE.PMREMGenerator|undefined,env:THREE.WebGLRenderTarget|undefined
  const started=performance.now()
  function* init(){
  try{renderer=new THREE.WebGLRenderer({antialias:true,alpha:true,preserveDrawingBuffer:false})}catch{setError('Trình duyệt chưa tạo được đồ họa 3D. Đóng bớt tab đồ họa rồi thử lại.');return}
  setError('');renderer.debug.checkShaderErrors=false;renderer.setClearColor(0,0);renderer.setPixelRatio(Math.min(2,window.devicePixelRatio));renderer.shadowMap.autoUpdate=false;renderer.shadowMap.enabled=true;renderer.shadowMap.type=THREE.PCFSoftShadowMap;renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1.05
  el.appendChild(renderer.domElement)
  yield
  yield* assetSteps(assets,renderer)
  pmrem=new THREE.PMREMGenerator(renderer);pmrem.compileEquirectangularShader()
  yield
  env=outdoorEnvironment(renderer,assets.sky,pmrem);pmrem=undefined
  yield
  const s=new THREE.Scene();s.environment=env.texture;s.environmentIntensity=.55
  const camera=new THREE.PerspectiveCamera(36,1,.1,5000),sky=new THREE.HemisphereLight(0xe6f1ff,0x8d9b74,.5),sun=new THREE.DirectionalLight(0xfff1d6,3)
  sun.castShadow=true;sun.shadow.mapSize.setScalar(shadowSize());sun.shadow.bias=-.0002;sun.shadow.normalBias=.012;sun.shadow.radius=3
  // The satellite picture is the ground; this plane only receives the shadows.
  const ground=new THREE.Mesh(new THREE.PlaneGeometry(600,600),new THREE.ShadowMaterial({opacity:.38}));ground.rotation.x=-Math.PI/2;ground.receiveShadow=true
  const house=new THREE.Group(),model=new THREE.Group(),decor=new THREE.Group(),mark=new THREE.Group();house.add(model,decor,mark,sun,sun.target);s.add(house,sky,ground)
  let enabled=false,dirty=true,moving=false,timer=0,capture=false,compiled=false,queued=false
  // MapLibre schedules the animation frame. A second RAF here would lag the map.
  const draw=()=>{dirty=true;if(enabled&&compiled&&!queued){queued=true;map.triggerRepaint()}}
  const invalidate=()=>{renderer.shadowMap.needsUpdate=true;draw();warm()}
  // While 3D is hidden, one frame nobody sees after each change: textures and shaders are ready before the click on 3D.
  let warming=0
  const warm=()=>{if(enabled||!compiled||dead)return;clearTimeout(warming);warming=window.setTimeout(()=>{if(enabled||dead)return
   try{
    camera.near=1;camera.far=2000;camera.position.set(0,260,1);camera.up.set(0,1,0);camera.lookAt(0,0,0);camera.updateProjectionMatrix();camera.updateMatrixWorld()
    renderer.shadowMap.needsUpdate=true;fitShadow();renderer.render(s,camera);renderer.shadowMap.needsUpdate=true
   }catch{if(!dead)setError('Không thể chuẩn bị vật liệu 3D. Vui lòng thử lại.')}
  },350)}
  // Fit in light space, including the feet of the walls and moving obstacles.
  const fitShadow=()=>{
   house.updateMatrixWorld(true)
   const cam=sun.shadow.camera,box=new THREE.Box3(),part=new THREE.Box3(),matrix=new THREE.Matrix4()
   cam.position.copy(sun.getWorldPosition(new THREE.Vector3()))
   cam.lookAt(sun.target.getWorldPosition(new THREE.Vector3()));cam.updateMatrixWorld()
   model.traverseVisible(o=>{
    if(!(o instanceof THREE.Mesh)||!o.castShadow)return
    const obj=o instanceof THREE.InstancedMesh?o:o.geometry
    if(!obj.boundingBox)obj.computeBoundingBox()
    matrix.multiplyMatrices(cam.matrixWorldInverse,o.matrixWorld)
    box.union(part.copy(obj.boundingBox!).applyMatrix4(matrix))
   })
   if(box.isEmpty())return
   cam.left=box.min.x-1;cam.right=box.max.x+1;cam.bottom=box.min.y-1;cam.top=box.max.y+1
   cam.near=.1;cam.far=Math.max(10,-box.min.z+10);cam.updateProjectionMatrix()
  }
  const move=()=>{dirty=true;moving=true;clearTimeout(timer);timer=window.setTimeout(()=>{moving=false;draw()},160)}
  const render=()=>{
   queued=false
   if(!enabled||!compiled||!dirty||latest.current.active===false)return
   const start=performance.now(),ratio=moving&&!capture?1:Math.min(2,window.devicePixelRatio)
   if(renderer.getPixelRatio()!==ratio)renderer.setPixelRatio(ratio)
   const box=map.getContainer(),w=box.clientWidth,h=box.clientHeight,c=map.getCenter(),fov=map.getVerticalFieldOfView(),pitch=map.getPitch()*D,bearing=map.getBearing()*D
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
   if(renderer.shadowMap.needsUpdate&&sun.castShadow)fitShadow()
   dirty=false;renderer.render(s,camera)
   stats.frame_ms=performance.now()-start;stats.draws=renderer.info.render.calls
   if(capture){capture=false;save()}
  }
  const lost=(e:Event)=>{e.preventDefault();setError('Mất kết nối đồ họa 3D (trình duyệt đã thu hồi WebGL).')};renderer.domElement.addEventListener('webglcontextlost',lost)
  const ray=new THREE.Raycaster(),aim=(x:number,y:number)=>{const b=map.getContainer();ray.setFromCamera(new THREE.Vector2(x/b.clientWidth*2-1,-(y/b.clientHeight)*2+1),camera)}
  const owner=(hit?:THREE.Intersection)=>{let o:THREE.Object3D|null=hit?.object??null;while(o&&o.userData.obstacle===undefined)o=o.parent;return o}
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
  const grab:Grab={
   down:(x,y)=>{const t=target(x,y),P=latest.current,o=P.obstacles.find(v=>v.id===P.selected),w=world.current;if(!t||!o)return false
    const view=camera.getWorldDirection(new THREE.Vector3()).setY(0).normalize(),top=w?.box?.max.y??0
    hold={id:o.id,kind:t.kind,from:t.at,plane:new THREE.Plane().setFromNormalAndCoplanarPoint(t.kind==='move'?new THREE.Vector3(0,1,0):view,t.at),dx:0,dy:0,height:o.height_m,first:o.height_m,base:top-o.height_m,moved:false};return true},
   move:(x,y)=>{const g=group(),w=world.current;if(!hold||!w)return;aim(x,y);const p=ray.ray.intersectPlane(hold.plane,new THREE.Vector3());if(!p)return;hold.moved=true
    if(hold.kind==='move'){const a=inHouse(hold.from),b=inHouse(p);if(Math.hypot(b.x-a.x,b.z-a.z)>400)return;hold.dx=b.x-a.x;hold.dy=a.z-b.z;g?.position.set(hold.dx,0,-hold.dy);mark.position.set(hold.dx,0,-hold.dy)}
    else{hold.height=Math.max(.1,Math.round((hold.first+p.y-hold.from.y)*10)/10);const k=hold.height/hold.first;for(const m of [g,mark]){m?.scale.setY(k);m?.position.setY(hold.base*(1-k))}
     if(tag.current)tag.current.textContent=`cao ${hold.height.toLocaleString('vi-VN')} m`}
    invalidate()},
   up:()=>{const h=hold,P=latest.current,o=P.obstacles.find(v=>v.id===h?.id);hold=null;if(!h?.moved||!o)return
    const cm=(v:number)=>Math.round(v*100)/100;P.onEditStart();P.onPatch(o.id,h.kind==='move'?{x:cm(o.x+h.dx),y:cm(o.y+h.dy)}:{height_m:h.height})
    // The check reads the project as it is after this change has been drawn.
    setTimeout(()=>latest.current.onEditEnd(),60)},
   click:(x,y)=>{aim(x,y);const hit=ray.intersectObject(model,true)[0],i=world.current?.field?.pick(hit),p=i==null?null:latest.current.design?.panels[i];latest.current.onSelect(!hit?null:p?'panel:'+p.id:owner(hit)?.userData.obstacle??'roof')},
   hover:(x,y)=>{const t=target(x,y);if(t)return t.kind==='move'?'grab':'ns-resize';aim(x,y);return ray.intersectObject(model,true).length?'pointer':''},
  }
  const probe=(x:number,y:number)=>{aim(x,y);const hit=ray.intersectObject(model,true)[0];if(!hit||owner(hit)?.userData.obstacle!==undefined)return null;const p=inHouse(hit.point),c=site.current;return {x:p.x+c.roof_width_m/2,y:c.roof_height_m/2-p.z}}
  const save=()=>{const a=map.getCanvas(),out=document.createElement('canvas');out.width=a.width;out.height=a.height;const g=out.getContext('2d')!;g.drawImage(a,0,0);g.drawImage(renderer.domElement,0,0,a.width,a.height)
   const link=document.createElement('a');link.href=out.toDataURL('image/png');link.download='SolarOpt-phoi-canh.png';link.click()}
  const activate=(on:boolean)=>{
   if(enabled===on)return
   enabled=on;queued=false
   const p=latest.current
   p.grab.current=on?grab:null;p.probe.current=on?probe:null
   if(on){
    map.on('render',render);map.on('move',move);map.on('resize',draw)
    p.onSnapshot(()=>{capture=true;draw()});draw()
   }else{
    map.off('render',render);map.off('move',move);map.off('resize',draw)
    clearTimeout(timer);moving=false;capture=false;hold=null;p.onSnapshot(null)
   }
  }
  let compiling=false
  const compile=()=>{
   if(compiling)return
   compiling=true
   cancel=idle(()=>{
    if(dead)return
    // compileAsync polls material programs even after a model change or renderer disposal.
    // Start compilation in this idle slot and let the next render finish the current scene.
    try{renderer.compile(s,camera)}catch{setError('Không thể chuẩn bị vật liệu 3D. Vui lòng thử lại.');return}
    compiled=true;stats.create_ms=performance.now()-started;draw();warm()
   })
  }
  world.current={renderer,scene:s,camera,house,model,decor,mark,sun,sky,ground,assets,photo:null,heat:null,around:null,box:null,handle:null,draw,activate,invalidate,compile}
  release=()=>{
   clearTimeout(warming);activate(false);renderer.domElement.removeEventListener('webglcontextlost',lost)
   const w=world.current!;empty(model,false);empty(s);sun.shadow.dispose()
   w.photo?.tex.dispose();w.heat?.tex.dispose();w.around?.tex.dispose();world.current=null
  }
  setReady(v=>v+1)
  }
  const steps=init(),next=()=>{
   try{if(!steps.next().done)cancel=idle(next)}
   catch{setError('Không thể chuẩn bị mô hình 3D. Vui lòng thử lại.')}
  }
  cancel=idle(next)
  return()=>{dead=true;cancel();release();pmrem?.dispose();env?.dispose();disposeAssets(assets);renderer?.dispose();renderer?.domElement.remove()}
 },[map,epoch])
 useLayoutEffect(()=>{world.current?.activate(active)},[active,ready])
 useEffect(()=>{const w=world.current;if(!w)return
  const start=performance.now()
  empty(w.model,false);w.house.rotation.y=-config.north_rotation_deg*D
  w.model.position.set(-config.roof_width_m/2,0,config.roof_height_m/2)
  w.field=buildModel(w.model,w.assets,{config,obstacles,scene:hasRoof?scene:null,design})
  stats.model_ms=performance.now()-start;w.invalidate();w.compile()
 },[config,obstacles,shape,design,hasRoof,ready])
 useEffect(()=>{const w=world.current;if(!w)return
  const apply=()=>{
   if(world.current!==w)return
   const p=latest.current,a=p.around,c=p.config
   const wide=a&&w.around?.src===a.url&&w.around.tex.image?{tex:w.around.tex,side:a.side,x0:(c.roof_width_m-a.side)/2,y0:(c.roof_height_m-a.side)/2}:null
   w.field?.finish(w.photo?.src===p.photo&&w.photo.tex.image?w.photo.tex:null,wide,p.hasRoof?w.heat?.tex??null:null,p.layers.loss)
   w.draw()
  }
  const load=(key:'photo'|'around',src?:string|null)=>{
   if(w[key]?.src===src)return
   if(key==='around'&&w.around?.tex.image)w.invalidate()
   w[key]?.tex.dispose();w[key]=null
   if(!src)return
   const tex=new THREE.TextureLoader().load(src,()=>{if(world.current===w&&w[key]?.tex===tex){apply();if(key==='around')w.invalidate()}else tex.dispose()})
   tex.colorSpace=THREE.SRGBColorSpace;tex.anisotropy=8;w[key]={src,tex}
  }
  load('photo',photo);load('around',props.around?.url)
  if(w.heat?.src!==heat?.canvas){
   w.heat?.tex.dispose();w.heat=null
   if(heat){const tex=new THREE.CanvasTexture(heat.canvas);tex.colorSpace=THREE.SRGBColorSpace;tex.anisotropy=8;w.heat={src:heat.canvas,tex}}
  }
  apply()
 },[config,obstacles,shape,design,hasRoof,photo,props.around?.url,props.around?.side,layers.loss,heat,ready])
 useEffect(()=>{const w=world.current;if(!w)return
  const alt=scene?.sun.altitude_deg??50,az=scene?.sun.azimuth_deg??150,rot=config.north_rotation_deg,day=alt>0&&layers.shadows
  w.field?.updateSun(scene?.sun)
  const reach=Math.max(4,Math.hypot(config.roof_width_m,config.roof_height_m,config.roof_elevation_m)*.5+2,...obstacles.map(o=>Math.hypot(o.x+o.width_m/2-config.roof_width_m/2,o.y+o.depth_m/2-config.roof_height_m/2,o.height_m)+Math.hypot(o.width_m,o.depth_m)/2+1))
  const look=clear==null?null:skyLight(alt,clear),L=look??WORK_LIGHT,a=((day||look?az:150)-rot)*D,up=(look&&alt<=0?35:day?Math.max(2,alt):55)*D
  w.sun.position.set(Math.sin(a)*Math.cos(up)*reach*2,Math.sin(up)*reach*2,-Math.cos(a)*Math.cos(up)*reach*2);w.sun.position.y+=config.roof_elevation_m/2;w.sun.target.position.set(0,config.roof_elevation_m/2,0)
  w.sun.castShadow=day;w.sun.shadow.normalBias=.012+.05*(1-Math.min(1,Math.max(0,alt)/22))
  w.sun.color.setRGB(...L.sun);w.sun.intensity=look||day?L.sunPower:1.6;w.sky.color.setRGB(...L.top);w.sky.groundColor.setRGB(...L.bottom);w.sky.intensity=look||day?L.skyPower:.9
  w.scene.environmentIntensity=L.shine;w.renderer.toneMappingExposure=L.exposure;(w.ground.material as THREE.ShadowMaterial).opacity=L.shadow
  w.light=L;paintMap(map,active?L:WORK_LIGHT)
  w.invalidate()
 },[config,obstacles,shape,design,scene?.sun.altitude_deg,scene?.sun.azimuth_deg,layers.shadows,clear,active,ready])
 // A new style (another base map, sharper tiles) comes without the light: paint it again.
 useEffect(()=>{const again=()=>{const L=world.current?.light;if(L&&latest.current.active!==false)paintMap(map,L)};map.on('styledata',again);return()=>{map.off('styledata',again);paintMap(map,WORK_LIGHT)}},[map])
 useEffect(()=>{const w=world.current;if(!w)return
  const rot=config.north_rotation_deg
  empty(w.decor)
  if(layers.sunPath){const o=new THREE.Vector3(),R=Math.max(26,Math.hypot(config.roof_width_m,config.roof_height_m)*1.4);w.decor.add(sunPath(o,R,config.latitude,config.longitude,date,rot),compass(o,R,rot))
   const disc=sunModel(R*.04);disc.name='sun';w.decor.add(disc)}
  w.draw()
 },[config,layers.sunPath,date,ready])
 useEffect(()=>{const w=world.current,disc=w?.decor.getObjectByName('sun');if(!disc||!w)return
  const R=Math.max(26,Math.hypot(config.roof_width_m,config.roof_height_m)*1.4),alt=scene?.sun.altitude_deg??50
  disc.visible=alt>0;disc.position.copy(skyPoint(new THREE.Vector3(),R,scene?.sun.azimuth_deg??150,alt,config.north_rotation_deg))
  w.draw()},[config,scene?.sun,layers.sunPath,date,ready])
 useEffect(()=>{const w=world.current;if(!w)return;empty(w.mark);w.box=null;w.handle=null;w.mark.scale.set(1,1,1)
  const i=selected?.startsWith('panel:')?design?.panels.findIndex(p=>'panel:'+p.id===selected)??-1:-1,corners=i>=0?w.field?.cornersOf(i):null,object=selected?w.model.children.find(o=>o.userData.obstacle===selected):null
  if(corners){const e=new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints([...corners]),new THREE.LineBasicMaterial({color:0x22d3ee,depthTest:false}));e.renderOrder=6;w.mark.add(e);w.mark.position.copy(w.model.position)}
  else if(object){w.house.updateMatrixWorld(true);const inv=w.house.matrixWorld.clone().invert(),box=new THREE.Box3(),v=new THREE.Vector3()
   object.traverse(o=>{if(o instanceof THREE.Mesh){const p=o.geometry.attributes.position;for(let k=0;k<p.count;k++)box.expandByPoint(v.fromBufferAttribute(p,k).applyMatrix4(o.matrixWorld).applyMatrix4(inv))}})
   const h=new THREE.Box3Helper(box,new THREE.Color(0x22d3ee));w.mark.position.set(0,0,0);w.mark.add(h);w.box=box
   const o=obstacles.find(v=>v.id===selected)
   if(props.editable&&o){const arrow=new THREE.Mesh(new THREE.ConeGeometry(.62,1.5,20).translate(0,1.6,0),new THREE.MeshBasicMaterial({color:0x22d3ee,depthTest:false,toneMapped:false}));arrow.renderOrder=7
    arrow.position.set((box.min.x+box.max.x)/2,box.max.y,(box.min.z+box.max.z)/2);w.mark.add(arrow);w.handle=arrow;if(tag.current)tag.current.textContent=`cao ${o.height_m.toLocaleString('vi-VN')} m${o.height_assumed?' ?':''}`}}
  w.draw()},[selected,design,obstacles,config,shape,scene?.sun,hasRoof,props.editable,ready])
 const style={visibility:active?'visible':'hidden',pointerEvents:'none'} as const
 return <><div style={style} ref={host} className="ed-stage3d" role="img" aria-label="Mô hình 3D ngôi nhà trên bản đồ"/><div ref={tag} className="ed-3dtag" style={{...style,display:'none'}}/>{active&&error&&<div className="ed-map-failed" role="alert">{error}<button type="button" className="ed-btn" onClick={()=>setEpoch(v=>v+1)}>Thử lại</button></div>}</>
}
