import {hasGPU} from './outlineGPU'
import {mapApi,OFFLINE,type OutlineAnswer,type OutlineBody,type OutlinePlan,type OutlineResult} from './mapImagery'

export type OutlineStatus={phase:'tai'|'chay'|'xong';loaded:number;total:number}
type Listener=(status:OutlineStatus)=>void
type Dependencies={
 api:Pick<typeof mapApi,'outline'|'outlinePlan'|'outlineFinish'>
 available:()=>boolean
 gpu:()=>Promise<boolean>
 download:()=>Promise<void>
 makeWorker:()=>Worker
 bitmap:(url:string)=>Promise<ImageBitmap>
 schedule:(fn:()=>void,ms:number)=>()=>void
}

export function canRunLocally(){
 if(typeof Worker==='undefined'||typeof WebAssembly==='undefined'||typeof OffscreenCanvas==='undefined'||typeof navigator==='undefined')return false
 const nav=navigator as Navigator&{deviceMemory?:number;connection?:{saveData?:boolean}}
 if((nav.deviceMemory??4)<4||nav.connection?.saveData)return false
 return !(globalThis.matchMedia?.('(pointer: coarse)').matches&&Math.min(screen.width,screen.height)<600)
}

let graphics:Promise<boolean>|undefined
export const outlineGPU=()=>graphics??=hasGPU()

export function canPreloadOutline(){
 const connection=(globalThis.navigator as Navigator&{connection?:{saveData?:boolean;type?:string}}|undefined)?.connection
 return canRunLocally()&&!connection?.saveData&&['wifi','ethernet'].includes(connection?.type??'')
}

async function downloadModels(){
 const cache=await caches.open('roofcut-v1')
 for(const [part,size] of [['encoder',28157093],['decoder',16496559]] as const){
  const url=`/mo-hinh/roofcut_${part}.onnx`,hit=await cache.match(url)
  if(hit?.ok&&(await hit.arrayBuffer()).byteLength===size)continue
  const response=await fetch(url)
  if(!response.ok)throw new Error('Chưa tải được bộ dò viền mái.')
  const bytes=await response.arrayBuffer()
  if(bytes.byteLength!==size)throw new Error('Bộ dò viền mái chưa tải đủ.')
  await cache.put(url,new Response(bytes))
 }
}

const defaults:Dependencies={
 api:mapApi,available:canRunLocally,gpu:outlineGPU,download:downloadModels,
 makeWorker:()=>new Worker(new URL('./outlineWorker.ts',import.meta.url),{type:'module'}),
 bitmap:async url=>createImageBitmap(await (await fetch(url)).blob()),
 schedule:(fn,ms)=>{const timer=setTimeout(fn,ms);return ()=>clearTimeout(timer)}
}

