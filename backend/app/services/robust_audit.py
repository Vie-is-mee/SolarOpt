"""Production opt-in bridge for T09 multi-scenario robust max-min CP-SAT audit & ASK_ENGINEER gate.

Converts a production DesignRequest into an immutable research SceneSnapshot, builds a common
multi-orientation conflict-graph CandidateUniverse (top_k_grids=3), solves R0_nominal and
R2_robust_maxmin on S_design (8 scenarios), evaluates both FIXED layouts on S_design and unseen
S_heldout (12 scenarios), and returns witness-backed ASK_ENGINEER review questions.
"""
from __future__ import annotations

import math

from app.research.contracts import (
    Calibration,
    DesignRules,
    ObstacleSpec,
    ResearchPanelSpec,
    RoofFaceSpec,
    RoofGeometry,
    SceneSnapshot,
    SolverConfig,
    WeatherRef,
    sha256_canonical,
)
from app.research.layout.universe import build_candidate_universe
from app.research.robustness.scenarios import (
    build_p1_design_scenarios,
    build_p1_heldout_scenarios,
    evaluate_universe_under_scenarios,
)
from app.research.robustness.solver import (
    evaluate_engineer_review_gate,
    evaluate_fixed_layout_across_scenarios,
    solve_r0_nominal,
    solve_r2_robust_maxmin,
)
from app.schemas import (
    CandidatePanel as StudioPanel,
    DesignRequest,
    ReviewQuestion,
    RobustAuditArmSummary,
    RobustAuditResult,
)
from app.services.energy import site_timezone_name, site_utc_offset_hours
from app.services.geometry import obstacle_polygon, roof_polygon


