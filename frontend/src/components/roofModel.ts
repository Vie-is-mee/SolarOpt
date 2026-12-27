// Builds the house, its surroundings and the panels as three.js meshes. Shared by the stand-alone 3D view
// (Roof3D) and by the 3D layer drawn over the map (editor/Stage3D).
import * as THREE from 'three'
import type {Config,Design,Obstacle,Scene} from '../studioTypes'
import {footprint} from '../editorGeometry'
import {panelPose,panelRows,railEnds,type Seat} from './panelField'
import {lossColor} from '../reportData'
import {assetModel,type AssetMats} from './scenery3d'

const D=Math.PI/180,FLOOR=3.3,BAY=3
type Face=NonNullable<Scene['faces']>[number]&{azimuth_deg?:number;origin?:number[];regions?:{boundary:number[][];openings:number[][][]}[];mount?:string|null;mount_tilt?:number;mount_azimuth?:number}
// Fixed, neutral palette that reads well next to any roof photo or roof colour.
export const PALETTE={plaster:'#ece5d8',plinth:'#a89f90',glass:'#3c4a57',frame:'#f6f3ec',parapet:0xd9d3c6,cap:0xb8b1a3,concrete:0xcfcac0,steel:0xdfe3e6,neighbour:'#e2ddd2',sky:'#9fc4e6',horizon:'#e8f0f3'}
// Drawing (x right, y up the page) -> three (X right, Y up in the air, Z towards the viewer).
const v3=(x:number,y:number,z:number)=>new THREE.Vector3(x,z,-y)
export const downhill=(azimuth:number,rot:number)=>{const b=(azimuth-rot)*D;return [Math.sin(b),Math.cos(b)]}
/** Same plane equation as the backend (geometry.surface_z): elevation at the face origin plus slope. */
function zOn(face:Face,x:number,y:number,rot:number){
 const [ux,uy]=downhill(face.azimuth_deg??180,rot),g=-Math.tan((face.tilt_deg||0)*D),[ox,oy]=face.origin||[0,0]
 return face.elevation_m+g*ux*(x-ox)+g*uy*(y-oy)
}
const inside=(pt:number[],ring:number[][])=>{let c=false;for(let i=0,j=ring.length-1;i<ring.length;j=i++){const [xi,yi]=ring[i],[xj,yj]=ring[j];if((yi>pt[1])!==(yj>pt[1])&&pt[0]<(xj-xi)*(pt[1]-yi)/(yj-yi)+xi)c=!c}return c}
const segDist=(p:number[],a:number[],b:number[])=>{const dx=b[0]-a[0],dy=b[1]-a[1],t=Math.max(0,Math.min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy||1)));return Math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)}
const onOutline=(p:number[],rings:number[][][])=>rings.some(r=>r.some((a,i)=>i<r.length-1&&segDist(p,a,r[i+1])<.02))

