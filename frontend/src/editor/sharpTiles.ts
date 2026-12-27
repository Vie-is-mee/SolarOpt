// Super-resolution tile protocol (`net://`), patch stitching, prioritized queue and LRU/CacheStorage caches.
import type {Map as MapLibre} from 'maplibre-gl'
import type {Sharp} from './sharpNet'

export type SharpState='off'|'loading'|'working'|'ready'|'none'
export type SharpStatus={state:SharpState;left:number}
export type TileCoord={z:number;x:number;y:number}
export type TileBounds={minX:number;maxX:number;minY:number;maxY:number}
export type PatchSource={dx:number;dy:number;sx:number;sy:number;tx:number;ty:number;w:number;h:number}
export type PatchSpec={qx:number;qy:number;coreX:number;coreY:number;width:number;height:number;cropX:number;cropY:number;cropSize:number;sources:PatchSource[]}

const STORAGE_KEY='solaropt.net'
const CACHE_NAME='solaropt-net-2'
const MAX_MEM_TILES=24
const MAX_CACHE_TILES=200
const MAX_RAW_BLOBS=96
const MAX_SCREEN_TILES=12
const MIN_WORK_ZOOM=18.5
const TILE_SIZE=256
const PATCH_SIZE=128
const PATCH_PAD=12

const nativeByTemplate=new Map<string,number>()

/** Builds a `net://` tile URL template and remembers its native maxzoom. */
export function netUrl(template:string,native=19):string{
 nativeByTemplate.set(template,native)
 return `net://${encodeURIComponent(template)}/{z}/{x}/{y}`}

/** Parses a `net://<encodedTemplate>/{z}/{x}/{y}` URL. */
export function parseNetUrl(url:string):{template:string;z:number;x:number;y:number}|null{
 const m=url.match(/^net:\/\/([^/]+)\/(\d+)\/(\d+)\/(\d+)$/)
 if(!m)return null
 try{return {template:decodeURIComponent(m[1]),z:Number(m[2]),x:Number(m[3]),y:Number(m[4])}}catch{return null}}

/** Maps a child tile (z > native) to its native parent tile and crop rect inside a `parentSize` px image. */
export function parentTile(z:number,x:number,y:number,native:number,parentSize=TILE_SIZE){
 const d=z-native,scale=2**d
 const px=Math.floor(x/scale),py=Math.floor(y/scale)
 const ox=x-px*scale,oy=y-py*scale,size=parentSize/scale
 return {z:native,x:px,y:py,scale,ox,oy,sx:ox*size,sy:oy*size,size}}

/** Lists all child tiles at zoom `cz` under parent tile `(pz, px, py)`. */
export function childTiles(pz:number,px:number,py:number,cz:number):TileCoord[]{
 const scale=2**(cz-pz),out:TileCoord[]=[]
 for(let dy=0;dy<scale;dy++)for(let dx=0;dx<scale;dx++)out.push({z:cz,x:px*scale+dx,y:py*scale+dy})
 return out}

/** Drops off-screen tiles, orders closest to viewport centre first, and caps to `limit` per screen. */
export function prioritizeTiles<T extends {x:number;y:number}>(tiles:T[],center:{x:number;y:number},bounds?:TileBounds,limit=MAX_SCREEN_TILES):T[]{
 const kept=bounds?tiles.filter(t=>t.x>=bounds.minX&&t.x<=bounds.maxX&&t.y>=bounds.minY&&t.y<=bounds.maxY):tiles.slice()
 kept.sort((a,b)=>{
  const da=(a.x+.5-center.x)**2+(a.y+.5-center.y)**2
  const db=(b.x+.5-center.x)**2+(b.y+.5-center.y)**2
  return da-db||(a.y-b.y)||(a.x-b.x)})
 return kept.length>limit?kept.slice(0,limit):kept}

