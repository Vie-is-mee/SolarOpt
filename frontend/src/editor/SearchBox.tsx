import {useEffect,useId,useRef,useState} from 'react'
import {Icon} from '../components/Icon'
import {parseLocation} from './geo'
import {mapApi,type Place} from './mapImagery'

export type Found={latitude:number;longitude:number;label:string;exact:boolean}
export function SearchBox({near,onFound,autoFocus,big=false,initial=''}:{initial?:string;near:{latitude:number;longitude:number}|null;onFound:(f:Found)=>void;autoFocus?:boolean;big?:boolean}){
 const [text,setText]=useState(initial),[list,setList]=useState<Place[]>([]),[state,setState]=useState<'idle'|'busy'|'none'|'error'>('idle'),[error,setError]=useState(''),[at,setAt]=useState(-1),[open,setOpen]=useState(!!initial)
 const id=useId(),input=useRef<HTMLInputElement>(null),spot=parseLocation(text),asked=useRef(''),
  outside=!spot&&/^\(?\s*-?\d+(\.\d+)?\s*[,;]\s*-?\d+(\.\d+)?\s*\)?$/.test(text.trim())
 useEffect(()=>{setAt(-1);const q=text.trim();if(spot||outside||q.length<3){setList([]);setState('idle');return}
  const stop=new AbortController(),t=setTimeout(async()=>{setState('busy');try{const r=await mapApi.search(q,near,stop.signal);asked.current=q;setList(r);setState(r.length?'idle':'none')}catch(e){if(!stop.signal.aborted){setList([]);setError(e instanceof Error?e.message:'');setState('error')}}},350)
  return()=>{clearTimeout(t);stop.abort()}},[text])
 const choose=(f:Found)=>{setOpen(false);input.current?.blur();setText(f.label);asked.current=f.label;onFound(f)}
 const place=(p:Place)=>choose({latitude:p.latitude,longitude:p.longitude,label:p.label,exact:p.exact})
 const typed=()=>spot&&choose({...spot,label:/^https?:/i.test(text)?`${spot.latitude.toFixed(6)}, ${spot.longitude.toFixed(6)}`:text.trim(),exact:true})
 return <div className={`ed-search${big?' big':''}`} onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node))setOpen(false)}}>
  <Icon name="search" size={big?20:16}/>
  <input ref={input} value={text} autoFocus={autoFocus} placeholder="Địa chỉ, tọa độ hoặc link Google Maps" aria-label="Tìm căn nhà theo địa chỉ, tọa độ hoặc link Google Maps" role="combobox" aria-expanded={open} aria-controls={id} aria-autocomplete="list" onFocus={()=>setOpen(true)} onChange={e=>{setText(e.target.value);setOpen(true)}}
   onKeyDown={e=>{if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();setAt(v=>list.length?(v+(e.key==='ArrowDown'?1:-1)+list.length)%list.length:-1)}else if(e.key==='Enter'){e.preventDefault();if(spot)typed();else if(list.length&&asked.current===text.trim())place(list[Math.max(0,at)])}else if(e.key==='Escape'){e.stopPropagation();setOpen(false);input.current?.blur()}}}/>
  {state==='busy'&&<span className="spinner"/>}{text&&state!=='busy'&&<button type="button" className="clear" aria-label="Xóa ô tìm kiếm" onClick={()=>{setText('');input.current?.focus()}}><Icon name="close" size={14}/></button>}
  {open&&(spot||outside||list.length>0||state==='none'||state==='error')&&<div className="ed-results" id={id} role="listbox">
   {spot&&<button type="button" role="option" aria-selected onClick={typed}><Icon name="pin" size={16}/><span><strong>Đến {spot.latitude.toFixed(6)}, {spot.longitude.toFixed(6)}</strong><small>Tọa độ chính xác</small></span></button>}
   {outside&&<p role="alert">Tọa độ không hợp lệ. Vĩ độ từ −89 đến 89, kinh độ từ −180 đến 180.</p>}
   {list.map((p,i)=><button key={i} type="button" role="option" aria-selected={at===i} className={at===i?'on':''} onClick={()=>place(p)}><Icon name={p.exact?'home':'pin'} size={16}/><span><strong>{p.label}</strong><small>{p.detail}{p.exact?'':' · chỉ đến con đường hoặc khu vực'}</small></span></button>)}
   {state==='none'&&<p>Không thấy địa chỉ này. Dán tọa độ từ Google Maps (nhấp chuột phải vào ngôi nhà rồi chép dòng đầu tiên).</p>}{state==='error'&&<p role="alert">{error||'Chưa tìm được địa chỉ.'} Vẫn có thể dán tọa độ.</p>}</div>}
 </div>
}