function canvasTexture(w:number,h:number,draw:(g:CanvasRenderingContext2D)=>void,repeat=true){
 const c=document.createElement('canvas');c.width=w;c.height=h;draw(c.getContext('2d')!)
 const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;t.anisotropy=8
 if(repeat){t.wrapS=t.wrapT=THREE.RepeatWrapping}
 return t
}
/** One facade bay (BAY m wide, one FLOOR high): plaster, a window band with frames and a sill shadow. */
const facadeTexture=(base:string)=>canvasTexture(256,256,g=>{
 g.fillStyle=base;g.fillRect(0,0,256,256)
 for(let i=0;i<900;i++){g.fillStyle=`rgba(0,0,0,${Math.random()*.035})`;g.fillRect(Math.random()*256,Math.random()*256,2,2)}
 g.fillStyle=PALETTE.frame;g.fillRect(36,70,184,112)
 const glass=g.createLinearGradient(0,78,0,176);glass.addColorStop(0,'#6f8394');glass.addColorStop(1,PALETTE.glass);g.fillStyle=glass;g.fillRect(44,78,168,96)
 g.fillStyle=PALETTE.frame;g.fillRect(124,78,8,96)
 g.fillStyle='rgba(0,0,0,.18)';g.fillRect(36,182,184,6)
 g.fillStyle='rgba(0,0,0,.06)';g.fillRect(0,250,256,6)
})
const plinthTexture=()=>canvasTexture(64,64,g=>{g.fillStyle=PALETTE.plinth;g.fillRect(0,0,64,64);for(let i=0;i<200;i++){g.fillStyle=`rgba(0,0,0,${Math.random()*.06})`;g.fillRect(Math.random()*64,Math.random()*64,2,2)}})
const cellTexture=()=>canvasTexture(1024,2048,g=>{
 g.fillStyle='#050b12';g.fillRect(0,0,1024,2048)
 const w=170,h=84.5
 g.fillStyle='#0e1622'
 for(let i=0;i<6;i++)for(let j=0;j<24;j++){
  const x=3+i*w,y=5+j*h+(j>=12?12:0)
  g.beginPath();g.roundRect(x,y,w-2,h-2,3);g.fill()
 }
 g.strokeStyle='rgba(166,187,209,.19)';g.lineWidth=.8;g.beginPath()
 for(let i=0;i<60;i++){const x=2+(i+.5)*17;g.moveTo(x,5);g.lineTo(x,2043)}
 g.stroke()
},false)
const contactTexture=()=>canvasTexture(128,128,g=>{
 for(let i=0;i<9;i++){g.fillStyle='rgba(0,0,0,.23)';g.fillRect(i,i,128-2*i,128-2*i)}
},false)
/** Weathered concrete / waterproofing screed, one tile = 4 m with joints every 2 m. */
function* concreteTexture(){
 const t=canvasTexture(512,512,g=>{
  g.fillStyle='#c8c4ba';g.fillRect(0,0,512,512)
 for(let i=0;i<16;i++){const x=Math.random()*512,y=Math.random()*512,r=40+Math.random()*120,s=g.createRadialGradient(x,y,0,x,y,r);s.addColorStop(0,`rgba(95,88,72,${.04+Math.random()*.06})`);s.addColorStop(1,'rgba(95,88,72,0)');g.fillStyle=s;g.fillRect(0,0,512,512)}
 })
 const g=(t.image as HTMLCanvasElement).getContext('2d')!
 for(let i=0;i<9000;i++){
  if(i%1500===0)yield
  g.fillStyle=Math.random()>.5?'rgba(255,255,255,.06)':'rgba(0,0,0,.07)';g.fillRect(Math.random()*512,Math.random()*512,1.5,1.5)}
 g.strokeStyle='rgba(80,74,62,.22)';g.lineWidth=2
 for(const q of [1,256]){g.beginPath();g.moveTo(q,0);g.lineTo(q,512);g.stroke();g.beginPath();g.moveTo(0,q);g.lineTo(512,q);g.stroke()}
 return t
}
/** Trapezoidal steel roof sheet, one tile = 1 m across the slope with four ribs; colour map or bump map. */
const sheetTexture=(bump:boolean)=>canvasTexture(256,16,g=>{
 g.fillStyle=bump?'#000':'#74889a';g.fillRect(0,0,256,16)
 for(let i=0;i<4;i++){const x=i*64+20,r=g.createLinearGradient(x,0,x+24,0)
  r.addColorStop(0,bump?'#000':'#627586');r.addColorStop(.5,bump?'#fff':'#a8b8c5');r.addColorStop(1,bump?'#000':'#627586');g.fillStyle=r;g.fillRect(x,0,24,16)}
})
const skyTexture=()=>canvasTexture(512,256,g=>{
 const s=g.createLinearGradient(0,0,0,256);s.addColorStop(0,'#497fbd');s.addColorStop(.4,PALETTE.sky);s.addColorStop(.5,PALETTE.horizon);s.addColorStop(.56,'#949b85');s.addColorStop(1,'#525749')
 g.fillStyle=s;g.fillRect(0,0,512,256)
 const glow=g.createRadialGradient(320,70,2,320,70,36);glow.addColorStop(0,'#fffcf2');glow.addColorStop(.22,'rgba(255,249,225,.55)');glow.addColorStop(1,'rgba(255,255,255,0)')
 g.fillStyle=glow;g.fillRect(280,30,80,80)
},false)
const groundTexture=()=>canvasTexture(256,256,g=>{g.fillStyle='#9fb284';g.fillRect(0,0,256,256);for(let i=0;i<4000;i++){const l=Math.random();g.fillStyle=l>.5?'rgba(255,255,230,.06)':'rgba(40,60,20,.07)';g.fillRect(Math.random()*256,Math.random()*256,2,2)}})

