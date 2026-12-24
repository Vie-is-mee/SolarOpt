import {useEffect,useRef,useState,type ReactNode} from 'react'
import {createPortal} from 'react-dom'
import {Map as MapLibre,setWorkerUrl,type StyleSpecification} from 'maplibre-gl'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import 'maplibre-gl/dist/maplibre-gl.css'
import type {MapConfig} from './mapImagery'
import type {LngLat} from './geo'

setWorkerUrl(workerUrl)
export type GeoMap=MapLibre
export type BaseLayer='satellite'|'street'|'custom'|'none'
/** Above this tilt the flat drawing gives way to the 3D model. */
export const TILT_3D=3

const styleOf=(c:MapConfig):StyleSpecification=>({version:8,
 sources:Object.fromEntries(c.layers.map(l=>[l.id,{type:'raster',tiles:[l.tiles],tileSize:256,maxzoom:l.maxzoom,attribution:l.attribution}])),
 layers:[{id:'paper',type:'background',paint:{'background-color':'#e6ebe6'}},...c.layers.map(l=>({id:l.id,type:'raster' as const,source:l.id,paint:{'raster-fade-duration':120}}))]})

/** The map fills the editor; overlays are drawn inside its canvas container so wheel and drag still reach the map. */
export function MapStage({layers,base,centre,zoom,onMap,orbit,children}:{layers:MapConfig;base:BaseLayer;centre:LngLat;zoom:number;onMap:(m:GeoMap|null)=>void;orbit:boolean;children:(map:GeoMap)=>ReactNode}){
 const host=useRef<HTMLDivElement>(null),[map,setMap]=useState<GeoMap|null>(null),[failed,setFailed]=useState(''),start=useRef({centre,zoom,layers})
 const orbitRef=useRef(orbit);orbitRef.current=orbit
 useEffect(()=>{let m:GeoMap
  try{m=new MapLibre({container:host.current!,style:styleOf(start.current.layers),center:start.current.centre,zoom:start.current.zoom,maxPitch:78,maxZoom:23,minZoom:3,attributionControl:false,doubleClickZoom:false,boxZoom:false,keyboard:false,renderWorldCopies:false,canvasContextAttributes:{antialias:true}})}
  catch{setFailed('Trình duyệt chưa mở được bản đồ (WebGL). Bật tăng tốc phần cứng hoặc đóng bớt tab đồ họa rồi tải lại trang.');return}
  const box=m.getCanvasContainer(),canvas=m.getCanvas();canvas.tabIndex=-1;canvas.setAttribute('aria-label','Bản đồ ảnh vệ tinh')
  // In 3D a plain drag turns the view around the house; Shift or the right button slides it.
  let from:{x:number;y:number;bearing:number;pitch:number}|null=null
  const down=(e:MouseEvent)=>{if(!orbitRef.current||e.button!==0||e.shiftKey||e.ctrlKey||m.getPitch()<=TILT_3D)return;e.stopImmediatePropagation();from={x:e.clientX,y:e.clientY,bearing:m.getBearing(),pitch:m.getPitch()}}
  const move=(e:MouseEvent)=>{if(!from)return;m.jumpTo({bearing:from.bearing+(e.clientX-from.x)*.35,pitch:Math.max(TILT_3D+2,Math.min(78,from.pitch-(e.clientY-from.y)*.3))})}
  const up=()=>{from=null}
  box.addEventListener('mousedown',down,true);window.addEventListener('mousemove',move);window.addEventListener('mouseup',up)
  // Missing close-up tiles are normal (the wider picture stays); nothing to report.
  m.on('error',()=>{})
  setMap(m);onMap(m)
  return()=>{box.removeEventListener('mousedown',down,true);window.removeEventListener('mousemove',move);window.removeEventListener('mouseup',up);onMap(null);setMap(null);m.remove()}},[])
 const styled=useRef(layers)
 useEffect(()=>{if(!map)return
  const show=()=>{for(const l of layers.layers)if(map.getLayer(l.id))map.setLayoutProperty(l.id,'visibility',l.id===base?'visible':'none')}
  if(styled.current!==layers){styled.current=layers;map.setStyle(styleOf(layers),{diff:false})}
  if(map.isStyleLoaded())show()
  map.on('styledata',show);return()=>{map.off('styledata',show)}},[map,layers,base])
 return <div className="ed-map"><div ref={host} className="ed-map-host"/>{failed&&<div className="ed-map-failed" role="alert">{failed}</div>}{map&&createPortal(children(map),map.getCanvasContainer())}</div>
}
/** Re-renders with the map, at most once per frame. */
export function useMapMoves(map:GeoMap){const [n,set]=useState(0)
 useEffect(()=>{let frame=0;const tick=()=>{if(!frame)frame=requestAnimationFrame(()=>{frame=0;set(v=>v+1)})}
  map.on('move',tick);map.on('resize',tick);return()=>{cancelAnimationFrame(frame);map.off('move',tick);map.off('resize',tick)}},[map])
 return n}
