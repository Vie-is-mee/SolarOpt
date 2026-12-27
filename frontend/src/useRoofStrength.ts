import {useEffect,useMemo,useState} from 'react'
import {roofStrength,type StrengthInputs} from './api'
import type {RoofStrength} from './roofStrength'

export function useRoofStrength({config,panel,design,survey,measured,panelMass}:StrengthInputs,paused=false){
 const inputs=useMemo(()=>({config,panel,design,survey,measured,panelMass}),[config,panel,design,survey,measured,panelMass])
 const [last,setLast]=useState<{inputs:StrengthInputs;result:RoofStrength}|null>(null)
 const [error,setError]=useState(''),[busy,setBusy]=useState(false),[retry,setRetry]=useState(0)
 useEffect(()=>{
  setError('')
  if(!design?.panels.length)setLast(null)
  if(paused||!design?.panels.length){setBusy(false);return}
  const stop=new AbortController()
  setBusy(true)
  const timer=setTimeout(()=>roofStrength(inputs,stop.signal).then(result=>{
   if(!stop.signal.aborted)setLast({inputs,result})
  }).catch(e=>{if(!stop.signal.aborted)setError(e instanceof TypeError?'Chưa kết nối được máy chủ để kiểm tra mái.':e.message)})
   .finally(()=>{if(!stop.signal.aborted)setBusy(false)}),500)
  return()=>{clearTimeout(timer);stop.abort()}
 },[inputs,paused,retry])
 return {result:design?.panels.length?last?.result??null:null,busy,error,stale:paused||!!last&&last.inputs!==inputs,run:()=>setRetry(v=>v+1)}
}