/** Outer walls under a face: textured facade above a darker plinth; inner seams between faces get none. */
function wallQuads(face:Face,rot:number,outline:number[][][]){
 const fac:number[]=[],facUV:number[]=[],pl:number[]=[],plUV:number[]=[]
 for(const region of face.regions||face.polygons.map(p=>({boundary:p,openings:[]}))){
  const ring=region.boundary;let run=0
  for(let i=0;i<ring.length-1;i++){
   const [ax,ay]=ring[i],[bx,by]=ring[i+1],len=Math.hypot(bx-ax,by-ay)
   if(len<1e-6||!onOutline([(ax+bx)/2,(ay+by)/2],outline)){run+=len;continue}
   const za=zOn(face,ax,ay,rot),zb=zOn(face,bx,by,rot),base=.6,u0=run/BAY,u1=(run+len)/BAY
   // UV in metres so windows repeat every bay and every floor whatever the wall size.
   fac.push(ax,base,-ay,bx,base,-by,bx,zb,-by,ax,base,-ay,bx,zb,-by,ax,za,-ay)
   facUV.push(u0,base/FLOOR,u1,base/FLOOR,u1,zb/FLOOR,u0,base/FLOOR,u1,zb/FLOOR,u0,za/FLOOR)
   pl.push(ax,0,-ay,bx,0,-by,bx,base,-by,ax,0,-ay,bx,base,-by,ax,base,-ay)
   plUV.push(u0,0,u1,0,u1,1,u0,0,u1,1,u0,1)
   run+=len
  }
 }
 const geo=(p:number[],uv:number[])=>{const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(p,3));g.setAttribute('uv',new THREE.Float32BufferAttribute(uv,2));g.computeVertexNormals();return g}
 return {facade:geo(fac,facUV),plinth:geo(pl,plUV)}
}

/** Walls under a stacked roof part (faces sub<n>-…): from its outer edges down to the main eave. The lower
 * roof hides the part of the wall below it, so a raised gable or second tier reads as standing on the roof. */
function riserWalls(face:Face,rot:number,faces:Face[],floor:number){
 const prefix=face.id.split('-')[0]+'-',siblings=faces.filter(f=>f!==face&&f.id.startsWith(prefix)),pts:number[]=[]
 const rings=(f:Face)=>(f.regions||f.polygons.map(p=>({boundary:p,openings:[] as number[][][]}))).map(r=>r.boundary)
 for(const ring of rings(face))for(let i=0;i<ring.length-1;i++){
  const [ax,ay]=ring[i],[bx,by]=ring[i+1],mid:[number,number]=[(ax+bx)/2,(ay+by)/2]
  if(Math.hypot(bx-ax,by-ay)<1e-6||siblings.some(s=>onOutline(mid,rings(s))))continue
  const za=zOn(face,ax,ay,rot),zb=zOn(face,bx,by,rot)
  pts.push(ax,floor,-ay,bx,floor,-by,bx,zb,-by,ax,floor,-ay,bx,zb,-by,ax,za,-ay)
 }
 const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.Float32BufferAttribute(pts,3));g.computeVertexNormals();return g
}

/** Low parapet with a darker coping along the outer edge of flat roof faces. */
function parapet(face:Face,rot:number,outline:number[][][],wallMat:THREE.Material,capMat:THREE.Material){
 const group=new THREE.Group();if((face.tilt_deg||0)>1)return group
 for(const region of face.regions||[]){const ring=region.boundary
  for(let i=0;i<ring.length-1;i++){const a=ring[i],b=ring[i+1],len=Math.hypot(b[0]-a[0],b[1]-a[1]);if(len<.05||!onOutline([(a[0]+b[0])/2,(a[1]+b[1])/2],outline))continue
   const z=zOn(face,(a[0]+b[0])/2,(a[1]+b[1])/2,rot),h=.45,t=.16
   const wall=new THREE.Mesh(new THREE.BoxGeometry(len+t,h,t),wallMat),cap=new THREE.Mesh(new THREE.BoxGeometry(len+t+.06,.06,t+.08),capMat)
   const mid=v3((a[0]+b[0])/2,(a[1]+b[1])/2,z),angle=Math.atan2(b[1]-a[1],b[0]-a[0])
   for(const [m,y] of [[wall,h/2],[cap,h+.03]] as const){m.position.copy(mid);m.position.y+=y;m.rotation.y=angle;m.castShadow=true;m.receiveShadow=true;group.add(m)}
  }}
 return group
}

