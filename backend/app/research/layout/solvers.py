"""Finite layout solver arms on matched CandidateUniverse (§7.2, §7.3).

Arms:
- L1_sort_grid: Exact top-k sort ONLY on single disjoint equal-cost grid (proven optimal by exchange argument).
- L2_greedy_graph: Conflict-aware descending greedy (never claims optimal / gap=0).
- L3_swap_graph: Greedy + bounded deterministic 1->1, 1->2, and 2->1 local swap improvement (max 1000 moves).
- L4_cpsat_graph: Google OR-Tools CP-SAT integer constraint programming on finite conflict graph, with
  64-bit overflow guards, exact bound/gap reporting, sequential epsilon-constraint preservation, and
  strict separation of raw solver status vs finite scope.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from time import perf_counter_ns
from typing import Literal

from ortools.sat.python import cp_model

from app.research.contracts import CandidatePanel, CandidateUniverse, SolveResult

MAX_INT64_SAFE = (1 << 61) - 1


def _eligible_map(universe: CandidateUniverse) -> tuple[list[int], dict[int, int], list[set[int]]]:
    """Return (eligible_orig_indices, orig_to_pos, adjacency_sets_over_orig_indices)."""
    n = len(universe.candidates)
    elig = [i for i, c in enumerate(universe.candidates) if c.eligible]
    elig_set = set(elig)
    adj: list[set[int]] = [set() for _ in range(n)]
    for u, v in universe.conflict_edges:
        if u in elig_set and v in elig_set:
            adj[u].add(v)
            adj[v].add(u)
    return elig, {orig: pos for pos, orig in enumerate(elig)}, adj


class LayoutSolver(ABC):
    arm_id: str

    @abstractmethod
    def solve(
        self,
        universe: CandidateUniverse,
        *,
        budget_vnd: int,
        objective: Literal["max_energy", "min_cost", "epsilon_repair"] = "max_energy",
        target_energy_kwh_year: float | None = None,
        preserved_ids: frozenset[str] = frozenset(),
        energy_floor_centi_kwh: int | None = None,
        time_limit_s: float = 3.0,
        threads: int = 1,
        seed: int = 20261206,
    ) -> SolveResult:
        """Solve layout selection strictly on the frozen finite CandidateUniverse."""


class ExactDisjointSortSolver(LayoutSolver):
    """L1: Mathematically exact O(n log n) sort for conflict-free equal-cost additive grids."""

    def __init__(self, arm_id: str = "L1_sort_grid") -> None:
        self.arm_id = arm_id

    def solve(
        self,
        universe: CandidateUniverse,
        *,
        budget_vnd: int,
        objective: Literal["max_energy", "min_cost", "epsilon_repair"] = "max_energy",
        target_energy_kwh_year: float | None = None,
        preserved_ids: frozenset[str] = frozenset(),
        energy_floor_centi_kwh: int | None = None,
        time_limit_s: float = 3.0,
        threads: int = 1,
        seed: int = 20261206,
    ) -> SolveResult:
        t0 = perf_counter_ns()
        elig_idx, _, _ = _eligible_map(universe)
        if not elig_idx:
            status = "INFEASIBLE_IN_UNIVERSE" if (objective == "min_cost" and (target_energy_kwh_year or 0) > 0) else "NO_CANDIDATE_IN_SEARCH"
            return SolveResult(
                arm_id=self.arm_id, raw_status=status, scope="SINGLE_DISJOINT_GRID",
                solver_backend="exact_sort", elapsed_wall_ms=(perf_counter_ns() - t0) / 1e6,
                seed=seed, workers=1, universe_sha=universe.universe_sha,
            )

        cands = [universe.candidates[i] for i in elig_idx]
        if universe.conflict_edges:
            raise ValueError("ExactDisjointSortSolver requires a conflict-free single grid (0 conflict edges).")
        costs = {c.cost_vnd for c in cands}
        if len(costs) != 1:
            raise ValueError("ExactDisjointSortSolver requires identical positive panel cost across candidates.")
        unit_cost = next(iter(costs))
        cap = budget_vnd // unit_cost

        ordered = sorted((c for c in cands if c.energy_centi_kwh > 0), key=lambda c: (-c.energy_centi_kwh, c.candidate_id))
        if objective == "min_cost":
            target_ckwh = math.ceil((target_energy_kwh_year or 0.0) * 100.0 - 1e-9)
            chosen: list[CandidatePanel] = []
            acc_e = 0
            for c in ordered[:cap]:
                chosen.append(c)
                acc_e += c.energy_centi_kwh
                if acc_e >= target_ckwh:
                    break
            if acc_e < target_ckwh:
                return SolveResult(
                    arm_id=self.arm_id, raw_status="INFEASIBLE_IN_UNIVERSE", scope="SINGLE_DISJOINT_GRID",
                    solver_backend="exact_sort", elapsed_wall_ms=(perf_counter_ns() - t0) / 1e6,
                    seed=seed, workers=1, universe_sha=universe.universe_sha,
                    notes=[f"Target {target_ckwh} centi-kWh unreachable within cap={cap} (max={acc_e})."],
                )
            chosen_ids = sorted(c.candidate_id for c in chosen)
            total_c = sum(c.cost_vnd for c in chosen)
            return SolveResult(
                arm_id=self.arm_id, raw_status="EXACT_DISJOINT_GRID", scope="SINGLE_DISJOINT_GRID",
                chosen_ids=chosen_ids, panel_count=len(chosen_ids),
                energy_centi_kwh=acc_e, annual_energy_kwh=round(acc_e / 100.0, 2),
                panel_only_cost_vnd=total_c,
                objective_components={"energy_centi_kwh": acc_e, "cost_vnd": total_c},
                bound_kind="EXACT_SORT", bound_value=total_c, absolute_gap=0, relative_gap=0.0,
                solver_backend="exact_sort", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
                seed=seed, workers=1, universe_sha=universe.universe_sha,
            )

        chosen = ordered[:cap]
        chosen_ids = sorted(c.candidate_id for c in chosen)
        total_e = sum(c.energy_centi_kwh for c in chosen)
        total_c = sum(c.cost_vnd for c in chosen)
        status = "EMPTY_FEASIBLE" if len(chosen_ids) == 0 else "EXACT_DISJOINT_GRID"
        return SolveResult(
            arm_id=self.arm_id, raw_status=status, scope="SINGLE_DISJOINT_GRID",
            chosen_ids=chosen_ids, panel_count=len(chosen_ids),
            energy_centi_kwh=total_e, annual_energy_kwh=round(total_e / 100.0, 2),
            panel_only_cost_vnd=total_c,
            objective_components={"energy_centi_kwh": total_e, "cost_vnd": total_c},
            bound_kind="EXACT_SORT", bound_value=total_e, absolute_gap=0, relative_gap=0.0,
            solver_backend="exact_sort", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
            seed=seed, workers=1, universe_sha=universe.universe_sha,
        )


def _greedy_select(
    universe: CandidateUniverse,
    budget_vnd: int,
    *,
    objective: str = "max_energy",
    target_ckwh: int | None = None,
) -> tuple[list[int], list[set[int]], list[int]]:
    elig_idx, _, adj = _eligible_map(universe)
    cands = universe.candidates
    costs = {cands[i].cost_vnd for i in elig_idx}
    mixed_cost = len(costs) > 1
    if mixed_cost:
        order = sorted(
            (i for i in elig_idx if cands[i].energy_centi_kwh > 0),
            key=lambda i: (-(cands[i].energy_centi_kwh / cands[i].cost_vnd), -cands[i].energy_centi_kwh, cands[i].candidate_id),
        )
    else:
        order = sorted(
            (i for i in elig_idx if cands[i].energy_centi_kwh > 0),
            key=lambda i: (-cands[i].energy_centi_kwh, cands[i].candidate_id),
        )

    selected: list[int] = []
    sel_set: set[int] = set()
    cur_cost = 0
    cur_e = 0
    for idx in order:
        c = cands[idx]
        if cur_cost + c.cost_vnd > budget_vnd:
            continue
        if any(nb in sel_set for nb in adj[idx]):
            continue
        selected.append(idx)
        sel_set.add(idx)
        cur_cost += c.cost_vnd
        cur_e += c.energy_centi_kwh
        if objective == "min_cost" and target_ckwh is not None and cur_e >= target_ckwh:
            break
    return selected, adj, elig_idx


class GreedyConflictSolver(LayoutSolver):
    """L2: Deterministic conflict-aware greedy heuristic (never claims optimal or gap=0)."""

    def __init__(self, arm_id: str = "L2_greedy_graph") -> None:
        self.arm_id = arm_id

    def solve(
        self,
        universe: CandidateUniverse,
        *,
        budget_vnd: int,
        objective: Literal["max_energy", "min_cost", "epsilon_repair"] = "max_energy",
        target_energy_kwh_year: float | None = None,
        preserved_ids: frozenset[str] = frozenset(),
        energy_floor_centi_kwh: int | None = None,
        time_limit_s: float = 3.0,
        threads: int = 1,
        seed: int = 20261206,
    ) -> SolveResult:
        t0 = perf_counter_ns()
        target_ckwh = math.ceil((target_energy_kwh_year or 0.0) * 100.0 - 1e-9) if objective == "min_cost" else None
        selected, _, elig_idx = _greedy_select(universe, budget_vnd, objective=objective, target_ckwh=target_ckwh)

        if not elig_idx:
            status = "INFEASIBLE_IN_UNIVERSE" if (objective == "min_cost" and (target_ckwh or 0) > 0) else "NO_CANDIDATE_IN_SEARCH"
            return SolveResult(
                arm_id=self.arm_id, raw_status=status, scope="FINITE_CONFLICT_UNIVERSE",
                solver_backend="greedy_python", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
                seed=seed, workers=1, universe_sha=universe.universe_sha,
            )

        cands = universe.candidates
        total_e = sum(cands[i].energy_centi_kwh for i in selected)
        total_c = sum(cands[i].cost_vnd for i in selected)

        if objective == "min_cost" and target_ckwh is not None and total_e < target_ckwh:
            return SolveResult(
                arm_id=self.arm_id, raw_status="INFEASIBLE_IN_UNIVERSE", scope="FINITE_CONFLICT_UNIVERSE",
                solver_backend="greedy_python", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
                seed=seed, workers=1, universe_sha=universe.universe_sha,
                notes=[f"Greedy reached {total_e} < target {target_ckwh} centi-kWh (does NOT prove global infeasibility)."],
            )

        chosen_ids = sorted(cands[i].candidate_id for i in selected)
        status = "EMPTY_FEASIBLE" if len(chosen_ids) == 0 else "GREEDY_HEURISTIC"
        return SolveResult(
            arm_id=self.arm_id, raw_status=status, scope="FINITE_CONFLICT_UNIVERSE",
            chosen_ids=chosen_ids, panel_count=len(chosen_ids),
            energy_centi_kwh=total_e, annual_energy_kwh=round(total_e / 100.0, 2),
            panel_only_cost_vnd=total_c,
            objective_components={"energy_centi_kwh": total_e, "cost_vnd": total_c},
            bound_kind="NONE", bound_value=None, absolute_gap=None, relative_gap=None,
            solver_backend="greedy_python", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
            seed=seed, workers=1, universe_sha=universe.universe_sha,
        )


class GreedyLocalSwapSolver(LayoutSolver):
    """L3: Greedy warm-start + bounded deterministic 1->1, 1->2, and 2->1 local search."""

    def __init__(self, arm_id: str = "L3_swap_graph", max_moves: int = 1000) -> None:
        self.arm_id = arm_id
        self.max_moves = max_moves

    def solve(
        self,
        universe: CandidateUniverse,
        *,
        budget_vnd: int,
        objective: Literal["max_energy", "min_cost", "epsilon_repair"] = "max_energy",
        target_energy_kwh_year: float | None = None,
        preserved_ids: frozenset[str] = frozenset(),
        energy_floor_centi_kwh: int | None = None,
        time_limit_s: float = 3.0,
        threads: int = 1,
        seed: int = 20261206,
    ) -> SolveResult:
        t0 = perf_counter_ns()
        deadline_ns = t0 + int(time_limit_s * 1e9)
        target_ckwh = math.ceil((target_energy_kwh_year or 0.0) * 100.0 - 1e-9) if objective == "min_cost" else None
        selected, adj, elig_idx = _greedy_select(universe, budget_vnd, objective="max_energy")
        if not elig_idx:
            status = "INFEASIBLE_IN_UNIVERSE" if (objective == "min_cost" and (target_ckwh or 0) > 0) else "NO_CANDIDATE_IN_SEARCH"
            return SolveResult(
                arm_id=self.arm_id, raw_status=status, scope="FINITE_CONFLICT_UNIVERSE",
                solver_backend="local_swap_python", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
                seed=seed, workers=1, universe_sha=universe.universe_sha,
            )

        cands = universe.candidates
        sel_set = set(selected)
        cur_cost = sum(cands[i].cost_vnd for i in sel_set)
        cur_e = sum(cands[i].energy_centi_kwh for i in sel_set)

        attempted = 0
        accepted = 0
        timed_out = False

        # Track for each unselected node how many selected neighbors conflict with it
        improved = True
        while improved and attempted < self.max_moves:
            if perf_counter_ns() >= deadline_ns:
                timed_out = True
                break
            improved = False
            # Compute conflict list with sel_set for all eligible unselected candidates
            unsel_by_blocker: dict[int, list[int]] = {}
            unsel_free: list[int] = []
            for v in elig_idx:
                if v in sel_set or cands[v].energy_centi_kwh <= 0:
                    continue
                blockers = [u for u in adj[v] if u in sel_set]
                if len(blockers) == 0:
                    unsel_free.append(v)
                elif len(blockers) == 1:
                    unsel_by_blocker.setdefault(blockers[0], []).append(v)

            # 0 -> 1 opportunistic add if budget allows
            for v in sorted(unsel_free, key=lambda i: (-cands[i].energy_centi_kwh, cands[i].candidate_id)):
                attempted += 1
                if cur_cost + cands[v].cost_vnd <= budget_vnd:
                    sel_set.add(v)
                    cur_cost += cands[v].cost_vnd
                    cur_e += cands[v].energy_centi_kwh
                    accepted += 1
                    improved = True
                    break
            if improved:
                continue

            # 1 -> 2 and 1 -> 1 swap
            for u in sorted(sel_set, key=lambda i: (cands[i].energy_centi_kwh, cands[i].candidate_id)):
                if perf_counter_ns() >= deadline_ns or attempted >= self.max_moves:
                    break
                cands_u = sorted(
                    unsel_by_blocker.get(u, []) + unsel_free,
                    key=lambda i: (-cands[i].energy_centi_kwh, cands[i].candidate_id),
                )
                rem_budget = budget_vnd - (cur_cost - cands[u].cost_vnd)
                best_move: tuple[int, tuple[int, ...]] | None = None

                # Try 1 -> 2 pairs first (up to top 24 neighbors for O(1) per node)
                top_n = cands_u[:24]
                for a_idx in range(len(top_n)):
                    v1 = top_n[a_idx]
                    attempted += 1
                    # 1 -> 1 check
                    if cands[v1].cost_vnd <= rem_budget and cands[v1].energy_centi_kwh > cands[u].energy_centi_kwh:
                        gain = cands[v1].energy_centi_kwh - cands[u].energy_centi_kwh
                        if best_move is None or gain > best_move[0]:
                            best_move = (gain, (v1,))
                    for b_idx in range(a_idx + 1, len(top_n)):
                        v2 = top_n[b_idx]
                        if v2 in adj[v1]:
                            continue
                        attempted += 1
                        pair_c = cands[v1].cost_vnd + cands[v2].cost_vnd
                        pair_e = cands[v1].energy_centi_kwh + cands[v2].energy_centi_kwh
                        if pair_c <= rem_budget and pair_e > cands[u].energy_centi_kwh:
                            gain = pair_e - cands[u].energy_centi_kwh
                            if best_move is None or gain > best_move[0]:
                                best_move = (gain, (v1, v2))
                        if attempted >= self.max_moves:
                            break
                    if attempted >= self.max_moves:
                        break

                if best_move is not None:
                    sel_set.remove(u)
                    cur_cost -= cands[u].cost_vnd
                    cur_e -= cands[u].energy_centi_kwh
                    for v in best_move[1]:
                        sel_set.add(v)
                        cur_cost += cands[v].cost_vnd
                        cur_e += cands[v].energy_centi_kwh
                    accepted += 1
                    improved = True
                    break
            if improved:
                continue

            # 2 -> 1 swap for unselected nodes blocked by exactly 2 selected nodes
            for v in sorted(elig_idx, key=lambda i: (-cands[i].energy_centi_kwh, cands[i].candidate_id)):
                if v in sel_set or attempted >= self.max_moves or perf_counter_ns() >= deadline_ns:
                    continue
                blockers = [u for u in adj[v] if u in sel_set]
                if len(blockers) == 2:
                    attempted += 1
                    u1, u2 = blockers
                    new_cost = cur_cost - cands[u1].cost_vnd - cands[u2].cost_vnd + cands[v].cost_vnd
                    new_e = cur_e - cands[u1].energy_centi_kwh - cands[u2].energy_centi_kwh + cands[v].energy_centi_kwh
                    if new_cost <= budget_vnd and new_e > cur_e:
                        sel_set.remove(u1)
                        sel_set.remove(u2)
                        sel_set.add(v)
                        cur_cost = new_cost
                        cur_e = new_e
                        accepted += 1
                        improved = True
                        break

        if objective == "min_cost" and target_ckwh is not None:
            # Trim lowest-energy panels while staying >= target_ckwh
            if cur_e < target_ckwh:
                return SolveResult(
                    arm_id=self.arm_id, raw_status="INFEASIBLE_IN_UNIVERSE", scope="FINITE_CONFLICT_UNIVERSE",
                    solver_backend="local_swap_python", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
                    seed=seed, workers=1, universe_sha=universe.universe_sha,
                    objective_components={"attempted_moves": attempted, "accepted_moves": accepted},
                )
            for u in sorted(sel_set, key=lambda i: (cands[i].energy_centi_kwh, -cands[i].cost_vnd, cands[i].candidate_id)):
                if cur_e - cands[u].energy_centi_kwh >= target_ckwh:
                    sel_set.remove(u)
                    cur_e -= cands[u].energy_centi_kwh
                    cur_cost -= cands[u].cost_vnd

        chosen_ids = sorted(cands[i].candidate_id for i in sel_set)
        status = "EMPTY_FEASIBLE" if len(chosen_ids) == 0 else "LOCAL_SWAP_HEURISTIC"
        return SolveResult(
            arm_id=self.arm_id, raw_status=status, scope="FINITE_CONFLICT_UNIVERSE",
            chosen_ids=chosen_ids, panel_count=len(chosen_ids),
            energy_centi_kwh=cur_e, annual_energy_kwh=round(cur_e / 100.0, 2),
            panel_only_cost_vnd=cur_cost,
            objective_components={
                "energy_centi_kwh": cur_e,
                "cost_vnd": cur_cost,
                "attempted_moves": attempted,
                "accepted_moves": accepted,
            },
            bound_kind="NONE", bound_value=None, absolute_gap=None, relative_gap=None,
            solver_backend="local_swap_python", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
            timed_out=timed_out, seed=seed, workers=1, universe_sha=universe.universe_sha,
        )


class CPSATConflictSolver(LayoutSolver):
    """L4: Exact/bounded Google OR-Tools CP-SAT on finite conflict graph."""

    def __init__(self, arm_id: str = "L4_cpsat_graph", scope: str = "FINITE_CONFLICT_UNIVERSE") -> None:
        self.arm_id = arm_id
        self.scope = scope

    def _build_base_model(
        self,
        universe: CandidateUniverse,
        elig_idx: list[int],
        budget_vnd: int,
    ) -> tuple[cp_model.CpModel, dict[int, cp_model.IntVar]]:
        cands = universe.candidates
        total_cost_sum = sum(cands[i].cost_vnd for i in elig_idx)
        total_energy_sum = sum(cands[i].energy_centi_kwh for i in elig_idx)
        if total_cost_sum > MAX_INT64_SAFE or total_energy_sum > MAX_INT64_SAFE or budget_vnd > MAX_INT64_SAFE:
            raise OverflowError("CP-SAT integer coefficient sum exceeds safe 64-bit bound.")

        model = cp_model.CpModel()
        xs = {i: model.NewBoolVar(f"x_{i}") for i in elig_idx}
        elig_set = set(elig_idx)
        for u, v in universe.conflict_edges:
            if u in elig_set and v in elig_set:
                model.Add(xs[u] + xs[v] <= 1)
        model.Add(sum(xs[i] * cands[i].cost_vnd for i in elig_idx) <= budget_vnd)
        return model, xs

    def _make_solver(self, time_limit_s: float, threads: int, seed: int) -> cp_model.CpSolver:
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = float(time_limit_s)
        solver.parameters.num_search_workers = max(1, int(threads))
        solver.parameters.random_seed = int(seed)
        return solver

    def solve(
        self,
        universe: CandidateUniverse,
        *,
        budget_vnd: int,
        objective: Literal["max_energy", "min_cost", "epsilon_repair"] = "max_energy",
        target_energy_kwh_year: float | None = None,
        preserved_ids: frozenset[str] = frozenset(),
        energy_floor_centi_kwh: int | None = None,
        time_limit_s: float = 3.0,
        threads: int = 1,
        seed: int = 20261206,
        hint_ids: frozenset[str] = frozenset(),
    ) -> SolveResult:
        t0 = perf_counter_ns()
        elig_idx, _, _ = _eligible_map(universe)
        if not elig_idx:
            status = "INFEASIBLE_IN_UNIVERSE" if (objective == "min_cost" and (target_energy_kwh_year or 0) > 0) else "NO_CANDIDATE_IN_SEARCH"
            return SolveResult(
                arm_id=self.arm_id, raw_status=status, scope=self.scope,
                solver_backend="ortools_cpsat", elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
                seed=seed, workers=threads, universe_sha=universe.universe_sha,
            )

        cands = universe.candidates
        model, xs = self._build_base_model(universe, elig_idx, budget_vnd)

        # Optional warm-start hints (never hard constraints!)
        if hint_ids:
            for i in elig_idx:
                model.AddHint(xs[i], 1 if cands[i].candidate_id in hint_ids else 0)

        is_min = False
        notes: list[str] = []
        if objective == "min_cost":
            is_min = True
            target_ckwh = math.ceil((target_energy_kwh_year or 0.0) * 100.0 - 1e-9)
            model.Add(sum(xs[i] * cands[i].energy_centi_kwh for i in elig_idx) >= target_ckwh)
            model.Minimize(sum(xs[i] * cands[i].cost_vnd for i in elig_idx))
        elif objective == "epsilon_repair":
            if energy_floor_centi_kwh is not None:
                model.Add(sum(xs[i] * cands[i].energy_centi_kwh for i in elig_idx) >= int(energy_floor_centi_kwh))
            # Maximize preserved count strictly as integer objective (sequential tie-break below if OPTIMAL)
            pres_vars = [xs[i] for i in elig_idx if cands[i].candidate_id in preserved_ids]
            model.Maximize(sum(pres_vars) if pres_vars else sum(xs[i] * cands[i].energy_centi_kwh for i in elig_idx))
        else:
            model.Maximize(sum(xs[i] * cands[i].energy_centi_kwh for i in elig_idx))

        solver = self._make_solver(time_limit_s, threads, seed)
        raw_code = solver.Solve(model)
        raw_name = solver.StatusName(raw_code)
        attempts = 1

        if raw_code not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            mapped = "INFEASIBLE" if raw_code == cp_model.INFEASIBLE else ("MODEL_INVALID" if raw_code == cp_model.MODEL_INVALID else "TIMEOUT")
            return SolveResult(
                arm_id=self.arm_id, raw_status=mapped, scope=self.scope,
                solver_backend="ortools_cpsat", attempts=attempts,
                elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
                timed_out=(raw_code == cp_model.UNKNOWN),
                seed=seed, workers=threads, universe_sha=universe.universe_sha,
                notes=[f"CP-SAT finished with raw status {raw_name}."],
            )

        selected_idx = [i for i in elig_idx if solver.Value(xs[i]) == 1]
        best_obj = int(round(solver.ObjectiveValue()))
        best_bound = int(round(solver.BestObjectiveBound()))

        # Sequential Phase 2 tie-break for epsilon_repair: fix preserved count == best_obj, then maximize energy!
        if objective == "epsilon_repair" and preserved_ids and raw_code == cp_model.OPTIMAL:
            rem_s = max(0.1, time_limit_s - (perf_counter_ns() - t0) / 1e9)
            m2, xs2 = self._build_base_model(universe, elig_idx, budget_vnd)
            if energy_floor_centi_kwh is not None:
                m2.Add(sum(xs2[i] * cands[i].energy_centi_kwh for i in elig_idx) >= int(energy_floor_centi_kwh))
            pres_vars2 = [xs2[i] for i in elig_idx if cands[i].candidate_id in preserved_ids]
            m2.Add(sum(pres_vars2) >= best_obj)
            for i in elig_idx:
                m2.AddHint(xs2[i], 1 if i in selected_idx else 0)
            m2.Maximize(sum(xs2[i] * cands[i].energy_centi_kwh for i in elig_idx))
            s2 = self._make_solver(rem_s, threads, seed)
            c2 = s2.Solve(m2)
            attempts += 1
            if c2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                selected_idx = [i for i in elig_idx if s2.Value(xs2[i]) == 1]
                notes.append(f"Sequential phase-2 energy maximization status={s2.StatusName(c2)} with preserved>={best_obj}.")

        chosen_ids = sorted(cands[i].candidate_id for i in selected_idx)
        total_e = sum(cands[i].energy_centi_kwh for i in selected_idx)
        total_c = sum(cands[i].cost_vnd for i in selected_idx)
        pres_cnt = sum(1 for cid in chosen_ids if cid in preserved_ids)

        # Exact gap in integer objective units
        if is_min:
            abs_gap = max(0, best_obj - best_bound)
            rel_gap = abs_gap / max(1, abs(best_obj))
            bound_kind = "SOLVER_LOWER_BOUND"
        else:
            abs_gap = max(0, best_bound - best_obj)
            rel_gap = abs_gap / max(1, abs(best_obj))
            bound_kind = "SOLVER_UPPER_BOUND"

        final_status = "EMPTY_FEASIBLE" if (len(chosen_ids) == 0 and raw_code == cp_model.OPTIMAL and objective != "min_cost") else (
            "OPTIMAL" if raw_code == cp_model.OPTIMAL else "FEASIBLE"
        )
        return SolveResult(
            arm_id=self.arm_id,
            raw_status=final_status,
            scope=self.scope,
            chosen_ids=chosen_ids,
            panel_count=len(chosen_ids),
            energy_centi_kwh=total_e,
            annual_energy_kwh=round(total_e / 100.0, 2),
            panel_only_cost_vnd=total_c,
            objective_components={
                "energy_centi_kwh": total_e,
                "cost_vnd": total_c,
                "preserved_count": pres_cnt,
                "raw_cp_objective": best_obj,
            },
            bound_kind=bound_kind,
            bound_value=best_bound,
            absolute_gap=abs_gap,
            relative_gap=round(rel_gap, 8),
            solver_backend="ortools_cpsat",
            attempts=attempts,
            elapsed_wall_ms=round((perf_counter_ns() - t0) / 1e6, 3),
            timed_out=(raw_code == cp_model.FEASIBLE),
            seed=seed,
            workers=threads,
            universe_sha=universe.universe_sha,
            notes=notes,
        )
