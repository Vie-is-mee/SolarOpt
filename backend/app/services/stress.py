from __future__ import annotations

from copy import deepcopy
from app.services.stress_advice import recommendations

from app.schemas import DesignResult, ReviewQuestion, StressRequest, StressResult, StressScenarioResult, VerifyRequest
from app.services.verifier import verify_design
from app.services.energy import recalculate_panels, summarize


def _run(name: str, sid: str, req: StressRequest, cfg, obstacles, panel, detail: str) -> tuple[StressScenarioResult, DesignResult]:
    # Test the ORIGINAL layout; do not optimize a different design and call it robust.
    design = req.design.model_copy(deep=True)
    for p in design.panels:
        # Keep each panel's plan footprint (shrunk on slopes), scaled by the scenario's size change.
        p.width_m *= panel.width_m / req.panel.width_m
        p.height_m *= panel.height_m / req.panel.height_m
    context, _ = recalculate_panels(cfg, panel, obstacles, design.panels)
    design.metrics = summarize(cfg, panel, design.panels, context.geometry.roof.area)
    ver = verify_design(VerifyRequest(config=cfg, panel=panel, obstacles=obstacles, design=design, sun=req.sun), energy_context=context)
    failed=[c for c in ver.checks if c.status=='FAIL']
    warnings=[c for c in ver.checks if c.status=='WARN']
    # Recalculating scenario numbers must not silently legitimize a forged input.
    if sid=='base':
        original=verify_design(VerifyRequest(config=cfg,panel=panel,obstacles=obstacles,design=req.design,sun=req.sun), energy_context=context)
        failed.extend(c for c in original.checks if c.id=='result_consistency' and c.status=='FAIL')
    relevant=failed+warnings
    return StressScenarioResult(
        failed_checks=failed,warning_checks=warnings,recommendations=recommendations(sid,req,cfg,panel,relevant),
        affected_panel_ids=sorted({id for c in relevant for id in c.affected_panel_ids}),
        id=sid, name=name, status="FAIL" if failed else "WARN" if warnings else "PASS",
        panel_count=design.metrics.panel_count,
        annual_energy_kwh=design.metrics.annual_energy_kwh,
        detail=detail + "; giữ vị trí/góc của bố trí gốc, tính lại bóng đại diện và điện năng. " + "; ".join(c.label for c in relevant),
    ), design


SCENARIOS = {
    'base':'Điều kiện cơ sở', 'obs20':'Vật cản cao hơn 20%', 'obs30':'Vật cản cao hơn 30%',
    'roof2':'Kích thước mái giảm 2%', 'panel1':'Kích thước tấm tăng 1%',
    'irr15':'Nắng năm giảm 15%', 'setback':'Lùi mép tăng 15 cm', 'budget':'Ngân sách giảm 15%',
}


NEW_SHADOWS = {'obs20','obs30','roof2'}


def scenario_inputs(req, sid):
    if sid not in SCENARIOS:raise ValueError('Tình huống không hợp lệ.')
    cfg, obstacles, panel=deepcopy(req.config),deepcopy(req.obstacles),deepcopy(req.panel)
    if sid in ('obs20','obs30'):
        for o in obstacles:o.height_m*=1.2 if sid=='obs20' else 1.3
    elif sid=='roof2':
        cfg.roof_width_m*=.98;cfg.roof_height_m*=.98
        for point in cfg.roof_polygon:point.x*=.98;point.y*=.98
        for face in cfg.roof_faces:
            for point in face.polygon:point.x*=.98;point.y*=.98
        for opening in cfg.roof_openings:
            for point in opening:point.x*=.98;point.y*=.98
    elif sid=='panel1':panel.width_m*=1.01;panel.height_m*=1.01
    elif sid=='irr15':cfg.annual_irradiance_kwh_m2*=.85
    elif sid=='setback':cfg.setback_m+=.15
    elif sid=='budget':cfg.budget_vnd*=.85
    return cfg,obstacles,panel


_CRIT_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}