/** Roof face with UVs in the roof frame, so an aligned roof photo lands exactly where it was traced. */
type RoofUV='photo'|'tile'|'sheet'
function roofSurface(face:Face,rot:number,cfg:Config,material:THREE.Material,mode:RoofUV){
 const group=new THREE.Group(),[ux,uy]=downhill(face.azimuth_deg??180,rot)
 // photo: roof frame (0..1) so a traced photo lands where it was traced; tile: 4 m concrete tiles;
 // sheet: metres across / along the fall line so the ribs of a steel sheet run downhill.
 const uvOf=(x:number,y:number)=>mode==='photo'?[x/cfg.roof_width_m,y/cfg.roof_height_m]:mode==='tile'?[x/4,y/4]:[x*-uy+y*ux,x*ux+y*uy]
 for(const region of face.regions||face.polygons.map(p=>({boundary:p,openings:[]}))){
  const shape=new THREE.Shape(region.boundary.map(([x,y])=>new THREE.Vector2(x,y)))
  region.openings.forEach(h=>shape.holes.push(new THREE.Path(h.map(([x,y])=>new THREE.Vector2(x,y)))))
  const geo=new THREE.ShapeGeometry(shape),pos=geo.attributes.position as THREE.BufferAttribute,uv=geo.attributes.uv as THREE.BufferAttribute
  for(let i=0;i<pos.count;i++){const x=pos.getX(i),y=pos.getY(i);pos.setXYZ(i,x,zOn(face,x,y,rot)+.005,-y);const [u,v]=uvOf(x,y);uv.setXY(i,u,v)}
  const photoUV=uv.clone();for(let i=0;i<pos.count;i++)photoUV.setXY(i,pos.getX(i)/cfg.roof_width_m,-pos.getZ(i)/cfg.roof_height_m)
  geo.setAttribute('uv1',photoUV);geo.computeVertexNormals()
  const mesh=new THREE.Mesh(geo,material);mesh.receiveShadow=true;mesh.castShadow=true;group.add(mesh)
 }
 return group
}

function prism(points:{x:number;y:number}[],base:number,height:number,material:THREE.Material){
 const shape=new THREE.Shape(points.map(p=>new THREE.Vector2(p.x,p.y)))
 const geo=new THREE.ExtrudeGeometry(shape,{depth:Math.max(.02,height),bevelEnabled:false})
 geo.rotateX(-Math.PI/2);geo.translate(0,base,0)
 const mesh=new THREE.Mesh(geo,material);mesh.castShadow=true;mesh.receiveShadow=true;return mesh
}

// Materials outlive geometry changes but never cross WebGL contexts.
function palette(A:ModelAssets){
 const frameSize=new THREE.Vector2()
 const real=new THREE.MeshPhysicalMaterial({map:A.cells,roughness:.11,ior:1.46,clearcoat:.12,clearcoatRoughness:.13})
 const loss=new THREE.MeshBasicMaterial({toneMapped:false}),heat=new THREE.MeshBasicMaterial({toneMapped:false})
 // Heat coordinates follow the drawing, independent of cell orientation and tracker angle.
 heat.onBeforeCompile=shader=>{
  shader.uniforms.frameSize={value:frameSize}
  shader.vertexShader='uniform vec2 frameSize;\n'+shader.vertexShader.replace('#include <uv_vertex>',`#include <uv_vertex>
   vMapUv = (instanceMatrix * vec4(position,1.)).xz * vec2(1.,-1.) / frameSize;`)
 }
 const frame=new THREE.MeshStandardMaterial({color:0x343940,metalness:.77,roughness:.32})
 const back=new THREE.MeshStandardMaterial({color:0xf2f0e5,side:THREE.BackSide,roughness:.8})
 const metal=new THREE.MeshStandardMaterial({color:0xbac1c6,roughness:.33,metalness:.74})
 const shade=new THREE.MeshBasicMaterial({map:A.contact,transparent:true,opacity:.35,depthWrite:false,blending:THREE.CustomBlending,blendSrc:THREE.ZeroFactor,blendDst:THREE.OneMinusSrcAlphaFactor,blendSrcAlpha:THREE.ZeroFactor,blendDstAlpha:THREE.OneFactor})
  // The roof photo (satellite / drone crop aligned to the roof frame) is kept as-is so the engineer sees the
  // real objects; without a photo, flat faces get weathered concrete and sloped faces a ribbed steel sheet.
  const photoMat=new THREE.MeshStandardMaterial({roughness:.92})
  // Sunlight view: the colours are data, so no lamp, shadow or tone curve may change them; pale edges keep the shape readable.
  const heatMat=new THREE.MeshBasicMaterial({toneMapped:false,side:THREE.DoubleSide}),edgeMat=new THREE.LineBasicMaterial({color:0xffffff,transparent:true,opacity:.7,toneMapped:false})
  const concreteMat=new THREE.MeshStandardMaterial({map:A.concrete,roughness:.95})
  const sheetMat=new THREE.MeshStandardMaterial({map:A.sheet,bumpMap:A.sheetBump,bumpScale:3,roughness:.45,metalness:.45})
  const facadeMat=new THREE.MeshStandardMaterial({map:A.facade,roughness:.9,side:THREE.DoubleSide}),plinthMat=new THREE.MeshStandardMaterial({map:A.plinth,roughness:1,side:THREE.DoubleSide})
  const wallMat=new THREE.MeshStandardMaterial({color:PALETTE.parapet,roughness:.9,side:THREE.DoubleSide})
  const parapetMat=new THREE.MeshStandardMaterial({color:PALETTE.parapet,roughness:.9}),capMat=new THREE.MeshStandardMaterial({color:PALETTE.cap,roughness:.8})
  const obstacleMat=new THREE.MeshStandardMaterial({color:PALETTE.concrete,roughness:.85}),steelMat=new THREE.MeshStandardMaterial({color:PALETTE.steel,roughness:.3,metalness:.7})
  const neighbourMat=new THREE.MeshStandardMaterial({map:A.neighbour,roughness:.9})
  // With the real picture on their roofs, neighbours need no drawn windows: plain walls let the house being designed stand out.
  const aroundMat=new THREE.MeshStandardMaterial({roughness:.95}),plainWall=new THREE.MeshStandardMaterial({color:0xd8d3c8,roughness:.95})
  const assetMats:AssetMats={concrete:obstacleMat,steel:steelMat,dark:new THREE.MeshStandardMaterial({color:0x3a4046,roughness:.6}),white:new THREE.MeshStandardMaterial({color:0xeef0ee,roughness:.5}),
   glass:new THREE.MeshPhysicalMaterial({color:0x8fb5c9,roughness:.08,metalness:0,transparent:true,opacity:.75}),trunk:new THREE.MeshStandardMaterial({color:0x6b4f36,roughness:1}),
   leaf:new THREE.MeshStandardMaterial({color:0x4f7d3a,roughness:.9,flatShading:true}),leaf2:new THREE.MeshStandardMaterial({color:0x6b9a45,roughness:.9,flatShading:true}),facade:neighbourMat,cap:capMat}
 return {real,loss,heat,frame,back,metal,shade,frameSize,photoMat,heatMat,edgeMat,concreteMat,sheetMat,facadeMat,plinthMat,wallMat,parapetMat,capMat,aroundMat,plainWall,assetMats,obstacleMat,steelMat,neighbourMat}
}
const cache=new WeakMap<ModelAssets,ReturnType<typeof palette>>()
function materials(A:ModelAssets){
 let m=cache.get(A)
 if(!m)cache.set(A,m=palette(A))
 return m
}
export function disposeAssets(A:ModelAssets){
 const m=cache.get(A)
 if(m)for(const item of new Set([...Object.values(m),...Object.values(m.assetMats)]))if(item instanceof THREE.Material)item.dispose()
 cache.delete(A);Object.values(A).forEach(t=>t.dispose())
}

