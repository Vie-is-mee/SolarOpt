// Can this roof carry the panels? Shows the load before and after, and which measurement settles the doubt first.
import {useId,useState} from 'react'
import {roofStrengthFields,type Measured,type RoofMeasurements,type RoofStrength,type StrengthCheck,type StrengthField} from '../roofStrength'
import {Icon} from './Icon'

export type StrengthState={result:RoofStrength|null;busy:boolean;error:string;stale:boolean;measured:RoofMeasurements;setMeasured:(m:RoofMeasurements)=>void;panelMass:number|null;setPanelMass:(v:number|null)=>void;limitPanels:(n:number)=>void}
const n=(v:number,d=0)=>v.toLocaleString('vi-VN',{maximumFractionDigits:d})
const CHECKS:[keyof RoofStrength['utilisation'],string][]=[['bending_down','Xà gồ bị uốn'],['deflection_down','Xà gồ bị võng'],['bending_up','Gió nhấc mái lên'],['feet_pullout','Chân bắt bị nhổ']]
const VERDICT:Record<RoofStrength['verdict'],[string,string]>={enough:['ok','Đủ sức với số đã nhập'],near_limit:['near','Sát giới hạn'],needs_measure:['ask','Cần đo thêm'],too_weak:['bad','Quá sức mái'],unknown:['ask','Chưa đủ số để tính']}
export const strengthTone=(s:RoofStrength|null)=>s?VERDICT[s.verdict][0]:'ask'
export const strengthWord=(s:RoofStrength|null)=>s?VERDICT[s.verdict][1]:'Chưa kiểm tra'

/** Load on one member as a share of its limit: grey is there already, colour is what the panels add. */
function Load({name,check}:{name:string;check:StrengthCheck}){const top=Math.max(1.3,check.ratio*1.05),at=(v:number)=>`${Math.min(100,Math.max(0,v/top*100))}%`,tone=check.ratio>1?'bad':check.ratio>.8?'near':'ok',low=Math.min(check.now_ratio,check.ratio)
 return <div className={'st-load '+tone}><div><span>{name}</span><b>{n(check.ratio*100)}%</b></div><p className="bar" role="img" aria-label={`${name}: hiện tại ${n(check.now_ratio*100)}%, có pin ${n(check.ratio*100)}% giới hạn`}><i style={{width:at(low)}}/><i className="add" style={{left:at(low),width:at(Math.max(0,check.ratio-low))}}/><em style={{left:at(1)}}/></p><small>{check.added>.005?`Trước khi lắp ${n(check.now_ratio*100)}%`:'Pin không làm tăng'}</small></div>
}
function Entry({f,value,onChange,note}:{f:StrengthField;value:unknown;onChange:(v:unknown)=>void;note?:string}){const id=useId(),[text,setText]=useState(value==null?'':String(value)),[bad,setBad]=useState('')
 const [seen,setSeen]=useState(value);if(seen!==value){setSeen(value);setText(value==null?'':String(value));setBad('')}
 function commit(){const t=text.trim().replace(',','.');if(!t){setBad('');if(value!=null)onChange(null);return}const v=Number(t);if(!Number.isFinite(v)||f.min!=null&&v<f.min||f.max!=null&&v>f.max){setBad(`Nhập từ ${n(f.min??0,2)} đến ${n(f.max??0,2)} ${f.unit||''}`);return}setBad('');if(v!==value)onChange(v)}
 return <div className="st-field"><label htmlFor={id}>{f.label}</label>{f.options?<select id={id} value={value==null?'':String(value)} onChange={e=>{const v=e.target.value;onChange(v===''?null:v==='true'?true:v==='false'?false:v)}}><option value="">Chưa đo</option>{Object.entries(f.options).map(([k,name])=><option key={k} value={k}>{name}</option>)}</select>
  :<span className={'unit'+(bad?' bad':'')}><input id={id} inputMode="decimal" placeholder="Chưa đo" value={text} aria-invalid={!!bad} onChange={e=>setText(e.target.value)} onBlur={commit} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur()}}/>{f.unit&&f.unit!=='năm'&&<i>{f.unit}</i>}</span>}{bad?<small role="alert">{bad}</small>:note&&<small>{note}</small>}</div>
}

