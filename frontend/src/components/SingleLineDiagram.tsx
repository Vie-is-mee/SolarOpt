import {useMemo} from 'react'
import type {Electrical} from '../electricalTypes'
import {singleLine, type Shape} from '../singleLine'
import {toDxf} from '../dxf'

function DrawShape({shape:s}:{shape:Shape}){
 if(s.kind==='text')return <text x={s.x} y={s.y} fontSize={s.height} fill="currentColor" stroke="none">{s.text}</text>
 if(s.kind==='line')return <line x1={s.x1} y1={s.y1} x2={s.x2} y2={s.y2}/>
 if(s.kind==='rect')return <rect x={s.x} y={s.y} width={s.width} height={s.height}/>
 if(s.kind==='circle')return <circle cx={s.x} cy={s.y} r={s.radius}/>
 return <polyline points={[...s.points,...(s.closed?[s.points[0]]:[])].map(p=>`${p.x},${p.y}`).join(' ')}/>
}

export function SingleLineDiagram({electrical,project,address,print=false}:{electrical:Electrical;project:string;address?:string;print?:boolean}){
 const drawing=useMemo(()=>singleLine(electrical,{project,address,date:new Date().toLocaleDateString('vi-VN')}),[electrical,project,address])
 function download(){
  const name=(project.normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/đ/gi,'d').replace(/[^a-z0-9_-]+/gi,'-').replace(/^-+|-+$/g,'').slice(0,80)||'SolarOpt')
  drawing.pages.forEach((page,i)=>{const url=URL.createObjectURL(new Blob([toDxf(page,drawing.width,drawing.height)],{type:'application/dxf'})),link=document.createElement('a');link.href=url;link.download=`${name}-so-do-mot-soi-${i+1}.dxf`;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)})
 }
 return <section className="economics-detail"><h4 className="form-group-title">Sơ đồ một sợi</h4>
  {!print&&<div className="section-actions"><button type="button" className="button secondary small" onClick={download}>Tải bản vẽ DXF</button></div>}
  {drawing.pages.map((page,i)=><div className={print?undefined:'table-scroll'} style={print?{breakBefore:i?'page':undefined}:undefined} key={i}><svg role="img" aria-label={`Sơ đồ một sợi ${project}, trang ${i+1}/${drawing.pages.length}`} viewBox={`0 0 ${drawing.width} ${drawing.height}`} style={{display:'block',width:'100%',minWidth:print?undefined:840}} fill="none" stroke="currentColor" strokeWidth={.25} fontFamily="Arial, sans-serif">{page.map((s,j)=><DrawShape key={j} shape={s}/>)}</svg></div>)}
 </section>
}
