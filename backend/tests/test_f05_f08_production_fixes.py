"""Regression tests for production fixes F05 (1-1 geometric matching) and F08b (strict verifier tolerances)."""
from __future__ import annotations

import pytest

from app.schemas import (
    CandidatePanel,
    DesignRequest,
    PanelSpec,
    ProjectConfig,
    RectObstacle,
    UncertaintyRequest,
    VerifyRequest,
)
from app.services.layout_search import match_panels_1to1, same_position
from app.services.optimizer import generate_design
from app.services.uncertainty import evaluate_uncertainty
from app.services.verifier import verify_design


def _panel(pid: str, x: float, y: float, w: float = 1.134, h: float = 2.278, rot: float = 0.0, face_id: str = "base") -> CandidatePanel:
    return CandidatePanel(
        id=pid, x=x, y=y, width_m=w, height_m=h, rotation_deg=rot,
        face_id=face_id, annual_energy_kwh=750.0, shading_loss_pct=0.0,
    )


def test_f05_same_position_uses_geometric_center_and_face_lineage():
    p1 = _panel("g0r0c0", 2.0, 2.0, face_id="base")
    p2 = _panel("g9r4c7", 2.0, 2.0, face_id="base")
    p_top = _panel("g0r0c0", 2.0, 2.0, face_id="top-tank")
    p_rot180 = _panel("g1r0c0", 2.0, 2.0, rot=180.0, face_id="base")
    p_rot90 = _panel("g1r0c0", 2.0, 2.0, rot=90.0, face_id="base")
    # Diagonal shift of (0.018, 0.018) -> Euclidean 0.0255 m > 0.02 m tolerance MUST NOT match!
    p_diag = _panel("g1r0c0", 2.018, 2.018, face_id="base")

    assert same_position(p1, p2) is True
    assert same_position(p1, p_rot180) is True
    assert same_position(p1, p_rot90) is False
    assert same_position(p1, p_top) is False
    assert same_position(p1, p_diag) is False


def test_f05_match_panels_1to1_prevents_many_to_one_double_counting():
    # Two closely spaced old panels (0.01 m apart) both within 0.02 m of a SINGLE new panel:
    # legacy `any(same_position)` falsely counted preserved=2 (> len(new_panels)=1)!
    old = [_panel("old_a", 2.000, 2.0), _panel("old_b", 2.010, 2.0)]
    new = [_panel("new_only", 2.008, 2.0)]
    matches = match_panels_1to1(old, new, tol=0.02)
    assert len(matches) == 1
    # Minimum displacement chooses old_b (dist=0.002 m) over old_a (dist=0.008 m)
    assert matches[0][0] == 1 and matches[0][1] == 0
    assert matches[0][2] == pytest.approx(0.002, abs=1e-6)


def test_f05_uncertainty_ignores_transient_panel_id_renumbering(monkeypatch):
    """If low and high designs place panels at IDENTICAL physical coordinates but different grid IDs
    (g0r* vs g7r*), geometric 1-1 matching MUST report 0.0% layout difference instead of legacy 100.0%."""
    cfg = ProjectConfig(roof_width_m=10, roof_height_m=8, budget_vnd=1e9, geometry_confirmed=True)
    obs = [RectObstacle(id="o1", label="Tank", x=4.5, y=3.5, width_m=1.0, depth_m=1.0, height_m=1.0)]
    spec = PanelSpec()
    base = generate_design(DesignRequest(config=cfg, panel=spec, obstacles=obs))
    assert len(base.panels) >= 4

    # Simulate trial-index shift on high design: exact same geometry, completely different IDs!
    calls = {"n": 0}

    def fake_gen(req: DesignRequest):
        calls["n"] += 1
        d = base.model_copy(deep=True)
        if calls["n"] == 2:
            d.panels = [p.model_copy(update={"id": f"g99_shifted_{i}"}) for i, p in enumerate(d.panels)]
        return d

    monkeypatch.setattr("app.services.uncertainty.generate_design", fake_gen)
    res = evaluate_uncertainty(UncertaintyRequest(
        config=cfg, panel=spec, obstacles=obs, obstacle_id="o1", low_height_m=1.0, high_height_m=1.0,
    ))
    assert res.layout_difference_pct == 0.0
    assert res.action == "AUTO_CONTINUE"


def test_f08b_verifier_rejects_half_vnd_budget_overflow():
    cfg = ProjectConfig(roof_width_m=10, roof_height_m=8, budget_vnd=10_000_000, geometry_confirmed=True)
    spec = PanelSpec(price_vnd=2_500_000)
    design = generate_design(DesignRequest(config=cfg, panel=spec))
    assert len(design.panels) == 4
    # Reduce budget by 0.5 VND (below 4 * 2.5M): legacy `+ 1` slack passed it; strict verifier MUST fail budget!
    tight_cfg = cfg.model_copy(update={"budget_vnd": 9_999_999.5})
    ver = verify_design(VerifyRequest(config=tight_cfg, panel=spec, design=design))
    budget_check = next(c for c in ver.checks if c.id == "budget")
    assert budget_check.status == "FAIL"
    assert ver.valid is False
