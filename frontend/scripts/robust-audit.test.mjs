import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import ts from 'typescript'

const source=readFileSync(new URL('../src/robustAudit.ts',import.meta.url),'utf8')
const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText
const {
  robustAuditKey,
  isAuditCurrent,
  formatRatePct,
  formatSignedPp,
  formatSignedNumber,
  solverStatusLabel,
  summarizeRobustDelta,
  worstCaseFeasibilityNote,
}=await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'))

function sampleAudit(overrides={}){
  return {
    scope:'DRAFT_RESEARCH_PRELIMINARY_SCREENING',
    n_candidates:42,
    n_conflict_edges:95,
    design_scenario_count:8,
    heldout_scenario_count:12,
    nominal:{
      arm_id:'R0_nominal',
      raw_status:'OPTIMAL',
      panel_count:16,
      nominal_energy_kwh:13500,
      price_of_robustness_pct:0,
      design_hard_feasible_rate:0.375,
      heldout_hard_feasible_rate:0.3333,
      design_worst_case_kwh:11200,
      heldout_worst_case_kwh:10900,
      solve_ms:18.4,
    },
    robust_maxmin:{
      arm_id:'R2_robust_maxmin',
      raw_status:'OPTIMAL',
      panel_count:10,
      nominal_energy_kwh:8600,
      price_of_robustness_pct:36.3,
      design_hard_feasible_rate:1.0,
      heldout_hard_feasible_rate:0.9167,
      design_worst_case_kwh:7400,
      heldout_worst_case_kwh:7350,
      solve_ms:24.9,
    },
    robust_panels:[
      {id:'p1',x:1,y:1,width_m:1.134,height_m:2.278,rotation_deg:0,annual_energy_kwh:860,shading_loss_pct:2.1,preserved:false,face_id:'base'},
    ],
    review_gate:'ASK_ENGINEER',
    review_triggers:['price_of_robustness_gt_15pct'],
    ranked_questions:[
      {
        question_id:'q1',
        criticality:'HIGH',
        trigger_code:'price_of_robustness_gt_15pct',
        scenario_witness_id:'d03_roof_shrink_2pct',
        metric_value:36.3,
        prompt:'Chi phí độ bền vượt 15%: xác minh lại sai số mép mái.',
      },
    ],
    caveats:['Sàng lọc sơ bộ'],
    ...overrides,
  }
}

test('robustAuditKey changes whenever config, obstacles, or panel mutate',()=>{
  const cfg={roof_width_m:12,roof_height_m:9,setback_m:0.35}
  const obs=[{id:'tank',height_m:1.2}]
  const pan={width_m:1.134,height_m:2.278}
  const k0=robustAuditKey(cfg,obs,pan)
  assert.equal(isAuditCurrent(k0,k0),true)
  assert.equal(isAuditCurrent(null,k0),false)
  assert.equal(isAuditCurrent(k0,robustAuditKey({...cfg,setback_m:0.5},obs,pan)),false)
  assert.equal(isAuditCurrent(k0,robustAuditKey(cfg,[{id:'tank',height_m:1.5}],pan)),false)
  assert.equal(isAuditCurrent(k0,robustAuditKey(cfg,obs,{...pan,width_m:1.2})),false)
})

test('summarizeRobustDelta computes held-out feasibility gain, apply guard, and amber tone for HIGH ASK_ENGINEER',()=>{
  const s=summarizeRobustDelta(sampleAudit())
  assert.ok(Math.abs(s.designDeltaRate-0.625)<1e-6)
  assert.ok(Math.abs(s.heldoutDeltaRate-0.5834)<1e-4)
  assert.equal(s.panelDelta,-6)
  assert.equal(s.canApplyRobustLayout,true)
  assert.equal(s.needsEngineerReview,true)
  assert.equal(s.highestCriticality,'HIGH')
  assert.equal(s.statusTone,'amber')
})

test('empty or zero-panel R2 disables applying layout and escalates tone to red',()=>{
  const base=sampleAudit()
  const empty=sampleAudit({
    robust_maxmin:{...base.robust_maxmin,raw_status:'INFEASIBLE',panel_count:0,heldout_hard_feasible_rate:0},
    robust_panels:[],
    review_gate:'ASK_ENGINEER',
    ranked_questions:[{
      question_id:'q_crit',
      criticality:'CRITICAL',
      trigger_code:'r2_infeasible',
      scenario_witness_id:'d07_setback_plus_15cm',
      metric_value:0,
      prompt:'Không có bố trí khả thi cứng.',
    }],
  })
  const s=summarizeRobustDelta(empty)
  assert.equal(s.canApplyRobustLayout,false)
  assert.equal(s.highestCriticality,'CRITICAL')
  assert.equal(s.statusTone,'red')
})

test('all-clear PROCEED_WITH_ADVISORY_CHECKS with 100% held-out feasibility yields green tone',()=>{
  const base=sampleAudit()
  const ok=sampleAudit({
    robust_maxmin:{...base.robust_maxmin,heldout_hard_feasible_rate:1.0},
    review_gate:'PROCEED_WITH_ADVISORY_CHECKS',
    review_triggers:[],
    ranked_questions:[],
  })
  const s=summarizeRobustDelta(ok)
  assert.equal(s.needsEngineerReview,false)
  assert.equal(s.highestCriticality,null)
  assert.equal(s.statusTone,'green')
})

test('formatters clamp bounds, handle NaN safely, and map solver statuses',()=>{
  assert.equal(formatRatePct(Number.NaN),'—')
  assert.equal(formatRatePct(1.5),'100%')
  assert.equal(formatRatePct(-0.2),'0%')
  assert.equal(formatSignedPp(0),'0 đpt')
  assert.ok(formatSignedPp(0.5834).startsWith('+'))
  assert.ok(formatSignedPp(-0.125).startsWith('-'))
  assert.equal(formatSignedNumber(Number.POSITIVE_INFINITY,'tấm'),'—')
  assert.equal(formatSignedNumber(-6,'tấm'),'-6 tấm')
  assert.equal(formatSignedNumber(0,'tấm'),'0 tấm')
  assert.equal(solverStatusLabel('OPTIMAL'),'Tối ưu trên đồ thị')
  assert.equal(solverStatusLabel('INFEASIBLE'),'Không khả thi cứng')
  assert.equal(solverStatusLabel('CUSTOM_STATUS'),'CUSTOM_STATUS')
})

test('worstCaseFeasibilityNote flags infeasible nominal scenarios instead of misleading raw kWh delta',()=>{
  assert.match(worstCaseFeasibilityNote(0.375,1.0,-3800),/vi phạm cứng/)
  assert.match(worstCaseFeasibilityNote(0.3333,0.9167,-3550),/vi phạm cứng/)
  assert.equal(worstCaseFeasibilityNote(1.0,1.0,250),'+250 kWh/năm')
})
