import {useEffect,useRef,useState} from 'react'
import {PRESETS} from '../assets'
import type {RoofFitKind,RoofFitOptions} from './readPlace'
// Review panel for region detection results before anything is committed to the drawing.
import {Icon} from '../components/Icon'
import {ringDims,looseFoldEnds,type Finding,type FindingKind} from './detect'

export type FindingsPanelProps={
 findings:Finding[]
 busy?:boolean
 onToggle:(id:string)=>void
 onToggleGroup:(kinds:FindingKind[],picked:boolean)=>void
 onAccept:()=>void
 onDrop:()=>void
 onRescan?:()=>void
 /** Which outline shows its corners on the map. */
 editing?:string|null
 onEdit?:(id:string|null)=>void
 onExtend?:(add:boolean)=>void
 onSquare?:()=>void
 onFit?:(options:RoofFitOptions,label:string,keepFolds?:boolean)=>void
 onDrawFold?:()=>void
 drawingFold?:boolean
 addingObject?:boolean
 onAddObject?:()=>void
 onObjectKind?:(id:string,kind:string)=>void
 onObjectHeight?:(id:string,raw:string)=>boolean
 onDeleteObject?:(id:string)=>void
}

const GROUPS:{id:string;title:string;icon:string;kinds:FindingKind[]}[]=[
 {id:'roof',title:'Mái',icon:'roof',kinds:['roof','face']},
 {id:'object',title:'Vật trên mái',icon:'cube',kinds:['object']},
 {id:'tree',title:'Cây',icon:'tree',kinds:['tree']},
 {id:'house',title:'Nhà xung quanh',icon:'building',kinds:['house']},
]

const num=(v:number)=>v.toLocaleString('vi-VN',{maximumFractionDigits:1})
/** Weak sides that nobody has moved yet. */
const weak=(f:Finding)=>(f.unsure??[]).filter(([a,b])=>f.ring.some((p,i)=>{const q=f.ring[(i+1)%f.ring.length],same=(u:number[],v:number[])=>Math.hypot(u[0]-v[0],u[1]-v[1])<3e-7;return same(p,a)&&same(q,b)||same(p,b)&&same(q,a)})).length
const trust=(score:number)=>score>=.7?'rõ':score>=.45?'vừa':'mờ'

function sizeText(f:Finding):string{
 if(f.kind==='tree'){const d=f.diameter_m??Math.max(ringDims(f.ring).width_m,ringDims(f.ring).height_m);return `tán ${num(d)} m`}
 const {width_m,height_m,area_m2}=ringDims(f.ring)
 if(f.kind==='object')return `${num(width_m)} × ${num(height_m)} m`
 if(f.kind==='face'&&f.tilt_deg)return `${num(area_m2)} m² · dốc ${num(f.tilt_deg)}°`
 return `${num(area_m2)} m²`
}

