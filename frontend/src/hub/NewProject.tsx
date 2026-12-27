import {useEffect,useRef,useState,type FormEvent} from 'react'
import {DEFAULT_CONFIG,DEFAULT_PANEL} from '../defaults'
import {Icon} from '../components/Icon'
import {SearchBox,type Found} from '../editor/SearchBox'
import type {StoredDraft} from '../projectStore'
import Still from './Still'

export type FirstStep={kind:'mau'}|{kind:'tep';file:File}|{kind:'anh';file:File}
export type Start={name:string;place:string;draft:StoredDraft;first?:FirstStep}
const OTHER:['ban-do'|FirstStep['kind'],string,string,string][]=[['ban-do','pin','Tự tìm trên bản đồ','Phóng từ quả địa cầu tới đúng mái nhà'],['anh','upload','Từ ảnh drone hoặc bản vẽ','JPG, PNG, WebP; cần một cạnh đo thật'],['tep','file','Từ tệp dự án đã lưu','Tệp .json xuất từ SolarOpt'],['mau','roof','Xem thử dự án mẫu','Nhà văn hóa ở TP. Hồ Chí Minh']]

export default function NewProject({place,onStart}:{place:string;onStart:(s:Start)=>Promise<void>}){
 const [found,setFound]=useState<Found|null>(null),[name,setName]=useState(''),[named,setNamed]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState(''),nameBox=useRef<HTMLInputElement>(null),photo=useRef<HTMLInputElement>(null),file=useRef<HTMLInputElement>(null)
 useEffect(()=>{if(found&&!named)setName((/^[-\d.,\s]+$/.test(found.label)?'Nhà tại '+found.label:found.label).slice(0,80))},[found])
 async function start(first?:FirstStep,bare=false){if(busy)return;setBusy(true);setError('')
  const at=found&&!bare&&first?.kind!=='mau'&&first?.kind!=='tep'?found:null,title=(name.trim()||(first?.kind==='mau'?'Dự án mẫu':'Dự án mới')).slice(0,80)
  const config={...DEFAULT_CONFIG,project_name:title,...(at?{latitude:Math.round(at.latitude*1e7)/1e7,longitude:Math.round(at.longitude*1e7)/1e7}:{})}
  try{await onStart({name:title,place:at?.label??'',first,draft:{config,panel:{...DEFAULT_PANEL},obstacles:[],sample:false}})}catch(e){setError((e as Error).message);setBusy(false)}}
 const submit=(e:FormEvent)=>{e.preventDefault();if(found)void start()}
 return <div className="hb-new"><form onSubmit={submit}>
   <h1>Dự án mới</h1><p className="hb-sub">Tìm đúng căn nhà, phần còn lại làm trên bản vẽ.</p>
   <div className="hb-field"><span>Căn nhà ở đâu</span><SearchBox near={null} initial={place} autoFocus onFound={f=>{setFound(f);nameBox.current?.focus()}}/><small>Địa chỉ, tọa độ, hoặc đường dẫn Google Maps</small></div>
   <label className="hb-field"><span>Tên dự án</span><input ref={nameBox} value={name} maxLength={80} placeholder="Ví dụ: Nhà chị Hoa, Quận 7" onChange={e=>{setName(e.target.value);setNamed(!!e.target.value.trim())}}/></label>
   {error&&<p role="alert" className="hb-bad">{error}</p>}
   <button className="hb-btn main big" disabled={!found||busy}>{busy?'Đang tạo…':'Mở bản vẽ'}</button>
   <div className="hb-other"><h2>Không có địa chỉ?</h2>{OTHER.map(([id,icon,title,text])=><button key={id} type="button" disabled={busy} onClick={()=>id==='ban-do'?void start(undefined,true):id==='mau'?void start({kind:'mau'}):(id==='anh'?photo:file).current?.click()}><Icon name={icon} size={18}/><span><b>{title}</b><small>{text}</small></span></button>)}
    <input ref={photo} type="file" hidden accept="image/jpeg,image/png,image/webp,application/pdf" onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)void start({kind:'anh',file:f})}}/><input ref={file} type="file" hidden accept="application/json,.json" onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)void start({kind:'tep',file:f})}}/></div></form>
  <figure className={found?'on':''}>{found?<><Still key={found.latitude+','+found.longitude} latitude={found.latitude} longitude={found.longitude} side={90} ratio={1} label={`Ảnh vệ tinh tại ${found.label}`}/><i aria-hidden="true"/><figcaption>{found.exact?'Vị trí chính xác':'Mới tới con đường hoặc khu vực. Chỉnh đúng nhà ở bước sau.'} · Ảnh © Esri, Maxar</figcaption></>
   :<svg viewBox="0 0 400 400" aria-hidden="true"><path d="M96 150 238 96l66 132-142 62z"/>{[[96,150],[238,96],[304,228],[162,290]].map(([x,y])=><rect key={x} x={x-6} y={y-6} width="12" height="12"/>)}</svg>}</figure></div>
}