/** Plans the 4 padded quadrant patches (128 + 2*12 = 152 px) and their neighbor tile slices. */
export function patchPlan(tileSize=TILE_SIZE,patchSize=PATCH_SIZE,pad=PATCH_PAD):PatchSpec[]{
 const patches:PatchSpec[]=[],cols=tileSize/patchSize,rows=tileSize/patchSize
 for(let qy=0;qy<rows;qy++)for(let qx=0;qx<cols;qx++){
  const coreX=qx*patchSize,coreY=qy*patchSize
  const x0=coreX-pad,x1=coreX+patchSize+pad,y0=coreY-pad,y1=coreY+patchSize+pad
  const sources:PatchSource[]=[]
  for(let dy=-1;dy<=1;dy++)for(let dx=-1;dx<=1;dx++){
   const ox0=Math.max(x0,dx*tileSize),ox1=Math.min(x1,(dx+1)*tileSize)
   const oy0=Math.max(y0,dy*tileSize),oy1=Math.min(y1,(dy+1)*tileSize)
   if(ox1>ox0&&oy1>oy0)sources.push({dx,dy,sx:ox0-dx*tileSize,sy:oy0-dy*tileSize,tx:ox0-x0,ty:oy0-y0,w:ox1-ox0,h:oy1-oy0})}
  patches.push({qx,qy,coreX,coreY,width:patchSize+pad*2,height:patchSize+pad*2,cropX:pad,cropY:pad,cropSize:patchSize,sources})}
 return patches}

/**
 * Assembles one padded RGBA patch from the centre tile and its 3 adjacent neighbors.
 * Missing neighbor tiles fall back to edge replication so no black seams appear.
 */
export function assemblePatchPixels(tileSize:number,patchSize:number,pad:number,qx:number,qy:number,getTile:(dx:number,dy:number)=>Uint8ClampedArray|null):Uint8ClampedArray{
 const spec=patchPlan(tileSize,patchSize,pad).find(p=>p.qx===qx&&p.qy===qy)!
 const pw=spec.width,ph=spec.height,out=new Uint8ClampedArray(pw*ph*4)
 const copyRect=(src:Uint8ClampedArray,sx:number,sy:number,tx:number,ty:number,w:number,h:number)=>{
  for(let r=0;r<h;r++){
   const sOff=((sy+r)*tileSize+sx)*4,dOff=((ty+r)*pw+tx)*4
   out.set(src.subarray(sOff,sOff+w*4),dOff)}}
 const center=getTile(0,0)
 if(!center)return out
 const cSrc=spec.sources.find(s=>s.dx===0&&s.dy===0)!
 copyRect(center,cSrc.sx,cSrc.sy,cSrc.tx,cSrc.ty,cSrc.w,cSrc.h)

 const dx=qx===0?-1:1,dy=qy===0?-1:1
 const hSpec=spec.sources.find(s=>s.dx===dx&&s.dy===0)
 const vSpec=spec.sources.find(s=>s.dx===0&&s.dy===dy)
 const kSpec=spec.sources.find(s=>s.dx===dx&&s.dy===dy)
 const hTile=hSpec?getTile(dx,0):null
 const vTile=vSpec?getTile(0,dy):null
 const kTile=kSpec?getTile(dx,dy):null

 // Horizontal neighbor strip or edge-replicated column from centre tile.
 if(hSpec){
  if(hTile)copyRect(hTile,hSpec.sx,hSpec.sy,hSpec.tx,hSpec.ty,hSpec.w,hSpec.h)
  else{
   const refX=dx<0?cSrc.tx:cSrc.tx+cSrc.w-1
   for(let y=hSpec.ty;y<hSpec.ty+hSpec.h;y++){
    const ref=(y*pw+refX)*4
    for(let x=hSpec.tx;x<hSpec.tx+hSpec.w;x++){
     const d=(y*pw+x)*4
     out[d]=out[ref];out[d+1]=out[ref+1];out[d+2]=out[ref+2];out[d+3]=out[ref+3]}}}}

 // Vertical neighbor strip or edge-replicated row from centre tile.
 if(vSpec){
  if(vTile)copyRect(vTile,vSpec.sx,vSpec.sy,vSpec.tx,vSpec.ty,vSpec.w,vSpec.h)
  else{
   const refY=dy<0?cSrc.ty:cSrc.ty+cSrc.h-1
   for(let y=vSpec.ty;y<vSpec.ty+vSpec.h;y++){
    const sRow=(refY*pw+vSpec.tx)*4,dRow=(y*pw+vSpec.tx)*4
    out.set(out.subarray(sRow,sRow+vSpec.w*4),dRow)}}}

 // Corner block: real corner tile if present, otherwise replicated from adjacent strips.
 if(kSpec){
  if(kTile)copyRect(kTile,kSpec.sx,kSpec.sy,kSpec.tx,kSpec.ty,kSpec.w,kSpec.h)
  else{
   const refX=dx<0?cSrc.tx:cSrc.tx+cSrc.w-1
   const refY=dy<0?cSrc.ty:cSrc.ty+cSrc.h-1
   for(let y=kSpec.ty;y<kSpec.ty+kSpec.h;y++){
    for(let x=kSpec.tx;x<kSpec.tx+kSpec.w;x++){
     const d=(y*pw+x)*4
     if(hTile&&vTile){
      const a=(refY*pw+x)*4,b=(y*pw+refX)*4
      out[d]=(out[a]+out[b])>>1;out[d+1]=(out[a+1]+out[b+1])>>1;out[d+2]=(out[a+2]+out[b+2])>>1;out[d+3]=(out[a+3]+out[b+3])>>1
     }else{
      const rx=hTile?x:refX,ry=vTile?y:refY
      const ref=(ry*pw+rx)*4
      out[d]=out[ref];out[d+1]=out[ref+1];out[d+2]=out[ref+2];out[d+3]=out[ref+3]}}}}}
 return out}

