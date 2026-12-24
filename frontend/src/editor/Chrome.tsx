// The editor's fixed furniture: menus, address search, sun strip, view controls, layer switches.
import {useEffect,useId,useRef,useState,type MutableRefObject,type ReactNode} from 'react'
import type {Point} from '../studioTypes'
import {Icon} from '../components/Icon'
import {solarPosition} from '../solarPosition'
import {directionName} from '../orientation'
import {parseLocation} from './geo'
import {mapApi,type MapConfig,type Place} from './mapImagery'
import {TILT_3D,tilt,useMapMoves,type BaseLayer,type GeoMap} from './MapStage'
import {LAYER_NAMES,type Layers} from './tools'
import {sunGradient,type SunMode,type SunPaint} from './sunPaint'
import {lngLatToFrame,type FrameRef} from './geo'
import {daylight,hourText,seasonDays,type Clock} from './liveSun'

/** Button with a panel under it; Esc, a click elsewhere or choosing an item closes it. */
export function Menu({icon,label,children,className='',title,text=false,side='left'}:{icon:string;label:string;children:(close:()=>void)=>ReactNode;className?:string;title?:string;text?:boolean;side?:'left'|'right'|'up'}){
 const [open,setOpen]=useState(false),box=useRef<HTMLDivElement>(null)
 useEffect(()=>{if(!open)return
  const away=(e:PointerEvent)=>{if(!box.current?.contains(e.target as Node))setOpen(false)},key=(e:KeyboardEvent)=>{if(e.key==='Escape'){e.stopImmediatePropagation();setOpen(false);box.current?.querySelector('button')?.focus()}}
  document.addEventListener('pointerdown',away);window.addEventListener('keydown',key,true);return()=>{document.removeEventListener('pointerdown',away);window.removeEventListener('keydown',key,true)}},[open])
 return <div className={'ed-menu '+className} ref={box}><button type="button" className={`ed-tool${text?' text':''}${open?' on':''}`} aria-expanded={open} aria-label={label} title={title||label} onClick={()=>setOpen(v=>!v)}><Icon name={icon} size={17}/>{text&&<span>{label}</span>}<i className="caret"/></button>{open&&<div className={'ed-pop '+side}>{children(()=>setOpen(false))}</div>}</div>
}
export const MenuItem=({icon,children,onClick,disabled,hint}:{icon?:string;children:ReactNode;onClick:()=>void;disabled?:boolean;hint?:string})=><button type="button" className="ed-item" disabled={disabled} onClick={onClick}>{icon&&<Icon name={icon} size={16}/>}<span>{children}</span>{hint&&<kbd>{hint}</kbd>}</button>

