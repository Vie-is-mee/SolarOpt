import type {RobustAuditResult} from './studioTypes'

/** Canonical fingerprint matching App.tsx inputKey so stale robust audits can never render. */
export function robustAuditKey(config:unknown,obstacles:unknown,panel:unknown):string{
  return JSON.stringify({config,obstacles,panel})
}

export function isAuditCurrent(runKey:string|null|undefined,currentKey:string):boolean{
  return Boolean(runKey)&&runKey===currentKey
}

export function formatRatePct(rate:number):string{
  if(typeof rate!=='number'||!Number.isFinite(rate))return '—'
  const pct=Math.max(0,Math.min(1,rate))*100
  return `${pct.toLocaleString('vi-VN',{maximumFractionDigits:1})}%`
}

export function formatSignedPp(deltaRate:number):string{
  if(typeof deltaRate!=='number'||!Number.isFinite(deltaRate))return '—'
  const pp=Math.round(deltaRate*1000)/10
  if(Math.abs(pp)<0.05)return '0 đpt'
  return `${pp>0?'+':''}${pp.toLocaleString('vi-VN',{maximumFractionDigits:1})} đpt`
}

export function formatSignedNumber(value:number,unit=''):string{
  if(typeof value!=='number'||!Number.isFinite(value))return '—'
  const rounded=Math.round(value*10)/10
  if(Math.abs(rounded)<0.05)return unit?`0 ${unit}`:'0'
  const prefix=rounded>0?'+':''
  const formatted=rounded.toLocaleString('vi-VN',{maximumFractionDigits:1})
  return unit?`${prefix}${formatted} ${unit}`:`${prefix}${formatted}`
}

export function solverStatusLabel(rawStatus:string):string{
  switch(rawStatus){
    case 'OPTIMAL':return 'Tối ưu trên đồ thị'
    case 'FEASIBLE':return 'Khả thi (giới hạn thời gian)'
    case 'INFEASIBLE':return 'Không khả thi cứng'
    case 'MODEL_INVALID':return 'Mô hình không hợp lệ'
    default:return rawStatus||'Không rõ'
  }
}

export function worstCaseFeasibilityNote(nominalRate:number,robustRate:number,deltaKwh:number):string{
  if(nominalRate<1&&robustRate>=1)return 'R0 vi phạm cứng ở một số kịch bản; R2 khả thi cứng 100%'
  if(nominalRate<1&&robustRate<1)return 'Cả R0 và R2 đều có kịch bản vi phạm cứng'
  return formatSignedNumber(deltaKwh,'kWh/năm')
}

export type RobustAuditSummary={
  designDeltaRate:number
  heldoutDeltaRate:number
  panelDelta:number
  designWorstDeltaKwh:number
  heldoutWorstDeltaKwh:number
  canApplyRobustLayout:boolean
  needsEngineerReview:boolean
  highestCriticality:'CRITICAL'|'HIGH'|'MEDIUM'|null
  statusTone:'red'|'amber'|'green'
}

export function summarizeRobustDelta(audit:RobustAuditResult):RobustAuditSummary{
  const nom=audit.nominal
  const rob=audit.robust_maxmin
  const designDeltaRate=rob.design_hard_feasible_rate-nom.design_hard_feasible_rate
  const heldoutDeltaRate=rob.heldout_hard_feasible_rate-nom.heldout_hard_feasible_rate
  const panelDelta=rob.panel_count-nom.panel_count
  const designWorstDeltaKwh=rob.design_worst_case_kwh-nom.design_worst_case_kwh
  const heldoutWorstDeltaKwh=rob.heldout_worst_case_kwh-nom.heldout_worst_case_kwh
  const canApplyRobustLayout=rob.panel_count>0&&Array.isArray(audit.robust_panels)&&audit.robust_panels.length>0
  const needsEngineerReview=audit.review_gate==='ASK_ENGINEER'

  let highestCriticality:'CRITICAL'|'HIGH'|'MEDIUM'|null=null
  const questions=Array.isArray(audit.ranked_questions)?audit.ranked_questions:[]
  if(questions.some(q=>q.criticality==='CRITICAL'))highestCriticality='CRITICAL'
  else if(questions.some(q=>q.criticality==='HIGH'))highestCriticality='HIGH'
  else if(questions.some(q=>q.criticality==='MEDIUM'))highestCriticality='MEDIUM'

  let statusTone:'red'|'amber'|'green'='green'
  if(highestCriticality==='CRITICAL'||!canApplyRobustLayout||rob.heldout_hard_feasible_rate<0.7){
    statusTone='red'
  }else if(needsEngineerReview||rob.heldout_hard_feasible_rate<1.0){
    statusTone='amber'
  }

  return {
    designDeltaRate,
    heldoutDeltaRate,
    panelDelta,
    designWorstDeltaKwh,
    heldoutWorstDeltaKwh,
    canApplyRobustLayout,
    needsEngineerReview,
    highestCriticality,
    statusTone,
  }
}