const PATCHES=patchPlan(TILE_SIZE,PATCH_SIZE,PATCH_PAD)
const tileKey=(template:string,z:number,x:number,y:number)=>`${template}|${z}|${x}|${y}`
const fillTemplate=(template:string,z:number,x:number,y:number)=>template.replace('{z}',String(z)).replace('{x}',String(x)).replace('{y}',String(y))
const cacheReqUrl=(template:string,z:number,x:number,y:number)=>`https://solaropt.net/tile/${z}/${x}/${y}?t=${encodeURIComponent(template)}`

const mercatorTile=(lon:number,lat:number,z:number)=>{
 const n=2**z,rad=lat*Math.PI/180
 return {x:(lon+180)/360*n,y:(1-Math.asinh(Math.tan(rad))/Math.PI)/2*n}}

const isSaveData=()=>{
 const conn=(typeof navigator!=='undefined'?(navigator as Navigator&{connection?:{saveData?:boolean}}).connection:undefined)
 return Boolean(conn?.saveData)}

const readPref=():boolean|null=>{
 try{
  const v=typeof localStorage!=='undefined'?localStorage.getItem(STORAGE_KEY):null
  return v==='1'?true:v==='0'?false:null
 }catch{return null}}

const writePref=(on:boolean)=>{try{if(typeof localStorage!=='undefined')localStorage.setItem(STORAGE_KEY,on?'1':'0')}catch{}}

// --- Runtime state ---
type QueueJob={key:string;template:string;z:number;x:number;y:number;children:Map<string,TileCoord>;patchIdx:number;canvas:HTMLCanvasElement|null}
type RawEntry={promise:Promise<Blob|null>;ctrl:AbortController;refs:number}
type RegisterProtocol=(name:string,handler:(params:{url:string},abort:AbortController)=>Promise<{data:ArrayBuffer|ImageBitmap}>)=>void

const memCache=new Map<string,ImageBitmap>()
const rawBlobs=new Map<string,Blob>()
const rawInflight=new Map<string,RawEntry>()
const queue=new Map<string,QueueJob>()
const maps=new Set<MapLibre>()
const listeners=new Set<(s:SharpStatus)=>void>()

let supportPromise:Promise<boolean>|null=null
let gpuSupported:boolean|null=null
let enabled=readPref()??!isSaveData()
let paused=false
const KEEP_ORIGINAL=.4
let failed=false
let protocolRegistered=false
let net:Sharp|null=null
let netPromise:Promise<Sharp|null>|null=null
let loadingNet=false
let workerRunning=false
let activeJob:QueueJob|null=null

function memGet(key:string):ImageBitmap|null{
 const v=memCache.get(key)
 if(!v)return null
 memCache.delete(key);memCache.set(key,v)
 return v}

function memSet(key:string,bmp:ImageBitmap){
 const prev=memCache.get(key)
 if(prev&&prev!==bmp)try{prev.close()}catch{}
 memCache.delete(key);memCache.set(key,bmp)
 while(memCache.size>MAX_MEM_TILES){
  const oldest=memCache.keys().next().value as string
  const old=memCache.get(oldest)!
  memCache.delete(oldest)
  try{old.close()}catch{}}}

async function storageGet(template:string,z:number,x:number,y:number):Promise<Blob|null>{
 if(typeof caches==='undefined')return null
 try{
  const c=await caches.open(CACHE_NAME)
  const r=await c.match(cacheReqUrl(template,z,x,y))
  return r?await r.blob():null
 }catch{return null}}

