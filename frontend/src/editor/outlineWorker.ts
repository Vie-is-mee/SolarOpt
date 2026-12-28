/// <reference types="vite/client" />
import * as ort from 'onnxruntime-web/webgpu'
import wasmUrl from 'onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url'
import {cubicTile,packMasks} from './outlineTile'
import type {OutlineAnswer,OutlinePrompt} from './mapImagery'

ort.env.wasm.numThreads=1
ort.env.wasm.wasmPaths={wasm:new URL(wasmUrl,self.location.href).href}

type Job={id:number;n:number;crop:[number,number,number];prompts:OutlinePrompt[]}&(
 {bitmap:ImageBitmap;rgba?:never}|{bitmap?:never;rgba:Uint8ClampedArray|Uint8Array})
const sizes={encoder:28_157_093,decoder:16_496_559},total=sizes.encoder+sizes.decoder
const progress=(loaded:number)=>self.postMessage({status:{phase:'tai',loaded,total}})
const running=()=>self.postMessage({status:{phase:'chay',loaded:total,total}})

async function model(part:keyof typeof sizes,offset:number){
 const url=`/mo-hinh/roofcut_${part}.onnx`,size=sizes[part]
 let cache:Cache|undefined
 progress(offset)
 try{
  cache=await caches.open('roofcut-v1')
  const hit=await cache.match(url)
  if(hit?.ok){
   const data=new Uint8Array(await hit.arrayBuffer())
   if(data.length===size){progress(offset+size);return data}
  }
 }catch{} // Private browsing or quota restrictions must not prevent inference.
 const res=await fetch(url)
 if(!res.ok)throw new Error(`HTTP ${res.status}: ${url}`)
 // The stream is decompressed. Content-Length may describe the compressed response.
 const reader=res.body?.getReader(),data=reader?new Uint8Array(size):new Uint8Array(await res.arrayBuffer())
 let loaded=reader?0:data.length,reported=0
 if(reader)for(;;){
  const {done,value}=await reader.read()
  if(done)break
  if(loaded+value.length>size){await reader.cancel();throw new Error(`Oversized model: ${url}`)}
  data.set(value,loaded)
  loaded+=value.length
  if(!reported||loaded-reported>=256*1024){progress(offset+loaded);reported=loaded}
 }
 if(loaded!==size)throw new Error(`Invalid model size: ${url}`)
 if(loaded!==reported)progress(offset+loaded)
 try{await cache?.put(url,new Response(data))}catch{}
 return data
}

async function hasGPU(){
 type Adapter={isFallbackAdapter?:boolean;info?:{isFallbackAdapter?:boolean}}
 try{
  const gpu=(navigator as Navigator&{gpu?:{requestAdapter():Promise<Adapter|null>}}).gpu
  const a=await gpu?.requestAdapter()
  return !!a&&!a.isFallbackAdapter&&!a.info?.isFallbackAdapter
 }catch{return false}
}

let encoder:ort.InferenceSession|undefined,decoder:ort.InferenceSession|undefined,useGPU:boolean|undefined
const embeddings=new Map<string,Float32Array>()
function fingerprint(data:Uint8Array|Uint8ClampedArray){
 let a=2166136261,b=5381
 for(let i=0;i<data.length;i++){
  a=Math.imul(a^data[i],16777619)
  b=Math.imul(b,33)^data[i]
 }
 return `${a}:${b}`
}

async function encode(rgb:Float32Array,bytes?:Uint8Array){
 const input_image=new ort.Tensor('float32',rgb,[1024,1024,3])
 try{
  useGPU??=await hasGPU()
  for(;;){
   try{
    encoder??=await ort.InferenceSession.create(bytes!,{executionProviders:[useGPU?'webgpu':'wasm']})
    const {image_embeddings:z}=await encoder.run({input_image},['image_embeddings'])
    try{
     const data=await z.getData()
     if(!(data instanceof Float32Array)||data.length!==256*64*64)throw new Error('Invalid image embeddings')
     return data.slice()
    }finally{z.dispose()}
   }catch(e){
    if(!useGPU)throw e
    useGPU=false
    try{await encoder?.release()}catch{}
    encoder=undefined
    // A later GPU failure can happen after the initial model buffers were freed.
    if(!bytes){bytes=await model('encoder',sizes.decoder);running()}
   }
  }
 }finally{input_image.dispose()}
}

const tensor=(values:number[],dims:number[])=>new ort.Tensor('float32',Float32Array.from(values),dims)
const mask_input=new ort.Tensor('float32',new Float32Array(65536),[1,1,256,256])
const has_mask_input=tensor([0],[1]),orig_im_size=tensor([1024,1024],[2])

async function decode(session:ort.InferenceSession,data:Float32Array,prompts:OutlinePrompt[]){
 const image_embeddings=new ort.Tensor('float32',data,[1,256,64,64]),answers:OutlineAnswer[]=[]
 try{
  for(const {points,labels} of prompts){
   const point_coords=tensor(points.flat(),[1,points.length,2]),point_labels=tensor(labels,[1,labels.length])
   try{
    const feeds={image_embeddings,point_coords,point_labels,mask_input,has_mask_input,orig_im_size}
    const {iou_predictions:iou,low_res_masks:low}=await session.run(feeds,['iou_predictions','low_res_masks'])
    try{
     const scores=Array.from(iou.data as Float32Array)
     if(scores.length!==4||!scores.every(Number.isFinite))throw new Error('Invalid outline scores')
     answers.push({scores,masks:packMasks(low.data as Float32Array)})
    }finally{iou.dispose();low.dispose()}
   }finally{point_coords.dispose();point_labels.dispose()}
  }
  return answers
 }finally{image_embeddings.dispose()}
}

function pixels({bitmap,rgba,n}:Job){
 if(!bitmap)return rgba
 try{
  if(bitmap.width!==n||bitmap.height!==n)throw new Error('Invalid outline image')
  const ctx=new OffscreenCanvas(n,n).getContext('2d')!
  ctx.drawImage(bitmap,0,0)
  return ctx.getImageData(0,0,n,n).data
 }finally{bitmap.close()}
}

async function run(job:Job){
 const rgba=pixels(job),key=`${fingerprint(rgba)}:${job.n}:${job.crop}`
 const enc=encoder?undefined:await model('encoder',decoder?sizes.decoder:0)
 const dec=decoder?undefined:await model('decoder',sizes.encoder)
 running()
 let z=embeddings.get(key)
 if(z)embeddings.delete(key)
 else z=await encode(cubicTile(rgba,job.n,job.crop),enc)
 embeddings.set(key,z)
 if(embeddings.size>3)embeddings.delete(embeddings.keys().next().value!)
 decoder??=await ort.InferenceSession.create(dec!,{executionProviders:['wasm']})
 return decode(decoder,z,job.prompts)
}

let queue=Promise.resolve()
self.onmessage=({data}:MessageEvent<Job>)=>{
 queue=queue.then(async()=>{
  const {id}=data
  try{self.postMessage({id,answers:await run(data)})}
  catch(e){self.postMessage({id,error:String(e)})}
 })
}