function panels(content:THREE.Group,A:ModelAssets,seats:Seat[],cfg:Config,sun?:Scene['sun']){
 const poses=seats.map(s=>panelPose(s,cfg.north_rotation_deg,sun,cfg.tracker_max_angle_deg))
 const rows=panelRows(seats,cfg.panel_gap_m),moving=rows.filter(r=>seats[r[0]].mount==='tracker')
 const {real,loss,heat,frame,back,metal,shade,frameSize}=materials(A)
 frameSize.set(cfg.roof_width_m,cfg.roof_height_m)
 const batch=(geo:THREE.BufferGeometry,mat:THREE.Material,count:number)=>{
  const mesh=new THREE.InstancedMesh(geo,mat,count)
  mesh.castShadow=mesh.receiveShadow=mat!==shade
  if(count)content.add(mesh)
  return mesh
 }
 const count=seats.length,glass=batch(new THREE.PlaneGeometry(),real,count),backs=batch(new THREE.PlaneGeometry(),back,count)
 const frames=batch(new THREE.BoxGeometry(),frame,count*4),contacts=batch(new THREE.PlaneGeometry(),shade,poses.filter(p=>p.flush).length)
 contacts.raycast=()=>{}
 let ci=0
 const moduleAt=(i:number)=>{
  const {w,h,matrix,glass:top,flush}=poses[i]
  glass.setMatrixAt(i,top);backs.setMatrixAt(i,matrix(0,0,-.03,w-.022,h-.022,1))
  let k=i*4
  for(const sign of [-1,1]){
   frames.setMatrixAt(k++,matrix(sign*(w-.011)/2,0,-.015,.011,h,.03))
   frames.setMatrixAt(k++,matrix(0,sign*(h-.011)/2,-.015,w-.022,.011,.03))
  }
  if(flush)contacts.setMatrixAt(ci++,matrix(0,0,-.117,w+.12,h+.12,1))
 }
 poses.forEach((_,i)=>moduleAt(i))
 const hardware:THREE.Matrix4[]=[],starts=new Map<number,number>(),ends=new Map<number,number>()
 const support=(row:number[])=>{
  const i=row[0],first=poses[i],last=poses[row[row.length-1]],seat=seats[i]
  let k=starts.get(i)??hardware.length;starts.set(i,k)
  const beam=(a:THREE.Vector3,b:THREE.Vector3,t:number)=>{
   const d=b.clone().sub(a),len=d.length()
   hardware[k++]=new THREE.Matrix4().compose(a.clone().lerp(b,.5),new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(1,0,0),d.normalize()),new THREE.Vector3(len,t,t))
  }
  const feet:THREE.Vector3[]=[]
  for(const sign of [-1,1]){
   const [a,b]=railEnds(first,last,sign)
   hardware[k++]=new THREE.Matrix4().makeBasis(first.x,first.y,first.n).scale(new THREE.Vector3(a.distanceTo(b),.04,.04)).setPosition(a.clone().lerp(b,.5))
   const clamp=(p:typeof first,u:number,width:number,stem:number)=>{
    const v=sign*p.h*.28
    hardware[k++]=p.matrix(u,v,.004,width,.045,.008)
    hardware[k++]=p.matrix(stem,v,-.016,.008,.04,.032)
   }
   clamp(first,-first.w/2,.034,-first.w/2-.004)
   for(let j=1;j<row.length;j++){
    const p=poses[row[j-1]],next=poses[row[j]]
    const gap=p.at(p.w/2,0,0).distanceTo(next.at(-next.w/2,0,0)),mid=(p.w+gap)/2
    if(gap<=.04)clamp(p,mid,gap+.022,mid)
    else{clamp(p,p.w/2,.034,p.w/2+.004);clamp(next,-next.w/2,.034,-next.w/2-.004)}
   }
   clamp(last,last.w/2,.034,last.w/2+.004)
   // Keep topology fixed as the tracker swings.
   const length=a.distanceTo(b),span=seat.mount==='tracker'?seat.p.width_m+.12:length
   const steps=Math.max(1,Math.round((span-.32)/1.2))
   for(let j=0;j<=steps;j++){
    const top=a.clone().lerp(b,(.16+(length-.32)*j/steps)/length)
    const foot=top.clone().setY(seat.roof(top.x,-top.z))
    beam(foot,top,.044)
    if(sign<0)feet.push(foot)
    else if(!first.flush)beam(feet[j],top,.032)
   }
  }
  ends.set(i,k)
 }
 rows.forEach(support)
 const rails=batch(new THREE.BoxGeometry(),metal,hardware.length)
 hardware.forEach((m,i)=>rails.setMatrixAt(i,m))
 let previous=sun
 const updateSun=(light?:Scene['sun'])=>{
  if(!moving.length||previous?.altitude_deg===light?.altitude_deg&&previous?.azimuth_deg===light?.azimuth_deg)return
  previous=light
  for(const row of moving){
   const i=row[0];poses[i]=panelPose(seats[i],cfg.north_rotation_deg,light,cfg.tracker_max_angle_deg)
   moduleAt(i);support(row)
   const start=starts.get(i)!
   const end=ends.get(i)!
   for(let j=start;j<end;j++)rails.setMatrixAt(j,hardware[j])
  }
  for(const m of [glass,frames,backs,rails]){m.instanceMatrix.needsUpdate=true;m.boundingSphere=null;m.boundingBox=null}
 }
 const paint=(map:THREE.Texture|null,showLoss:boolean)=>{
  heat.map=map;glass.material=map?heat:showLoss?loss:real;contacts.visible=!map
  seats.forEach(({p},i)=>{
   const tone=1+.02*Math.sin(i*73.7)
   glass.setColorAt(i,map?new THREE.Color(0xffffff):showLoss?new THREE.Color(lossColor(Math.round(p.shading_loss_pct*2)/2)):new THREE.Color(tone,tone,tone))
  })
  if(glass.instanceColor)glass.instanceColor.needsUpdate=true
 }
 const pick=(hit?:THREE.Intersection)=>{
  if(hit?.instanceId===undefined)return null
  if(hit.object===frames)return Math.floor(hit.instanceId/4)
  return hit.object===glass||hit.object===backs?hit.instanceId:null
 }
 return {pick,updateSun,paint,cornersOf:(i:number)=>poses[i]?.corners}
}