async function storagePut(template:string,z:number,x:number,y:number,blob:Blob):Promise<void>{
 if(typeof caches==='undefined')return
 try{
  const c=await caches.open(CACHE_NAME)
  await c.put(cacheReqUrl(template,z,x,y),new Response(blob,{headers:{'Content-Type':blob.type||'image/jpeg'}}))
  const keys=await c.keys()
  if(keys.length>MAX_CACHE_TILES)await Promise.all(keys.slice(0,keys.length-MAX_CACHE_TILES).map(k=>c.delete(k)))
 }catch{}}

async function canvasToBlob(canvas:HTMLCanvasElement):Promise<Blob|null>{
 const enc=(type:string)=>new Promise<Blob|null>(res=>canvas.toBlob(res,type,.9))
 const webp=await enc('image/webp')
 if(webp&&webp.type==='image/webp')return webp
 return enc('image/jpeg')}

function statusNow():SharpStatus{
 if(failed||gpuSupported!==true)return {state:'none',left:0}
 if(!enabled)return {state:'off',left:0}
 const left=queue.size+(activeJob&&!queue.has(activeJob.key)?1:0)
 if(loadingNet)return {state:'loading',left}
 return {state:left>0?'working':'ready',left}}

let lastState='',lastLeft=-1
function notify(){
 const s=statusNow()
 if(s.state===lastState&&s.left===lastLeft)return
 lastState=s.state;lastLeft=s.left
 for(const fn of listeners)try{fn(s)}catch{}}

function checkSupport():Promise<boolean>{
 if(supportPromise)return supportPromise
 supportPromise=(async()=>{
  try{
   const gpu=typeof navigator!=='undefined'?(navigator as unknown as {gpu?:{requestAdapter(o?:{powerPreference?:string}):Promise<{features:{has(n:string):boolean}}|null>}}).gpu:undefined
   if(!gpu)return false
   const adapter=await gpu.requestAdapter({powerPreference:'high-performance'})
   return Boolean(adapter&&adapter.features.has('shader-f16'))
  }catch{return false}})().then(ok=>{
  gpuSupported=ok
  if(ok){const pref=readPref();enabled=pref===null?!isSaveData():pref}
  notify();return ok})
 return supportPromise}

function abortErr(){const e=new Error('Aborted');e.name='AbortError';return e}

function fetchRawBlob(template:string,z:number,x:number,y:number,signal?:AbortSignal):Promise<Blob|null>{
 const maxN=2**z
 if(y<0||y>=maxN)return Promise.resolve(null)
 const wx=((x%maxN)+maxN)%maxN
 const url=fillTemplate(template,z,wx,y)
 const hit=rawBlobs.get(url)
 if(hit){rawBlobs.delete(url);rawBlobs.set(url,hit);return Promise.resolve(hit)}
 if(signal?.aborted)return Promise.reject(abortErr())

 let entry=rawInflight.get(url)
 if(!entry){
  const ctrl=new AbortController()
  const promise=fetch(url,{signal:ctrl.signal}).then(async r=>{
   if(!r.ok)return null
   const b=await r.blob()
   rawBlobs.set(url,b)
   while(rawBlobs.size>MAX_RAW_BLOBS)rawBlobs.delete(rawBlobs.keys().next().value as string)
   return b
  }).catch(()=>null).finally(()=>{rawInflight.delete(url)})
  entry={promise,ctrl,refs:0}
  rawInflight.set(url,entry)}
 entry.refs++

 if(!signal)return entry.promise.finally(()=>{entry!.refs--})
 return new Promise<Blob|null>((resolve,reject)=>{
  const onAbort=()=>{
   signal.removeEventListener('abort',onAbort)
   entry!.refs--
   if(entry!.refs<=0)entry!.ctrl.abort()
   reject(abortErr())}
  signal.addEventListener('abort',onAbort,{once:true})
  entry!.promise.then(v=>{
   signal.removeEventListener('abort',onAbort)
   entry!.refs--
   resolve(v)},err=>{
   signal.removeEventListener('abort',onAbort)
   entry!.refs--
   reject(err)})})}

async function renderSmoothChild(blob:Blob,sx:number,sy:number,size:number,outSize:number):Promise<ImageBitmap>{
 const bmp=await createImageBitmap(blob)
 try{
  const c=document.createElement('canvas');c.width=outSize;c.height=outSize
  const g=c.getContext('2d')!
  g.imageSmoothingEnabled=true;g.imageSmoothingQuality='high'
  g.drawImage(bmp,sx,sy,size,size,0,0,outSize,outSize)
  return await createImageBitmap(c)
 }finally{bmp.close()}}

