// Map layers, imagery cut-outs and imagery date. Tiles come straight from the provider (CORS is open there);
// address search and building outlines go through our server.
import type {Point} from '../studioTypes'
import type {LngLat} from './geo'
import {metresPerDegree,tilePixel} from './geo'
import type {ReadBody,Reading} from './readPlace'
import {sharp} from './sharpTiles'

const base=import.meta.env?.VITE_API_BASE||''
export type MapLayer={id:'satellite'|'street'|'custom';label:string;tiles:string;maxzoom:number;attribution:string;dated:boolean}
export type MapConfig={layers:MapLayer[];keyed:boolean;geocoder:string;reader?:boolean;outliner?:boolean}
type Picture={image_data_url:string;width_m:number}
export type OutlineBody=Picture&{at?:Point;box?:[Point,Point];hint?:Point[];plus?:Point[];minus?:Point[]}
export type OutlinePrompt={points:[number,number][];labels:number[]}
export type OutlinePlan={image_px:number;crop:[number,number,number]|null;prompts:OutlinePrompt[]}
export type OutlineAnswer={scores:number[];masks:string}
export type OutlineResult={notes:string[]}&({ring:null}|{ring:Point[];source:'sam'|'map';score:number;edges?:number[];area_m2:number;agreement?:number;sure?:boolean})
export type Place={label:string;detail:string;latitude:number;longitude:number;exact:boolean}
export type Building={id:string;ring:LngLat[];height_m:number|null;height_basis:'height'|'levels'|null;name:string;area_m2:number;distance_m:number;contains:boolean;/** Moved onto the roof edge seen in the picture; raw footprints are metres off. */fit?:true}
export type FoundTree={x_pct:number;y_pct:number;crown_diameter_m:number}
export type RoofThingKind='tank'|'ac'|'stair'|'skylight'|'solar_heater'|'box'|'unknown'
export type RoofThing={ring:Point[];kind_guess:RoofThingKind;height_m:number|null;height_from:'shadow'|'guess';score:number;seen_by:string[]}
export type ObjectsBody={image_data_url:string;width_m:number;roof:Point[];latitude:number;longitude:number}
export type ObjectsResult={objects:RoofThing[];notes:string[]}

export const OFFLINE='Chưa kết nối được máy chủ. Kiểm tra mạng rồi thử lại.'
async function get<T>(path:string,init?:RequestInit):Promise<T>{
 const r=await fetch(base+'/api/map/'+path,{credentials:'include',...init,headers:{'X-SolarOpt-Request':'1','Content-Type':'application/json'},signal:init?.signal??AbortSignal.timeout(30_000)}).catch(e=>{throw e instanceof TypeError?new Error(OFFLINE):e?.name==='TimeoutError'?new Error('Dịch vụ bản đồ trả lời quá lâu. Thử lại sau ít phút.'):e})
 if(!r.ok){let detail='';try{const d=await r.json();if(typeof d.detail==='string')detail=d.detail}catch{}const err=new Error(detail||`Dịch vụ bản đồ chưa phản hồi (${r.status}).`) as Error&{status?:number};err.status=r.status;throw err}
 return r.json()}
/** Asks again while a sleeping server wakes up; null once every try has failed. */
export async function loadWithRetry<T>(ask:()=>Promise<T>,waits:number[]=[2000,5000,10000],pause=(ms:number)=>new Promise<void>(done=>setTimeout(done,ms))):Promise<T|null>{
 for(let i=0;;i++)try{return await ask()}catch{if(i>=waits.length)return null;await pause(waits[i])}
}
/** Works before the calculation server answers: the free satellite layer needs no key. */
export const FALLBACK_MAP:MapConfig={keyed:false,geocoder:'photon',layers:[{id:'satellite',label:'Ảnh vệ tinh Esri',tiles:'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?blankTile=false',maxzoom:19,attribution:'Esri, Maxar, Earthstar Geographics',dated:true}]}
export const mapApi={
 outline:(body:OutlineBody,signal?:AbortSignal)=>get<OutlineResult>('outline',{method:'POST',body:JSON.stringify(body),signal:signal??AbortSignal.timeout(90_000)}),
 outlinePlan:(body:OutlineBody,signal?:AbortSignal)=>get<OutlinePlan>('outline/plan',{method:'POST',body:JSON.stringify(body),signal}),
 outlineFinish:(body:OutlineBody&{answers:OutlineAnswer[]},signal?:AbortSignal)=>get<OutlineResult>('outline/finish',{method:'POST',body:JSON.stringify(body),signal:signal??AbortSignal.timeout(90_000)}),
 outlines:(body:Picture&{houses:{id:string;ring:Point[]}[]})=>get<(OutlineResult&{id:string})[]>('outlines',{method:'POST',body:JSON.stringify(body),signal:AbortSignal.timeout(90_000)}),
 config:()=>get<MapConfig>('config'),
 search:(q:string,near:{latitude:number;longitude:number}|null,signal?:AbortSignal)=>get<{results:Place[]}>(`search?q=${encodeURIComponent(q)}${near?`&lat=${near.latitude}&lon=${near.longitude}`:''}`,{signal}).then(r=>r.results),
 buildings:(lat:number,lon:number,radius=70)=>get<{buildings:Building[];source:string}>(`buildings?lat=${lat.toFixed(6)}&lon=${lon.toFixed(6)}&radius=${Math.round(radius)}`),
 trees:(body:{image_data_url:string;width_m:number;exclude:{x:number;y:number}[]})=>get<{trees:FoundTree[];cover_pct:number;notes:string[]}>('trees',{method:'POST',body:JSON.stringify(body)}),
 read:(body:ReadBody)=>get<Reading>('read',{method:'POST',body:JSON.stringify(body),signal:AbortSignal.timeout(75_000)}),
 objects:(body:ObjectsBody)=>get<ObjectsResult>('objects',{method:'POST',body:JSON.stringify(body),signal:AbortSignal.timeout(45_000)}),
}

