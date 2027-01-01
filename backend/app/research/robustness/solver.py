"""Robust multi-scenario CP-SAT layout solvers, fixed-layout evaluator, and ASK_ENGINEER gate (§9).

All robust arms operate on the EXACT SAME frozen finite CandidateUniverse:
- R0_nominal: nominal CP-SAT maximizing e_{i, nom} on nominal constraints only.
- R1_intersection_nominal: nominal objective restricted to intersection-feasible hard set across S_design.
- R2_robust_maxmin: exact two-phase CP-SAT maximizing worst-case energy z = min_s sum_i e_{i,s} x_i
  subject to hard feasibility in ALL scenarios s in S_design, with Phase-2 nominal tie-break and
  Phase-3 cost tie-break. NEVER relaxes hard constraints if infeasible.
- R3_robust_cvar: experimental discrete lower-tail CVaR CP-SAT (exact integer Rockafellar-Uryasev
  for q = max(1, floor((1-alpha)*|S|)) worst scenarios), explicitly tagged non-probabilistic.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Any, Literal

from ortools.sat.python import cp_model

from app.research.contracts import CandidateUniverse, ResearchModel, SceneSnapshot
from app.research.layout.matching import GeometricMatchReport, match_layouts_1to1
from app.research.robustness.scenarios import PerScenarioData, ScenarioCoefficients
from pydantic import Field

MAX_INT64_SAFE = (1 << 61) - 1


@dataclass(frozen=True)
class ScenarioLayoutOutcome:
    scenario_id: str
    is_nominal: bool
    hard_feasible: bool
    violation_reasons: tuple[str, ...]
    energy_centi_kwh: int
    cost_vnd: int
    budget_vnd: int
    panel_count: int


@dataclass(frozen=True)
class FixedLayoutRobustEval:
    arm_id: str
    scenario_set_id: str
    scenario_role: str
    chosen_ids: tuple[str, ...]
    panel_count: int
    n_scenarios: int
    n_feasible: int
    hard_feasible_rate: float
    all_hard_feasible: bool
    nominal_energy_centi_kwh: int
    worst_case_energy_centi_kwh: int
    worst_case_feasible_energy_centi_kwh: int | None
    mean_energy_centi_kwh: float
    cvar_tail_energy_centi_kwh: float
    worst_scenario_id: str
    energy_swing_pct: float
    per_scenario: tuple[ScenarioLayoutOutcome, ...]

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "arm_id": self.arm_id,
            "scenario_set_id": self.scenario_set_id,
            "scenario_role": self.scenario_role,
            "panel_count": self.panel_count,
            "n_scenarios": self.n_scenarios,
            "n_feasible": self.n_feasible,
            "hard_feasible_rate": round(self.hard_feasible_rate, 6),
            "all_hard_feasible": self.all_hard_feasible,
            "nominal_energy_kwh": round(self.nominal_energy_centi_kwh / 100.0, 2),
            "worst_case_energy_kwh": round(self.worst_case_energy_centi_kwh / 100.0, 2),
            "worst_case_feasible_energy_kwh": (
                round(self.worst_case_feasible_energy_centi_kwh / 100.0, 2)
                if self.worst_case_feasible_energy_centi_kwh is not None
                else None
            ),
            "mean_energy_kwh": round(self.mean_energy_centi_kwh / 100.0, 2),
            "cvar_tail_energy_kwh": round(self.cvar_tail_energy_centi_kwh / 100.0, 2),
            "worst_scenario_id": self.worst_scenario_id,
            "energy_swing_pct": round(self.energy_swing_pct, 3),
        }


@dataclass(frozen=True)
class RobustSolveResult:
    arm_id: str
    raw_status: str
    scope: str
    chosen_ids: tuple[str, ...]
    panel_count: int
    worst_case_energy_centi_kwh: int
    nominal_energy_centi_kwh: int
    nominal_cost_vnd: int
    elapsed_wall_ms: float
    scenario_set_sha: str
    universe_sha: str
    is_experimental_non_probabilistic: bool = False
    notes: tuple[str, ...] = ()


def evaluate_fixed_layout_across_scenarios(
    arm_id: str,
    chosen_ids: list[str] | tuple[str, ...],
    universe: CandidateUniverse,
    coeffs: ScenarioCoefficients,
    *,
    max_panels: int | None = None,
    cvar_alpha: float = 0.75,
) -> FixedLayoutRobustEval:
    """Strictly evaluate ONE fixed layout x across every scenario s (panels NEVER move or re-solve)."""
    id_to_idx = {c.candidate_id: i for i, c in enumerate(universe.candidates)}
    chosen_sorted = tuple(sorted(set(chosen_ids)))
    chosen_idx = [id_to_idx[cid] for cid in chosen_sorted]
    chosen_set = set(chosen_idx)

    outcomes: list[ScenarioLayoutOutcome] = []
    for s_data in coeffs.per_scenario:
        reasons: list[str] = []
        for idx in chosen_idx:
            if not s_data.eligible[idx]:
                r = s_data.ineligible_reasons.get(idx, "ineligible")
                if r not in reasons:
                    reasons.append(r)
        for u, v in s_data.conflict_edges:
            if u in chosen_set and v in chosen_set:
                if "panel_overlap_or_gap" not in reasons:
                    reasons.append("panel_overlap_or_gap")
                break
        cost_s = sum(s_data.cost_vnd[idx] for idx in chosen_idx)
        if cost_s > s_data.budget_vnd:
            reasons.append("budget_exceeded")
        if max_panels is not None and len(chosen_idx) > max_panels:
            reasons.append("max_panels_exceeded")
        energy_s = sum(s_data.energy_centi_kwh[idx] for idx in chosen_idx)
        outcomes.append(ScenarioLayoutOutcome(
            scenario_id=s_data.spec.scenario_id,
            is_nominal=s_data.spec.is_nominal,
            hard_feasible=(len(reasons) == 0),
            violation_reasons=tuple(reasons),
            energy_centi_kwh=energy_s,
            cost_vnd=cost_s,
            budget_vnd=s_data.budget_vnd,
            panel_count=len(chosen_idx),
        ))

    n_scen = len(outcomes)
    n_feas = sum(1 for o in outcomes if o.hard_feasible)
    all_feas = n_feas == n_scen
    energies = [o.energy_centi_kwh for o in outcomes]
    nom_e = outcomes[coeffs.nominal_index].energy_centi_kwh if outcomes else 0
    worst_o = min(outcomes, key=lambda o: (0 if not o.hard_feasible else 1, o.energy_centi_kwh, o.scenario_id))
    worst_raw_e = min(energies) if energies else 0
    worst_feas_e = worst_raw_e if all_feas else None

    sorted_e = sorted(energies)
    q = max(1, int(math.floor((1.0 - cvar_alpha) * n_scen + 1e-9)))
    cvar_tail = float(sum(sorted_e[:q]) / q) if sorted_e else 0.0
    mean_e = float(sum(energies) / n_scen) if energies else 0.0
    if nom_e > 0:
        swing_pct = abs(max(energies) - min(energies)) / float(nom_e) * 100.0
    else:
        swing_pct = 0.0 if (not energies or max(energies) == 0) else 100.0

    return FixedLayoutRobustEval(
        arm_id=arm_id,
        scenario_set_id=coeffs.scenario_set.set_id,
        scenario_role=coeffs.scenario_set.role,
        chosen_ids=chosen_sorted,
        panel_count=len(chosen_sorted),
        n_scenarios=n_scen,
        n_feasible=n_feas,
        hard_feasible_rate=(n_feas / n_scen) if n_scen else 0.0,
        all_hard_feasible=all_feas,
        nominal_energy_centi_kwh=nom_e,
        worst_case_energy_centi_kwh=worst_raw_e,
        worst_case_feasible_energy_centi_kwh=worst_feas_e,
        mean_energy_centi_kwh=mean_e,
        cvar_tail_energy_centi_kwh=cvar_tail,
        worst_scenario_id=worst_o.scenario_id,
        energy_swing_pct=swing_pct,
        per_scenario=tuple(outcomes),
    )


def _configure_solver(time_limit_s: float, threads: int, seed: int) -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(0.000001, float(time_limit_s))
    solver.parameters.num_search_workers = max(1, int(threads))
    solver.parameters.random_seed = int(seed)
    return solver


def _build_hard_model(
    universe: CandidateUniverse,
    scenarios_subset: list[PerScenarioData],
    *,
    max_panels: int | None = None,
    min_panels: int = 0,
) -> tuple[cp_model.CpModel, list[int], dict[int, cp_model.IntVar], list[tuple[int, int]]]:
    """Create CP-SAT model enforcing hard feasibility across every scenario in `scenarios_subset`."""
    n = len(universe.candidates)
    common_elig: list[int] = [
        i for i in range(n) if all(s.eligible[i] for s in scenarios_subset)
    ]
    elig_set = set(common_elig)
    union_edges_set: set[tuple[int, int]] = set()
    for s in scenarios_subset:
        for u, v in s.conflict_edges:
            if u in elig_set and v in elig_set:
                a, b = (u, v) if u < v else (v, u)
                union_edges_set.add((a, b))
    union_edges = sorted(union_edges_set)

    model = cp_model.CpModel()
    x: dict[int, cp_model.IntVar] = {i: model.NewBoolVar(f"x_{i}") for i in common_elig}
    for u, v in union_edges:
        model.Add(x[u] + x[v] <= 1)

    for s in scenarios_subset:
        cost_sum = sum(s.cost_vnd[i] * x[i] for i in common_elig)
        if sum(s.cost_vnd[i] for i in common_elig) > MAX_INT64_SAFE or s.budget_vnd > MAX_INT64_SAFE:
            raise OverflowError("Budget or total candidate cost exceeds safe int64 CP-SAT bound.")
        model.Add(cost_sum <= s.budget_vnd)

    if max_panels is not None and common_elig:
        model.Add(sum(x[i] for i in common_elig) <= int(max_panels))
    if min_panels > 0:
        if len(common_elig) < min_panels:
            # Explicit unsatisfiable hard constraint -> never weakens constraints!
            model.Add(0 >= 1)
        else:
            model.Add(sum(x[i] for i in common_elig) >= int(min_panels))

    return model, common_elig, x, union_edges


def _status_name(status_code: int) -> str:
    return {
        cp_model.OPTIMAL: "OPTIMAL",
        cp_model.FEASIBLE: "FEASIBLE",
        cp_model.INFEASIBLE: "INFEASIBLE",
        cp_model.MODEL_INVALID: "MODEL_INVALID",
        cp_model.UNKNOWN: "UNKNOWN",
    }.get(status_code, f"STATUS_{status_code}")


def _greedy_start(elig, edges, scenarios, *, max_panels=None, min_panels=0):
    """Keep a feasible incumbent even when presolve consumes the entire solver budget."""
    neighbours = {i: set() for i in elig}
    for u, v in edges:
        neighbours[u].add(v)
        neighbours[v].add(u)
    blocked, chosen = set(), set()
    costs = [0] * len(scenarios)
    for i in sorted(elig, key=lambda i: (-min(s.energy_centi_kwh[i] for s in scenarios), i)):
        if i in blocked or (max_panels is not None and len(chosen) >= max_panels):
            continue
        if any(costs[k] + s.cost_vnd[i] > s.budget_vnd for k, s in enumerate(scenarios)):
            continue
        chosen.add(i)
        blocked.update(neighbours[i])
        for k, s in enumerate(scenarios):
            costs[k] += s.cost_vnd[i]
    return {i: int(i in chosen) for i in elig} if len(chosen) >= min_panels else None


def solve_r0_nominal(
    universe: CandidateUniverse,
    coeffs: ScenarioCoefficients,
    *,
    max_panels: int | None = None,
    time_limit_s: float = 3.0,
    threads: int = 1,
    seed: int = 20261206,
) -> RobustSolveResult:
    """R0: Standard nominal CP-SAT on nominal scenario only (unaware of other scenarios)."""
    t0 = perf_counter_ns()
    nom = coeffs.per_scenario[coeffs.nominal_index]
    model, elig, x, edges = _build_hard_model(universe, [nom], max_panels=max_panels)
    if not elig:
        return RobustSolveResult(
            "R0_nominal", "EMPTY_FEASIBLE", "NOMINAL_UNIVERSE", (), 0, 0, 0, 0,
            (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
        )
    nom_expr = sum(nom.energy_centi_kwh[i] * x[i] for i in elig)
    model.Maximize(nom_expr)
    start = _greedy_start(elig, edges, [nom], max_panels=max_panels)
    for i in elig:
        model.AddHint(x[i], start[i])
    solver = _configure_solver(time_limit_s, threads, seed)
    st = solver.Solve(model)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE, cp_model.UNKNOWN):
        return RobustSolveResult(
            "R0_nominal", _status_name(st), "NOMINAL_UNIVERSE", (), 0, 0, 0, 0,
            (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
        )
    vals = start if st == cp_model.UNKNOWN else {i: int(solver.Value(x[i])) for i in elig}
    if sum(nom.energy_centi_kwh[i]*start[i] for i in elig) > sum(nom.energy_centi_kwh[i]*vals[i] for i in elig):
        vals = start
    chosen = tuple(sorted(universe.candidates[i].candidate_id for i in elig if vals[i] == 1))
    ev = evaluate_fixed_layout_across_scenarios("R0_nominal", chosen, universe, coeffs, max_panels=max_panels)
    nom_cost = sum(nom.cost_vnd[i] for i in elig if vals[i] == 1)
    return RobustSolveResult(
        "R0_nominal", "FEASIBLE" if st == cp_model.UNKNOWN else _status_name(st), "NOMINAL_UNIVERSE", chosen, len(chosen),
        ev.worst_case_energy_centi_kwh, ev.nominal_energy_centi_kwh, nom_cost,
        (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
        notes=("Time limit reached before optimality was proven; returning a feasible layout.",) if st != cp_model.OPTIMAL else (),
    )


def solve_r1_intersection_nominal(
    universe: CandidateUniverse,
    coeffs: ScenarioCoefficients,
    *,
    max_panels: int | None = None,
    min_panels: int = 0,
    time_limit_s: float = 3.0,
    threads: int = 1,
    seed: int = 20261206,
) -> RobustSolveResult:
    """R1: Maximize nominal energy over intersection-feasible robust hard constraint set."""
    t0 = perf_counter_ns()
    nom = coeffs.per_scenario[coeffs.nominal_index]
    model, elig, x, _ = _build_hard_model(universe, coeffs.per_scenario, max_panels=max_panels, min_panels=min_panels)
    if not elig and min_panels == 0:
        return RobustSolveResult(
            "R1_intersection_nominal", "EMPTY_ROBUST", "ROBUST_INTERSECTION_UNIVERSE", (), 0, 0, 0, 0,
            (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
            notes=("No candidate remained eligible across all design scenarios.",),
        )
    model.Maximize(sum(nom.energy_centi_kwh[i] * x[i] for i in elig))
    solver = _configure_solver(time_limit_s, threads, seed)
    st = solver.Solve(model)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return RobustSolveResult(
            "R1_intersection_nominal", "INFEASIBLE_ROBUST" if st == cp_model.INFEASIBLE else _status_name(st),
            "ROBUST_INTERSECTION_UNIVERSE", (), 0, 0, 0, 0,
            (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
            notes=("Hard constraints infeasible across design scenarios; never relaxed.",),
        )
    chosen = tuple(sorted(universe.candidates[i].candidate_id for i in elig if solver.Value(x[i]) == 1))
    ev = evaluate_fixed_layout_across_scenarios("R1_intersection_nominal", chosen, universe, coeffs, max_panels=max_panels)
    nom_cost = sum(nom.cost_vnd[i] for i in elig if solver.Value(x[i]) == 1)
    return RobustSolveResult(
        "R1_intersection_nominal", _status_name(st), "ROBUST_INTERSECTION_UNIVERSE", chosen, len(chosen),
        ev.worst_case_energy_centi_kwh, ev.nominal_energy_centi_kwh, nom_cost,
        (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
    )


def solve_r2_robust_maxmin(
    universe: CandidateUniverse,
    coeffs: ScenarioCoefficients,
    *,
    max_panels: int | None = None,
    min_panels: int = 0,
    time_limit_s: float = 3.0,
    threads: int = 1,
    seed: int = 20261206,
) -> RobustSolveResult:
    """R2: Exact lexicographic max-min CP-SAT across all scenarios in S_design.

    Phase 1: maximize z  s.t. z <= sum_i e_{i,s} x_i  for all s in S_design (under hard feasibility for all s).
    Phase 2: subject to z >= z*, maximize nominal energy sum_i e_{i,nom} x_i.
    Phase 3: subject to z >= z* and nominal >= nom*, minimize nominal cost.
    """
    t0 = perf_counter_ns()
    nom = coeffs.per_scenario[coeffs.nominal_index]
    model, elig, x, edges = _build_hard_model(universe, coeffs.per_scenario, max_panels=max_panels, min_panels=min_panels)
    if not elig and min_panels == 0:
        return RobustSolveResult(
            "R2_robust_maxmin", "EMPTY_ROBUST", "ROBUST_MAXMIN_UNIVERSE", (), 0, 0, 0, 0,
            (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
            notes=("No candidate remained eligible across all design scenarios.",),
        )

    max_possible_e = max((sum(s.energy_centi_kwh[i] for i in elig) for s in coeffs.per_scenario), default=0)
    if max_possible_e > MAX_INT64_SAFE:
        raise OverflowError("Scenario energy sum exceeds safe int64 CP-SAT bound.")
    z = model.NewIntVar(0, max(0, max_possible_e), "z_worst_case")
    for s_idx, s in enumerate(coeffs.per_scenario):
        model.Add(z <= sum(s.energy_centi_kwh[i] * x[i] for i in elig))

    # Phase 1: maximize worst-case energy z
    model.Maximize(z)
    start = _greedy_start(elig, edges, coeffs.per_scenario, max_panels=max_panels, min_panels=min_panels)
    if start is not None:
        for i in elig:
            model.AddHint(x[i], start[i])
        model.AddHint(z, min(sum(s.energy_centi_kwh[i] * start[i] for i in elig) for s in coeffs.per_scenario))
    p1_budget = time_limit_s * 0.55
    solver1 = _configure_solver(p1_budget, threads, seed)
    st1 = solver1.Solve(model)
    if st1 not in (cp_model.OPTIMAL, cp_model.FEASIBLE) and not (st1 == cp_model.UNKNOWN and start is not None):
        return RobustSolveResult(
            "R2_robust_maxmin", "INFEASIBLE_ROBUST" if st1 == cp_model.INFEASIBLE else _status_name(st1),
            "ROBUST_MAXMIN_UNIVERSE", (), 0, 0, 0, 0,
            (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
            notes=("Hard constraints infeasible across design scenarios; never relaxed.",) if st1 == cp_model.INFEASIBLE else ("Time limit reached without finding a feasible layout.",),
        )
    best_vals = start if st1 == cp_model.UNKNOWN else {i: int(solver1.Value(x[i])) for i in elig}
    if start is not None:
        def incumbent_rank(values):
            return (min(sum(s.energy_centi_kwh[i]*values[i] for i in elig) for s in coeffs.per_scenario),
                    sum(nom.energy_centi_kwh[i]*values[i] for i in elig))
        if incumbent_rank(start) > incumbent_rank(best_vals): best_vals = start
    z_star = min(sum(s.energy_centi_kwh[i] * best_vals[i] for i in elig) for s in coeffs.per_scenario)
    final_status = "FEASIBLE"

    # Phase 2: fix z >= z_star, maximize nominal energy (warm-started from Phase 1)
    model.Add(z >= z_star)
    nom_expr = sum(nom.energy_centi_kwh[i] * x[i] for i in elig)
    model.Maximize(nom_expr)
    model.ClearHints()
    for i in elig:
        model.AddHint(x[i], best_vals[i])
    model.AddHint(z, z_star)
    p2_budget = time_limit_s * 0.30
    solver2 = _configure_solver(p2_budget, threads, seed)
    st2 = solver2.Solve(model)
    if st2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        best_vals = {i: int(solver2.Value(x[i])) for i in elig}
        nom_star = int(round(solver2.ObjectiveValue()))
        if st1 == cp_model.OPTIMAL and st2 == cp_model.OPTIMAL:
            final_status = "OPTIMAL"
        else:
            final_status = "FEASIBLE"

        # Phase 3: minimize nominal cost at exact (z_star, nom_star)
        model.Add(nom_expr >= nom_star)
        model.Minimize(sum(nom.cost_vnd[i] * x[i] for i in elig))
        model.ClearHints()
        for i in elig:
            model.AddHint(x[i], best_vals[i])
        model.AddHint(z, z_star)
        p3_budget = time_limit_s * 0.15
        solver3 = _configure_solver(p3_budget, threads, seed)
        st3 = solver3.Solve(model)
        if st3 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            best_vals = {i: int(solver3.Value(x[i])) for i in elig}
        if st3 != cp_model.OPTIMAL:
            final_status = "FEASIBLE"

    chosen = tuple(sorted(universe.candidates[i].candidate_id for i in elig if best_vals[i] == 1))
    ev = evaluate_fixed_layout_across_scenarios("R2_robust_maxmin", chosen, universe, coeffs, max_panels=max_panels)
    nom_cost = sum(nom.cost_vnd[i] for i in elig if best_vals[i] == 1)
    return RobustSolveResult(
        "R2_robust_maxmin",
        "EMPTY_ROBUST" if len(chosen) == 0 else final_status,
        "ROBUST_MAXMIN_UNIVERSE",
        chosen,
        len(chosen),
        ev.worst_case_energy_centi_kwh,
        ev.nominal_energy_centi_kwh,
        nom_cost,
        (perf_counter_ns() - t0) / 1e6,
        coeffs.scenario_set.scenario_set_sha,
        universe.universe_sha,
        notes=("Time limit reached before optimality was proven; returning a feasible layout.",) if final_status != "OPTIMAL" else (),
    )


def solve_r3_robust_cvar(
    universe: CandidateUniverse,
    coeffs: ScenarioCoefficients,
    *,
    alpha: float = 0.75,
    max_panels: int | None = None,
    min_panels: int = 0,
    time_limit_s: float = 3.0,
    threads: int = 1,
    seed: int = 20261206,
) -> RobustSolveResult:
    """R3 (Experimental non-probabilistic): Exact integer lower-tail CVaR over equal-weight scenarios.

    For q = max(1, floor((1 - alpha) * |S|)), maximizes sum of the q smallest scenario energies
    via exact linear formulation max_{eta, d >= 0} q * eta - sum_s d_s  s.t.  d_s >= eta - E_s(x),
    subject to hard feasibility across ALL scenarios s in S_design.
    """
    t0 = perf_counter_ns()
    nom = coeffs.per_scenario[coeffs.nominal_index]
    model, elig, x, _ = _build_hard_model(universe, coeffs.per_scenario, max_panels=max_panels, min_panels=min_panels)
    if not elig and min_panels == 0:
        return RobustSolveResult(
            "R3_robust_cvar", "EMPTY_ROBUST", "EXPERIMENTAL_SCENARIO_CVAR", (), 0, 0, 0, 0,
            (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
            is_experimental_non_probabilistic=True,
            notes=("Experimental non-probabilistic equal-weight scenario tail; no common eligible candidates.",),
        )

    s_count = len(coeffs.per_scenario)
    q = max(1, int(math.floor((1.0 - alpha) * s_count + 1e-9)))
    max_possible_e = max((sum(s.energy_centi_kwh[i] for i in elig) for s in coeffs.per_scenario), default=0)
    eta = model.NewIntVar(0, max(0, max_possible_e), "cvar_eta")
    d_vars = [model.NewIntVar(0, max(0, max_possible_e), f"cvar_d_{k}") for k in range(s_count)]
    for k, s in enumerate(coeffs.per_scenario):
        e_expr = sum(s.energy_centi_kwh[i] * x[i] for i in elig)
        model.Add(d_vars[k] >= eta - e_expr)

    cvar_sum_expr = q * eta - sum(d_vars)
    model.Maximize(cvar_sum_expr)
    solver1 = _configure_solver(max(0.1, time_limit_s * 0.70), threads, seed)
    st1 = solver1.Solve(model)
    if st1 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return RobustSolveResult(
            "R3_robust_cvar", "INFEASIBLE_ROBUST" if st1 == cp_model.INFEASIBLE else _status_name(st1),
            "EXPERIMENTAL_SCENARIO_CVAR", (), 0, 0, 0, 0,
            (perf_counter_ns() - t0) / 1e6, coeffs.scenario_set.scenario_set_sha, universe.universe_sha,
            is_experimental_non_probabilistic=True,
            notes=("Hard constraints infeasible across design scenarios; never relaxed.",),
        )

    cvar_star = int(round(solver1.ObjectiveValue()))
    best_vals = {i: int(solver1.Value(x[i])) for i in elig}
    final_status = _status_name(st1)

    # Phase 2 nominal tie-break at exact CVaR optimum
    model.Add(cvar_sum_expr >= cvar_star)
    model.Maximize(sum(nom.energy_centi_kwh[i] * x[i] for i in elig))
    for i in elig:
        model.AddHint(x[i], best_vals[i])
    solver2 = _configure_solver(max(0.1, time_limit_s * 0.30), threads, seed)
    st2 = solver2.Solve(model)
    if st2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        best_vals = {i: int(solver2.Value(x[i])) for i in elig}
        if st1 == cp_model.OPTIMAL and st2 == cp_model.OPTIMAL:
            final_status = "OPTIMAL"

    chosen = tuple(sorted(universe.candidates[i].candidate_id for i in elig if best_vals[i] == 1))
    ev = evaluate_fixed_layout_across_scenarios("R3_robust_cvar", chosen, universe, coeffs, max_panels=max_panels, cvar_alpha=alpha)
    nom_cost = sum(nom.cost_vnd[i] for i in elig if best_vals[i] == 1)
    return RobustSolveResult(
        "R3_robust_cvar",
        "EMPTY_ROBUST" if len(chosen) == 0 else final_status,
        "EXPERIMENTAL_SCENARIO_CVAR",
        chosen,
        len(chosen),
        ev.worst_case_energy_centi_kwh,
        ev.nominal_energy_centi_kwh,
        nom_cost,
        (perf_counter_ns() - t0) / 1e6,
        coeffs.scenario_set.scenario_set_sha,
        universe.universe_sha,
        is_experimental_non_probabilistic=True,
        notes=(f"Experimental non-probabilistic discrete CVaR over worst q={q}/{s_count} equal-weight scenarios.",),
    )


def run_diagnostic_illegal_per_scenario_reopt(
    universe: CandidateUniverse,
    coeffs: ScenarioCoefficients,
    nominal_chosen_ids: tuple[str, ...],
    *,
    max_panels: int | None = None,
    time_limit_s: float = 1.0,
    seed: int = 20261206,
) -> tuple[dict[str, Any], dict[str, GeometricMatchReport]]:
    """Separate what-if per-scenario re-optimization (NEVER scored as a fixed robust layout!).

    Returns:
      - diagnostic_summary: shows how much re-optimizing per scenario overstates worst-case energy vs fixed x.
      - reopt_matches: 1-1 geometric matches against nominal_chosen_ids for ASK_ENGINEER retention analysis.
    """
    cand_by_id = {c.candidate_id: c for c in universe.candidates}
    nom_panels = [cand_by_id[cid] for cid in nominal_chosen_ids]
    per_s_energies: dict[str, int] = {}
    matches: dict[str, GeometricMatchReport] = {}

    for s in coeffs.per_scenario:
        model, elig, x, _ = _build_hard_model(universe, [s], max_panels=max_panels)
        if not elig:
            per_s_energies[s.spec.scenario_id] = 0
            matches[s.spec.scenario_id] = match_layouts_1to1(nom_panels, [])
            continue
        model.Maximize(sum(s.energy_centi_kwh[i] * x[i] for i in elig))
        solver = _configure_solver(time_limit_s, 1, seed)
        st = solver.Solve(model)
        if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            chosen_s = [universe.candidates[i] for i in elig if solver.Value(x[i]) == 1]
            e_s = sum(s.energy_centi_kwh[i] for i in elig if solver.Value(x[i]) == 1)
        else:
            chosen_s = []
            e_s = 0
        per_s_energies[s.spec.scenario_id] = e_s
        matches[s.spec.scenario_id] = match_layouts_1to1(
            nom_panels, chosen_s, budget_reduced=(s.spec.budget_scale < 1.0),
        )

    vals = list(per_s_energies.values())
    retentions = [
        m.retention_all_old for sid, m in matches.items()
        if m.retention_all_old is not None and sid != coeffs.per_scenario[coeffs.nominal_index].spec.scenario_id
    ]
    summary = {
        "warning": "DIAGNOSTIC_ONLY_NOT_A_FIXED_LAYOUT: panels moved between scenarios; invalid for fixed-layout robustness claims.",
        "worst_case_reopt_energy_kwh": round(min(vals) / 100.0, 2) if vals else 0.0,
        "mean_reopt_energy_kwh": round((sum(vals) / len(vals)) / 100.0, 2) if vals else 0.0,
        "min_whatif_retention_all_old": round(min(retentions), 6) if retentions else 1.0,
        "per_scenario_energy_kwh": {k: round(v / 100.0, 2) for k, v in per_s_energies.items()},
    }
    return summary, matches


class EngineerQuestion(ResearchModel):
    question_id: str = Field(min_length=1, max_length=64)
    criticality: Literal["CRITICAL", "HIGH", "MEDIUM"]
    trigger_code: str = Field(min_length=1, max_length=64)
    scenario_witness_id: str = Field(min_length=1, max_length=64)
    metric_value: float
    prompt: str = Field(min_length=5, max_length=400)


class EngineerReviewGateResult(ResearchModel):
    decision: Literal["ASK_ENGINEER", "PROCEED_WITH_ADVISORY_CHECKS"]
    triggers: list[str] = Field(default_factory=list)
    ranked_questions: list[EngineerQuestion] = Field(default_factory=list)
    summary_note: str


_CRIT_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2}


def evaluate_engineer_review_gate(
    snapshot: SceneSnapshot,
    nominal_eval: FixedLayoutRobustEval,
    robust_eval: FixedLayoutRobustEval,
    robust_result: RobustSolveResult,
    *,
    reopt_matches: dict[str, GeometricMatchReport] | None = None,
    scale_confirmed: bool | None = None,
    geometry_confirmed: bool | None = None,
    max_energy_swing_pct: float = 5.0,
    min_retention_pct: float = 90.0,
) -> EngineerReviewGateResult:
    """Typed ASK_ENGINEER decision gate (§9.5) — deterministic, witness-backed, ranked by criticality then swing."""
    questions: list[EngineerQuestion] = []
    triggers: list[str] = []

    is_scale_ok = (
        snapshot.geometry.calibration.confirmation_state == "ENGINEER_CONFIRMED"
        if scale_confirmed is None
        else scale_confirmed
    )
    is_geom_ok = (
        snapshot.geometry.confirmation_state == "ENGINEER_CONFIRMED"
        if geometry_confirmed is None
        else geometry_confirmed
    )

    if not is_scale_ok or not is_geom_ok:
        triggers.append("UNCONFIRMED_GEOMETRY_OR_SCALE")
        questions.append(EngineerQuestion(
            question_id="q_confirm_scale_geom",
            criticality="CRITICAL",
            trigger_code="UNCONFIRMED_GEOMETRY_OR_SCALE",
            scenario_witness_id="s0_nominal",
            metric_value=100.0,
            prompt="Confirm on-site measured roof edge dimensions and obstacle footprint coordinates before accepting layout.",
        ))

    if robust_result.raw_status in ("INFEASIBLE_ROBUST", "EMPTY_ROBUST") or robust_eval.panel_count == 0:
        triggers.append("EMPTY_OR_INFEASIBLE_ROBUST_SET")
        questions.append(EngineerQuestion(
            question_id="q_infeasible_robust",
            criticality="CRITICAL",
            trigger_code="EMPTY_OR_INFEASIBLE_ROBUST_SET",
            scenario_witness_id=robust_eval.worst_scenario_id,
            metric_value=0.0,
            prompt=(
                f"No non-empty layout survives all design perturbations (witness: {robust_eval.worst_scenario_id}). "
                "Verify exact roof setbacks, obstacle clearances, or budget ceiling before re-running."
            ),
        ))

    # Hard feasibility failure of nominal layout under perturbed scenarios
    failed_nom = [o for o in nominal_eval.per_scenario if not o.hard_feasible]
    if failed_nom:
        triggers.append("NOMINAL_HARD_VIOLATION_UNDER_UNCERTAINTY")
        witness = failed_nom[0]
        fail_rate_pct = round((len(failed_nom) / max(1, nominal_eval.n_scenarios)) * 100.0, 2)
        reasons_str = ", ".join(witness.violation_reasons)
        questions.append(EngineerQuestion(
            question_id="q_nominal_hard_fail",
            criticality="CRITICAL",
            trigger_code="NOMINAL_HARD_VIOLATION_UNDER_UNCERTAINTY",
            scenario_witness_id=witness.scenario_id,
            metric_value=fail_rate_pct,
            prompt=(
                f"Nominal layout violates hard constraints ({reasons_str}) in {len(failed_nom)}/{nominal_eval.n_scenarios} "
                f"scenarios (e.g. {witness.scenario_id}). Confirm physical measurements or adopt robust layout R2."
            ),
        ))

    # Energy swing > threshold across scenarios
    if robust_eval.energy_swing_pct > max_energy_swing_pct:
        triggers.append("ENERGY_SWING_EXCEEDS_THRESHOLD")
        questions.append(EngineerQuestion(
            question_id="q_energy_swing",
            criticality="HIGH",
            trigger_code="ENERGY_SWING_EXCEEDS_THRESHOLD",
            scenario_witness_id=robust_eval.worst_scenario_id,
            metric_value=round(robust_eval.energy_swing_pct, 2),
            prompt=(
                f"Fixed robust layout annual energy swings by {robust_eval.energy_swing_pct:.1f}% across perturbations "
                f"(worst witness: {robust_eval.worst_scenario_id}). Verify obstacle heights and local irradiance assumptions."
            ),
        ))

    # What-if reoptimization retention < threshold
    if reopt_matches:
        worst_ret = 1.0
        worst_ret_sid = "s0_nominal"
        for sid, rep in reopt_matches.items():
            if rep.retention_all_old is not None and rep.retention_all_old < worst_ret:
                worst_ret = rep.retention_all_old
                worst_ret_sid = sid
        if worst_ret * 100.0 < min_retention_pct:
            triggers.append("LAYOUT_RETENTION_BELOW_THRESHOLD")
            questions.append(EngineerQuestion(
                question_id="q_retention_churn",
                criticality="MEDIUM",
                trigger_code="LAYOUT_RETENTION_BELOW_THRESHOLD",
                scenario_witness_id=worst_ret_sid,
                metric_value=round((1.0 - worst_ret) * 100.0, 2),
                prompt=(
                    f"Optimal layout panel retention drops to {worst_ret * 100.0:.1f}% under {worst_ret_sid}. "
                    "Confirm boundary/setback tolerances to avoid mid-project redesign churn."
                ),
            ))

    ranked = sorted(questions, key=lambda q: (_CRIT_ORDER[q.criticality], -q.metric_value, q.question_id))
    decision: Literal["ASK_ENGINEER", "PROCEED_WITH_ADVISORY_CHECKS"] = (
        "ASK_ENGINEER" if ranked else "PROCEED_WITH_ADVISORY_CHECKS"
    )
    note = (
        f"ASK_ENGINEER triggered ({len(ranked)} item(s): {', '.join(triggers)})."
        if ranked
        else "No robustness gate triggers fired; advisory structural/fire/electrical sign-off still required."
    )
    return EngineerReviewGateResult(
        decision=decision,
        triggers=triggers,
        ranked_questions=ranked,
        summary_note=note,
    )