function mapViewport(native:number):{map:MapLibre;center:{x:number;y:number};bounds:TileBounds;zoom:number}|null{
 for(const m of maps){
  const z=m.getZoom(),c=m.getCenter(),b=m.getBounds()
  const ctr=mercatorTile(c.lng,c.lat,native)
  const nw=mercatorTile(b.getWest(),b.getNorth(),native)
  const se=mercatorTile(b.getEast(),b.getSouth(),native)
  return {map:m,center:ctr,zoom:z,bounds:{
   minX:Math.floor(Math.min(nw.x,se.x)),maxX:Math.floor(Math.max(nw.x,se.x)),
   minY:Math.floor(Math.min(nw.y,se.y)),maxY:Math.floor(Math.max(nw.y,se.y))}}}
 return null}

function isAnyMapMoving(){for(const m of maps)if(m.isMoving())return true;return false}

function isTemplateVisible(template:string):boolean{
 if(!maps.size)return true
 const prefix=`net://${encodeURIComponent(template)}/`
 for(const m of maps){
  const st=m.getStyle()
  if(!st?.sources||!st.layers)continue
  for(const l of st.layers){
   if(l.type!=='raster'||!('source' in l)||typeof l.source!=='string')continue
   const src=st.sources[l.source]
   if(!src||src.type!=='raster'||!('tiles' in src)||!Array.isArray(src.tiles)||!src.tiles[0]?.startsWith(prefix))continue
   if(m.getLayoutProperty(l.id,'visibility')!=='none')return true}}
 return false}

function refreshChildren(template:string,pz:number,px:number,py:number,children:Map<string,TileCoord>){
 const prefix=`net://${encodeURIComponent(template)}/`
 const list=children.size?[...children.values()]:[...childTiles(pz,px,py,pz+1),...childTiles(pz,px,py,pz+2)]
 for(const m of maps){
  const st=m.getStyle()
  if(!st?.sources)continue
  for(const [id,src] of Object.entries(st.sources)){
   if(src.type==='raster'&&'tiles' in src&&Array.isArray(src.tiles)&&src.tiles[0]?.startsWith(prefix)){
    const fn=(m as MapLibre&{refreshTiles?:(s:string,t:TileCoord[])=>void}).refreshTiles
    if(typeof fn==='function'&&m.getSource(id))fn.call(m,id,list)}}}}

function enqueue(template:string,native:number,px:number,py:number,child:TileCoord){
 if(!enabled||failed||gpuSupported!==true)return
 const vp=mapViewport(native)
 if(vp&&vp.zoom<MIN_WORK_ZOOM)return
 const key=tileKey(template,native,px,py)
 if(memCache.has(key))return
 let job=queue.get(key)
 if(!job&&activeJob?.key===key)job=activeJob
 if(!job){
  job={key,template,z:native,x:px,y:py,children:new Map(),patchIdx:0,canvas:null}
  queue.set(key,job)}
 job.children.set(`${child.z}/${child.x}/${child.y}`,child)
 pruneQueue()
 notify()
 kickWorker()}

function pruneQueue(){
 if(!queue.size)return
 const first=queue.values().next().value as QueueJob
 const vp=mapViewport(first.z)
 if(!vp)return
 if(vp.zoom<MIN_WORK_ZOOM){queue.clear();return}
 const kept=prioritizeTiles([...queue.values()],vp.center,vp.bounds,MAX_SCREEN_TILES)
 const keepKeys=new Set(kept.map(j=>j.key))
 for(const k of [...queue.keys()])if(!keepKeys.has(k))queue.delete(k)}

async function ensureNet():Promise<Sharp|null>{
 if(net)return net
 if(failed)return null
 if(netPromise)return netPromise
 loadingNet=true;notify()
 netPromise=(async()=>{
  try{
   const mod=await import('./sharpNet')
   const inst=await mod.createSharp()
   if(!inst){gpuSupported=false;return null}
   net=inst;return inst
  }catch{failed=true;return null}
  finally{loadingNet=false;netPromise=null;notify()}})()
 return netPromise}