export type Found={latitude:number;longitude:number;label:string;exact:boolean}
export function SearchBox({near,onFound,autoFocus,big=false}:{near:{latitude:number;longitude:number}|null;onFound:(f:Found)=>void;autoFocus?:boolean;big?:boolean}){
 const [text,setText]=useState(''),[list,setList]=useState<Place[]>([]),[state,setState]=useState<'idle'|'busy'|'none'|'error'>('idle'),[error,setError]=useState(''),[at,setAt]=useState(-1),[open,setOpen]=useState(false)
 const id=useId(),input=useRef<HTMLInputElement>(null),spot=parseLocation(text),asked=useRef('')
 useEffect(()=>{setAt(-1);const q=text.trim();if(spot||q.length<3){setList([]);setState('idle');return}
  const stop=new AbortController(),t=setTimeout(async()=>{setState('busy');try{const r=await mapApi.search(q,near,stop.signal);asked.current=q;setList(r);setState(r.length?'idle':'none')}catch(e){if(!stop.signal.aborted){setList([]);setError(e instanceof Error?e.message:'');setState('error')}}},350)
  return()=>{clearTimeout(t);stop.abort()}},[text])
 const choose=(f:Found)=>{setOpen(false);input.current?.blur();setText(f.label);asked.current=f.label;onFound(f)}
 const place=(p:Place)=>choose({latitude:p.latitude,longitude:p.longitude,label:p.label,exact:p.exact})
 const typed=()=>spot&&choose({...spot,label:/^https?:/i.test(text)?`${spot.latitude.toFixed(6)}, ${spot.longitude.toFixed(6)}`:text.trim(),exact:true})
 return <div className={`ed-search${big?' big':''}`} onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget as Node))setOpen(false)}}>
  <Icon name="search" size={big?20:16}/>
  <input ref={input} value={text} autoFocus={autoFocus} placeholder="Địa chỉ, tọa độ hoặc link Google Maps" aria-label="Tìm căn nhà theo địa chỉ, tọa độ hoặc link Google Maps" role="combobox" aria-expanded={open} aria-controls={id} aria-autocomplete="list" onFocus={()=>setOpen(true)} onChange={e=>{setText(e.target.value);setOpen(true)}}
   onKeyDown={e=>{if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();setAt(v=>list.length?(v+(e.key==='ArrowDown'?1:-1)+list.length)%list.length:-1)}else if(e.key==='Enter'){e.preventDefault();if(spot)typed();else if(list.length)place(list[Math.max(0,at)])}else if(e.key==='Escape'){e.stopPropagation();setOpen(false);input.current?.blur()}}}/>
  {state==='busy'&&<span className="spinner"/>}{text&&state!=='busy'&&<button type="button" className="clear" aria-label="Xóa ô tìm kiếm" onClick={()=>{setText('');input.current?.focus()}}><Icon name="close" size={14}/></button>}
  {open&&(spot||list.length>0||state==='none'||state==='error')&&<div className="ed-results" id={id} role="listbox">
   {spot&&<button type="button" role="option" aria-selected onClick={typed}><Icon name="pin" size={16}/><span><strong>Đến {spot.latitude.toFixed(6)}, {spot.longitude.toFixed(6)}</strong><small>Tọa độ chính xác</small></span></button>}
   {list.map((p,i)=><button key={i} type="button" role="option" aria-selected={at===i} className={at===i?'on':''} onClick={()=>place(p)}><Icon name={p.exact?'home':'pin'} size={16}/><span><strong>{p.label}</strong><small>{p.detail}{p.exact?'':' · chỉ đến con đường hoặc khu vực'}</small></span></button>)}
   {state==='none'&&<p>Không thấy địa chỉ này. Dán tọa độ từ Google Maps (nhấp chuột phải vào ngôi nhà rồi chép dòng đầu tiên).</p>}{state==='error'&&<p role="alert">{error||'Chưa tìm được địa chỉ.'} Vẫn có thể dán tọa độ.</p>}</div>}
 </div>
}

export function LayersMenu({layers,onLayers,base,onBase,config,hasPhoto}:{layers:Layers;onLayers:(l:Layers)=>void;base:BaseLayer;onBase:(b:BaseLayer)=>void;config:MapConfig;hasPhoto:boolean}){
 return <Menu icon="layers" label="Lớp hiển thị">{()=><div className="ed-layers"><p>Nền</p><div className="ed-seg">{config.layers.map(l=><button key={l.id} type="button" className={base===l.id?'on':''} onClick={()=>onBase(l.id)}>{l.id==='street'?'Đường phố':l.id==='custom'?l.label:'Vệ tinh'}</button>)}<button type="button" className={base==='none'?'on':''} onClick={()=>onBase('none')}>Trống</button></div>
  <p>Lớp vẽ</p>{LAYER_NAMES.filter(([k])=>k!=='photo'||hasPhoto).map(([k,name])=><button key={k} type="button" role="switch" aria-checked={layers[k]} className={`ed-item${layers[k]?'':' off'}`} onClick={()=>onLayers({...layers,[k]:!layers[k]})}><Icon name={layers[k]?'eye':'eyeoff'} size={16}/><span>{name}</span></button>)}</div>}</Menu>
}