const cache=new Map<string,Promise<ImageBitmap|null>>()
function tile(layer:MapLayer,z:number,x:number,y:number){const url=layer.tiles.replace('{z}',String(z)).replace('{x}',String(x)).replace('{y}',String(y))
 let p=cache.get(url);if(!p){if(cache.size>400)cache.clear()
  p=fetch(url,{signal:AbortSignal.timeout(15_000)}).then(async r=>r.ok?createImageBitmap(await r.blob()):null).catch(()=>null);cache.set(url,p)
  // A failed request may be a passing network fault: ask again next time.
  void p.then(v=>{if(!v)setTimeout(()=>cache.delete(url),20_000)})}
 return p}
/** The tile, or the part of a wider one that covers it where the provider has no picture this close. */
async function tileOrParent(layer:MapLayer,z:number,x:number,y:number){
 for(let up=0;up<=4&&z-up>=12;up++){const n=2**up,img=await tile(layer,z-up,Math.floor(x/n),Math.floor(y/n))
  if(img)return {img,up,sx:(x%n)*img.width/n,sy:(y%n)*img.height/n,size:img.width/n}}
 return null}

export type Ground={dataUrl:string;width_m:number;height_m:number;zoom:number}
/** Straight-down picture of the ground: width × height metres around a point, +Y pointing to `rotation`.
 *  Always uses original tiles for recognition/measurement; pass `look=true` to reuse in-memory sharp tiles for display. */
export async function captureGround(layer:MapLayer,centre:LngLat,width:number,height:number,rotation=0,longPx=1200,look=false):Promise<Ground>{
 const k=longPx/Math.max(width,height),m=metresPerDegree(centre[1]),cos=Math.cos(centre[1]*Math.PI/180)
 const reach=Math.hypot(width,height)/2,z=(()=>{for(let z=layer.maxzoom;z>14;z--)if((reach*2/(m.lon*360/(256*2**z))/256+1)**2<=64)return z;return 14})()
 const n=256*2**z,mE=m.lon*360/n,mN=m.lat*360*cos/n,c=tilePixel(centre,z),span=reach/Math.min(mE,mN),a=rotation*Math.PI/180
 const canvas=document.createElement('canvas');canvas.width=Math.max(1,Math.round(width*k));canvas.height=Math.max(1,Math.round(height*k))
 const g=canvas.getContext('2d')!;g.imageSmoothingQuality='high'
 g.setTransform(k*mE*Math.cos(a),-k*mE*Math.sin(a),k*mN*Math.sin(a),k*mN*Math.cos(a),canvas.width/2,canvas.height/2)
 const jobs:Promise<number>[]=[]
 for(let x=Math.floor((c.x-span)/256);x<=Math.floor((c.x+span)/256);x++)for(let y=Math.floor((c.y-span)/256);y<=Math.floor((c.y+span)/256);y++)
  jobs.push((async()=>{
   const hit=look?sharp.region(layer.tiles,z,x,y):null
   if(hit){g.drawImage(hit,0,0,hit.width,hit.height,x*256-c.x-.3,y*256-c.y-.3,256.6,256.6);return z}
   const t=await tileOrParent(layer,z,x,y);if(!t)return 0
   g.drawImage(t.img,t.sx,t.sy,t.size,t.size,x*256-c.x-.3,y*256-c.y-.3,256.6,256.6);return z-t.up})())
 const zooms=await Promise.all(jobs)
 if(!zooms.some(Boolean))throw new Error('Chưa tải được ảnh vệ tinh ở đây. Kiểm tra mạng rồi thử lại.')
 return {dataUrl:canvas.toDataURL('image/jpeg',.9),width_m:width,height_m:height,zoom:Math.min(...zooms.filter(Boolean))}}
export async function dataUrlToFile(url:string,name:string){return new File([await (await fetch(url)).blob()],name,{type:'image/jpeg'})}

export type ImageryInfo={date:string;resolution_m:number|null;source:string}
/** When the picture was taken, from the provider's own metadata; null when it does not say. */
export async function imageryInfo([lon,lat]:LngLat,signal?:AbortSignal):Promise<ImageryInfo|null>{
 const q=new URLSearchParams({geometry:`${lon},${lat}`,geometryType:'esriGeometryPoint',sr:'4326',layers:'all',tolerance:'1',mapExtent:`${lon-.001},${lat-.001},${lon+.001},${lat+.001}`,imageDisplay:'400,400,96',returnGeometry:'false',f:'json'})
 try{const r=await fetch('https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/identify?'+q,{signal}),d=await r.json()
  const found=(d.results||[]).map((x:{attributes:Record<string,string>})=>x.attributes).filter((a:Record<string,string>)=>/^\d{8}$/.test(a['DATE (YYYYMMDD)']||''))
  if(!found.length)return null
  const best=found.sort((a:Record<string,string>,b:Record<string,string>)=>Number(a['RESOLUTION (M)']||99)-Number(b['RESOLUTION (M)']||99))[0],s=best['DATE (YYYYMMDD)']
  return {date:`${s.slice(6)}/${s.slice(4,6)}/${s.slice(0,4)}`,resolution_m:Number(best['RESOLUTION (M)'])||null,source:best['SOURCE_INFO']||best['DESCRIPTION']||''}}catch{return null}}