def _evaluate_stress_review_gate(req: StressRequest, scenarios: list[StressScenarioResult]) -> tuple[str, list[str], list[ReviewQuestion], float | None, float]:
    """Compute witness-backed ASK_ENGINEER decision gate on fixed-layout stress outcomes."""
    energies = [s.annual_energy_kwh for s in scenarios]
    worst_e = round(min(energies), 1) if energies else None
    base_s = next((s for s in scenarios if s.id == "base"), scenarios[0] if scenarios else None)
    base_e = base_s.annual_energy_kwh if base_s is not None else 0.0
    swing_pct = round(abs(max(energies) - min(energies)) / base_e * 100.0, 2) if energies and base_e > 0 else 0.0

    triggers: list[str] = []
    questions: list[ReviewQuestion] = []

    if not req.config.geometry_confirmed or any(not o.confirmed for o in req.obstacles):
        triggers.append("UNCONFIRMED_GEOMETRY_OR_SCALE")
        questions.append(ReviewQuestion(
            question_id="q_confirm_inputs",
            criticality="CRITICAL",
            trigger_code="UNCONFIRMED_GEOMETRY_OR_SCALE",
            scenario_witness_id="base",
            metric_value=100.0,
            prompt="Xác nhận số đo biên mái và kích thước/cao độ tất cả vật cản ngoài hiện trường trước khi chốt bố trí.",
        ))

    failed_scens = [s for s in scenarios if s.status == "FAIL"]
    if failed_scens:
        triggers.append("HARD_VIOLATION_UNDER_STRESS")
        w = failed_scens[0]
        labels = ", ".join(c.label for c in w.failed_checks[:2]) or "ràng buộc bắt buộc"
        questions.append(ReviewQuestion(
            question_id="q_hard_stress_fail",
            criticality="CRITICAL",
            trigger_code="HARD_VIOLATION_UNDER_STRESS",
            scenario_witness_id=w.id,
            metric_value=round(len(failed_scens) / max(1, len(scenarios)) * 100.0, 1),
            prompt=f"Bố trí gốc không đạt ở {len(failed_scens)}/{len(scenarios)} tình huống sai số (ví dụ '{w.name}': {labels}). Cần đo kiểm lại kích thước hoặc tăng khoảng dự phòng.",
        ))

    if swing_pct > 5.0:
        triggers.append("ENERGY_SWING_EXCEEDS_THRESHOLD")
        worst_s = min(scenarios, key=lambda s: (s.annual_energy_kwh, s.id))
        questions.append(ReviewQuestion(
            question_id="q_energy_swing",
            criticality="HIGH",
            trigger_code="ENERGY_SWING_EXCEEDS_THRESHOLD",
            scenario_witness_id=worst_s.id,
            metric_value=swing_pct,
            prompt=f"Sản lượng ước tính dao động {swing_pct:.1f}% giữa các tình huống (thấp nhất ở '{worst_s.name}': {worst_s.annual_energy_kwh:,.1f} kWh/năm). Xác minh cao độ vật cản và giả định bức xạ.",
        ))

    warned_scens = [s for s in scenarios if s.status == "WARN"]
    if warned_scens and not failed_scens:
        triggers.append("STRESS_WARNING_PRESENT")
        w = warned_scens[0]
        questions.append(ReviewQuestion(
            question_id="q_stress_warning",
            criticality="MEDIUM",
            trigger_code="STRESS_WARNING_PRESENT",
            scenario_witness_id=w.id,
            metric_value=float(len(warned_scens)),
            prompt=f"Có {len(warned_scens)} tình huống phát sinh cảnh báo (ví dụ '{w.name}'). Rà soát danh sách tấm bị ảnh hưởng trên mô phỏng trước khi triển khai.",
        ))

    ranked = sorted(questions, key=lambda q: (_CRIT_ORDER[q.criticality], -q.metric_value, q.question_id))
    gate = "ASK_ENGINEER" if ranked else "PROCEED_WITH_ADVISORY_CHECKS"
    return gate, triggers, ranked, worst_e, swing_pct


def run_stress_tests(req: StressRequest) -> StressResult:
    # Scenarios that leave the shadows alone run first and share one raster; the order of the report does not change.
    order=sorted(SCENARIOS,key=lambda sid:sid in NEW_SHADOWS)
    done={sid:_run(SCENARIOS[sid],sid,req,*scenario_inputs(req,sid),SCENARIOS[sid])[0] for sid in order}
    scenarios=[done[sid] for sid in SCENARIOS]
    gate, triggers, ranked, worst_e, swing_pct = _evaluate_stress_review_gate(req, scenarios)
    return StressResult(passed=sum(s.status=='PASS' for s in scenarios),
        warned=sum(s.status=='WARN' for s in scenarios),failed=sum(s.status=='FAIL' for s in scenarios),
        total=len(scenarios),scenarios=scenarios,
        review_gate=gate, review_triggers=triggers, ranked_questions=ranked,
        worst_case_energy_kwh=worst_e, energy_swing_pct=swing_pct)


def preview_stress(req):
    from app.schemas import SceneRequest, SunPosition
    from app.services.scene import simulate_scene
    cfg,obstacles,panel=scenario_inputs(req,req.scenario_id)
    scene=simulate_scene(SceneRequest(config=cfg,obstacles=obstacles,date=req.date,hour_local=req.hour_local))
    current=req.model_copy(update={'sun':SunPosition(**scene['sun'])})
    # Show the exact projected footprints and production used by the scenario checks.
    result,design=_run(SCENARIOS[req.scenario_id],req.scenario_id,current,cfg,obstacles,panel,SCENARIOS[req.scenario_id])
    from app.services.optimizer import describe_production
    describe_production(cfg,obstacles,design)
    design.layout_trials=[]
    design.robustness_checks=[]
    base_scene=simulate_scene(SceneRequest(config=req.config,obstacles=req.obstacles,date=req.date,hour_local=req.hour_local))
    return {'base_scene':base_scene,'config':cfg,'obstacles':obstacles,'panel':panel,'design':design,'scene':scene,'result':result}