/** Bottom-right: compass, tilt, 2D/3D and zoom. */
export function ViewControls({map,onHome,onSun,sunUp,onSnapshot,heat,onHeat}:{map:GeoMap;heat:boolean;onHeat:(()=>void)|null;onHome:()=>void;onSun:()=>void;sunUp:boolean;onSnapshot:(()=>void)|null}){
 useMapMoves(map);const pitch=map.getPitch(),bearing=map.getBearing(),is3d=pitch>TILT_3D
 return <div className="ed-view" aria-label="Góc nhìn">
  {is3d&&<label className="ed-tilt" title="Độ nghiêng góc nhìn"><input type="range" min="6" max="78" value={Math.round(pitch)} aria-label="Độ nghiêng góc nhìn" onChange={e=>map.jumpTo({pitch:Number(e.target.value)})}/></label>}
  <div className="ed-view-col">
   {onHeat&&<button type="button" className={heat?'on':''} aria-pressed={heat} onClick={onHeat} title="Bức xạ trên mái, xem được cả 2D và 3D (X)" aria-label="Bức xạ trên mái"><Icon name="irradiance" size={18}/></button>}
   {is3d&&<button type="button" onClick={onSun} disabled={!sunUp} title="Nhìn theo tia nắng: phần không thấy được là phần đang bị che" aria-label="Nhìn từ mặt trời"><Icon name="sun" size={17}/></button>}
   {is3d&&onSnapshot&&<button type="button" onClick={onSnapshot} title="Tải ảnh phối cảnh" aria-label="Tải ảnh phối cảnh"><Icon name="download" size={16}/></button>}
   <button type="button" onClick={()=>map.easeTo({bearing:0,duration:400})} title={`Đang nhìn về ${directionName(bearing)}. Bấm để quay về hướng Bắc`} aria-label="Quay về hướng Bắc"><svg width="22" height="22" viewBox="0 0 24 24" style={{transform:`rotate(${-bearing}deg)`}} aria-hidden="true"><path d="M12 2 8 12h8L12 2Z" fill="#d2432f"/><path d="m12 22 4-10H8l4 10Z" fill="#8b9a92"/></svg></button>
   <button type="button" className="big" aria-pressed={is3d} onClick={()=>tilt(map,!is3d)} title={is3d?'Về mặt bằng để vẽ (2)':'Xem ngôi nhà trong không gian (3)'}>{is3d?'2D':'3D'}</button>
   <button type="button" onClick={onHome} title="Về ngôi nhà (H)" aria-label="Về ngôi nhà"><Icon name="home" size={16}/></button>
   <button type="button" onClick={()=>map.zoomIn({duration:200})} aria-label="Phóng to"><Icon name="plus" size={16}/></button><button type="button" onClick={()=>map.zoomOut({duration:200})} aria-label="Thu nhỏ"><Icon name="minus" size={16}/></button></div>
 </div>
}

/** Scale of the sunlight colours, with the value under the pointer. */
export function SunLegend({map,frame,paint,mode,onMode,waiting,night,probe,onClose}:{map:GeoMap;frame:FrameRef;paint:SunPaint|null;mode:SunMode;onMode:(m:SunMode)=>void;waiting:boolean;night:boolean;probe:MutableRefObject<((x:number,y:number)=>Point|null)|null>;onClose:()=>void}){
 const [value,setValue]=useState<number|null>(null),n=(v:number)=>Math.round(v).toLocaleString('vi-VN'),latest=useRef({frame,paint});latest.current={frame,paint}
 useEffect(()=>{let frameId=0;const look=(e:{point:{x:number;y:number};lngLat:{lng:number;lat:number}})=>{if(frameId)return;frameId=requestAnimationFrame(()=>{frameId=0;const {frame:f,paint:p}=latest.current,at=probe.current?probe.current(e.point.x,e.point.y):lngLatToFrame(f,[e.lngLat.lng,e.lngLat.lat]);setValue(at&&p?p.valueAt(at):null)})},out=()=>setValue(null)
  map.on('mousemove',look);map.on('mouseout',out);return()=>{cancelAnimationFrame(frameId);map.off('mousemove',look);map.off('mouseout',out)}},[map])
 return <section className="ed-legend" aria-label="Bức xạ trên mái"><header><strong>Bức xạ trên mái</strong><div className="ed-seg">{([['now','Lúc này'],['year','Cả năm']] as const).map(([id,name])=><button key={id} type="button" className={mode===id?'on':''} aria-pressed={mode===id} onClick={()=>onMode(id)}>{name}</button>)}</div><button type="button" className="ed-x" aria-label="Tắt bức xạ" onClick={onClose}><Icon name="close" size={14}/></button></header>
  {paint?<><div className="ramp" style={{background:sunGradient}}>{value!=null&&<i style={{left:`${Math.max(0,Math.min(100,(value-paint.low)/(paint.high-paint.low)*100))}%`}}/>}</div><div className="ends"><span>{n(paint.low)}</span><b>{value!=null?`${n(value)} ${paint.unit}`:paint.unit}</b><span>{n(paint.high)}</span></div></>
   :<p>{waiting?'Đang tính nắng từng giờ trong năm…':mode==='now'&&night?'Trời đang tối. Chọn Cả năm, hoặc kéo giờ ở thanh mặt trời.':'Chưa có số liệu nắng cho mái này.'}</p>}</section>
}

