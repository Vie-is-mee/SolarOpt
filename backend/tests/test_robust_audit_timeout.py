"""A short solver budget must preserve a feasible incumbent, not an empty layout."""
from dataclasses import replace

import pytest
from ortools.sat.python import cp_model

from app.research.robustness.benchmark import build_exact_small_robust_oracle_suite
from app.research.robustness.solver import (
    evaluate_fixed_layout_across_scenarios, solve_r0_nominal, solve_r2_robust_maxmin,
)
from app.schemas import DesignRequest, PanelSpec, ProjectConfig
from app.services.robust_audit import run_robust_audit


@pytest.mark.parametrize('solve', [solve_r0_nominal, solve_r2_robust_maxmin])
@pytest.mark.parametrize('force_timeout', [False, True])
def test_tiny_limit_keeps_feasible_nonempty_layout(solve, force_timeout, monkeypatch):
    if force_timeout:
        monkeypatch.setattr(cp_model.CpSolver, 'Solve', lambda *args: cp_model.UNKNOWN)
    for item in build_exact_small_robust_oracle_suite():
        result = solve(item['universe'], item['coeffs'], time_limit_s=.01, max_panels=2)
        assert 0 < result.panel_count <= 2
        ev = evaluate_fixed_layout_across_scenarios(result.arm_id, result.chosen_ids, item['universe'], item['coeffs'], max_panels=2)
        outcomes = ev.per_scenario if solve == solve_r2_robust_maxmin else [ev.per_scenario[item['coeffs'].nominal_index]]
        assert all(o.hard_feasible for o in outcomes)
        if force_timeout:
            assert result.raw_status == 'FEASIBLE' and result.notes


def test_timeout_does_not_relax_budget_or_minimum(monkeypatch):
    monkeypatch.setattr(cp_model.CpSolver, 'Solve', lambda *args: cp_model.UNKNOWN)
    item = build_exact_small_robust_oracle_suite()[0]
    coeffs = replace(item['coeffs'], per_scenario=[replace(s, budget_vnd=0) for s in item['coeffs'].per_scenario])
    for solve in (solve_r0_nominal, solve_r2_robust_maxmin):
        assert solve(item['universe'], coeffs, time_limit_s=.01).panel_count == 0
    assert solve_r2_robust_maxmin(item['universe'], item['coeffs'], time_limit_s=.01, min_panels=99).panel_count == 0


def test_audit_tiny_limit_reports_feasible_layout_and_caveat():
    req = DesignRequest(config=ProjectConfig(roof_width_m=12, roof_height_m=9, budget_vnd=120_000_000), panel=PanelSpec())
    result = run_robust_audit(req, time_limit_s=.01)
    assert result.nominal.panel_count > 0
    assert result.robust_maxmin.panel_count == len(result.robust_panels) > 0
    assert result.robust_maxmin.design_hard_feasible_rate == 1
    assert any('chứng minh tối ưu' in c for c in result.caveats)
