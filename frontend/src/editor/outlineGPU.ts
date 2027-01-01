export async function hasGPU(){
 type Adapter={isFallbackAdapter?:boolean;info?:{isFallbackAdapter?:boolean}}
 try{
  const gpu=(globalThis.navigator as Navigator&{gpu?:{requestAdapter():Promise<Adapter|null>}}|undefined)?.gpu
  const adapter=await gpu?.requestAdapter()
  return !!adapter&&!adapter.isFallbackAdapter&&!adapter.info?.isFallbackAdapter
 }catch{return false}
}