export function FindingsPanel({findings,busy=false,onToggle,onToggleGroup,onAccept,onDrop,onRescan,editing,onEdit,onExtend,onSquare,onFit,onDrawFold,drawingFold=false,onObjectKind,onObjectHeight,onDeleteObject,addingObject=false,onAddObject}:FindingsPanelProps){
 const [changing,setChanging]=useState(false),[picked,setKind]=useState<RoofFitKind>('gable'),[order,setOrder]=useState<string[]>([]),[tilt,setTilt]=useState('20'),[ridge,setRidge]=useState(0),[count,setCount]=useState(4)
 const addObjectButton=onAddObject&&<button type="button" className="ed-btn" disabled={busy} aria-pressed={addingObject} onClick={onAddObject}>{addingObject?'Hủy thêm vật':'Thêm vật sót'}</button>
 const validTilt=tilt.trim()!==''&&Number.isFinite(Number(tilt))&&Number(tilt)>=0&&Number(tilt)<=60
 const pickedCount=findings.filter(f=>f.picked).length
 const shape=findings.find(f=>f.roof_kind)
 const roof=findings.find(f=>f.kind==='roof'),loose=roof?looseFoldEnds(roof.ring,roof.fit_lines??[]).length:0
 // Pitch and direction change the shape that is on the map now, not the one picked last.
 const kind=ROOF_KINDS.find(k=>k.id===shape?.roof_kind?.id)?.id??picked,ends=roof?.fit_options?.params?.ends??'hip'
 // Folds drawn on a flat roof make it a hand-shaped one, no longer flat.
 const handFlat=kind==='flat'&&(shape?.face_count??1)>1
 return <section className="ed-panel-box" aria-label="Kết quả nhận diện">
  <header><Icon name="sparkles" size={17}/><strong>Kết quả nhận diện</strong><span className="ed-count">{pickedCount}/{findings.length}</span><button type="button" className="ed-x" aria-label="Bỏ kết quả nhận diện" onClick={onDrop}><Icon name="close" size={15}/></button></header>
  {addingObject&&<p className="ed-note" role="status">Bấm vào vật trên bản đồ. Escape để hủy.</p>}
  {findings.length===0?<>
   <div style={{display:'grid',gap:6}}><strong>Vật trên mái (0)</strong>{addObjectButton}</div>
   <p className="ed-note">Không thấy gì? Khoanh nhỏ lại quanh đúng mái.</p>
   <footer>{onRescan&&<button type="button" className="ed-btn primary" disabled={busy} onClick={onRescan}><Icon name="crop" size={15}/>Khoanh lại</button>}<button type="button" className="ed-btn" disabled={busy} onClick={onDrop}>Bỏ hết</button></footer>
  </>:<>
   {shape?.roof_kind&&<p className="ed-note">Đọc được: {shape.roof_kind.label.charAt(0).toLocaleLowerCase('vi-VN')+shape.roof_kind.label.slice(1)}, {shape.face_count||1} mặt. {onFit&&<button type="button" className="text-button" onClick={()=>{setOrder([shape.roof_kind!.id,...(shape.roof_kind!.alternatives??[])]);setChanging(!changing)}}>Đổi dạng mái</button>}</p>}
   {shape?.roof_kind&&!shape.roof_kind.sure&&<p className="ed-note">Chưa chắc dạng mái, hãy đối chiếu ảnh</p>}
   {changing&&onFit&&<div style={{display:'grid',gap:8}}><div style={{display:'flex',flexWrap:'wrap',gap:4}}>{[...ROOF_KINDS].sort((a,b)=>{return (order.includes(a.id)?order.indexOf(a.id):99)-(order.includes(b.id)?order.indexOf(b.id):99)}).map(k=><button type="button" className="ed-btn" key={k.id} title={k.label} aria-label={k.label} aria-pressed={kind===k.id&&!handFlat} disabled={busy||!validTilt} style={{padding:4,borderRadius:0,...(kind===k.id&&!handFlat?{outline:'2px solid currentColor',outlineOffset:-2}:{})}} onClick={()=>{setKind(k.id);onFit({kind:k.id,tilt_deg:Number(tilt),ridge_deg:ridge,params:{count,...(k.id==='l_or_t'?{ends}:{})}},k.label)}}><svg width="42" height="30" viewBox="0 0 42 30" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true"><path d={k.path}/></svg></button>)}</div>{kind==='l_or_t'&&<div role="group" aria-label="Đầu mái chữ L hoặc T" style={{display:'flex',gap:4}}>{([{id:'hip',label:'Đầu bốn dốc'},{id:'gable',label:'Đầu hồi'}] as const).map(end=><button type="button" className="ed-btn" key={end.id} aria-pressed={ends===end.id} disabled={busy||!validTilt} onClick={()=>onFit({kind,tilt_deg:Number(tilt),ridge_deg:ridge,params:{count,ends:end.id}},ROOF_KINDS.find(k=>k.id===kind)!.label)}>{end.label}</button>)}</div>}<label className="field"><span>Độ dốc (giả định có thể sửa)</span><input aria-label="Độ dốc mái" type="number" min="0" max="60" value={tilt} onChange={e=>{const raw=e.target.value,v=Number(raw);setTilt(raw);if(raw.trim()!==''&&Number.isFinite(v)&&v>=0&&v<=60)onFit({kind,tilt_deg:v,ridge_deg:ridge,params:{count,...(kind==='l_or_t'?{ends}:{})}},ROOF_KINDS.find(k=>k.id===kind)!.label,true)}}/></label><button type="button" className="ed-btn" disabled={busy||!validTilt} onClick={()=>{const v=(ridge+90)%360;setRidge(v);onFit({kind,tilt_deg:Number(tilt),ridge_deg:v,params:{count,...(kind==='l_or_t'?{ends}:{})}},ROOF_KINDS.find(k=>k.id===kind)!.label)}}>Xoay nóc 90°</button>{(kind==='vault'||kind==='sawtooth')&&<label className="field"><span>{kind==='vault'?'Số dải':'Số nhịp'}</span><input disabled={busy||!validTilt} type="number" min="2" max="24" value={count} onChange={e=>{const v=Number(e.target.value);setCount(v);if(Number.isInteger(v)&&v>=2&&v<=24)onFit({kind,tilt_deg:Number(tilt),ridge_deg:ridge,params:{count:v}},ROOF_KINDS.find(k=>k.id===kind)!.label)}}/></label>}<p className="ed-note">Độ dốc cần đo tại hiện trường. Ctrl Z để hoàn tác.</p></div>}
   <p className="ed-note">Bấm vật trên bản đồ để sửa, đánh dấu mục muốn dùng. Chiều cao đọc từ ảnh là ước tính; số bạn nhập được giữ nguyên.</p>
   {onDrawFold&&findings.some(f=>f.kind==='roof')&&<div style={{display:'grid',gap:6}}><strong>Nếp mái</strong><p className="ed-note" role="status">{drawingFold?'Chọn điểm đầu, rồi điểm cuối trên bản đồ. Dùng phím mũi tên và Enter cũng được. Escape để hủy.':'Kéo đầu nếp để chỉnh; dùng Tab và phím mũi tên cũng được. Bấm đúp hoặc Delete để xóa. Ctrl Z để hoàn tác.'}</p><button type="button" className="ed-btn" disabled={busy} aria-pressed={drawingFold} onClick={onDrawFold}>{drawingFold?'Hủy vẽ nếp mái':'Thêm nếp mái'}</button></div>}
   {(!!loose||roof?.fit_incomplete)&&<p className="ed-note" role="status">{loose?'Còn đầu nếp chưa nối. ':roof?.fit_incomplete+' '}Bản đồ đang giữ các mặt mái hợp lệ gần nhất. “Đưa vào bản vẽ” sẽ dùng các mặt này.</p>}
   {GROUPS.map(g=>{
    const items=findings.filter(f=>g.kinds.includes(f.kind))
    if(!items.length&&g.id!=='object')return null
    const allPicked=items.every(f=>f.picked)
    return <div key={g.id} style={{display:'grid',gap:6}}>
     <div style={{display:'flex',alignItems:'center',justifyContent:'space-between',gap:8}}>
      <strong style={{display:'inline-flex',alignItems:'center',gap:6,fontSize:12.5}}><Icon name={g.icon} size={14}/>{g.title} ({items.length})</strong>
      <button type="button" className="text-button" onClick={()=>onToggleGroup(g.kinds,!allPicked)}>{allPicked?'Bỏ nhóm':'Chọn cả nhóm'}</button>
     </div>
     {g.id==='object'&&addObjectButton}
     {items.map(f=>{const outline=f.kind==='roof'||f.kind==='house',object=f.kind==='object',open=(outline||object)&&editing===f.id;return <div key={f.id} className="fd-item"><label className="check-line">
      <input type="checkbox" checked={f.picked} onChange={()=>onToggle(f.id)}/>
      <span style={{display:'grid',minWidth:0,flex:1}}>
       <strong style={{fontSize:12.5,fontWeight:600}}>{f.label}</strong>
       <small style={{fontSize:11.5,color:'var(--ed-ink-2)'}}>{sizeText(f)} · {trust(f.score)} · {f.height_m!=null?`cao ${num(f.height_m)} m${f.height_from==='user'?' (bạn nhập)':' (ước tính)'}`:'chưa biết chiều cao'}</small>
      </span>
     </label>
     {(outline||object)&&!open&&onEdit&&<button type="button" className="text-button" disabled={busy} onClick={()=>onEdit(f.id)}>{object?'Sửa':'Sửa viền'}</button>}
     {open&&object&&<ObjectEdit finding={f} busy={busy} onKind={onObjectKind} onHeight={onObjectHeight} onDelete={onDeleteObject}/>}
      {open&&outline&&<div className="fd-edit">{!!weak(f)&&<p className="weak"><i/>{weak(f)} cạnh nét đứt đỏ khó thấy trên ảnh, xem trước. Các cạnh khác cũng nên nhìn qua.</p>}
      <p>Kéo đỉnh để khớp mái, hoặc dùng Tab và phím mũi tên. Chấm giữa cạnh: Enter để thêm đỉnh; Delete để xóa đỉnh.</p>
      {(onExtend||onSquare)&&<div>{onSquare&&<button type="button" className="ed-btn" disabled={busy} onClick={onSquare}>Nắn vuông góc</button>}{onExtend&&<><button type="button" className="ed-btn" disabled={busy} onClick={()=>onExtend(true)}>Thêm phần thiếu</button><button type="button" className="ed-btn" disabled={busy} onClick={()=>onExtend(false)}>Bớt phần thừa</button></>}</div>}</div>}
     </div>})}
    </div>
   })}
   <footer>
    <button type="button" className="ed-btn primary" disabled={busy||pickedCount===0} onClick={onAccept}>Đưa {pickedCount} mục vào bản vẽ</button>
    <button type="button" className="ed-btn" disabled={busy} onClick={onDrop}>Bỏ hết</button>
   </footer>
  </>}
 </section>
}

const ROOF_KINDS:{id:RoofFitKind;label:string;path:string}[]=[{id:'flat',label:'Mái bằng',path:'M3 8H39V24H3Z'},{id:'shed',label:'Mái một dốc',path:'M3 23V15L39 6V23Z'},{id:'gable',label:'Mái chữ A',path:'M3 23L21 6L39 23ZM21 6V23'},{id:'hip',label:'Mái bốn dốc',path:'M3 8H39V24H3ZM3 8L14 16H28L39 8M3 24L14 16M28 16L39 24'},{id:'l_or_t',label:'Mái chữ L hoặc T',path:'M3 5H19V15H39V25H3ZM10 5V20H39'},{id:'thai',label:'Mái Thái hai tầng',path:'M3 24L10 18L13 18L21 5L29 18H32L39 24Z'},{id:'sawtooth',label:'Mái răng cưa',path:'M3 24V9L15 24V9L27 24V9L39 24Z'},{id:'vault',label:'Mái vòm chia dải',path:'M3 24L7 15L13 8L21 5L29 8L35 15L39 24ZM13 8V24M21 5V24M29 8V24'},{id:'pyramid',label:'Mái chóp',path:'M3 8H39V24H3ZM3 8L21 16L39 8M3 24L21 16L39 24'}]

function ObjectEdit({finding:f,busy,onKind,onHeight,onDelete}:{finding:Finding;busy:boolean;onKind?:FindingsPanelProps['onObjectKind'];onHeight?:FindingsPanelProps['onObjectHeight'];onDelete?:FindingsPanelProps['onDeleteObject']}){
 const shown=String(f.height_m??'').replace('.',','),[height,setHeight]=useState(shown),box=useRef<HTMLDivElement>(null)
 // The list is long: bring the block the user just opened into view. Braces matter: newer browsers return a promise here.
 useEffect(()=>{box.current?.scrollIntoView({block:'nearest'})},[f.id])
 useEffect(()=>setHeight(shown),[f.id,shown])
 return <div className="fd-edit" ref={box}>{f.placeholder&&<p role="status">Đây là khung tạm 1 × 1 m theo hướng mái. Hãy chỉnh viền và nhập loại vật, chiều cao nếu biết.</p>}<p>Kéo thân vật để di chuyển, kéo đỉnh để đổi cỡ; giữ Shift để bẻ lệch một đỉnh. Tab và phím mũi tên để chỉnh đỉnh; Ctrl Z để hoàn tác.</p>
  <label className="field"><span>Loại vật</span><select aria-label="Loại vật trên mái" disabled={busy} value={f.kind_guess??''} onChange={e=>onKind?.(f.id,e.target.value)}><option value="">Chưa rõ loại vật</option>{PRESETS.filter(p=>p.group==='roof').map(p=><option key={p.kind} value={p.kind}>{p.label}</option>)}</select></label>
  <label className="field"><span>Chiều cao (m; để trống nếu chưa biết)</span><input aria-label="Chiều cao vật trên mái" inputMode="decimal" disabled={busy} value={height} onChange={e=>setHeight(e.target.value)} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur()}} onBlur={()=>{if(height!==shown&&onHeight?.(f.id,height)===false)setHeight(shown)}}/></label>
  <button type="button" className="ed-btn" disabled={busy} onClick={()=>onDelete?.(f.id)}>Xóa vật</button>
 </div>
}
