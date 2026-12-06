"""Integration & red-team tests for ASK_ENGINEER gate on /api/design/stress-test and /api/design/robust-audit."""
from __future__ import annotations

from app.schemas import DesignRequest, PanelSpec, ProjectConfig, RectObstacle, StressRequest
from app.services.optimizer import generate_design
from app.services.stress import run_stress_tests
from tests.test_studio import client  # noqa: F401


def test_stress_test_emits_ranked_ask_engineer_gate_with_witnesses():
    cfg = ProjectConfig(roof_width_m=12, roof_height_m=9, budget_vnd=120_000_000, geometry_confirmed=False)
    obs = [RectObstacle(id="t1", label="Bồn nước", x=5.5, y=4.0, width_m=1.4, depth_m=1.4, height_m=1.8, confirmed=False)]
    spec = PanelSpec()
    design = generate_design(DesignRequest(config=cfg, panel=spec, obstacles=obs, objective="max_energy"))
    stress = run_stress_tests(StressRequest(config=cfg, panel=spec, obstacles=obs, design=design))

    assert stress.review_gate == "ASK_ENGINEER"
    assert "UNCONFIRMED_GEOMETRY_OR_SCALE" in stress.review_triggers
    assert stress.worst_case_energy_kwh is not None
    assert stress.energy_swing_pct >= 14.0  # irr15 drops annual energy by 15%
    assert stress.ranked_questions[0].criticality == "CRITICAL"
    # Criticality ordering strictly non-decreasing (CRITICAL=0 <= HIGH=1 <= MEDIUM=2)
    order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}
    ranks = [order[q.criticality] for q in stress.ranked_questions]
    assert ranks == sorted(ranks)


def test_robust_audit_endpoint_compares_nominal_vs_maxmin_and_enforces_limits(client):  # noqa: F811
    payload = {
        "config": {
            "project_name": "Robust Audit Roof",
            "roof_width_m": 12.0,
            "roof_height_m": 9.0,
            "setback_m": 0.5,
            "panel_gap_m": 0.04,
            "budget_vnd": 120_000_000,
            "geometry_confirmed": True,
        },
        "panel": PanelSpec().model_dump(),
        "obstacles": [
            {"id": "tank", "label": "Bồn", "x": 5.5, "y": 4.2, "width_m": 1.4, "depth_m": 1.4, "height_m": 1.8, "confirmed": True}
        ],
        "objective": "max_energy",
    }
    r = client.post("/api/design/robust-audit", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scope"] == "DRAFT_RESEARCH_PRELIMINARY_SCREENING"
    assert body["design_scenario_count"] == 8 and body["heldout_scenario_count"] == 12
    assert body["robust_maxmin"]["design_hard_feasible_rate"] == 1.0
    assert body["robust_maxmin"]["heldout_hard_feasible_rate"] >= body["nominal"]["heldout_hard_feasible_rate"]
    assert body["review_gate"] in ("ASK_ENGINEER", "PROCEED_WITH_ADVISORY_CHECKS")
    assert len(body["caveats"]) >= 2

    # Roundtrip check matching frontend "Áp dụng thử bố trí Max-Min lên bản vẽ" button:
    # passing robust_panels directly into /api/design/evaluate must verify cleanly!
    assert len(body["robust_panels"]) == body["robust_maxmin"]["panel_count"] > 0
    design_resp = client.post("/api/design/generate", json=payload)
    assert design_resp.status_code == 200
    base_design = design_resp.json()
    eval_payload = {
        "config": payload["config"],
        "panel": payload["panel"],
        "obstacles": payload["obstacles"],
        "design": {**base_design, "panels": body["robust_panels"]},
    }
    r_eval = client.post("/api/design/evaluate", json=eval_payload)
    assert r_eval.status_code == 200, r_eval.text
    eval_body = r_eval.json()
    assert eval_body["design"]["metrics"]["panel_count"] == len(body["robust_panels"])
    assert eval_body["verification"]["valid"] is True, eval_body["verification"]["checks"]

    # Oversized roof (>10,000 grid slots) MUST be rejected with 422 (DoS guard)
    huge = {**payload, "config": {**payload["config"], "roof_width_m": 250.0, "roof_height_m": 250.0}}
    r_huge = client.post("/api/design/robust-audit", json=huge)
    assert r_huge.status_code == 422

    # Low-budget infeasible robust case (budget < 1 panel price) must NOT crash and MUST trigger ASK_ENGINEER!
    broke = {**payload, "config": {**payload["config"], "budget_vnd": 100_000}}
    r_broke = client.post("/api/design/robust-audit", json=broke)
    assert r_broke.status_code == 200, r_broke.text
    b_broke = r_broke.json()
    assert b_broke["robust_maxmin"]["panel_count"] == 0
    assert b_broke["review_gate"] == "ASK_ENGINEER"

    # CSRF check: with session cookie and WITHOUT X-SolarOpt-Request header MUST return 403!
    client.cookies.set("solaropt_session", "dummy-session-token")
    try:
        r_csrf = client.post("/api/design/robust-audit", json=payload)
        assert r_csrf.status_code == 403
    finally:
        client.cookies.clear()
