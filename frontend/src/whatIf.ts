// "Nếu mà": changes to the roof itself (move a tank, take down a dead heater…) that make the system pay more.
// Mirrors backend/app/services/whatif/models.py and whatif_api.py. The server computes every number.
import type {Config,Obstacle} from './studioTypes'
import type {Economics} from './economics'
import type {Customer} from './advisorTypes'
import {daytimeShare,nearestProfile} from './loadProfiles'
import {vnd} from './format'

export type ChangeKind='move_obstacle'|'remove_obstacle'|'lower_obstacle'|'panels_on_top'|'mounting'|'budget'|'load_shift'
export type Change={kind:ChangeKind;obstacle_id?:string|null;new_height_m?:number|null;mounting?:'flush'|'tilted_rack'|null;budget_vnd?:number|null;shift_kwh_year?:number|null}
export type Idea={id:string;title:string;changes:Change[];evidence:string;who:string;cost_low_vnd:number;cost_high_vnd:number;doubt:string}
export type Outcome={panel_count:number;peak_power_kwp:number;annual_energy_kwh:number;shading_loss_pct:number;investment_vnd:number;annual_saving_vnd:number;payback_years:number|null;npv_vnd:number}
export type Tested={idea_id:string;status:'ok'|'no_gain'|'rejected'|'not_run';reason:string;outcome:Outcome|null;delta_panels:number;delta_energy_kwh:number;delta_saving_vnd:number;delta_npv_vnd:number;net_low_vnd:number;net_high_vnd:number;moved_to:Record<string,[number,number]>}
export type Report={mode:'llm'|'rules';model:string;base:Outcome;ideas:Idea[];tested:Tested[];picks:{idea_id:string;pitch:string;refs:string[]}[];questions:string[];calls:number;notice:string;elapsed_ms:number}
export type JobStatus='queued'|'thinking'|'computing'|'choosing'|'done'|'failed'|'cancelled'
export type Job={id:string;status:JobStatus;ideas_done:number;ideas_total:number;elapsed_s:number;error:string;report:Report|null}
export type Finding={idea:Idea;tested:Tested;pitch:string}

export const running=(j:Job|null|undefined)=>!!j&&(j.status==='queued'||j.status==='thinking'||j.status==='computing'||j.status==='choosing')

/** Picks joined with their numbers; the rest keeps the server's order of worth. */
export function findings(r:Report):{picks:Finding[];rest:Finding[]}{
 const all=r.tested.flatMap(tested=>{const idea=r.ideas.find(i=>i.id===tested.idea_id);return idea?[{idea,tested,pitch:r.picks.find(p=>p.idea_id===idea.id)?.pitch??''}]:[]})
 const chosen=new Set(r.picks.map(p=>p.idea_id))
 return {picks:r.picks.flatMap(p=>all.filter(f=>f.idea.id===p.idea_id)),rest:all.filter(f=>!chosen.has(f.idea.id)).sort((a,b)=>b.tested.net_low_vnd-a.tested.net_low_vnd)}
}

const keyOf=(c:Change)=>c.obstacle_id?'o:'+c.obstacle_id:c.kind
/** Two ideas that touch the same object or the same setting cannot both be drawn. */
export const clash=(a:Idea,b:Idea)=>a.id!==b.id&&a.changes.some(x=>b.changes.some(y=>keyOf(x)===keyOf(y)))

export const span=(low:number,high:number)=>{const a=vnd(low).replace(/ /g,'\u00a0'),b=vnd(high).replace(/ /g,'\u00a0');return a===b?a:`${a} đến ${b}`}
export const signed=(v:number)=>(v>0?'+':v<0?'−':'')+Math.abs(Math.round(v)).toLocaleString('vi-VN')

/** What the customer pays and when they use power: the advisor's answers first, then the finance sheet. */
export function customerFor(c:Customer,e:Economics):Customer{
 const own=c.monthly_kwh!=null||c.monthly_bill_vnd!=null,trade=own?c.tariff==='business':e.customer_type==='business'||e.customer_type==='industrial'
 return {...c,tariff:trade?'business':'residential',monthly_kwh:own?c.monthly_kwh:e.monthly_use_kwh??null,monthly_bill_vnd:own?c.monthly_bill_vnd:e.monthly_bill_vnd??null,
  business_price_vnd_kwh:c.business_price_vnd_kwh??(trade&&!own&&e.customer_type==='industrial'?1966:null),
  daytime_share_pct:c.daytime_share_pct??(e.load_profile?Math.round(daytimeShare(e.load_profile)*10)/10:null),
  capex_million_per_kwp:c.capex_million_per_kwp??(e.cost_mode==='per_kwp'?e.capex_million_per_kwp??null:null)}
}

/** Site work the drawing now takes for granted; kept with the project until the engineer ticks it off. */
export const worksOf=(chosen:Finding[])=>chosen.filter(f=>f.idea.changes.some(c=>c.obstacle_id||c.kind==='load_shift'))
 .map(({idea})=>idea.title+(idea.cost_high_vnd>0?`, ước tính ${span(idea.cost_low_vnd,idea.cost_high_vnd)}`:''))

/** Draws the chosen ideas into the project. The layout is then computed again by the usual button path. */
export function applyIdeas(config:Config,obstacles:Obstacle[],economics:Economics,customer:Customer,chosen:Finding[],panelPrice:number){
 let next={...config},objects=obstacles,money=economics
 for(const {idea,tested} of chosen)for(const c of idea.changes){
  if(c.kind==='mounting'&&c.mounting)next={...next,mounting:c.mounting}
  else if(c.kind==='remove_obstacle')objects=objects.filter(o=>o.id!==c.obstacle_id)
  else if(c.kind==='load_shift'&&c.shift_kwh_year){
   const year=(money.monthly_use_kwh??customer.monthly_kwh??0)*12,kind=customer.tariff==='business'?'business':'residential'
   if(year&&customer.daytime_share_pct!=null)money={...money,load_profile:nearestProfile(money.customer_type??kind,Math.min(100,customer.daytime_share_pct+c.shift_kwh_year/year*100))}
  }else if(c.obstacle_id)objects=objects.map(o=>{
   if(o.id!==c.obstacle_id)return o
   if(c.kind==='move_obstacle'){const at=tested.moved_to[o.id];return at?{...o,x:at[0],y:at[1],position_assumed:false}:o}
   if(c.kind==='lower_obstacle'&&c.new_height_m!=null)return {...o,height_m:c.new_height_m,height_assumed:false,clear_height_m:Math.min(o.clear_height_m??0,c.new_height_m)}
   if(c.kind==='panels_on_top')return {...o,top_installable:true}
   return o
  })
 }
 // Room for the largest layout among the chosen ideas; several ideas together may use more.
 const panels=Math.max(...chosen.map(f=>f.tested.outcome?.panel_count??0))+(chosen.length>1?chosen.reduce((s,f)=>s+Math.max(0,f.tested.delta_panels),0):0)
 return {config:{...next,budget_vnd:Math.max(next.budget_vnd,panels*panelPrice)},obstacles:objects,economics:money}
}