export function StrengthPanel({value:s,panels}:{value:StrengthState;panels:number}){
 const r=s.result,type=s.measured.roof_type||'unknown',set=(k:StrengthField['field'],v:unknown)=>k==='panel_mass_kg'?s.setPanelMass(v as number|null):s.setMeasured({...s.measured,[k]:v as never}),get=(k:StrengthField['field'])=>k==='panel_mass_kg'?s.panelMass:s.measured[k as keyof Measured]
 const kind=roofStrengthFields[0],shown=roofStrengthFields.slice(1).filter(f=>f.roofTypes.includes(type)&&(!f.shapes||!s.measured.purlin_shape||f.shapes.includes(s.measured.purlin_shape))),first=type==='unknown'?[]:(r?.measure_next||[]).filter(m=>get(m.field)==null&&shown.some(f=>f.field===m.field)).slice(0,3),filled=shown.filter(f=>get(f.field)!=null).length
 return <div className="st">
  <Entry f={kind} value={s.measured.roof_type??null} onChange={v=>set('roof_type',v)}/>
  {s.error&&<p className="st-error" role="alert">{s.error}</p>}
  {!r&&!s.error&&<p className="ed-note">{s.busy?'Đang tính…':panels?'Chọn loại mái để bắt đầu.':'Nhập trước được. Kết quả hiện ra khi đã xếp tấm pin, vì tải tính theo từng tấm.'}</p>}
  {r&&<section className={'st-verdict '+strengthTone(r)+(s.stale||s.busy?' old':'')} aria-live="polite"><b>{strengthWord(r)}</b><p>{r.headline}</p>{r.ratio_low!=null&&r.ratio_high!=null&&r.ratio_high-r.ratio_low>.05&&<small>Tùy số chưa đo, tải nằm trong khoảng {n(r.ratio_low*100)}% đến {n(r.ratio_high*100)}% sức chịu.</small>}</section>}
  {r&&CHECKS.some(([k])=>r.utilisation[k])&&<section className="st-loads">{CHECKS.map(([k,name])=>{const c=r.utilisation[k];return c&&<Load key={k} name={name} check={c}/>})}<p className="st-key"><i/>Đang có <i className="add"/>Pin thêm vào <em/>Giới hạn</p></section>}
  {r?.max_panels!=null&&panels>0&&r.max_panels<panels&&<div className="st-fix"><p>Mái này chịu được khoảng <b>{r.max_panels} tấm</b>, bản vẽ đang có {panels}.</p><button type="button" className="ed-btn" onClick={()=>s.limitPanels(r.max_panels!)}>Bớt còn {r.max_panels} tấm</button></div>}
  {first.length>0&&<section><h4>Đo cái này trước</h4>{first.map(m=>{const f=shown.find(v=>v.field===m.field)!;return <Entry key={m.field} f={f} value={get(m.field)} onChange={v=>set(m.field,v)} note={m.how}/>})}</section>}
  {!!r?.suggestions.length&&<section><h4>Cách làm nhẹ tải</h4><ul>{r.suggestions.map(v=><li key={v.text}><span>{v.text}</span><b>{n(v.ratio*100)}%</b></li>)}</ul></section>}
  {!!r?.warning_signs.length&&<section className="st-signs"><h4>Dấu hiệu phải xem tận nơi</h4>{r.warning_signs.map(v=><p key={v}><Icon name="alert" size={14}/>{v}</p>)}</section>}
  {type!=='unknown'&&<details className="ed-more"><summary>Tất cả số đo <span className="ed-count">{filled}/{shown.length}</span></summary><div className="st-all">{shown.map(f=><Entry key={f.field} f={f} value={get(f.field)} onChange={v=>set(f.field,v)}/>)}</div></details>}
  {r&&<details className="ed-more"><summary>Giả định và nguồn</summary><ul className="st-src">{[...r.assumptions,...r.sources].map(v=><li key={v}>{v}</li>)}</ul></details>}
  <p className="ed-note">Kiểm tra sơ bộ để biết nên đo gì và có nên lắp tiếp không. Trước khi thi công vẫn cần kỹ sư kết cấu xem tại chỗ.</p>
 </div>
}
