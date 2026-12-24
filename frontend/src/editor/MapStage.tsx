import {useEffect,useRef,useState,type MutableRefObject,type ReactNode} from 'react'
import {createPortal} from 'react-dom'
import {Map as MapLibre,setWorkerUrl,type StyleSpecification} from 'maplibre-gl'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import 'maplibre-gl/dist/maplibre-gl.css'
import type {MapConfig} from './mapImagery'
import type {LngLat} from './geo'
import {nightCanvas} from './liveSun'

setWorkerUrl(workerUrl)
export type GeoMap=MapLibre
export type BaseLayer='satellite'|'street'|'custom'|'none'
/** From here down single houses are visible: the editor's tools come in, and leave again a little further out. */
export const HOUSE_ZOOM=16
/** What an overlay may take from the pointer before the map does (screen pixels inside the map). */
export type Grab={down:(x:number,y:number)=>boolean;move:(x:number,y:number)=>void;up:()=>void;click:(x:number,y:number)=>void;hover:(x:number,y:number)=>string}
/** Above this tilt the flat drawing gives way to the 3D model. */
export const TILT_3D=3
/** Into 3D and back. Stepping back a little on the way in keeps the houses around in view without losing the roof. */
export function tilt(map:GeoMap,on:boolean){const is=map.getPitch()>TILT_3D;if(is!==on)map.easeTo({pitch:on?58:0,bearing:on?map.getBearing()||-25:0,zoom:map.getZoom()+(on?-.7:.7),duration:700})}

const styleOf=(c:MapConfig):StyleSpecification=>({version:8,projection:{type:'globe'},
 sky:{'atmosphere-blend':['interpolate',['linear'],['zoom'],0,.55,5,.55,7,0]},
 sources:Object.fromEntries(c.layers.map(l=>[l.id,{type:'raster',tiles:[l.tiles],tileSize:256,maxzoom:l.maxzoom,attribution:l.attribution}])),
 layers:[{id:'paper',type:'background',paint:{'background-color':'#e6ebe6'}},...c.layers.map(l=>({id:l.id,type:'raster' as const,source:l.id,paint:{'raster-fade-duration':120}}))]})

/** The map fills the editor; overlays are drawn inside its canvas container so wheel and drag still reach the map. */
export function MapStage({layers,base,centre,zoom,onMap,onFail,orbit,grab,children}:{layers:MapConfig;base:BaseLayer;centre:LngLat;zoom:number;onMap:(m:GeoMap|null)=>void;onFail:()=>void;orbit:boolean;grab:MutableRefObject<Grab|null>;children:(map:GeoMap)=>ReactNode}){
 const host=useRef<HTMLDivElement>(null),[map,setMap]=useState<GeoMap|null>(null),[failed,setFailed]=useState(''),start=useRef({centre,zoom,layers})
 const orbitRef=useRef(orbit);orbitRef.current=orbit
 useEffect(()=>{let m:GeoMap
  try{m=new MapLibre({container:host.current!,style:styleOf(start.current.layers),center:start.current.centre,zoom:start.current.zoom,maxPitch:78,maxZoom:23,minZoom:.6,attributionControl:false,doubleClickZoom:false,boxZoom:false,keyboard:false,renderWorldCopies:false,canvasContextAttributes:{antialias:true}})}
  catch{setFailed('Trình duyệt chưa mở được bản đồ (WebGL). Bật tăng tốc phần cứng hoặc đóng bớt tab đồ họa rồi tải lại trang.');onFail();return}
  const box=m.getCanvasContainer(),canvas=m.getCanvas();canvas.tabIndex=-1;canvas.setAttribute('aria-label','Bản đồ ảnh vệ tinh')
  // In 3D a plain drag turns the view around the house; Shift or the right button slides it.
  // A selected object is the exception: dragging it moves the object, not the view.
  let from:{x:number;y:number;bearing:number;pitch:number}|null=null,held=false,press:{x:number;y:number}|null=null,frame=0
  const at=(e:{clientX:number;clientY:number})=>{const r=box.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top] as const}
  const down=(e:MouseEvent)=>{press=null;if(!orbitRef.current||e.button!==0||m.getPitch()<=TILT_3D)return;press={x:e.clientX,y:e.clientY}
   if(grab.current?.down(...at(e))){held=true;canvas.style.cursor='grabbing';e.stopImmediatePropagation();e.preventDefault();return}
   if(e.shiftKey||e.ctrlKey)return
   e.stopImmediatePropagation();from={x:e.clientX,y:e.clientY,bearing:m.getBearing(),pitch:m.getPitch()}}
  const move=(e:MouseEvent)=>{if(held){grab.current?.move(...at(e));return}
   if(from){m.jumpTo({bearing:from.bearing+(e.clientX-from.x)*.35,pitch:Math.max(TILT_3D+2,Math.min(78,from.pitch-(e.clientY-from.y)*.3))});return}
   if(e.buttons||frame||!grab.current||!box.contains(e.target as Node))return
   frame=requestAnimationFrame(()=>{frame=0;canvas.style.cursor=grab.current?.hover(...at(e))??''})}
  const up=(e:MouseEvent)=>{const still=press&&Math.hypot(e.clientX-press.x,e.clientY-press.y)<4;press=null;from=null
   if(held){held=false;canvas.style.cursor='';grab.current?.up()}
   if(still)grab.current?.click(...at(e))}
  const touch=(e:TouchEvent)=>{if(e.touches.length!==1||!orbitRef.current||m.getPitch()<=TILT_3D){if(held){held=false;grab.current?.up()}return}
   if(grab.current?.down(...at(e.touches[0]))){held=true;e.stopImmediatePropagation();e.preventDefault()}}
  const slide=(e:TouchEvent)=>{if(!held)return;e.stopImmediatePropagation();e.preventDefault();grab.current?.move(...at(e.touches[0]))}
  const lift=(e:TouchEvent)=>{if(!held)return;held=false;e.stopImmediatePropagation();grab.current?.up()}
  box.addEventListener('mousedown',down,true);window.addEventListener('mousemove',move);window.addEventListener('mouseup',up)
  box.addEventListener('touchstart',touch,{capture:true,passive:false});box.addEventListener('touchmove',slide,{capture:true,passive:false});box.addEventListener('touchend',lift,true);box.addEventListener('touchcancel',lift,true)
  // Seen from space, the side of the earth in the dark is really in the dark; it clears up on the way down.
  const night=document.createElement('canvas'),paint=()=>nightCanvas(night,new Date())
  const dusk=()=>{if(m.getSource('night'))return;paint();m.addSource('night',{type:'canvas',canvas:night,animate:false,coordinates:[[-180,85.0511],[180,85.0511],[180,-85.0511],[-180,-85.0511]]} as never)
   m.addLayer({id:'night',type:'raster',source:'night',maxzoom:8,paint:{'raster-opacity':['interpolate',['linear'],['zoom'],3,.46,6.5,0],'raster-fade-duration':0}})}
  m.on('style.load',dusk)
  // Missing close-up tiles are normal (the wider picture stays); nothing to report.
  m.on('error',()=>{})
  setMap(m);onMap(m)
  return()=>{cancelAnimationFrame(frame);box.removeEventListener('mousedown',down,true);window.removeEventListener('mousemove',move);window.removeEventListener('mouseup',up);onMap(null);setMap(null);m.remove()}},[])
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
