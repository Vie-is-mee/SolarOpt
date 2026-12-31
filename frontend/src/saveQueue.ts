// Only state references travel through update. Serialize writes so an older
// request can never finish after a newer one and replace it.
export function saveQueue<T>(initial:T,write:(value:T,leaving:boolean)=>Promise<void>,status:(s:string)=>void){
 let latest=initial,saved=initial,writing=initial,drag=false,closed=false
 let timer:ReturnType<typeof setTimeout>|undefined,running:Promise<void>|undefined
 function schedule(ms:number){
  clearTimeout(timer)
  if(!closed&&!drag&&(latest!==saved||running&&writing!==latest))timer=setTimeout(()=>void flush(false),ms)
 }
 async function flush(leaving=true):Promise<boolean>{
  clearTimeout(timer)
  if(running){
   const pending=latest
   await running
   if((leaving||latest===pending)&&latest!==saved&&latest!==writing)return flush(leaving)
   return latest===saved
  }
  if(latest===saved||drag&&!leaving||closed)return latest===saved
  const value=writing=latest
  status('Đang lưu…')
  running=write(value,leaving).then(()=>{
   saved=value
   if(value===latest)status('Đã lưu')
  }).catch(e=>{
   if(value===latest){
    status('Chưa lưu được: '+(e instanceof Error&&e.message||typeof e==='string'&&e||'lỗi không xác định'))
    schedule(15000)
   }
  }).finally(()=>{running=undefined})
  await running
  if(leaving&&latest!==saved&&latest!==value)return flush(true)
  return latest===saved
 }
 return {flush,update(value:T,paused=false){
  latest=value;drag=paused
  if(latest!==saved&&!paused)status('Đang lưu…')
  schedule(800)
 },reset(value:T){clearTimeout(timer);latest=saved=value},cancel(){closed=true;clearTimeout(timer)}}
}
