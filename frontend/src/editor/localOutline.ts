import {mapApi,OFFLINE,type OutlineAnswer,type OutlineBody,type OutlinePlan,type OutlineResult} from './mapImagery'

export type OutlineStatus={phase:'tai'|'chay'|'xong';loaded:number;total:number}
type Listener=(status:OutlineStatus)=>void
type Dependencies={
 api:Pick<typeof mapApi,'outline'|'outlinePlan'|'outlineFinish'>
 available:()=>boolean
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

const defaults:Dependencies={
 api:mapApi,available:canRunLocally,
 makeWorker:()=>new Worker(new URL('./outlineWorker.ts',import.meta.url),{type:'module'}),
 bitmap:async url=>createImageBitmap(await (await fetch(url)).blob()),
 schedule:(fn,ms)=>{const timer=setTimeout(fn,ms);return ()=>clearTimeout(timer)}
}

export function createLocalOutline(options:Partial<Dependencies>={}){
 const {api,available,makeWorker,bitmap,schedule}={...defaults,...options}
 let worker:Worker|undefined,serial=0,ready=false,failures=0,disabled=false
 let queue=Promise.resolve()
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

 function infer(url:string,{image_px:n,crop,prompts}:OutlinePlan){
  const w=worker??=makeWorker(),id=++serial
  return new Promise<OutlineAnswer[]>((resolve,reject)=>{
   let active=true,cancel=()=>{}
   function stop(){
    active=false
    cancel()
    w.onmessage=w.onerror=w.onmessageerror=null
   }
   function abort(error:unknown){
    if(!active)return
    stop()
    w.terminate()
    worker=undefined
    reject(error)
   }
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
    try{w.postMessage({id,bitmap:image,n,crop,prompts},[image])}
    catch(e){image.close();abort(e)}
   }).catch(abort)
  })
 }

 async function local(body:OutlineBody):Promise<OutlineResult>{
  loaded=total=0
  try{
   let plan:OutlinePlan
   try{plan=await api.outlinePlan(body)}
   catch(e){
    if((e as {status?:number})?.status===404)disable()
    throw e
   }
   if(plan.crop===null)return {ring:null,notes:[]}
   let answers:OutlineAnswer[]
   try{
    answers=await infer(body.image_data_url,plan)
    failures=0
   }catch(e){
    if(++failures>=2)disable()
    throw e
   }
   return await api.outlineFinish({...body,answers})
  }finally{notify({phase:'xong',loaded,total})}
 }

 // Start the worker deadline only when this request reaches the head of the queue.
 function request(body:OutlineBody,fallback:boolean){
  const result=queue.then(async()=>{
   if(fallback&&(disabled||!available()))return api.outline(body)
   try{return await local(body)}
   catch(e){
    const err=e as Error&{status?:number}
    if(!fallback||err?.status===422||err?.message===OFFLINE||e===OFFLINE)throw e
    return api.outline(body)
   }
  })
  queue=result.then(()=>{},()=>{})
  return result
 }
 return {onOutlineStatus,localOutline:(body:OutlineBody)=>request(body,false),outlineAnywhere:(body:OutlineBody)=>request(body,true)}
}

export const {onOutlineStatus,localOutline,outlineAnywhere}=createLocalOutline()