export function outdoorEnvironment(renderer:THREE.WebGLRenderer,sky:THREE.Texture,pmrem=new THREE.PMREMGenerator(renderer)){
 const target=pmrem.fromEquirectangular(sky);pmrem.dispose();return target
}

const textures={facade:()=>facadeTexture(PALETTE.plaster),neighbour:()=>facadeTexture(PALETTE.neighbour),plinth:plinthTexture,cells:cellTexture,contact:contactTexture,sky:skyTexture,ground:groundTexture,sheet:()=>sheetTexture(false),sheetBump:()=>sheetTexture(true)}
export type ModelAssets=Record<keyof typeof textures|'concrete',THREE.Texture>
export function* assetSteps(assets:Partial<ModelAssets>,renderer:THREE.WebGLRenderer){
 let start=performance.now()
 for(const key of Object.keys(textures) as (keyof typeof textures)[]){
  const t=assets[key]=textures[key]()
  if(key==='cells')t.anisotropy=renderer.capabilities.getMaxAnisotropy()
  if(key==='cells'||performance.now()-start>5){yield;start=performance.now()}
  renderer.initTexture(t)
  if(key==='cells'||performance.now()-start>5){yield;start=performance.now()}
 }
 yield
 assets.concrete=yield* concreteTexture()
 yield
 renderer.initTexture(assets.concrete);yield
}
export function modelAssets(renderer:THREE.WebGLRenderer){
 const assets={} as ModelAssets
 for(const _ of assetSteps(assets,renderer))continue
 return assets
}
export const shadowSize=()=>window.devicePixelRatio<=1||navigator.hardwareConcurrency<=4?1536:2048