def _design_request_to_snapshot(req: DesignRequest) -> SceneSnapshot:
    cfg, spec = req.config, req.panel
    if (cfg.roof_width_m / (spec.width_m + cfg.panel_gap_m)) * (cfg.roof_height_m / (spec.height_m + cfg.panel_gap_m)) > 10000:
        raise ValueError("Mái quá lớn cho phân tích độ bền đa kịch bản; hãy chia khu nhỏ hơn (dưới 10.000 vị trí).")

    outer = (
        [(float(p.x), float(p.y)) for p in cfg.roof_polygon]
        if cfg.roof_polygon
        else [(0.0, 0.0), (float(cfg.roof_width_m), 0.0), (float(cfg.roof_width_m), float(cfg.roof_height_m)), (0.0, float(cfg.roof_height_m))]
    )
    holes = [[(float(p.x), float(p.y)) for p in h] for h in cfg.roof_openings]

    faces: list[RoofFaceSpec] = []
    if cfg.roof_faces:
        for f in cfg.roof_faces:
            faces.append(RoofFaceSpec(
                face_id=f.id,
                label=f.label,
                outer_ring_m=[(float(p.x), float(p.y)) for p in f.polygon],
                elevation_m=float(f.elevation_m),
                tilt_deg=float(f.tilt_deg),
                azimuth_deg=float(f.azimuth_deg),
                installable=bool(f.installable),
                group=f.group,
                mount=cfg.mounting if cfg.mounting in ("flush", "tilted_rack", "tracker") else "flush",
            ))
    else:
        faces.append(RoofFaceSpec(
            face_id="base",
            label="Mái cơ sở",
            outer_ring_m=outer,
            holes_m=holes,
            elevation_m=float(cfg.roof_elevation_m),
            tilt_deg=float(cfg.roof_tilt_deg),
            azimuth_deg=float(cfg.roof_azimuth_deg),
            installable=True,
            mount=cfg.mounting if cfg.mounting in ("flush", "tilted_rack", "tracker") else "flush",
        ))

    obs_specs: list[ObstacleSpec] = []
    for o in req.obstacles:
        poly = obstacle_polygon(o)
        ring = [(round(float(x), 5), round(float(y), 5)) for x, y in list(poly.exterior.coords)[:-1]]
        obs_specs.append(ObstacleSpec(
            obstacle_id=o.id,
            label=o.label or o.id,
            scope="neighbor" if o.scope == "neighbor" else "roof",
            footprint_m=ring,
            height_m=float(o.height_m),
            base_z_m=float(o.base_elevation_m) if o.base_elevation_m is not None else None,
            top_installable=bool(o.top_installable),
            top_confirmed=bool(o.confirmed) if o.top_installable else False,
            source="MEASURED" if o.confirmed and not o.height_assumed else "ASSUMED",
            confirmed=bool(o.confirmed),
        ))

    confirm_state = (
        "ENGINEER_CONFIRMED"
        if (cfg.geometry_confirmed and all(o.confirmed for o in req.obstacles))
        else "UNCONFIRMED_DRAFT"
    )
    cal = Calibration(
        calibration_id=f"cal_{sha256_canonical({'name': cfg.project_name, 'outer': outer})[:10]}",
        mode="MEASURED_SIMILARITY",
        scale_m_per_px=0.05,
        confirmation_state=confirm_state,
        source="MEASURED" if confirm_state == "ENGINEER_CONFIRMED" else "ASSUMED",
    )
    geom = RoofGeometry(
        geometry_id=f"studio_{sha256_canonical({'name': cfg.project_name, 'outer': outer})[:12]}",
        calibration=cal,
        north_rotation_deg=float(cfg.north_rotation_deg) % 360.0,
        outer_rings_m=[outer],
        holes_m=holes,
        faces=faces,
        obstacles=obs_specs,
        confirmation_state=confirm_state,
        needs_review=(confirm_state != "ENGINEER_CONFIRMED"),
    )
    panel_spec = ResearchPanelSpec(
        spec_revision=f"studio_{spec.manufacturer}_{spec.model}",
        manufacturer=spec.manufacturer,
        model=spec.model,
        width_m=float(spec.width_m),
        height_m=float(spec.height_m),
        power_w=float(spec.power_w),
        price_vnd=max(1, int(round(spec.price_vnd))),
        voc_v=float(spec.voc_v),
        vmp_v=float(spec.vmp_v),
        imp_a=float(spec.imp_a),
    )
    rules = DesignRules(
        setback_m=float(cfg.setback_m),
        layout_edge_reserve_m=float(cfg.layout_edge_reserve_m),
        panel_gap_m=max(0.02, float(cfg.panel_gap_m)),
        obstacle_clearance_m=float(cfg.obstacle_clearance_m),
        budget_vnd=max(1, int(round(cfg.budget_vnd))),
        target_energy_kwh_year=float(cfg.target_energy_kwh_year) if cfg.target_energy_kwh_year is not None else None,
        layout_angle_deg=float(cfg.layout_angle_deg) if cfg.layout_angle_deg is not None else None,
        fire_code=bool(cfg.fire_code),
        parapet=bool(cfg.parapet),
    )
    w_sha = sha256_canonical({"lat": round(cfg.latitude, 4), "lon": round(cfg.longitude, 4), "irr": cfg.annual_irradiance_kwh_m2})
    w_ref = WeatherRef(
        weather_id=f"studio_sky_{w_sha[:10]}",
        latitude=float(cfg.latitude),
        longitude=float(cfg.longitude),
        timezone_name=site_timezone_name(cfg.longitude),
        utc_offset_hours=float(site_utc_offset_hours(cfg.longitude)),
        source="pvlib_clearsky_studio",
        source_version="2.0",
        radiation_db="CLEARSKY",
        data_sha256=w_sha,
        period_label="2026_12rep",
        rights_status="APPROVED_LOCAL_OFFLINE",
    )
    return SceneSnapshot(
        project_scope="studio/robust_audit",
        project_name=cfg.project_name,
        revision=1,
        geometry=geom,
        panel_spec=panel_spec,
        rules=rules,
        weather_ref=w_ref,
        annual_irradiance_kwh_m2=float(cfg.annual_irradiance_kwh_m2),
        performance_ratio=float(cfg.performance_ratio),
        solver_config=SolverConfig(top_k_grids=3, solver_time_s=2.5, max_candidates=600, max_edges=100_000),
    )


