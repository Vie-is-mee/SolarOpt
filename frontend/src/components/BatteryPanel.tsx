import {batteryFields} from '../battery'
import {compareBatteries,type Economics} from '../economics'
import {consumptionOf} from '../loadProfiles'
import type {Design} from '../studioTypes'
import {vnd} from '../format'
import {MoneyInput} from './MoneyInput'

const num=(v:number,d=1)=>v.toLocaleString('vi-VN',{maximumFractionDigits:d})
export function BatteryPanel({value,onChange,design,latitude,print=false}:{value:Economics;onChange?:(v:Economics)=>void;design:Design;latitude:number;print?:boolean}){
 if(print&&!(value.battery_kwh&&value.battery_kwh>0))return null
 const site={profile:design.month_hour_kwh,latitude},c=consumptionOf(value,latitude)
 const hasOutput=!!(site.profile?.length===288&&site.profile.every(v=>Number.isFinite(v)&&v>=0)&&design.metrics.annual_energy_kwh>0),ready=hasOutput&&!!c
 const comparison=ready?compareBatteries(value,design.metrics.estimated_cost_vnd,design.metrics.annual_energy_kwh,design.metrics.peak_power_kwp,site):null
 const best=comparison?.best,priced=value.battery_price_kwh!=null&&Number.isFinite(value.battery_price_kwh)&&value.battery_price_kwh>=0&&value.battery_price_kwh<=1e9
 const content=<>
  {!print&&<>
   <p className="muted-note">Độ sâu xả 90%, hiệu suất vòng 90%, dự trữ mất điện 10% phần dung lượng được xả, công suất bằng nửa dung lượng, thay sau 12 năm và suy giảm 2%/năm là giả định có thể sửa. Giá pin gồm lắp đặt và VAT, chưa có giá tham khảo.</p>
   <div className="field-grid three">{batteryFields.map(([key,label,unit,lo,hi,fallback])=>key==='battery_price_kwh'?<MoneyInput key={key} label={label} value={value[key]??null} unit={unit} onChange={v=>onChange?.({...value,[key]:v})}/>:<label key={key} className="field"><span>{label}</span><div className="input-wrap"><input aria-label={label} type="number" min={key==='battery_power_kw'?0.001:lo} max={hi} step={key==='battery_life_years'?1:'any'} value={value[key]??''} placeholder={fallback!=null?'Giả định: '+fallback:key==='battery_power_kw'?(value.battery_kwh?'Giả định: '+num(value.battery_kwh/2):'Bằng nửa dung lượng'):'Không có'} onChange={e=>onChange?.({...value,[key]:e.target.value===''?null:Number(e.target.value)})}/><small>{unit}</small></div></label>)}</div>
  </>}
  {!ready?<p className="muted-note">Chưa tính được pin: {!hasOutput?'thiếu sản lượng theo giờ của phương án bố trí':''}{!hasOutput&&!c?' và ':''}{!c?'thiếu điện tiêu thụ hoặc hóa đơn của khách hàng':''}.</p>:<>
   <div className="table-scroll"><table className="data-table"><caption>So sánh riêng phần pin với phương án không pin</caption><thead><tr><th className="num">Pin (kWh)</th><th className="num">Điện pin cấp/năm (kWh)</th>{priced&&<><th className="num">Vốn pin</th><th className="num">Lợi ích thêm năm 1</th><th className="num">Hoàn vốn pin</th><th className="num">NPV pin</th></>}</tr></thead><tbody>{comparison!.rows.map(row=><tr key={row.kwh}><td className="num">{num(row.kwh)}</td><td className="num">{num(row.deliveredKwh,0)}</td>{priced&&<><td className="num">{row.capex==null?'—':vnd(row.capex)}</td><td className="num">{row.firstYearGain==null?'—':vnd(row.firstYearGain)}</td><td className="num">{row.payback==null?'Chưa hoàn vốn':num(row.payback)+' năm'}</td><td className="num">{row.npv==null?'—':vnd(row.npv)}</td></>}</tr>)}</tbody></table></div>
   <p className="muted-note">{!priced?'Nhập giá pin để biết có hoàn vốn không.':best?'Theo số liệu này, mức '+num(best.kwh)+' kWh có lợi nhất: thêm khoảng '+vnd(best.firstYearGain??0)+' mỗi năm, hoàn vốn riêng phần pin sau '+(best.payback==null?'hơn '+value.years:num(best.payback))+' năm.':'Chưa đáng lắp pin chỉ để giảm tiền điện; nên lắp khi khách cần điện lúc mất điện.'}</p>
  </>}
 </>
 return print?<>{content}</>:<details className="economics-detail"><summary>Pin lưu trữ</summary>{content}</details>
}