/** Ignore changing irradiance when the server returns the same roof for another hour. */
export const shapeKey=(scene:Scene|null)=>JSON.stringify([scene?.faces?.map(f=>{
 const a=f as Face
 return [a.id,a.polygons,a.regions,a.origin,a.elevation_m,a.tilt_deg,a.azimuth_deg,a.mount,a.mount_tilt,a.mount_azimuth]
}),scene?.roof_polygons,scene?.obstacle_elevations])

/** Satellite square around the roof: its texture, side length and lower-left corner in the roof frame, metres. */
export type Around={tex:THREE.Texture;side:number;x0:number;y0:number}
/** A flat lid over a footprint showing the part of a picture that lies there. */
function lid(pts:{x:number;y:number}[],z:number,mat:THREE.Material,uvOf:(x:number,y:number)=>[number,number]){
 const g=new THREE.ShapeGeometry(new THREE.Shape(pts.map(p=>new THREE.Vector2(p.x,p.y)))),at=g.attributes.position,uv=g.attributes.uv as THREE.BufferAttribute
 for(let i=0;i<at.count;i++)uv.setXY(i,...uvOf(at.getX(i),at.getY(i)))
 g.setAttribute('uv1',uv);g.rotateX(-Math.PI/2);g.translate(0,z,0);const mesh=new THREE.Mesh(g,mat);mesh.receiveShadow=true;return mesh}

