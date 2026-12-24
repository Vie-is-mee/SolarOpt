// The 3D model standing on the map. Its camera copies the map's, so tilting or turning the map turns the house.
import {useEffect,useRef,useState} from 'react'
import * as THREE from 'three'
import type {Config,Design,Obstacle,Scene} from '../studioTypes'
import {buildModel,modelAssets,outdoorEnvironment,type ModelAssets} from '../components/roofModel'
import {compass,skyPoint,sunModel,sunPath} from '../components/scenery3d'
import {centreOf,metresPerDegree,toEN} from './geo'
import type {GeoMap} from './MapStage'
import type {Layers} from './tools'

const D=Math.PI/180
type World={renderer:THREE.WebGLRenderer;scene:THREE.Scene;camera:THREE.PerspectiveCamera;house:THREE.Group;model:THREE.Group;decor:THREE.Group;mark:THREE.Group;sun:THREE.DirectionalLight;sky:THREE.HemisphereLight;ground:THREE.Mesh;assets:ModelAssets;glass:THREE.Mesh[];photo:{src:string;tex:THREE.Texture}|null;draw:()=>void}
const empty=(g:THREE.Object3D)=>{g.traverse(o=>{if(o instanceof THREE.Mesh||o instanceof THREE.Line)o.geometry.dispose()});g.clear()}

export default function Stage3D({map,config,obstacles,scene,design,photo,layers,date,selected,hasRoof,onSelect,onSnapshot}:{map:GeoMap;config:Config;obstacles:Obstacle[];scene:Scene|null;design:Design|null;photo:string|null;layers:Layers;date:string;selected:string|null;hasRoof:boolean;onSelect:(id:string|null)=>void;onSnapshot:(fn:(()=>void)|null)=>void}){
 const host=useRef<HTMLDivElement>(null),world=useRef<World|null>(null),[error,setError]=useState(''),[epoch,setEpoch]=useState(0),[loaded,setLoaded]=useState('')
 const site=useRef(config);site.current=config
 const pick=useRef(onSelect);pick.current=onSelect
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
   camera.up.set(Math.sin(bearing)*Math.cos(pitch),Math.sin(pitch),-Math.cos(bearing)*Math.cos(pitch));camera.lookAt(at.x,0,-at.y)
   renderer.render(s,camera)}
  world.current={renderer,scene:s,camera,house,model,decor,mark,sun,sky,ground,assets,glass:[],photo:null,draw}
  const lost=(e:Event)=>{e.preventDefault();setError('Mất kết nối đồ họa 3D (trình duyệt đã thu hồi WebGL).')};renderer.domElement.addEventListener('webglcontextlost',lost)
  const ray=new THREE.Raycaster(),click=(e:{point:{x:number;y:number}})=>{const b=map.getContainer();ray.setFromCamera(new THREE.Vector2(e.point.x/b.clientWidth*2-1,-(e.point.y/b.clientHeight)*2+1),camera)
   const hit=ray.intersectObject(model,true)[0];let o:THREE.Object3D|null=hit?.object??null
   while(o&&o.userData.panelId===undefined&&o.userData.obstacle===undefined)o=o.parent
   pick.current(!hit?null:o?.userData.panelId?'panel:'+o.userData.panelId:o?.userData.obstacle??'roof')}
  map.on('move',draw);map.on('resize',draw);map.on('click',click)
  onSnapshot(()=>{map.once('render',()=>{draw();const a=map.getCanvas(),out=document.createElement('canvas');out.width=a.width;out.height=a.height;const g=out.getContext('2d')!;g.drawImage(a,0,0);g.drawImage(renderer.domElement,0,0,a.width,a.height)
   const link=document.createElement('a');link.href=out.toDataURL('image/png');link.download='SolarOpt-phoi-canh.png';link.click()});map.triggerRepaint()})
  return()=>{onSnapshot(null);map.off('move',draw);map.off('resize',draw);map.off('click',click);renderer.domElement.removeEventListener('webglcontextlost',lost);empty(model);empty(decor);empty(mark);Object.values(assets).forEach(t=>t.dispose());world.current?.photo?.tex.dispose();s.environment?.dispose();renderer.dispose();renderer.forceContextLoss();renderer.domElement.remove();world.current=null}},[map,epoch])
 useEffect(()=>{const w=world.current;if(!w)return
  if(photo&&w.photo?.src!==photo){w.photo?.tex.dispose();const tex=new THREE.TextureLoader().load(photo,()=>{if(world.current?.photo?.tex===tex)setLoaded(photo);else tex.dispose()});tex.colorSpace=THREE.SRGBColorSpace;tex.anisotropy=8;w.photo={src:photo,tex}}
  // A picture still loading would paint the roof black: use the plain roof until it is here.
  const ready=w.photo?.src===photo&&w.photo?.tex.image?w.photo.tex:null
  empty(w.model);w.house.rotation.y=-config.north_rotation_deg*D
  // The model is built with the drawing's corner at the origin; the frame centre sits on the project's coordinates.
  w.model.position.set(-config.roof_width_m/2,0,config.roof_height_m/2)
  w.glass=buildModel(w.model,w.assets,{config,obstacles,scene:hasRoof?scene:null,design,photo:ready,loss:layers.loss})
  design?.panels.forEach((p,i)=>{if(w.glass[i])w.glass[i].userData.panelId=p.id})
  w.draw()},[config,obstacles,scene?.faces,scene?.roof_polygons,scene?.obstacle_elevations,design,photo,loaded,layers.loss,hasRoof,epoch])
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
 useEffect(()=>{const w=world.current;if(!w)return;empty(w.mark)
  const cyan=new THREE.LineBasicMaterial({color:0x22d3ee,depthTest:false})
  const i=selected?.startsWith('panel:')?design?.panels.findIndex(p=>'panel:'+p.id===selected)??-1:-1,glass=i>=0?w.glass[i]:null,object=selected?w.model.children.find(o=>o.userData.obstacle===selected):null
  if(glass){const e=new THREE.LineSegments(new THREE.EdgesGeometry(glass.geometry),cyan);e.renderOrder=6;w.mark.add(e);w.mark.position.copy(w.model.position)}
  else if(object){w.house.updateMatrixWorld(true);const inv=w.house.matrixWorld.clone().invert(),box=new THREE.Box3(),v=new THREE.Vector3()
   object.traverse(o=>{if(o instanceof THREE.Mesh){const p=o.geometry.attributes.position;for(let k=0;k<p.count;k++)box.expandByPoint(v.fromBufferAttribute(p,k).applyMatrix4(o.matrixWorld).applyMatrix4(inv))}})
   const h=new THREE.Box3Helper(box,new THREE.Color(0x22d3ee));w.mark.position.set(0,0,0);w.mark.add(h)}
  w.draw()},[selected,design,obstacles,config,scene?.faces,epoch])
 return <><div ref={host} className="ed-stage3d" role="img" aria-label="Mô hình 3D ngôi nhà trên bản đồ"/>{error&&<div className="ed-map-failed" role="alert">{error}<button type="button" className="ed-btn" onClick={()=>setEpoch(v=>v+1)}>Thử lại</button></div>}</>
}
