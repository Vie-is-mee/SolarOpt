import {useEffect,useMemo,useState} from 'react'
import type {Economics} from '../economics'
import type {Config,Design} from '../studioTypes'
import type {SiteSurvey} from '../siteSurvey'
import type {Electrical} from '../electricalTypes'
import type {RoofStrength} from '../roofStrength'
import {adderAmount,applyLaborAdders,readLaborPreferences,suggestAdders,writeLaborPreferences,type AdderSelection,type LaborThresholds} from '../laborAdders'
import {grouped} from '../format'

type Props={value:Economics;onChange:(v:Economics)=>void;config:Config;design:Design;survey:SiteSurvey|null;electrical:Electrical|null;strength?:RoofStrength|null}
const storage=()=>{try{return window.localStorage}catch{return null}}
export function LaborAdders({value,onChange,config,design,survey,electrical,strength}:Props){
 const [preferences,setPreferences]=useState(()=>readLaborPreferences(storage())),[edits,setEdits]=useState<Record<string,Partial<AdderSelection>>>({}),[messages,setMessages]=useState<string[]>([])
 const suggestions=useMemo(()=>suggestAdders(config,design,survey,electrical,preferences.thresholds,strength),[config,design,survey,electrical,preferences.thresholds,strength])
 const selections=suggestions.map(s=>({...s,selected:s.applies==='yes',unitPrice:preferences.prices[s.id]??null,...edits[s.id]})),perKwp=value.cost_mode==='per_kwp'
 const pending=selections.filter(s=>s.selected&&s.unitPrice==null).length,total=selections.filter(s=>s.selected).reduce((sum,s)=>sum+(adderAmount(s.quantity,s.unitPrice)??0),0)
 useEffect(()=>{writeLaborPreferences(preferences,storage())},[preferences])
 function edit(id:string,patch:Partial<AdderSelection>){setEdits(old=>({...old,[id]:{...old[id],...patch}}));setMessages([])}
 function price(id:string,n:number|null){if(n!==null&&adderAmount(1,n)===null){setMessages(['Đơn giá không hợp lệ: nhập số hữu hạn từ 0 đến 1.000 tỷ đồng.']);return}setPreferences(old=>({...old,prices:{...old.prices,[id]:n}}));edit(id,{unitPrice:n})}
 function quantity(id:string,raw:string){const n=raw===''?null:Number(raw);if(n!==null&&adderAmount(n,1)===null){setMessages(['Khối lượng không hợp lệ: nhập số hữu hạn từ 0 đến 1.000 tỷ.']);return}edit(id,{quantity:n})}
 function threshold(key:keyof LaborThresholds,raw:string){const n=Number(raw),max=key==='steepRoofDeg'?90:1e9;if(raw===''||!Number.isFinite(n)||n<0||n>max){setMessages(['Ngưỡng không hợp lệ: độ dốc từ 0 đến 90°, chiều dài từ 0 đến 1 tỷ mét.']);return}setPreferences(old=>({...old,thresholds:{...old.thresholds,[key]:n}}));setMessages([])}
 function apply(){const result=applyLaborAdders(value,selections);setMessages(result.errors);if(!result.errors.length)onChange(result.value)}
 return <details className="econ-inputs"><summary>Phụ phí thi công</summary>
  <p className="muted-note">Ngưỡng dưới đây là giả định có thể sửa của đơn vị lắp đặt. Đơn giá để trống đến khi có báo giá; chỉ đơn giá và ngưỡng được nhớ trên máy này.</p>
  <div className="field-grid three">
   <label className="field"><span>Ngưỡng mái dốc (°)</span><input aria-label="Ngưỡng mái dốc" type="number" min="0" max="90" value={preferences.thresholds.steepRoofDeg} onChange={e=>threshold('steepRoofDeg',e.target.value)}/></label>
   <label className="field"><span>Ngưỡng đường dây DC dài (m/chuỗi)</span><input aria-label="Ngưỡng đường dây DC dài" type="number" min="0" max="1000000000" value={preferences.thresholds.longDcRunM} onChange={e=>threshold('longDcRunM',e.target.value)}/></label>
  </div>
  {/* Stacked, not a table: the side panel is too narrow for five columns and hid the names. */}
  {selections.map(s=>{const amount=adderAmount(s.quantity,s.unitPrice);return <div key={s.id} role="group" aria-label={s.name} style={{display:'grid',gap:8,padding:'12px 0',borderTop:'1px solid var(--line,#d9ddd6)'}}>
    <label className="check-line"><input type="checkbox" aria-label={'Chọn '+s.name} checked={s.selected} onChange={e=>edit(s.id,{selected:e.target.checked})}/><span style={{minWidth:0}}><b>{s.name}</b></span></label>
    <p className="muted-note" style={{margin:0}}>{s.applies==='maybe'&&!s.reason.startsWith('Cần')?'Cần xác nhận: ':''}{s.reason}</p>
    <div style={{display:'grid',gridTemplateColumns:'repeat(auto-fit,minmax(130px,1fr))',gap:8}}>
     <label className="field"><span>Khối lượng ({s.unit})</span><input aria-label={'Khối lượng '+s.name} type="number" min="0" max="1000000000000" step="any" value={s.quantity??''} placeholder="Chưa xác nhận" onChange={e=>quantity(s.id,e.target.value)}/></label>
     <label className="field"><span>Đơn giá (đ/{s.unit})</span><input aria-label={'Đơn giá '+s.name} type="number" min="0" max="1000000000000" step="any" value={s.unitPrice??''} placeholder="Chưa nhập" onChange={e=>price(s.id,e.target.value===''?null:Number(e.target.value))}/></label>
    </div>
    {s.selected&&<div style={{display:'flex',justifyContent:'space-between',gap:8}}><span>Thành tiền</span><b>{amount==null?'Chưa đủ số liệu':grouped(amount)+' đ'}</b></div>}
   </div>})}
  <div style={{display:'flex',justifyContent:'space-between',gap:8,padding:'12px 0',borderTop:'1px solid var(--line,#d9ddd6)'}}><b>Tổng phụ phí đã chọn có đủ số liệu</b><b style={{whiteSpace:'nowrap'}}>{grouped(total)} đ</b></div>
  {pending>0&&<p className="muted-note">Còn {pending} phụ phí đã chọn chưa nhập đơn giá.</p>}
  {perKwp&&<p className="muted-note">Giá trọn gói theo kWp đã gồm nhân công; chuyển sang dự toán chi tiết để thêm phụ phí.</p>}
  {messages.length>0&&<p className="muted-note" role="alert">{messages.join(' ')}</p>}
  <button type="button" className="button secondary small" disabled={perKwp} onClick={apply}>Đưa vào dự toán</button>
 </details>
}
