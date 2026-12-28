import {useEffect,useState} from 'react'
import {onOutlineStatus,type OutlineStatus} from './localOutline'

const mb=(bytes:number)=>Math.round(bytes/1e6)

/** Extra words for the busy bar while the browser fetches the outline model, once per machine. */
export function OutlineProgress(){
 const [status,setStatus]=useState<OutlineStatus|null>(null)
 useEffect(()=>onOutlineStatus(setStatus),[])
 if(status?.phase!=='tai'||!status.loaded||status.loaded>=status.total)return null
 return <small> Tải bộ dò mái lần đầu: {mb(status.loaded)}/{mb(status.total)} MB</small>
}