/** Live sun at the site; opening it lets the engineer look at another time without changing the design. */
export function SunStrip({latitude,longitude,now,preview,onPreview,irradiance,power,shadedPct,open,onOpen,children}:{latitude:number;longitude:number;now:Clock;preview:Clock|null;onPreview:(c:Clock|null)=>void;irradiance:number|null;power:{kw:number;pctOfPeak:number;shadedPct:number}|null;shadedPct:number|null;open:boolean;onOpen:(v:boolean)=>void;children?:ReactNode}){
 const shown=preview??now,sun=solarPosition(latitude,longitude,shown.date,shown.hour),{rise,set}=daylight(latitude,longitude,shown.date),up=sun.alt>-.833,[playing,setPlaying]=useState(false),n=(v:number,d=0)=>v.toLocaleString('vi-VN',{maximumFractionDigits:d})
 const latest=useRef(shown);latest.current=shown
 useEffect(()=>{if(!playing)return;const t=setInterval(()=>{const c=latest.current,h=c.hour+.25;onPreview({...c,hour:h>(set??18)?Math.ceil((rise??6)*4)/4:h})},700);return()=>clearInterval(t)},[playing,rise,set])
 useEffect(()=>{if(!open)setPlaying(false)},[open])
 return <div className={`ed-sun${open?' open':''}${preview?' preview':''}`}>
  {open&&<div className="ed-sun-panel"><header><strong>{preview?'Đang xem thử lúc khác':'Mặt trời lúc này'}</strong><button type="button" className="ed-x" aria-label="Thu gọn" onClick={()=>onOpen(false)}><Icon name="close" size={15}/></button></header>
   <dl><div><dt>Độ cao</dt><dd>{n(sun.alt,1)}°</dd></div><div><dt>Hướng</dt><dd>{directionName(Math.round(sun.az))}</dd></div><div><dt>Nắng trên mái</dt><dd>{up&&irradiance!=null?`${n(irradiance)} W/m²`:'—'}</dd></div><div><dt>Mái bị bóng</dt><dd>{up&&shadedPct!=null?`${n(shadedPct,1)}%`:'—'}</dd></div></dl>
   <div className="ed-sun-time"><button type="button" aria-label={playing?'Dừng':'Chạy cả ngày'} onClick={()=>setPlaying(v=>!v)}><Icon name={playing?'pause':'play'} size={14}/></button><input type="range" min={5} max={19} step={.25} value={Math.min(19,Math.max(5,shown.hour))} aria-label="Xem thử giờ khác" onChange={e=>{setPlaying(false);onPreview({date:shown.date,hour:Number(e.target.value)})}}/><output>{hourText(shown.hour)}</output></div>
   <div className="ed-seg">{seasonDays(Number(now.date.slice(0,4))).map(([name,d])=>{const date=d||now.date;return <button key={name} type="button" className={shown.date===date?'on':''} onClick={()=>onPreview({date,hour:shown.hour>5&&shown.hour<19?shown.hour:9})}>{name}</button>})}</div>
   {preview&&<button type="button" className="ed-btn full" onClick={()=>{setPlaying(false);onPreview(null)}}><Icon name="clock" size={15}/>Về thời gian thực</button>}
   <p className="ed-note">Giờ Việt Nam. Xem thử giờ khác không làm đổi sản lượng năm: số đó tính trên cả 12 tháng, đủ giờ sáng tối.</p>{children}</div>}
  <button type="button" className="ed-sun-chip" aria-expanded={open} onClick={()=>onOpen(!open)}><Icon name={up?'sun':'moon'} size={17}/><b>{hourText(shown.hour)}</b>{preview&&<em>xem thử</em>}
   {up?<><span>cao {n(sun.alt)}°</span>{irradiance!=null&&<span>{n(irradiance)} W/m²</span>}{power&&<span className="kw">{n(power.kw,2)} kW · {n(power.pctOfPeak)}% công suất</span>}</>:<span>{shown.hour<12?`trời tối, mặt trời mọc ${rise!=null?hourText(rise):'—'}`:`trời tối, mặt trời lặn ${set!=null?hourText(set):'—'}`}</span>}</button>
  {!up&&!open&&<button type="button" className="ed-sun-peek" onClick={()=>{onPreview({date:now.date,hour:9});onOpen(true)}}>Xem bóng lúc 9:00</button>}
 </div>
}

/** Wide panel over the right of the map for electrical, money and handover work. */
export function Sheet({title,onClose,children}:{title:string;onClose:()=>void;children:ReactNode}){
 const ref=useRef<HTMLElement>(null);useEffect(()=>{ref.current?.focus({preventScroll:true})},[title])
 return <section ref={ref} className="ed-sheet" tabIndex={-1} aria-label={title}><header><h2>{title}</h2><button type="button" className="ed-x" aria-label="Đóng" title="Về bản đồ (Esc)" onClick={onClose}><Icon name="close" size={18}/></button></header><div className="ed-sheet-body">{children}</div></section>
}
