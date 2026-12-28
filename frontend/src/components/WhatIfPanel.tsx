import {useEffect,useState} from 'react'
import type {Customer} from '../advisorTypes'
import {footprint,outerRoof,pathOf} from '../editorGeometry'
import {studioApi as api} from '../services/studioApi'
import type {Config,Obstacle} from '../studioTypes'
import type {useWhatIf} from '../useWhatIf'
import {clash,findings,running,signed,span,type Finding,type Job,type Outcome} from '../whatIf'
import {vnd} from '../format'
import {Icon} from './Icon'
import {MoneyInput} from './MoneyInput'

const n=(v:number,d=0)=>v.toLocaleString('vi-VN',{maximumFractionDigits:d})
const STAGES=['Đọc mái và ghi chép','Tính thử từng ý','Chọn ý đáng làm']
const stageOf=(j:Job)=>j.status==='computing'?1:j.status==='choosing'?2:0
const clock=(s:number)=>`${Math.floor(s/60)}:${String(Math.floor(s%60)).padStart(2,'0')}`
const WHY:Record<Finding['tested']['status'],string>={ok:'',no_gain:'Không lợi thêm',rejected:'Không làm được trên mái này',not_run:'Chưa kịp tính'}

/** The roof from above with only what this idea touches in colour. */
function Plan({config,obstacles,finding}:{config:Config;obstacles:Obstacle[];finding:Finding}){
 const roof=outerRoof(config),on=obstacles.filter(o=>o.scope==='roof'||finding.idea.changes.some(c=>c.obstacle_id===o.id))
 const change=(id:string)=>finding.idea.changes.find(c=>c.obstacle_id===id),moved=(o:Obstacle)=>{const at=finding.tested.moved_to[o.id];return at?{...o,x:at[0],y:at[1]}:null}
 const all=[...roof,...on.filter(o=>change(o.id)).flatMap(footprint)],x0=Math.min(...all.map(p=>p.x)),x1=Math.max(...all.map(p=>p.x)),y0=Math.min(...all.map(p=>p.y)),y1=Math.max(...all.map(p=>p.y)),pad=Math.max(x1-x0,y1-y0)*.04
 const mid=(o:Obstacle)=>({x:o.x+o.width_m/2,y:o.y+o.depth_m/2})
 return <svg className="wi-plan" viewBox={`${x0-pad} ${-y1-pad} ${x1-x0+2*pad} ${y1-y0+2*pad}`} role="img" aria-label={`Mặt bằng mái: ${finding.idea.title}`}><g transform="scale(1,-1)">
  <path className="roof" fillRule="evenodd" d={[roof,...(config.roof_openings??[])].map(pathOf).join('')}/>
  {on.map(o=>{const c=change(o.id),to=moved(o),a=mid(o),b=to&&mid(to);return <g key={o.id}>
   <path className={c?.kind==='remove_obstacle'||to?'gone':c?'touched':'obj'} d={pathOf(footprint(o))}/>
   {to&&b&&<><path className="touched" d={pathOf(footprint(to))}/><line className="way" x1={a.x} y1={a.y} x2={b.x} y2={b.y}/></>}
  </g>})}</g></svg>
}

function Change({label,from,to,unit}:{label:string;from:number;to:number;unit:string}){return <div><dt>{label}</dt><dd><s>{n(from)}</s><i aria-hidden="true">→</i><b>{n(to)}</b> <small>{unit}</small></dd></div>}

function Card({f,base,config,obstacles,on,blocked,onToggle,years}:{f:Finding;base:Outcome;config:Config;obstacles:Obstacle[];on:boolean;blocked:string;onToggle:()=>void;years:number}){
 const o=f.tested.outcome,draws=f.idea.changes.some(c=>c.obstacle_id)
 return <article className={'wi-card'+(on?' on':'')}>
  <div className="wi-head">{draws&&<Plan config={config} obstacles={obstacles} finding={f}/>}<div><h4>{f.idea.title}</h4><p className="wi-net"><b>{span(f.tested.net_low_vnd,f.tested.net_high_vnd)}</b><small>lợi thêm trong {years} năm, đã trừ chi phí sửa và quy về tiền hôm nay</small></p></div></div>
  {o&&<dl className="wi-nums">{f.tested.delta_panels!==0&&<Change label="Số tấm" from={base.panel_count} to={o.panel_count} unit="tấm"/>}{Math.abs(f.tested.delta_energy_kwh)>=1&&<Change label="Điện mỗi năm" from={base.annual_energy_kwh} to={o.annual_energy_kwh} unit="kWh"/>}<div><dt>Bớt tiền điện</dt><dd><b>{f.tested.delta_saving_vnd<0?'−':'+'}{vnd(Math.abs(f.tested.delta_saving_vnd))}</b> <small>mỗi năm</small></dd></div><div><dt>Chi phí sửa</dt><dd><b>{f.idea.cost_high_vnd?span(f.idea.cost_low_vnd,f.idea.cost_high_vnd):'Không tốn'}</b></dd></div></dl>}
  <dl className="wi-why"><dt>Căn cứ</dt><dd>{f.idea.evidence}</dd>{f.idea.who&&<><dt>Ai làm</dt><dd>{f.idea.who}</dd></>}{f.idea.doubt&&<><dt>Cần kiểm tra</dt><dd>{f.idea.doubt}</dd></>}</dl>
  <label className="check-line"><input type="checkbox" checked={on} disabled={!!blocked} onChange={onToggle}/><span>{blocked||'Đưa vào bản vẽ'}</span></label>
 </article>
}