def run_robust_audit(req: DesignRequest, *, time_limit_s: float = 2.5, seed: int = 20261206) -> RobustAuditResult:
    """Compare R0_nominal vs R2_robust_maxmin on matched conflict graph across design & held-out scenarios."""
    snap = _design_request_to_snapshot(req)
    universe = build_candidate_universe(snap, mode="conflict_graph", top_k_grids=3)
    design_set = build_p1_design_scenarios()
    heldout_set = build_p1_heldout_scenarios(seed=seed + 3)

    coeffs_d = evaluate_universe_under_scenarios(snap, universe, design_set)
    coeffs_h = evaluate_universe_under_scenarios(snap, universe, heldout_set)

    r0 = solve_r0_nominal(universe, coeffs_d, time_limit_s=min(2.5, time_limit_s), seed=seed)
    r2 = solve_r2_robust_maxmin(universe, coeffs_d, time_limit_s=min(2.5, time_limit_s), seed=seed)

    ev0_d = evaluate_fixed_layout_across_scenarios("R0_nominal", r0.chosen_ids, universe, coeffs_d)
    ev0_h = evaluate_fixed_layout_across_scenarios("R0_nominal", r0.chosen_ids, universe, coeffs_h)
    ev2_d = evaluate_fixed_layout_across_scenarios("R2_robust_maxmin", r2.chosen_ids, universe, coeffs_d)
    ev2_h = evaluate_fixed_layout_across_scenarios("R2_robust_maxmin", r2.chosen_ids, universe, coeffs_h)

    gate = evaluate_engineer_review_gate(snap, ev0_d, ev2_d, r2)

    nom_e0 = ev0_d.nominal_energy_centi_kwh
    por_pct = round(((nom_e0 - ev2_d.nominal_energy_centi_kwh) / float(nom_e0)) * 100.0, 2) if nom_e0 > 0 else 0.0

    cand_by_id = {c.candidate_id: c for c in universe.candidates}
    robust_panels = [
        StudioPanel(
            id=cid,
            x=round(cand_by_id[cid].origin_xy_m[0], 4),
            y=round(cand_by_id[cid].origin_xy_m[1], 4),
            width_m=round(cand_by_id[cid].projected_dims_m[0], 4),
            height_m=round(cand_by_id[cid].projected_dims_m[1], 4),
            rotation_deg=round(((cand_by_id[cid].rotation_deg + 180.0) % 360.0) - 180.0, 3),
            annual_energy_kwh=round(cand_by_id[cid].annual_energy_kwh, 2),
            shading_loss_pct=round(cand_by_id[cid].shading_loss_pct, 2),
            face_id=cand_by_id[cid].face_id,
        )
        for cid in r2.chosen_ids
        if cid in cand_by_id
    ]

    return RobustAuditResult(
        scope="DRAFT_RESEARCH_PRELIMINARY_SCREENING",
        n_candidates=len(universe.candidates),
        n_conflict_edges=len(universe.conflict_edges),
        design_scenario_count=len(design_set.scenarios),
        heldout_scenario_count=len(heldout_set.scenarios),
        nominal=RobustAuditArmSummary(
            arm_id="R0_nominal",
            raw_status=r0.raw_status,
            panel_count=r0.panel_count,
            nominal_energy_kwh=round(ev0_d.nominal_energy_centi_kwh / 100.0, 2),
            price_of_robustness_pct=0.0,
            design_hard_feasible_rate=round(ev0_d.hard_feasible_rate, 4),
            heldout_hard_feasible_rate=round(ev0_h.hard_feasible_rate, 4),
            design_worst_case_kwh=round(ev0_d.worst_case_energy_centi_kwh / 100.0, 2),
            heldout_worst_case_kwh=round(ev0_h.worst_case_energy_centi_kwh / 100.0, 2),
            solve_ms=round(r0.elapsed_wall_ms, 2),
        ),
        robust_maxmin=RobustAuditArmSummary(
            arm_id="R2_robust_maxmin",
            raw_status=r2.raw_status,
            panel_count=r2.panel_count,
            nominal_energy_kwh=round(ev2_d.nominal_energy_centi_kwh / 100.0, 2),
            price_of_robustness_pct=por_pct,
            design_hard_feasible_rate=round(ev2_d.hard_feasible_rate, 4),
            heldout_hard_feasible_rate=round(ev2_h.hard_feasible_rate, 4),
            design_worst_case_kwh=round(ev2_d.worst_case_energy_centi_kwh / 100.0, 2),
            heldout_worst_case_kwh=round(ev2_h.worst_case_energy_centi_kwh / 100.0, 2),
            solve_ms=round(r2.elapsed_wall_ms, 2),
        ),
        robust_panels=robust_panels,
        review_gate=gate.decision,
        review_triggers=list(gate.triggers),
        ranked_questions=[
            ReviewQuestion(
                question_id=q.question_id,
                criticality=q.criticality,
                trigger_code=q.trigger_code,
                scenario_witness_id=q.scenario_witness_id,
                metric_value=q.metric_value,
                prompt=q.prompt,
            )
            for q in gate.ranked_questions
        ],
        caveats=[
            "Phân tích độ bền sơ bộ (DRAFT_RESEARCH); các kịch bản nhiễu là biên kỹ thuật tổng hợp, không phải phân phối xác suất đo đạc thực địa.",
            "Không thay thế kiểm định kết cấu mái, PCCC, an toàn điện chi tiết hoặc cam kết sản lượng điện thực tế.",
            *(["Đã hết thời gian giải trước khi chứng minh tối ưu; kết quả là bố trí hợp lệ tốt nhất đã tìm được."] if any('Time limit' in note for note in (*r0.notes, *r2.notes)) else []),
        ],
    )
