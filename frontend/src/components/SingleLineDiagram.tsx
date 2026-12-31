import {useEffect,useMemo,useRef,useState} from 'react'
import type {Electrical} from '../electricalTypes'
import {singleLine, type Shape} from '../singleLine'
import {toDxf} from '../dxf'

function DrawShape({shape:s}:{shape:Shape}){
 if(s.kind==='text')return <text x={s.x} y={s.y} fontSize={s.height} fill="currentColor" stroke="none">{s.text}</text>
 if(s.kind==='line')return <line x1={s.x1} y1={s.y1} x2={s.x2} y2={s.y2}/>
 if(s.kind==='rect')return <rect x={s.x} y={s.y} width={s.width} height={s.height}/>
 if(s.kind==='circle')return <circle cx={s.x} cy={s.y} r={s.radius}/>
 return <polyline points={[...s.points,...(s.closed?[s.points[0]]:[])].map(p=>p.x+','+p.y).join(' ')}/>
}
export function SingleLineDiagram({electrical,project,address,print=false}:{electrical:Electrical;project:string;address?:string;print?:boolean}){
 const drawing=useMemo(()=>singleLine(electrical,{project,address,date:new Date().toLocaleDateString('vi-VN')}),[electrical,project,address])
 const [open,setOpen]=useState(false),[zoom,setZoom]=useState(1),trigger=useRef<HTMLButtonElement>(null),close=useRef<HTMLButtonElement>(null),dialog=useRef<HTMLElement>(null)
 useEffect(()=>{if(!open)return;const previous=document.activeElement as HTMLElement|null;close.current?.focus();const overflow=document.body.style.overflow;document.body.style.overflow='hidden'
  const key=(e:KeyboardEvent)=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();setOpen(false)}if(e.key==='Tab'){const controls=Array.from(dialog.current?.querySelectorAll<HTMLElement>('button,input,[tabindex="0"]')||[]),first=controls[0],last=controls.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus()}}}
  document.addEventListener('keydown',key,true);return()=>{document.body.style.overflow=overflow;document.removeEventListener('keydown',key,true);(trigger.current||previous)?.focus()}
 },[open])
 function download(){
  const name=(project.normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/đ/gi,'d').replace(/[^a-z0-9_-]+/gi,'-').replace(/^-+|-+$/g,'').slice(0,80)||'SolarOpt')
  drawing.pages.forEach((page,i)=>{const url=URL.createObjectURL(new Blob([toDxf(page,drawing.width,drawing.height)],{type:'application/dxf'})),link=document.createElement('a');link.href=url;link.download=name+'-so-do-mot-soi-'+(i+1)+'.dxf';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)})
 }
 const sheet=(page:Shape[],i:number,large=false)=><svg role="img" aria-label={'Sơ đồ một sợi '+project+', trang '+(i+1)+'/'+drawing.pages.length} viewBox={'0 0 '+drawing.width+' '+drawing.height} style={{display:'block',width:large?Math.ceil(drawing.width*12/2.5*zoom):'100%',maxWidth:large?'none':undefined,height:print?'297mm':undefined}} fill="none" stroke="currentColor" strokeWidth={.25} fontFamily="Arial, sans-serif">{page.map((s,j)=><DrawShape key={j} shape={s}/>)}</svg>
 return <section className="economics-detail"><h4 className="form-group-title">Sơ đồ một sợi</h4>
  {!print&&<div className="section-actions"><button ref={trigger} type="button" className="button secondary small" onClick={()=>{setZoom(1);setOpen(true)}}>Xem lớn</button><button type="button" className="button secondary small" onClick={download}>Tải bản vẽ DXF</button></div>}
  {drawing.pages.map((page,i)=><div style={print?{breakBefore:i?'page':undefined,width:'420mm'}:undefined} key={i}>{sheet(page,i)}</div>)}
  {open&&<div className="modal-backdrop" onClick={()=>setOpen(false)}><section ref={dialog} className="history-modal" role="dialog" aria-modal="true" aria-label="Xem lớn sơ đồ một sợi" style={{width:'96vw',maxWidth:'none',height:'92vh',display:'flex',flexDirection:'column'}} onClick={e=>e.stopPropagation()}><div className="card-heading"><h2>Sơ đồ một sợi</h2><button ref={close} type="button" className="button secondary" onClick={()=>setOpen(false)}>Đóng</button></div><div className="section-actions"><button type="button" className="button secondary small" disabled={zoom<=1} onClick={()=>setZoom(v=>Math.max(1,v-.25))}>Thu nhỏ</button><span aria-live="polite">{Math.round(zoom*100)}%</span><button type="button" className="button secondary small" disabled={zoom>=3} onClick={()=>setZoom(v=>Math.min(3,v+.25))}>Phóng to</button></div><p className="muted-note">Cuộn ngang và dọc để xem bản vẽ. Chữ cao ít nhất 12 px; bản in A3 và DXF dùng cùng hình học.</p><div className="table-scroll" tabIndex={0} aria-label="Vùng cuộn bản vẽ" style={{overflow:'auto',flex:1,minHeight:0}}>{drawing.pages.map((page,i)=><div key={i}>{sheet(page,i,true)}</div>)}</div></section></div>}
 </section>
}