export function createLocalOutline(options:Partial<Dependencies>={}){
 const {api,available,makeWorker,bitmap,schedule,gpu,download}={...defaults,...options}
 let worker:Worker|undefined,serial=0,ready=false,failures=0,disabled=false
 let queue=Promise.resolve(),preloaded:Promise<void>|undefined
 let card:Promise<boolean>|undefined
 const graphics=()=>card??=gpu().catch(()=>false)
 const aborted=(signal?:AbortSignal)=>{if(signal?.aborted)throw new DOMException('Đã dừng dò viền mái.','AbortError')}
 async function preloadOutline(){
  if(!canPreloadOutline()||!await graphics())return
  return preloaded??=download().catch(()=>{})
 }
 const listeners=new Set<Listener>()
 let loaded=0,total=0
 function disable(){
  disabled=true
  worker?.terminate()
  worker=undefined
 }
 function onOutlineStatus(fn:Listener){
  listeners.add(fn)
  return ()=>{listeners.delete(fn)}
 }
 function notify(status:OutlineStatus){
  loaded=status.loaded
  total=status.total
  for(const fn of listeners)try{fn(status)}catch{}
 }

 function infer(url:string,{image_px:n,crop,prompts}:OutlinePlan,signal:AbortSignal|undefined,card:boolean){
  const w=worker??=makeWorker(),id=++serial
  return new Promise<OutlineAnswer[]>((resolve,reject)=>{
   let active=true,cancel=()=>{}
   function stop(){
    active=false
    cancel()
    signal?.removeEventListener('abort',onAbort)
    w.onmessage=w.onerror=w.onmessageerror=null
   }
   function abort(error:unknown){
    if(!active)return
    stop()
    w.terminate()
    worker=undefined
    reject(error)
   }
   const onAbort=()=>abort(new DOMException('Đã dừng dò viền mái.','AbortError'))
   signal?.addEventListener('abort',onAbort,{once:true})
   if(signal?.aborted){onAbort();return}
   cancel=schedule(()=>abort(new Error('Dò viền mái quá hạn.')),ready?60_000:180_000)
   if(!active)return
   w.onerror=w.onmessageerror=()=>abort(new Error('Không chạy được bộ dò viền mái.'))
   w.onmessage=({data})=>{
    if(data.status){
     if(data.status.phase==='chay')ready=true
     notify(data.status)
     return
    }
    if(data.id!==id)return
    stop()
    if(data.error||!Array.isArray(data.answers)||data.answers.length!==prompts.length){
     reject(new Error(data.error||'Thiếu kết quả dò viền mái.'))
     return
    }
    ready=true
    resolve(data.answers)
   }
   void Promise.resolve().then(()=>bitmap(url)).then(image=>{
    if(!active){image.close();return}
    try{w.postMessage({id,bitmap:image,n,crop,prompts,gpu:card},[image])}
    catch(e){image.close();abort(e)}
   }).catch(abort)
  })
 }

 async function local(body:OutlineBody,signal:AbortSignal|undefined,card:boolean):Promise<OutlineResult>{
  await preloaded
  aborted(signal)
  loaded=total=0
  try{
   let plan:OutlinePlan
   try{plan=await api.outlinePlan(body,signal)}
   catch(e){
    if((e as {status?:number})?.status===404)disable()
    throw e
   }
   if(plan.crop===null)return {ring:null,notes:[]}
   let answers:OutlineAnswer[]
   try{
    answers=await infer(body.image_data_url,plan,signal,card)
    failures=0
   }catch(e){
    if(!signal?.aborted&&++failures>=2)disable()
    throw e
   }
   aborted(signal)
   return await api.outlineFinish({...body,answers},signal)
  }finally{notify({phase:'xong',loaded,total})}
 }

 // Start the worker deadline only when this request reaches the head of the queue.
 async function serverFirst(body:OutlineBody,signal?:AbortSignal){
  const controller=new AbortController(),abort=()=>controller.abort()
  signal?.addEventListener('abort',abort,{once:true})
  let cancel=()=>{}
  try{
   aborted(signal)
   const deadline=new Promise<never>((_,reject)=>{cancel=schedule(()=>{controller.abort();reject(new Error('Máy chủ dò viền mái quá 20 giây.'))},20_000)})
   return await Promise.race([api.outline(body,controller.signal),deadline])
  }finally{cancel();signal?.removeEventListener('abort',abort)}
 }
 function request(body:OutlineBody,fallback:boolean,signal?:AbortSignal){
  const result=queue.then(async()=>{
   aborted(signal)
   if(fallback&&(disabled||!available()))return api.outline(body,signal)
   const card=await graphics()
   if(fallback&&!card){
    try{return await serverFirst(body,signal)}
    catch(e){if(signal?.aborted||(e as {status?:number})?.status===422)throw e}
    aborted(signal)
    return local(body,signal,card)
   }
   try{return await local(body,signal,card)}
   catch(e){
    const err=e as Error&{status?:number}
    if(!fallback||signal?.aborted||err?.name==='AbortError'||err?.status===422||err?.message===OFFLINE||e===OFFLINE)throw e
    return api.outline(body,signal)
   }
  })
  queue=result.then(()=>{},()=>{})
  return result
 }
 return {onOutlineStatus,preloadOutline,localOutline:(body:OutlineBody,signal?:AbortSignal)=>request(body,false,signal),outlineAnywhere:(body:OutlineBody,signal?:AbortSignal)=>request(body,true,signal)}
}

export const {onOutlineStatus,localOutline,outlineAnywhere,preloadOutline}=createLocalOutline()
