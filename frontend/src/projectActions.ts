import type {Design,PlacedPanel,Verification} from './studioTypes'
import type {RoofStrength} from './roofStrength'

export type ProjectStart={kind:'mau'}|{kind:'tep';file:File}|{kind:'anh';file:File}
export function startOnce(done:{current:boolean},start:ProjectStart|undefined,ready:boolean,actions:{mau:()=>void;tep:(f:File)=>void;anh:(f:File)=>void}){
 if(!start||!ready||done.current)return
 done.current=true
 if(start.kind==='mau')actions.mau()
 else actions[start.kind](start.file)
}

export function limitPanels(panels:PlacedPanel[],n:number,risk:RoofStrength['per_panel']){
 if(!Number.isFinite(n)||n>=panels.length)return panels
 const ratios=new Map(risk.map(p=>[p.id,p.ratio]))
 const sorted=[...panels].sort((a,b)=>(ratios.get(b.id)??0)-(ratios.get(a.id)??0)||a.annual_energy_kwh-b.annual_energy_kwh)
 const remove=new Set(sorted.slice(0,panels.length-Math.max(0,Math.floor(n))))
 return panels.filter(p=>!remove.has(p))
}

type PanelStep={design:Design;verification:Verification|null;edits:number}
export type PanelHistory={past:PanelStep[];future:PanelStep[]}

/** Only evaluated layouts can become undo/redo targets or be saved in a draft. */
export async function evaluatePanelEdit(before:PanelStep,panels:PlacedPanel[],history:PanelHistory,
 evaluate:(proposal:Design)=>Promise<{design:Design;verification:Verification}>,isCurrent:()=>boolean){
 const result=await evaluate({...before.design,panels})
 if(!isCurrent())return null
 if(result.design?.metrics?.panel_count!==panels.length||result.design.panels?.length!==panels.length||!Array.isArray(result.verification?.checks)){
  throw new Error('Máy chủ chưa trả đủ kết quả tính lại bố trí.')
 }
 return {...result,edits:before.edits+1,history:{past:[...history.past.slice(-59),before],future:[]}}
}