export type PanelField=ReturnType<typeof buildModel>
export function buildModel(content:THREE.Group,assets:ModelAssets,{config,obstacles,scene,design}:{config:Config;obstacles:Obstacle[];scene:Scene|null;design:Design|null}){
  const surfaces:((photo:THREE.Texture|null,around:Around|null,heat:THREE.Texture|null)=>void)[]=[]
  const toggle=(mesh:THREE.Mesh,visible:boolean)=>{mesh.visible=visible;mesh.raycast=visible?THREE.Mesh.prototype.raycast:()=>{}}
  const rot=config.north_rotation_deg,faces=(scene?.faces||[]) as Face[],outline=scene?.roof_polygons||[],A=assets
  const {photoMat,heatMat,edgeMat,concreteMat,sheetMat,facadeMat,plinthMat,wallMat,parapetMat,capMat,aroundMat,plainWall,assetMats,obstacleMat,steelMat,neighbourMat}=materials(A)
  for(const f of faces){
   const sloped=(f.tilt_deg||0)>3
   const base=sloped?sheetMat:concreteMat,roof=roofSurface(f,rot,config,base,sloped?'sheet':'tile'),edges=new THREE.Group()
   content.add(roof,edges)
   surfaces.push((photo,_,heat)=>{edges.visible=!!heat;roof.children.forEach(m=>{if(m instanceof THREE.Mesh)m.material=heat?heatMat:photo?photoMat:base})})
   for(const region of f.regions||f.polygons.map(p=>({boundary:p,openings:[]})))for(const ring of [region.boundary,...region.openings]){
    const line=new THREE.Line(new THREE.BufferGeometry().setFromPoints(ring.map(([x,y])=>v3(x,y,zOn(f,x,y,rot)+.02))),edgeMat)
    line.raycast=()=>{};edges.add(line)
   }
   const {facade,plinth}=wallQuads(f,rot,outline)
   for(const [g,m] of [[facade,facadeMat],[plinth,plinthMat]] as const){const mesh=new THREE.Mesh(g,m);mesh.castShadow=true;mesh.receiveShadow=true;content.add(mesh)}
   if(!f.id.startsWith('top-'))content.add(parapet(f,rot,outline,parapetMat,capMat))
   if(/^sub\d+-/.test(f.id)){const mesh=new THREE.Mesh(riserWalls(f,rot,faces,config.roof_elevation_m),wallMat);mesh.castShadow=true;mesh.receiveShadow=true;content.add(mesh)}
  }
  const levels=new Map((scene?.obstacle_elevations||[]).map(e=>[e.id,e]))
  for(const o of obstacles){
   const own=new THREE.Group();own.userData.obstacle=o.id;content.add(own)
   const lv=levels.get(o.id),base=lv?lv.base_min_m:o.scope==='neighbor'?0:config.roof_elevation_m
   if(o.scope==='neighbor'&&o.kind){own.add(assetModel(o,base,assetMats,()=>prism(footprint(o),base,o.height_m,neighbourMat)));continue}
   if(o.scope==='neighbor'){
    // Neighbour: facade-textured block (UV in metres for one window per bay and floor) with a roof cap.
    const pts=footprint(o)
    const mesh=prism(pts,base,o.height_m,neighbourMat)
    const uv=mesh.geometry.attributes.uv as THREE.BufferAttribute;for(let i=0;i<uv.count;i++)uv.setXY(i,uv.getX(i)/BAY,uv.getY(i)/FLOOR)
    const cap=prism(pts,base+o.height_m,.25,capMat),top=lid(pts,base+o.height_m+.03,aroundMat,(x,y)=>[x,y])
    own.add(mesh,cap,top)
    surfaces.push((_,around)=>{mesh.material=around?plainWall:neighbourMat;toggle(cap,!around);toggle(top,!!around)})
   }else{
    // On a slope or across a ridge the object keeps its height above the highest roof point under it,
    // on a plinth down to the lowest one, the way a tank sits on a pitched roof; the roof never swallows it.
    // A server not yet updated sends no roof range; fall back to the base range it does send.
    const low=lv?.roof_min_m??base,seat=lv?.roof_max_m??lv?.base_max_m??base
    if(seat-low>.01)own.add(prism(footprint(o),low,seat-low,obstacleMat))
    own.add(assetModel(o,seat,assetMats,()=>prism(footprint(o),seat,o.height_m,o.shape==='ellipse'?steelMat:obstacleMat)))
    // An object read from the picture shows what it looks like from above.
    if(!o.kind){const top=lid(footprint(o),seat+o.height_m+.02,photoMat,(x,y)=>[x/config.roof_width_m,y/config.roof_height_m])
     own.add(top);surfaces.push((photo,_,heat)=>toggle(top,!!photo&&!heat))}
   }
  }
  const faceById=new Map(faces.map(f=>[f.id,f]))
  const faceAt=(x:number,y:number)=>faces.find(f=>(f.regions||[]).some(r=>inside([x,y],r.boundary)&&!r.openings.some(h=>inside([x,y],h))))
  const seats=(design?.panels??[]).map(p=>{
   const f=(p.face_id&&faceById.get(p.face_id))||faceAt(p.x+p.width_m/2,p.y+p.height_m/2)
   return {p,face:f?.id??p.face_id??'',mount:f?.mount,az:f?.mount_azimuth,tilt:f?.mount_tilt,roof:(x:number,y:number)=>f?zOn(f,x,y,rot):config.roof_elevation_m}
  })
  const field=panels(content,A,seats,config,scene?.sun)
  const finish=(photo:THREE.Texture|null,around:Around|null,heat:THREE.Texture|null,loss:boolean)=>{
   if(photo)photo.channel=1
   if(heat)heat.channel=1
   const bind=(m:THREE.MeshStandardMaterial|THREE.MeshBasicMaterial,t:THREE.Texture|null)=>{
    if(!!m.map!==!!t)m.needsUpdate=true
    m.map=t
   }
   bind(photoMat,photo);bind(heatMat,heat);bind(aroundMat,around?.tex??null)
   if(around){
    const {tex,side,x0,y0}=around
    tex.repeat.set(1/side,1/side);tex.offset.set(-x0/side,-y0/side)
   }
   surfaces.forEach(apply=>apply(photo,around,heat))
   field.paint(heat,loss)
  }
  return {...field,finish}
}