export function WhatIfPanel({state,config,obstacles,customer,years=25,inputKey,confirmed,disabled,onCustomer,onStart,onApply,onConfirm}:{state:ReturnType<typeof useWhatIf>;config:Config;obstacles:Obstacle[];customer:Customer;years?:number;inputKey:string;confirmed:boolean;disabled:boolean;onCustomer:(p:Partial<Customer>)=>void;onStart:()=>void;onApply:(chosen:Finding[])=>void;onConfirm:()=>void}){
 const [status,setStatus]=useState<{llm:boolean;left_today:number;signed_in:boolean}|null>(null),[chosen,setChosen]=useState<string[]>([]),[tick,setTick]=useState(0)
 const {job}=state,busy=running(job),report=job?.status==='done'?job.report:null,old=!!report&&state.key!==inputKey
 useEffect(()=>{let on=true;api.whatIfStatus().then(s=>{if(on)setStatus(s)}).catch(()=>{});return()=>{on=false}},[job?.status])
 useEffect(()=>setChosen([]),[job?.id])
 // The server reports whole seconds every few seconds; count in between.
 useEffect(()=>{setTick(0);if(!busy)return;const t=setInterval(()=>setTick(v=>v+1),1000);return()=>clearInterval(t)},[busy,job?.elapsed_s])
 const split=report?findings(report):null,picked=split?.picks.filter(f=>chosen.includes(f.idea.id))??[]
 const bill=customer.monthly_kwh!=null||customer.monthly_bill_vnd!=null
 const ai=status?.llm&&status.signed_in&&status.left_today>0

 return <div className="wi">
  {!busy&&<section className="wi-ask">
   {!report&&<p className="wi-lead">Máy thử dời bồn nước, tháo đồ bỏ, tỉa cây, đổi giờ dùng điện, rồi chỉ ra việc nào đáng tiền nhất.</p>}
   <label className="field"><span>Ghi chép khi khảo sát</span><textarea rows={report?3:7} maxLength={20000} value={state.notes} onChange={e=>state.setNotes(e.target.value)} placeholder={'Viết như nói chuyện, càng cụ thể càng tốt. Ví dụ:\nMáy nước nóng hỏng từ Tết, chủ nhà chưa tháo. Bồn nước kê trên chân sắt, ống nối mềm. Cây xoài của mình, nhà bên không cho cắt cây me. Hay giặt sấy buổi tối.'}/></label>
   <div className="field-grid"><MoneyInput label="Tiền điện mỗi tháng" value={customer.monthly_bill_vnd} placeholder={customer.monthly_kwh!=null?`Đang dùng ${n(customer.monthly_kwh)} kWh`:undefined} onChange={v=>onCustomer({monthly_bill_vnd:v,monthly_kwh:v==null?customer.monthly_kwh:null})}/><MoneyInput label="Khách có tối đa" value={customer.budget_vnd} placeholder="Chưa biết" onChange={v=>onCustomer({budget_vnd:v})}/></div>
   {!confirmed?<div className="wi-gate"><span>Xác nhận mặt bằng trước để máy tính đúng mái.</span><button type="button" className="ed-btn" onClick={onConfirm}>Xác nhận mặt bằng</button></div>
    :<button type="button" className={'ed-btn full'+(report?'':' primary')} disabled={disabled||state.starting||!bill} onClick={onStart}>{state.starting?'Đang gửi…':report?'Thử lại với ghi chép này':'Tìm cách sửa mái'}</button>}
   {confirmed&&!bill&&<p className="ed-note">Nhập tiền điện để tính được lời lỗ.</p>}
   {status&&<p className="ed-note">{ai?`Ghi chép và số đo mái được gửi tới mô hình AI bên ngoài. Số điện thoại, email, số giấy tờ được che; đừng ghi tên hay địa chỉ khách. Còn ${status.left_today} lần hôm nay, mỗi lần khoảng 1 đến 10 phút.`:!status.llm?'Máy chủ chưa nối AI, nên máy dùng bộ quy tắc có sẵn và ít hiểu ghi chép hơn.':!status.signed_in?'Đăng nhập để AI đọc ghi chép. Hiện máy dùng bộ quy tắc có sẵn.':'Hết lượt AI hôm nay, máy dùng bộ quy tắc có sẵn. Lượt mới có lúc 23 giờ.'}</p>}
   {state.error&&<p className="st-error" role="alert">{state.error}</p>}
   {job?.status==='failed'&&<p className="st-error" role="alert">{job.error||'Chưa làm xong. Bấm chạy lại.'}</p>}
   {job?.status==='cancelled'&&<p className="ed-note" role="status">Đã dừng.</p>}
  </section>}

  {busy&&job&&<section className="wi-run" aria-live="polite">
   <ol>{STAGES.map((s,i)=>{const at=stageOf(job);return <li key={s} className={i<at?'done':i===at?'now':''} aria-current={i===at?'step':undefined}><i>{i<at?<Icon name="check" size={13}/>:i+1}</i><span>{job.status==='queued'&&i===0?'Chờ tới lượt':s}{i===1&&at===1&&job.ideas_total>0&&<small>{job.ideas_done}/{job.ideas_total} ý</small>}</span></li>})}</ol>
   {job.status==='computing'&&job.ideas_total>0&&<progress max={job.ideas_total} value={job.ideas_done} aria-label="Số ý đã tính"/>}
   <p className="ed-note"><b className="wi-time">{clock(job.elapsed_s+tick)}</b> Cứ làm việc khác, xong máy sẽ báo.</p>
   <button type="button" className="ed-btn" onClick={()=>void state.cancel()}>Dừng</button>
  </section>}

  {report&&split&&<>
   {old&&<p className="wi-old" role="status">Bản vẽ đã đổi sau lần thử này. Xem lại thì được, muốn đưa vào bản vẽ thì thử lại.</p>}
   {report.notice&&<p className="ed-note">{report.notice}</p>}
   {split.picks.length?<section className="wi-cards"><h3>{split.picks.length===1?'Một việc đáng làm':`${split.picks.length} việc đáng làm`}</h3>
     {split.picks.map(f=>{const other=picked.find(p=>clash(p.idea,f.idea));return <Card key={f.idea.id} f={f} base={report.base} config={config} obstacles={obstacles} years={years} on={chosen.includes(f.idea.id)} blocked={old?'Cần thử lại trên bản vẽ mới':other?`Trùng với “${other.idea.title}”`:''} onToggle={()=>setChosen(c=>c.includes(f.idea.id)?c.filter(v=>v!==f.idea.id):[...c,f.idea.id])}/>})}
     <button type="button" className="ed-btn primary full" disabled={!picked.length||old||disabled} onClick={()=>onApply(picked)}>{picked.length?`Đưa ${picked.length} việc vào bản vẽ và xếp lại pin`:'Chọn việc muốn đưa vào bản vẽ'}</button>
     {picked.length>1&&<p className="ed-note">Lợi ích của từng việc không cộng thẳng vào nhau. Số đúng có sau khi xếp lại.</p>}
    </section>
    :<section className="wi-none"><h3>Mái này không cần sửa gì</h3><p>Máy đã thử {report.tested.length} ý và không thấy việc nào đủ đáng tiền.</p></section>}
   {report.questions.length>0&&<section><h3>Hỏi khách trước khi làm</h3><ul className="wi-list">{report.questions.map(q=><li key={q}>{q}</li>)}</ul></section>}
   {split.rest.length>0&&<details className="ed-more"><summary>{split.rest.length} ý khác đã thử</summary><ul className="wi-rest">{split.rest.map(f=><li key={f.idea.id}><span>{f.idea.title}{f.tested.reason&&<small>{f.tested.reason}</small>}</span><b className={f.tested.status==='ok'&&f.tested.net_low_vnd>0?'':'no'}>{f.tested.status==='ok'?(f.tested.net_low_vnd<0?'−':'+')+vnd(Math.abs(f.tested.net_low_vnd)):WHY[f.tested.status]}</b></li>)}</ul></details>}
   <p className="ed-note">{report.mode==='llm'?'AI nêu ý, máy tính mọi con số.':'Bộ quy tắc nêu ý, máy tính mọi con số.'} Chi phí sửa là ước tính, hãy lấy báo giá thật. Bản hiện tại: {n(report.base.panel_count)} tấm, {signed(report.base.annual_energy_kwh).replace('+','')} kWh mỗi năm.</p>
  </>}
 </div>
}
