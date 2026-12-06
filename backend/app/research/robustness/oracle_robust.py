"""Strictly independent exact integer robust max-min oracle (n <= 14 across scenarios).

INDEPENDENCE GUARANTEE:
- Imports ONLY Python standard library + app.research.evaluation.oracle (itself stdlib-only).
- NEVER imports app.services.*, app.research.layout.*, shapely, ortools, or cv2.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.research.evaluation.oracle import OracleScene, compute_oracle_eligibility_and_edges


@dataclass(frozen=True)
class RobustOracleScenario:
    scenario_id: str
    scene: OracleScene
    is_nominal: bool = False


@dataclass(frozen=True)
class RobustOracleResult:
    status: Literal["EXACT_ROBUST_OPTIMAL", "EMPTY_FEASIBLE", "INFEASIBLE_ROBUST"]
    chosen_ids: tuple[str, ...]
    panel_count: int
    worst_case_energy_centi_kwh: int
    nominal_energy_centi_kwh: int
    per_scenario_energy_centi_kwh: dict[str, int]
    feasible_subsets_count: int


def solve_robust_maxmin_exact_oracle(
    scenarios: tuple[RobustOracleScenario, ...],
    *,
    max_n: int = 14,
) -> RobustOracleResult:
    """Exact exhaustive bitmask enumeration over all subsets feasible in EVERY scenario s in S.

    Maximizes:
      1. worst_case_energy = min_{s in S} sum_{i in x} e_{i,s}
      2. nominal_energy    = sum_{i in x} e_{i,nominal}
      3. -nominal_cost
      4. lexicographically smallest chosen_ids tuple
    """
    if not scenarios:
        raise ValueError("scenarios must be non-empty.")
    base_ids = tuple(c.candidate_id for c in scenarios[0].scene.candidates)
    n = len(base_ids)
    if n > max_n:
        raise ValueError(f"Robust exact oracle limited to n <= {max_n}, got n={n}.")

    nom_idx = next((i for i, sc in enumerate(scenarios) if sc.is_nominal), 0)

    # Precompute intersection of eligibility and union of conflict edges across ALL scenarios
    common_elig = set(range(n))
    union_adj = [0] * n
    scen_energies: list[list[int]] = []
    scen_costs: list[list[int]] = []
    scen_budgets: list[int] = []

    for sc in scenarios:
        if tuple(c.candidate_id for c in sc.scene.candidates) != base_ids:
            raise ValueError("All scenarios in a RobustOracleScenario tuple must share identical candidate ordering.")
        elig, edges = compute_oracle_eligibility_and_edges(sc.scene)
        common_elig &= set(elig)
        for u, v in edges:
            union_adj[u] |= (1 << v)
            union_adj[v] |= (1 << u)
        scen_energies.append([c.energy_centi_kwh for c in sc.scene.candidates])
        scen_costs.append([c.cost_vnd for c in sc.scene.candidates])
        scen_budgets.append(sc.scene.budget_vnd)

    elig_list = sorted(common_elig)
    m = len(elig_list)
    pos_map = {orig: k for k, orig in enumerate(elig_list)}
    adj_m = [0] * m
    for k, orig in enumerate(elig_list):
        for orig2 in elig_list:
            if (union_adj[orig] >> orig2) & 1:
                adj_m[k] |= (1 << pos_map[orig2])

    s_count = len(scenarios)
    best_key: tuple | None = None
    best_mask = 0
    best_per_s: list[int] = [0] * s_count
    feasible_subsets = 0

    cur_e = [0] * s_count
    cur_c = [0] * s_count

    def _dfs(idx: int, chosen_mask: int, forbidden_mask: int) -> None:
        nonlocal best_key, best_mask, best_per_s, feasible_subsets
        if idx == m:
            feasible_subsets += 1
            worst_e = min(cur_e)
            nom_e = cur_e[nom_idx]
            nom_c = cur_c[nom_idx]
            chosen_tuple = tuple(sorted(base_ids[elig_list[k]] for k in range(m) if (chosen_mask >> k) & 1))
            comp = (worst_e, nom_e, -nom_c, chosen_tuple)
            if best_key is None or comp[:3] > best_key[:3] or (comp[:3] == best_key[:3] and comp[3] < best_key[3]):
                best_key = comp
                best_mask = chosen_mask
                best_per_s = list(cur_e)
            return

        # Branch 1: exclude idx
        _dfs(idx + 1, chosen_mask, forbidden_mask)

        # Branch 2: include idx iff no conflict in ANY scenario and within budget in EVERY scenario
        bit = 1 << idx
        if not (forbidden_mask & bit):
            orig = elig_list[idx]
            if all(cur_c[s] + scen_costs[s][orig] <= scen_budgets[s] for s in range(s_count)):
                for s in range(s_count):
                    cur_e[s] += scen_energies[s][orig]
                    cur_c[s] += scen_costs[s][orig]
                _dfs(idx + 1, chosen_mask | bit, forbidden_mask | adj_m[idx])
                for s in range(s_count):
                    cur_e[s] -= scen_energies[s][orig]
                    cur_c[s] -= scen_costs[s][orig]

    _dfs(0, 0, 0)

    if best_key is None:
        return RobustOracleResult("INFEASIBLE_ROBUST", (), 0, 0, 0, {}, 0)

    chosen_ids = tuple(sorted(base_ids[elig_list[k]] for k in range(m) if (best_mask >> k) & 1))
    per_s_dict = {scenarios[s].scenario_id: best_per_s[s] for s in range(s_count)}
    status: Literal["EXACT_ROBUST_OPTIMAL", "EMPTY_FEASIBLE"] = "EMPTY_FEASIBLE" if len(chosen_ids) == 0 else "EXACT_ROBUST_OPTIMAL"
    return RobustOracleResult(
        status=status,
        chosen_ids=chosen_ids,
        panel_count=len(chosen_ids),
        worst_case_energy_centi_kwh=min(best_per_s),
        nominal_energy_centi_kwh=best_per_s[nom_idx],
        per_scenario_energy_centi_kwh=per_s_dict,
        feasible_subsets_count=feasible_subsets,
    )
