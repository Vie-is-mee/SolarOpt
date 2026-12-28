import {useEffect,useRef,useState} from 'react'
import {studioApi as api} from './services/studioApi'
import {accountIdentity} from './draftOwner'
import {running,type Job} from './whatIf'

type Saved={notes:string;id:string|null;key:string}
const blank:Saved={notes:'',id:null,key:''}
/** One background search per project. It survives closing the panel, the tab or the browser: only its id is kept here. */
export function useWhatIf(project:string,onDone:(job:Job)=>void){
 const store=`solaropt-whatif:${accountIdentity()}:${project}`
 const [saved,setSaved]=useState<Saved>(()=>{try{return{...blank,...JSON.parse(localStorage.getItem(store)||'{}')}}catch{return blank}})
 const [job,setJob]=useState<Job|null>(null),[error,setError]=useState(''),[starting,setStarting]=useState(false)
 const done=useRef(onDone);done.current=onDone
 useEffect(()=>{try{localStorage.setItem(store,JSON.stringify(saved))}catch{}},[store,saved])
 useEffect(()=>{
  if(!saved.id){setJob(null);return}
  const id=saved.id;let timer=0,active=true,watched=false
  const look=async()=>{
   try{
    const next=await api.whatIf(id);if(!active)return
    setJob(next);setError('')
    if(running(next)){watched=true;timer=window.setTimeout(look,3000)}else if(watched)done.current(next)
   }catch(e){
    if(!active)return
    // Results are kept for a week on the server. Anything else is a passing network problem.
    if((e as {status?:number}).status===404)setSaved(s=>s.id===id?{...s,id:null}:s)
    else timer=window.setTimeout(look,6000)
   }
  }
  void look()
  return()=>{active=false;clearTimeout(timer)}
 },[saved.id])
 return {
  notes:saved.notes,key:saved.key,job,error,starting,
  setNotes:(notes:string)=>setSaved(s=>({...s,notes})),
  async start(body:Parameters<typeof api.startWhatIf>[0],key:string){
   setStarting(true);setError('')
   try{const next=await api.startWhatIf(body);setJob(next);setSaved(s=>({...s,id:next.id,key}))}
   catch(e){setError(e instanceof Error?e.message:'Chưa bắt đầu được.')}
   finally{setStarting(false)}
  },
  async cancel(){if(!saved.id)return;try{setJob(await api.cancelWhatIf(saved.id))}catch(e){setError(e instanceof Error?e.message:'Chưa dừng được.')}},
  clear(){setSaved(s=>({...s,id:null,key:''}));setJob(null)},
 }
}