async function decodeTileRgba(blob:Blob):Promise<Uint8ClampedArray>{
 const bmp=await createImageBitmap(blob)
 try{
  const c=document.createElement('canvas');c.width=TILE_SIZE;c.height=TILE_SIZE
  const g=c.getContext('2d',{willReadFrequently:true})!
  g.drawImage(bmp,0,0,TILE_SIZE,TILE_SIZE)
  return g.getImageData(0,0,TILE_SIZE,TILE_SIZE).data
 }finally{bmp.close()}}

const yieldTick=()=>new Promise<void>(r=>setTimeout(r,0))

function kickWorker(){
 if(workerRunning||paused||!enabled||failed||isAnyMapMoving())return
 if(!queue.size&&!activeJob)return
 workerRunning=true
 void runWorker().finally(()=>{workerRunning=false;notify()})}

async function runWorker(){
 while(enabled&&!paused&&!failed&&!isAnyMapMoving()){
  pruneQueue()
  // Pick the highest-priority job (preferring activeJob if still on screen and visible).
  let job:QueueJob|null=null
  if(activeJob){
   const vp=mapViewport(activeJob.z)
   const ok=!vp||(vp.zoom>=MIN_WORK_ZOOM&&activeJob.x>=vp.bounds.minX&&activeJob.x<=vp.bounds.maxX&&activeJob.y>=vp.bounds.minY&&activeJob.y<=vp.bounds.maxY)
   if(ok&&isTemplateVisible(activeJob.template))job=activeJob
   else activeJob=null}
  if(!job){
   if(!queue.size)break
   const first=queue.values().next().value as QueueJob
   const vp=mapViewport(first.z)
   if(vp&&vp.zoom<MIN_WORK_ZOOM){queue.clear();break}
   const ordered=vp?prioritizeTiles([...queue.values()],vp.center,vp.bounds,MAX_SCREEN_TILES):[...queue.values()]
   job=ordered.find(j=>isTemplateVisible(j.template))||null
   if(!job){queue.clear();break}
   queue.delete(job.key)
   activeJob=job}

  notify()
  if(memCache.has(job.key)){activeJob=null;continue}
  const inst=await ensureNet()
  if(!inst||!enabled||paused||failed||isAnyMapMoving())break

  // Run ONE patch per iteration so pan/zoom/pause can preempt smoothly.
  const spec=PATCHES[job.patchIdx]
  const need:[number,number][]=[]
  for(const s of spec.sources)need.push([s.dx,s.dy])
  const blobs=await Promise.all(need.map(([dx,dy])=>fetchRawBlob(job!.template,job!.z,job!.x+dx,job!.y+dy).catch(()=>null)))
  if(!enabled||paused||failed||isAnyMapMoving())break
  const tilePixels=new Map<string,Uint8ClampedArray>()
  for(let i=0;i<need.length;i++){
   const b=blobs[i];if(!b)continue
   tilePixels.set(`${need[i][0]},${need[i][1]}`,await decodeTileRgba(b))}
  if(!tilePixels.has('0,0')){activeJob=null;continue}

  const patchRgba=assemblePatchPixels(TILE_SIZE,PATCH_SIZE,PATCH_PAD,spec.qx,spec.qy,(dx,dy)=>tilePixels.get(`${dx},${dy}`)??null)
  const patchImg=new ImageData(new Uint8ClampedArray(patchRgba.buffer as ArrayBuffer,patchRgba.byteOffset,patchRgba.byteLength),spec.width,spec.height)

  let outImg:ImageData
  try{outImg=await inst.run(patchImg)}
  catch{
   // Device lost or fatal GPU error: disable sharpening permanently.
   try{inst.dispose()}catch{}
   net=null;failed=true;activeJob=null;queue.clear();notify();return}

  if(!enabled||failed){activeJob=null;break}
  const face:HTMLCanvasElement=job.canvas??(job.canvas=Object.assign(document.createElement('canvas'),{width:TILE_SIZE*4,height:TILE_SIZE*4}))
  const g=face.getContext('2d')!
  const cropPx=PATCH_PAD*4,coreOut=PATCH_SIZE*4
  g.putImageData(outImg,spec.qx*coreOut-cropPx,spec.qy*coreOut-cropPx,cropPx,cropPx,coreOut,coreOut)
  job.patchIdx++

  if(job.patchIdx>=PATCHES.length){
   const finished=job
   activeJob=null
   // Some of the original stays on top: edges remain crisp while leaves and tiles do not look painted.
   const raw=document.createElement('canvas');raw.width=raw.height=TILE_SIZE
   raw.getContext('2d')!.putImageData(new ImageData(new Uint8ClampedArray(tilePixels.get('0,0')!),TILE_SIZE,TILE_SIZE),0,0)
   g.globalAlpha=KEEP_ORIGINAL;g.imageSmoothingEnabled=true;g.imageSmoothingQuality='high';g.drawImage(raw,0,0,face.width,face.height);g.globalAlpha=1
   const bmp=await createImageBitmap(face)
   if(!enabled||failed){bmp.close();break}
   memSet(finished.key,bmp)
   void canvasToBlob(face).then(b=>{if(b)return storagePut(finished.template,finished.z,finished.x,finished.y,b)})
   refreshChildren(finished.template,finished.z,finished.x,finished.y,finished.children)
   notify()}
  await yieldTick()}}

