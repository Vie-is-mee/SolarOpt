import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {draftFingerprint,draftSummary,writeDraft,type DraftState,type SummaryEconomics} from './projectDraft'
import {inputFingerprint} from './projectArchive'
import {draftKey} from './draftOwner'
import {writeEvidence} from './services/evidenceStore'
import {projectThumb} from './projectThumb'
import {captureGround,type MapLayer} from './editor/mapImagery'
import {centreOf,sameFrame,type FrameRef} from './editor/geo'
import type {Design} from './studioTypes'
import type {ProjectPatch} from './projectStore'
import {saveQueue} from './saveQueue'

type Save={state:DraftState;design:Design|null;money1:SummaryEconomics;placed:boolean;activeLayer:MapLayer;base:string;groundPhoto:{frame:FrameRef;url:string}|null;hasRoof:boolean;evKey?:string;onSave?:(patch:ProjectPatch)=>Promise<unknown>;local:boolean;pending:boolean;ready:boolean;dragging:boolean;hydrated:boolean;setSaveStatus:(msg:string)=>void}
function visualKey({state:{config,obstacles,extras:{referenceImage}},design}:Save){
 return inputFingerprint({w:config.roof_width_m,h:config.roof_height_m,p:config.roof_polygon,f:config.roof_faces,o:config.roof_openings,lat:config.latitude,lon:config.longitude,n:config.north_rotation_deg,obs:obstacles.filter(o=>o.scope==='roof').map(o=>[o.id,o.x,o.y,o.width_m,o.depth_m,o.rotation_deg,o.shape,o.points]),panels:design?.panels.map(p=>[p.id,p.x,p.y,p.width_m,p.height_m,p.rotation_deg]),ref:referenceImage||''})
}
async function thumbnail(cur:Save,allowCapture:boolean){
 const {config,obstacles,extras:{referenceImage}}=cur.state
 let ground=referenceImage?{frame:config as FrameRef,url:referenceImage}:cur.groundPhoto&&sameFrame(cur.groundPhoto.frame,config)?cur.groundPhoto:null
 if(!ground&&allowCapture&&cur.placed&&cur.base!=='none'){
  try{const g=await captureGround(cur.activeLayer,centreOf(config),config.roof_width_m,config.roof_height_m,config.north_rotation_deg,600);ground={frame:config,url:g.dataUrl}}catch{}
 }
 return projectThumb({config,design:cur.design,obstacles,ground})
}

export function useProjectSave(cur:Save){
 const latest=useRef(cur),baseline=useRef(cur),mounted=useRef(true),ready=useRef(false)
 const [save]=useState(()=>{
  let savedFp:string|undefined,thumbKey:string|undefined,thumbTimer:ReturnType<typeof setTimeout>|undefined
  let pendingThumb:{state:DraftState;key:string}|undefined
  async function saveThumb(capture:boolean){
   clearTimeout(thumbTimer)
   const view=latest.current,{state,onSave}=view
   if(!onSave||state!==pendingThumb?.state||capture&&view.dragging)return
   const {key}=pendingThumb
   pendingThumb=undefined
   try{
    const thumb=await thumbnail(view,capture)
    if(thumb&&latest.current.state===state&&(!capture||!latest.current.dragging)){
     await onSave({thumb});thumbKey=key
    }
   }catch{}
  }
  const queue=saveQueue(cur.state,async(state,leaving)=>{
   const view=latest.current,{onSave,evKey,money1,local}=view
   const {config,obstacles,panel,extras}=state
   const draft=writeDraft(state),fp=draftFingerprint(draft)
   savedFp??=draftFingerprint(writeDraft(baseline.current.state))
   if(fp===savedFp)return
   const evidence={...draft.evidence!,source_image:extras.sourceImage,reference_image:extras.referenceImage}
   const fingerprint=inputFingerprint({config,obstacles,panel})
   if(local){
    localStorage.setItem(draftKey(),JSON.stringify(draft))
    await writeEvidence({fingerprint,evidence})
   }else if(onSave){
    void writeEvidence({fingerprint,evidence},evKey).catch(()=>{})
    await onSave({name:config.project_name.trim(),draft,summary:draftSummary(state,money1)})
    thumbKey??=visualKey(baseline.current)
    const key=visualKey(view)
    if(view.hasRoof&&key!==thumbKey){
     pendingThumb={state,key}
     clearTimeout(thumbTimer)
     if(!leaving)thumbTimer=setTimeout(()=>void saveThumb(true),3200)
    }
   }
   savedFp=fp
  },s=>{if(mounted.current)cur.setSaveStatus(s)})
  return {queue,saveThumb}
 })
 const {queue,saveThumb}=save
 useLayoutEffect(()=>{latest.current=cur})
 useLayoutEffect(()=>{
  if(!cur.local&&!cur.onSave)return
  if(!ready.current&&cur.ready){
   ready.current=true
   if(cur.hydrated){baseline.current=cur;queue.reset(cur.state)}
   if(cur.local)cur.setSaveStatus('Đã lưu bản nháp')
  }
  queue.update(cur.state,!cur.ready||cur.dragging||cur.pending)
  if(cur.pending)cur.setSaveStatus('Đang chuẩn hóa ảnh…')
 },[cur.state,cur.ready,cur.dragging,cur.pending,queue])
 async function flushDraftNow(){
  if(latest.current.pending||!await queue.flush())return false
  await saveThumb(false)
  return !latest.current.pending&&queue.flush()
 }
 useEffect(()=>{
  mounted.current=true
  const leave=()=>{void flushDraftNow()}
  const hide=()=>{if(document.hidden)leave()}
  window.addEventListener('pagehide',leave);document.addEventListener('visibilitychange',hide)
  return()=>{mounted.current=false;window.removeEventListener('pagehide',leave);document.removeEventListener('visibilitychange',hide)
   void flushDraftNow().finally(()=>{if(!mounted.current)queue.cancel()})}
 },[queue])
 return {flushDraftNow,cancelSave:queue.cancel}
}
