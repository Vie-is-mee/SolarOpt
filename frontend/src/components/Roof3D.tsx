import {useMemo,useEffect,useRef,useState} from 'react'
import {Icon} from './Icon'
import * as THREE from 'three'
import {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js'
import type {Config,Design,Obstacle,Scene} from '../studioTypes'
import {panelLabel} from '../layoutMeasurements'
import {lossColor} from '../reportData'
import {empty,compass,skyPoint,sunModel,sunPath} from './scenery3d'
import {PALETTE,disposeAssets,buildModel,downhill,modelAssets,outdoorEnvironment,shadowSize,shapeKey,type PanelField,type ModelAssets} from './roofModel'

const D=Math.PI/180
type Look='real'|'loss'
type Tool='orbit'|'measure'
type Views={home:()=>void;top:()=>void;fromSun:()=>void;sunArc:()=>void}
type Stage={renderer:THREE.WebGLRenderer;scene:THREE.Scene;camera:THREE.PerspectiveCamera;controls:OrbitControls;content:THREE.Group;decor:THREE.Group;overlay:THREE.Group;sun:THREE.DirectionalLight;ambient:THREE.HemisphereLight;
 framed:number;assets:ModelAssets;photo?:{src:string;tex:THREE.Texture};views?:Views;field?:PanelField;photoReady?:()=>void}
const fmt=(n:number,d=1)=>n.toLocaleString('vi-VN',{minimumFractionDigits:d,maximumFractionDigits:d})

export default function Roof3D({config,obstacles,scene,design,photo,sunDate}:{config:Config;obstacles:Obstacle[];scene:Scene|null;design:Design|null;photo?:string|null;sunDate?:string}){
 const shape=useMemo(()=>shapeKey(scene),[scene])
 const host=useRef<HTMLDivElement>(null),state=useRef<Stage|null>(null)
 const [glError,setGlError]=useState(''),[epoch,setEpoch]=useState(0)
 const [look,setLook]=useState<Look>('real'),[tool,setTool]=useState<Tool>('orbit'),[picked,setPicked]=useState<number|null>(null),[points,setPoints]=useState<THREE.Vector3[]>([])
 const toolRef=useRef<Tool>(tool);toolRef.current=tool
 // One collapsible menu and one help popover keep the scene clear; Esc or a click elsewhere closes them.
 const [open,setOpen]=useState<'menu'|'help'|null>(null),chrome=useRef<HTMLDivElement>(null)
 useEffect(()=>{if(!open)return
  const away=(e:PointerEvent)=>{if(!chrome.current?.contains(e.target as Node))setOpen(null)}
  const key=(e:KeyboardEvent)=>{if(e.key==='Escape')setOpen(null)}
  document.addEventListener('pointerdown',away);window.addEventListener('keydown',key)
  return()=>{document.removeEventListener('pointerdown',away);window.removeEventListener('keydown',key)}},[open])
 useEffect(()=>{const key=(e:KeyboardEvent)=>{if(e.key==='Escape'&&!open){setPicked(null);setTool('orbit')}};window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key)},[open])
 useEffect(()=>{
  const el=host.current!
  // WebGL can be unavailable (old driver, too many contexts, GPU reset). Show a message, never crash the app.
  let renderer:THREE.WebGLRenderer
  try{renderer=new THREE.WebGLRenderer({antialias:true})}catch{setGlError('Trình duyệt chưa tạo được đồ họa 3D (WebGL). Đóng bớt tab có 3D hoặc bật tăng tốc phần cứng rồi tải lại.');return}
  setGlError('')
  const lost=(e:Event)=>{e.preventDefault();setGlError('Mất kết nối đồ họa 3D (trình duyệt đã thu hồi WebGL).')}
  renderer.domElement.addEventListener('webglcontextlost',lost)
  renderer.setPixelRatio(Math.min(2,window.devicePixelRatio));renderer.shadowMap.autoUpdate=false;renderer.shadowMap.enabled=true;renderer.shadowMap.type=THREE.PCFSoftShadowMap
  renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1
  el.appendChild(renderer.domElement)
  const assets=modelAssets(renderer)
  const s=new THREE.Scene();s.background=assets.sky;s.fog=new THREE.Fog(PALETTE.horizon,120,420)
  const env=outdoorEnvironment(renderer,assets.sky);s.environment=env.texture;s.environmentIntensity=.55
  const camera=new THREE.PerspectiveCamera(42,1,.1,2000),controls=new OrbitControls(camera,renderer.domElement)
  controls.enableDamping=true;controls.maxPolarAngle=Math.PI*.48;controls.minDistance=2
  // normalBias keeps surfaces from shadowing themselves (acne) without detaching contact shadows.
  const ambient=new THREE.HemisphereLight(0xe6f1ff,0x8d9b74,.45),sun=new THREE.DirectionalLight(0xfff1d6,3)
  sun.castShadow=true;sun.shadow.mapSize.setScalar(shadowSize());sun.shadow.bias=-.0002;sun.shadow.normalBias=.012;sun.shadow.radius=3;s.add(ambient,sun,sun.target)
  assets.ground.repeat.set(60,60)
  const ground=new THREE.Mesh(new THREE.CircleGeometry(400,64),new THREE.MeshStandardMaterial({map:assets.ground,roughness:1}))
  ground.rotation.x=-Math.PI/2;ground.receiveShadow=true;s.add(ground)
  const content=new THREE.Group(),decor=new THREE.Group(),overlay=new THREE.Group();s.add(content,decor,overlay)
  state.current={renderer,scene:s,camera,controls,content,decor,overlay,sun,ambient,framed:0,assets}
  const resize=()=>{const w=el.clientWidth,h=el.clientHeight;renderer.setSize(w,h);camera.aspect=w/Math.max(1,h);camera.updateProjectionMatrix()}
  const ro=new ResizeObserver(resize);ro.observe(el);resize()
  // A click (not a drag) picks a panel, or drops a measuring point on whatever surface is under the cursor.
  const ray=new THREE.Raycaster(),down={x:0,y:0}
  const onDown=(e:PointerEvent)=>{down.x=e.clientX;down.y=e.clientY}
  const onUp=(e:PointerEvent)=>{
   if(e.button!==0||Math.hypot(e.clientX-down.x,e.clientY-down.y)>5)return
   const r=renderer.domElement.getBoundingClientRect();ray.setFromCamera(new THREE.Vector2((e.clientX-r.left)/r.width*2-1,-(e.clientY-r.top)/r.height*2+1),camera)
   const hit=ray.intersectObject(content,true)[0]
   if(toolRef.current==='measure'){if(hit)setPoints(p=>p.length>=2?[hit.point.clone()]:[...p,hit.point.clone()]);return}
   setPicked(state.current?.field?.pick(hit)??null)
  }
  renderer.domElement.addEventListener('pointerdown',onDown);renderer.domElement.addEventListener('pointerup',onUp)
  let frame=0;const loop=()=>{frame=requestAnimationFrame(loop);controls.update();renderer.render(s,camera)};loop()
  return()=>{cancelAnimationFrame(frame);ro.disconnect();renderer.domElement.removeEventListener('pointerdown',onDown);renderer.domElement.removeEventListener('webglcontextlost',lost);renderer.domElement.removeEventListener('pointerup',onUp);controls.dispose();disposeAssets(assets);empty(content,false);empty(s);sun.shadow.dispose();env.dispose();state.current?.photo?.tex.dispose();renderer.dispose();el.removeChild(renderer.domElement);state.current=null}
 },[epoch])
 useEffect(()=>{
  const st=state.current;if(!st)return
  empty(st.content,false)
  st.field=buildModel(st.content,st.assets,{config,obstacles,scene,design})
 },[config,obstacles,shape,design,epoch])
 useEffect(()=>{
  const st=state.current;if(!st)return
  const apply=()=>{st.field?.finish(st.photo?.tex.image?st.photo.tex:null,null,null,look==='loss')}
  if(st.photo?.src!==photo){
   st.photo?.tex.dispose();st.photo=undefined
   if(photo){const tex=new THREE.TextureLoader().load(photo,()=>{if(state.current===st&&st.photo?.tex===tex)st.photoReady?.()});tex.colorSpace=THREE.SRGBColorSpace;tex.anisotropy=8;st.photo={src:photo,tex}}
  }
  st.photoReady=apply;apply()
 },[config,obstacles,shape,design,photo,look,epoch])
 useEffect(()=>{
  const st=state.current;if(!st)return
  st.field?.updateSun(scene?.sun);st.renderer.shadowMap.needsUpdate=true
  const rot=config.north_rotation_deg
  const box=new THREE.Box3().setFromObject(st.content),size=box.getSize(new THREE.Vector3()),centre=box.getCenter(new THREE.Vector3())
  const reach=Math.max(8,size.length())
  const alt=scene?.sun.altitude_deg??45,az=scene?.sun.azimuth_deg??180,[bx,by]=downhill(az,rot)
  const dir=new THREE.Vector3(bx*Math.cos(alt*D),Math.sin(Math.max(alt,0)*D),-by*Math.cos(alt*D)).normalize()
  st.sun.position.copy(centre).addScaledVector(dir,reach*2);st.sun.target.position.copy(centre);st.sun.intensity=alt>0?3:0;st.ambient.intensity=alt>0?.45:.3
  // Sun disc on its sky position for this hour, the whole day's path, and a ground compass,
  // kept outside `content` so they never change the camera framing.
  const ground=new THREE.Vector3(centre.x,0,centre.z),skyR=Math.max(25,reach*1.5)
  const key=JSON.stringify([config.latitude,config.longitude,sunDate,rot,ground,skyR,size.x,size.z])
  if(st.decor.userData.key!==key){
   empty(st.decor);st.decor.userData.key=key
   const disc=sunModel(skyR*.035);disc.name='sun';st.decor.add(disc)
  if(sunDate)st.decor.add(sunPath(ground,skyR,config.latitude,config.longitude,sunDate,rot))
  st.decor.add(compass(ground,Math.max(size.x,size.z)*.62+4,rot))
  }
  const disc=st.decor.getObjectByName('sun')!;disc.visible=alt>0;disc.position.copy(skyPoint(ground,skyR,az,alt,rot))
  st.controls.maxDistance=skyR*3
  const place=(position:THREE.Vector3,target:THREE.Vector3)=>{st.camera.position.copy(position);st.controls.target.copy(target);st.controls.update()}
  st.views={
   home:()=>place(centre.clone().add(new THREE.Vector3(reach*.55,reach*.62,reach*.8)),centre),
   // Straight down, drawing +Y at the top of the screen like the 2D plan.
   top:()=>place(centre.clone().add(new THREE.Vector3(0,reach*1.25,.001)),centre),
   // Looking along the sun's rays: whatever is hidden from this view is in shade at this hour.
   fromSun:()=>place(centre.clone().addScaledVector(dir,reach*1.3),centre),
   // The sun's daily arc as an observer sees it: from the pole side facing the equator, so east is on
   // the left, the sun rises left and sets right; aim between the building and the sky.
   sunArc:()=>{const [nx,ny]=downhill(config.latitude>=0?0:180,rot),side=new THREE.Vector3(nx,0,-ny).normalize()
    const sunPos=skyPoint(ground,skyR,180,55,rot),aim=ground.clone().lerp(sunPos,.5)
    place(aim.clone().addScaledVector(side,skyR*2.4).add(new THREE.Vector3(0,skyR*.2,0)),aim)},
  }
  const cam=st.sun.shadow.camera;cam.left=cam.bottom=-reach*.55;cam.right=cam.top=reach*.55;cam.near=.1;cam.far=reach*5;cam.updateProjectionMatrix()
  // Frame from the south-east, above the roof; reframe only when the model size changes a lot
  // (e.g. roof faces arrive after obstacles), so user orbiting is kept on ordinary updates.
  if(!box.isEmpty()&&(st.framed===0||reach>st.framed*1.3||reach<st.framed/1.3)){st.views.home();st.framed=reach}
 },[config,obstacles,shape,scene?.sun,design,sunDate,epoch])
 // Selection highlight and measuring line live in their own group, so they never rebuild the model.
 useEffect(()=>{
  const st=state.current;if(!st)return
  empty(st.overlay)
  const corners=picked!==null?st.field?.cornersOf(picked):undefined
  if(corners){const plane=new THREE.BufferGeometry().setFromPoints([...corners]);plane.setIndex([0,1,2,0,2,3])
   const mark=new THREE.Mesh(plane,new THREE.MeshBasicMaterial({color:0xffc928,transparent:true,opacity:.55,depthTest:false,side:THREE.DoubleSide}));mark.renderOrder=5;st.overlay.add(mark)
   const edge=new THREE.LineSegments(new THREE.EdgesGeometry(plane),new THREE.LineBasicMaterial({color:0xff9d00,depthTest:false}));edge.renderOrder=6;st.overlay.add(edge)}
  const dot=new THREE.MeshBasicMaterial({color:0xff5a1f,depthTest:false})
  for(const p of points){const m=new THREE.Mesh(new THREE.SphereGeometry(.07,16,8),dot);m.position.copy(p);m.renderOrder=7;st.overlay.add(m)}
  if(points.length===2){const line=new THREE.Line(new THREE.BufferGeometry().setFromPoints(points),new THREE.LineBasicMaterial({color:0xff5a1f,depthTest:false}));line.renderOrder=7;st.overlay.add(line)}
 },[picked,points,design,config,scene,look,epoch])
 useEffect(()=>{if(picked!==null&&!design?.panels[picked])setPicked(null)},[design,picked])
 useEffect(()=>{if(tool==='orbit')setPoints([]);else setPicked(null)},[tool])

 function snapshot(){
  const st=state.current;if(!st)return
  const ratio=st.renderer.getPixelRatio(),{clientWidth:w,clientHeight:h}=host.current!
  st.renderer.setPixelRatio(Math.max(2,ratio));st.renderer.setSize(w,h,false);st.renderer.render(st.scene,st.camera)
  const url=st.renderer.domElement.toDataURL('image/png')
  st.renderer.setPixelRatio(ratio);st.renderer.setSize(w,h,false)
  const a=document.createElement('a');a.href=url;a.download=`SolarOpt-phoi-canh-${(config.project_name||'du-an').replace(/[^\p{L}\p{N}]+/gu,'-')}.png`;a.click()
 }
 const sun=scene?.sun,panel=picked!==null?design?.panels[picked]:undefined,panels=design?.panels||[]
 const mean=panels.length?panels.reduce((s,p)=>s+p.annual_energy_kwh,0)/panels.length:0
 const rank=panel?panels.filter(p=>p.annual_energy_kwh>panel.annual_energy_kwh).length+1:0
 const faceName=panel?.face_id?(scene?.faces?.find(f=>f.id===panel.face_id)?.label??panel.face_id):'Mái'
 const span=points.length===2?{d:points[0].distanceTo(points[1]),flat:Math.hypot(points[1].x-points[0].x,points[1].z-points[0].z),rise:Math.abs(points[1].y-points[0].y)}:null
 return <div className="roof-3d">
  {glError&&<div className="roof-3d-error" role="alert"><p>{glError}</p><button type="button" className="button secondary" onClick={()=>setEpoch(e=>e+1)}>Tải lại 3D</button></div>}
  <div ref={host} className={'roof-3d-view'+(tool==='measure'?' measuring':'')} role="img" aria-label="Phối cảnh 3D mái nhà, vật cản, tấm pin và bóng theo giờ"/>
  <div ref={chrome} className="roof-3d-chrome">
   <div className="roof-3d-menu">
    {tool==='measure'&&<button type="button" className="roof-3d-chip" onClick={()=>setTool('orbit')} title="Thoát chế độ đo (Esc)">Đang đo <span aria-hidden="true">×</span></button>}
    <button type="button" className={'roof-3d-toggle'+(open==='menu'?' on':'')} aria-expanded={open==='menu'} aria-haspopup="menu" aria-label="Góc nhìn và công cụ 3D" onClick={()=>setOpen(o=>o==='menu'?null:'menu')}><Icon name="layers" size={15}/><span className="label">Góc nhìn & công cụ</span><span className="caret" aria-hidden="true">▾</span></button>
    {open==='menu'&&<div className="roof-3d-pop" role="menu">
     <p>Góc nhìn</p>
     <div className="views">{([['home','Tổng thể','Góc nhìn mặc định từ Đông Nam'],['top','Từ trên xuống','Nhìn thẳng xuống, giống mặt bằng'],['fromSun','Từ mặt trời','Nhìn theo tia nắng: phần không thấy được là phần đang bị che'],['sunArc','Đường mặt trời','Toàn cảnh đường đi của mặt trời trong ngày']] as const).map(([id,label,hint])=><button key={id} type="button" role="menuitem" title={hint} disabled={id==='fromSun'&&(!sun||sun.altitude_deg<=0)} onClick={()=>{state.current?.views?.[id]();setOpen(null)}}>{label}</button>)}</div>
     <p>Màu tấm pin</p>
     <div className="seg" role="group" aria-label="Kiểu hiển thị tấm pin"><button type="button" className={look==='real'?'on':''} onClick={()=>setLook('real')}>Phối cảnh</button><button type="button" className={look==='loss'?'on':''} disabled={!panels.length} onClick={()=>setLook('loss')}>Tổn thất bóng</button></div>
     <p>Công cụ</p>
     <div className="views"><button type="button" role="menuitemcheckbox" aria-checked={tool==='measure'} className={'item'+(tool==='measure'?' on':'')} title="Bấm hai điểm bất kỳ trên mô hình" onClick={()=>{setTool(t=>t==='measure'?'orbit':'measure');setOpen(null)}}>Đo khoảng cách</button>
     <button type="button" role="menuitem" className="item" title="Ảnh độ phân giải cao, đúng góc đang xem" onClick={()=>{snapshot();setOpen(null)}}>Tải ảnh PNG</button></div>
    </div>}
   </div>
   <div className="roof-3d-help">
    <button type="button" className={'roof-3d-round'+(open==='help'?' on':'')} aria-label="Hướng dẫn thao tác 3D" aria-expanded={open==='help'} onClick={()=>setOpen(o=>o==='help'?null:'help')}>?</button>
    {open==='help'&&<div className="roof-3d-pop up" role="dialog" aria-label="Hướng dẫn thao tác">
     <ul><li><b>Kéo</b> để xoay · <b>chuột phải kéo</b> để dịch · <b>cuộn</b> để phóng</li><li><b>Bấm một tấm</b> để xem sản lượng và bóng của tấm đó</li><li><b>Esc</b> bỏ chọn hoặc thoát chế độ đo</li></ul>
     {(sun||photo)&&<small>{sun?`Nắng lúc này: cao ${sun.altitude_deg.toFixed(0)}°, hướng ${sun.azimuth_deg.toFixed(0)}°`:''}{sun&&photo?' · ':''}{photo?'Mái dùng ảnh chụp thật':''}</small>}
    </div>}
   </div>
  </div>
  {look==='loss'&&<div className="roof-3d-legend" aria-label="Thang tổn thất bóng cả năm"><span>Tổn thất bóng</span><b style={{background:`linear-gradient(90deg,${[0,2.5,5,7.5,10].map(v=>lossColor(v)).join(',')})`}}/><em>0%</em><em>≥ 10%</em></div>}
  {panel&&<div className="roof-3d-card" role="status"><button type="button" className="x" onClick={()=>setPicked(null)} aria-label="Bỏ chọn tấm">×</button>
   <strong>{panelLabel(picked!)}<span style={{background:lossColor(panel.shading_loss_pct)}}>{fmt(panel.shading_loss_pct)}% bóng</span></strong>
   <dl><dt>Điện năng</dt><dd>{fmt(panel.annual_energy_kwh,0)} kWh/năm · {mean?(panel.annual_energy_kwh>=mean?'+':'')+fmt((panel.annual_energy_kwh/mean-1)*100):'0'}% so với trung bình</dd>
    <dt>Xếp hạng</dt><dd>{rank}/{panels.length} theo sản lượng</dd>
    <dt>Vị trí</dt><dd>{faceName} · X {fmt(panel.x,2)} · Y {fmt(panel.y,2)} m · xoay {fmt(panel.rotation_deg||0,0)}°</dd></dl>
   {panel.shading_loss_pct>=5&&<p>Tấm này mất nhiều điện vì bóng che. Kéo thanh giờ sang sáng hoặc chiều rồi chọn “Từ mặt trời” để thấy vật gây bóng.</p>}
  </div>}
  {tool==='measure'&&<div className="roof-3d-card measure" role="status"><strong>Đo khoảng cách</strong>
   {span?<dl><dt>Khoảng cách</dt><dd>{fmt(span.d,2)} m</dd><dt>Theo phương ngang</dt><dd>{fmt(span.flat,2)} m</dd><dt>Chênh cao</dt><dd>{fmt(span.rise,2)} m</dd></dl>
    :<p>{points.length?'Bấm điểm thứ hai.':'Bấm hai điểm bất kỳ trên mái, vật cản hoặc tấm pin.'}</p>}</div>}
 </div>
}