async function handleProtocol(params:{url:string},abort:AbortController):Promise<{data:ArrayBuffer|ImageBitmap}>{
 const parsed=parseNetUrl(params.url)
 if(!parsed)throw new Error(`Invalid net URL: ${params.url}`)
 const {template,z,x,y}=parsed
 const native=nativeByTemplate.get(template)??19

 if(z<=native){
  const r=await fetch(fillTemplate(template,z,x,y),{signal:abort.signal})
  if(!r.ok)throw new Error(`Tile ${r.status}`)
  return {data:await r.arrayBuffer()}}

 const p=parentTile(z,x,y,native,TILE_SIZE*4)
 const key=tileKey(template,native,p.x,p.y)
 const hit=memGet(key)
 if(hit){
  const sub=await createImageBitmap(hit,p.sx,p.sy,p.size,p.size)
  if(abort.signal.aborted){sub.close();throw abortErr()}
  return {data:sub}}

 const cached=await storageGet(template,native,p.x,p.y)
 if(abort.signal.aborted)throw abortErr()
 if(cached){
  const full=await createImageBitmap(cached)
  if(abort.signal.aborted){full.close();throw abortErr()}
  memSet(key,full)
  const sub=await createImageBitmap(full,p.sx,p.sy,p.size,p.size)
  if(abort.signal.aborted){sub.close();throw abortErr()}
  return {data:sub}}

 const raw=await fetchRawBlob(template,native,p.x,p.y,abort.signal)
 if(!raw)throw new Error('Tile 404')
 const pr=parentTile(z,x,y,native,TILE_SIZE)
 const outSize=z===native+1?512:256
 const smooth=await renderSmoothChild(raw,pr.sx,pr.sy,pr.size,outSize)
 if(abort.signal.aborted){smooth.close();throw abortErr()}
 enqueue(template,native,p.x,p.y,{z,x,y})
 return {data:smooth}}

/** Registers the `net://` MapLibre protocol once (independent of any map instance). */
export function setupSharp(register?:RegisterProtocol):void{
 if(protocolRegistered)return
 if(register){
  protocolRegistered=true
  register('net',handleProtocol)
  void checkSupport()
  return}
 void import('maplibre-gl').then(m=>{
  if(protocolRegistered)return
  protocolRegistered=true
  m.addProtocol('net',handleProtocol as never)
  void checkSupport()})}

/** Binds a map instance for viewport priority, movement pausing and tile refresh. */
export function attachSharpMap(map:MapLibre):()=>void{
 maps.add(map)
 const onMoveEnd=()=>{pruneQueue();notify();kickWorker()}
 map.on('moveend',onMoveEnd)
 map.on('zoomend',onMoveEnd)
 return()=>{
  map.off('moveend',onMoveEnd)
  map.off('zoomend',onMoveEnd)
  maps.delete(map)}}

/** UI control API for close-up satellite sharpening. */
export const sharp={
 supported():Promise<boolean>{return checkSupport()},
 setOn(on:boolean):void{
  enabled=on;writePref(on)
  if(!on){activeJob=null;queue.clear()}
  notify()
  if(on)kickWorker()},
 pause(p:boolean):void{
  paused=p
  if(!p)kickWorker()},
 subscribe(fn:(s:SharpStatus)=>void):()=>void{
  listeners.add(fn)
  fn(statusNow())
  void checkSupport()
  return()=>{listeners.delete(fn)}},
 region(template:string,z:number,x:number,y:number):ImageBitmap|null{
  return memGet(tileKey(template,z,x,y))}}
