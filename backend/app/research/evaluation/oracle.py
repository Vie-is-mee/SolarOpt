"""Strictly independent integer-millimeter geometry & exhaustive bitmask oracle (n <= 18).

INDEPENDENCE GUARANTEE:
- Imports ONLY Python standard library modules (dataclasses, math, typing).
- NEVER imports app.services.*, app.research.layout.*, shapely, ortools, or cv2.
- All geometric containment, hole/obstacle exclusion, pairwise overlap, Euclidean gap,
  and exhaustive combinatorial optimization run in exact integer arithmetic (mm, centi-kWh, VND).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class IntRect:
    """Axis-aligned closed rectangle [x0, x1] x [y0, y1] in exact integer millimeters."""
    x0: int
    y0: int
    x1: int
    y1: int

    def __post_init__(self) -> None:
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise ValueError(f"Degenerate IntRect: {self}")

    @property
    def area_mm2(self) -> int:
        return (self.x1 - self.x0) * (self.y1 - self.y0)

    def shrink(self, margin_mm: int) -> "IntRect | None":
        if margin_mm < 0:
            raise ValueError("margin_mm must be >= 0")
        nx0, ny0 = self.x0 + margin_mm, self.y0 + margin_mm
        nx1, ny1 = self.x1 - margin_mm, self.y1 - margin_mm
        if nx1 <= nx0 or ny1 <= ny0:
            return None
        return IntRect(nx0, ny0, nx1, ny1)

    def expand(self, margin_mm: int) -> "IntRect":
        if margin_mm < 0:
            raise ValueError("margin_mm must be >= 0")
        return IntRect(self.x0 - margin_mm, self.y0 - margin_mm, self.x1 + margin_mm, self.y1 + margin_mm)

    def intersection_area_mm2(self, other: "IntRect") -> int:
        ix0 = max(self.x0, other.x0)
        iy0 = max(self.y0, other.y0)
        ix1 = min(self.x1, other.x1)
        iy1 = min(self.y1, other.y1)
        if ix1 <= ix0 or iy1 <= iy0:
            return 0
        return (ix1 - ix0) * (iy1 - iy0)

    def squared_distance_mm2(self, other: "IntRect") -> int:
        """Exact squared Euclidean distance between two axis-aligned rectangles in mm^2."""
        dx = max(0, max(self.x0 - other.x1, other.x0 - self.x1))
        dy = max(0, max(self.y0 - other.y1, other.y0 - self.y1))
        return dx * dx + dy * dy

    def conflicts_with(self, other: "IntRect", gap_mm: int) -> bool:
        """True iff rectangles have positive overlap area OR Euclidean distance < gap_mm.

        Boundary contact (area == 0 and d == 0) is allowed ONLY when gap_mm == 0.
        """
        if gap_mm < 0:
            raise ValueError("gap_mm must be >= 0")
        if self.intersection_area_mm2(other) > 0:
            return True
        if gap_mm == 0:
            return False
        return self.squared_distance_mm2(other) < gap_mm * gap_mm


def rect_contained_in_union_minus_forbidden(
    rect: IntRect,
    allowed_rects: tuple[IntRect, ...],
    forbidden_rects: tuple[IntRect, ...],
) -> bool:
    """Exact integer coordinate-compression test: rect subseteq (Union(allowed) \\ Union(forbidden)).

    Every elementary cell inside `rect` must be covered by at least one `allowed` rect
    and covered by ZERO `forbidden` rects. Zero floating-point arithmetic.
    """
    if not allowed_rects:
        return False
    xs_set = {rect.x0, rect.x1}
    ys_set = {rect.y0, rect.y1}
    for r in allowed_rects + forbidden_rects:
        if rect.x0 < r.x0 < rect.x1:
            xs_set.add(r.x0)
        if rect.x0 < r.x1 < rect.x1:
            xs_set.add(r.x1)
        if rect.y0 < r.y0 < rect.y1:
            ys_set.add(r.y0)
        if rect.y0 < r.y1 < rect.y1:
            ys_set.add(r.y1)
    xs = sorted(xs_set)
    ys = sorted(ys_set)

    for ix in range(len(xs) - 1):
        cx0, cx1 = xs[ix], xs[ix + 1]
        for iy in range(len(ys) - 1):
            cy0, cy1 = ys[iy], ys[iy + 1]
            # Check if elementary cell [cx0, cx1] x [cy0, cy1] is covered by any allowed rect
            in_allowed = any(
                a.x0 <= cx0 and cx1 <= a.x1 and a.y0 <= cy0 and cy1 <= a.y1
                for a in allowed_rects
            )
            if not in_allowed:
                return False
            # Check if covered by any forbidden rect (positive overlap with forbidden)
            in_forbidden = any(
                f.x0 <= cx0 and cx1 <= f.x1 and f.y0 <= cy0 and cy1 <= f.y1
                for f in forbidden_rects
            )
            if in_forbidden:
                return False
    return True


@dataclass(frozen=True)
class OracleCandidate:
    candidate_id: str
    rect: IntRect
    energy_centi_kwh: int
    cost_vnd: int
    face_id: str = "base"


@dataclass(frozen=True)
class OracleScene:
    case_id: str
    # Allowed installable region AFTER setback + edge reserve (as exact union of axis-aligned IntRects)
    usable_rects: tuple[IntRect, ...]
    # Forbidden regions: holes + obstacles expanded by clearance + no-go zones
    forbidden_rects: tuple[IntRect, ...]
    gap_mm: int
    budget_vnd: int
    candidates: tuple[OracleCandidate, ...]
    target_energy_centi_kwh: int | None = None


@dataclass(frozen=True)
class OracleSolveResult:
    status: Literal["EXACT_EXHAUSTIVE", "EMPTY_FEASIBLE", "INFEASIBLE_IN_UNIVERSE", "NO_CANDIDATE_IN_SEARCH"]
    chosen_ids: tuple[str, ...]
    panel_count: int
    energy_centi_kwh: int
    cost_vnd: int
    preserved_count: int
    eligible_indices: tuple[int, ...]
    conflict_edges: tuple[tuple[int, int], ...]
    subsets_evaluated: int


def compute_oracle_eligibility_and_edges(scene: OracleScene) -> tuple[tuple[int, ...], tuple[tuple[int, int], ...]]:
    """Independently compute exact eligible candidate indices and complete pairwise conflict graph."""
    eligible: list[int] = []
    for idx, cand in enumerate(scene.candidates):
        if cand.cost_vnd <= 0:
            raise ValueError(f"Candidate {cand.candidate_id} has non-positive cost {cand.cost_vnd}.")
        if cand.energy_centi_kwh < 0:
            raise ValueError(f"Candidate {cand.candidate_id} has negative energy {cand.energy_centi_kwh}.")
        if rect_contained_in_union_minus_forbidden(cand.rect, scene.usable_rects, scene.forbidden_rects):
            eligible.append(idx)

    edges: list[tuple[int, int]] = []
    n = len(scene.candidates)
    for i in range(n):
        ri = scene.candidates[i].rect
        for j in range(i + 1, n):
            if ri.conflicts_with(scene.candidates[j].rect, scene.gap_mm):
                edges.append((i, j))
    return tuple(eligible), tuple(edges)


def solve_exact_bitmask(
    scene: OracleScene,
    *,
    objective: Literal["max_energy", "min_cost", "epsilon_repair"] = "max_energy",
    preserved_ids: frozenset[str] = frozenset(),
    energy_floor_centi_kwh: int | None = None,
    max_n: int = 18,
) -> OracleSolveResult:
    """Exact exhaustive bitmask enumeration over all independent feasible subsets (n <= max_n).

    Lexicographic tie-breaking (strictly deterministic):
    - max_energy:     maximize energy, minimize cost, minimize sorted chosen_ids tuple
    - min_cost:       satisfy energy >= target, minimize cost, maximize energy, minimize sorted chosen_ids
    - epsilon_repair: satisfy energy >= floor, maximize preserved, maximize energy, minimize cost, minimize chosen_ids
    """
    n = len(scene.candidates)
    if n > max_n:
        raise ValueError(f"Exact oracle limited to n <= {max_n}, got n={n}.")

    eligible, edges = compute_oracle_eligibility_and_edges(scene)
    if not eligible:
        if objective == "min_cost" and (scene.target_energy_centi_kwh or 0) > 0:
            return OracleSolveResult("INFEASIBLE_IN_UNIVERSE", (), 0, 0, 0, 0, eligible, edges, 0)
        if objective == "epsilon_repair" and (energy_floor_centi_kwh or 0) > 0:
            return OracleSolveResult("INFEASIBLE_IN_UNIVERSE", (), 0, 0, 0, 0, eligible, edges, 0)
        return OracleSolveResult("NO_CANDIDATE_IN_SEARCH", (), 0, 0, 0, 0, eligible, edges, 0)

    eligible_set = set(eligible)
    elig_list = list(eligible)
    m = len(elig_list)
    pos_map = {orig_i: k for k, orig_i in enumerate(elig_list)}

    adj_mask = [0] * m
    for u, v in edges:
        if u in eligible_set and v in eligible_set:
            ku, kv = pos_map[u], pos_map[v]
            adj_mask[ku] |= (1 << kv)
            adj_mask[kv] |= (1 << ku)

    cands = [scene.candidates[i] for i in elig_list]
    energies = [c.energy_centi_kwh for c in cands]
    costs = [c.cost_vnd for c in cands]
    is_pres = [1 if c.candidate_id in preserved_ids else 0 for c in cands]
    ids = [c.candidate_id for c in cands]

    best_key: tuple | None = None
    best_mask = 0
    best_stats = (0, 0, 0, 0)  # (count, energy, cost, preserved)
    subsets_evaluated = 0

    target = scene.target_energy_centi_kwh if objective == "min_cost" else energy_floor_centi_kwh

    def _dfs(idx: int, chosen_mask: int, forbidden_mask: int, cur_e: int, cur_c: int, cur_p: int, cur_cnt: int) -> None:
        nonlocal best_key, best_mask, best_stats, subsets_evaluated
        if idx == m:
            subsets_evaluated += 1
            if objective == "min_cost":
                if target is not None and cur_e < target:
                    return
                chosen_tuple = tuple(sorted(ids[k] for k in range(m) if (chosen_mask >> k) & 1))
                key = (-cur_c, cur_e, tuple(reversed(chosen_tuple)))  # maximize key -> min cost, max energy
                # Compare with exact tie-breaker: smaller chosen_tuple wins
                comp = (-cur_c, cur_e, chosen_tuple)
                if best_key is None or (comp[0], comp[1]) > (best_key[0], best_key[1]) or (
                    (comp[0], comp[1]) == (best_key[0], best_key[1]) and comp[2] < best_key[2]
                ):
                    best_key = comp
                    best_mask = chosen_mask
                    best_stats = (cur_cnt, cur_e, cur_c, cur_p)
            elif objective == "epsilon_repair":
                if target is not None and cur_e < target:
                    return
                chosen_tuple = tuple(sorted(ids[k] for k in range(m) if (chosen_mask >> k) & 1))
                comp = (cur_p, cur_e, -cur_c, chosen_tuple)
                if best_key is None or comp[:3] > best_key[:3] or (comp[:3] == best_key[:3] and comp[3] < best_key[3]):
                    best_key = comp
                    best_mask = chosen_mask
                    best_stats = (cur_cnt, cur_e, cur_c, cur_p)
            else:  # max_energy
                chosen_tuple = tuple(sorted(ids[k] for k in range(m) if (chosen_mask >> k) & 1))
                comp = (cur_e, -cur_c, chosen_tuple)
                if best_key is None or comp[:2] > best_key[:2] or (comp[:2] == best_key[:2] and comp[2] < best_key[2]):
                    best_key = comp
                    best_mask = chosen_mask
                    best_stats = (cur_cnt, cur_e, cur_c, cur_p)
            return

        # Branch 1: exclude idx
        _dfs(idx + 1, chosen_mask, forbidden_mask, cur_e, cur_c, cur_p, cur_cnt)
        # Branch 2: include idx if not conflicting and within integer budget
        bit = 1 << idx
        if not (forbidden_mask & bit) and (cur_c + costs[idx] <= scene.budget_vnd):
            _dfs(
                idx + 1,
                chosen_mask | bit,
                forbidden_mask | adj_mask[idx],
                cur_e + energies[idx],
                cur_c + costs[idx],
                cur_p + is_pres[idx],
                cur_cnt + 1,
            )

    _dfs(0, 0, 0, 0, 0, 0, 0)

    if best_key is None:
        return OracleSolveResult("INFEASIBLE_IN_UNIVERSE", (), 0, 0, 0, 0, eligible, edges, subsets_evaluated)

    chosen_ids = tuple(sorted(ids[k] for k in range(m) if (best_mask >> k) & 1))
    cnt, total_e, total_c, total_p = best_stats
    status: Literal["EXACT_EXHAUSTIVE", "EMPTY_FEASIBLE"] = "EMPTY_FEASIBLE" if cnt == 0 else "EXACT_EXHAUSTIVE"
    return OracleSolveResult(
        status=status,
        chosen_ids=chosen_ids,
        panel_count=cnt,
        energy_centi_kwh=total_e,
        cost_vnd=total_c,
        preserved_count=total_p,
        eligible_indices=eligible,
        conflict_edges=edges,
        subsets_evaluated=subsets_evaluated,
    )


def verify_oracle_solution_independent(
    scene: OracleScene,
    chosen_ids: tuple[str, ...] | list[str],
    *,
    claimed_energy_centi_kwh: int | None = None,
    claimed_cost_vnd: int | None = None,
) -> tuple[bool, list[str]]:
    """Independently verify any layout on an OracleScene without trusting solver claims."""
    violations: list[str] = []
    if len(chosen_ids) != len(set(chosen_ids)):
        violations.append("duplicate_candidate_id")

    by_id = {c.candidate_id: c for c in scene.candidates}
    chosen: list[OracleCandidate] = []
    for cid in chosen_ids:
        if cid not in by_id:
            violations.append(f"unknown_candidate:{cid}")
        else:
            chosen.append(by_id[cid])

    for c in chosen:
        if c.cost_vnd <= 0:
            violations.append(f"non_positive_cost:{c.candidate_id}")
        if not rect_contained_in_union_minus_forbidden(c.rect, scene.usable_rects, scene.forbidden_rects):
            violations.append(f"outside_or_forbidden:{c.candidate_id}")

    for i in range(len(chosen)):
        for j in range(i + 1, len(chosen)):
            a, b = chosen[i], chosen[j]
            if a.rect.intersection_area_mm2(b.rect) > 0:
                violations.append(f"overlap:{a.candidate_id}:{b.candidate_id}")
            elif a.rect.conflicts_with(b.rect, scene.gap_mm):
                violations.append(f"gap_violation:{a.candidate_id}:{b.candidate_id}")

    total_cost = sum(c.cost_vnd for c in chosen)
    total_energy = sum(c.energy_centi_kwh for c in chosen)
    if total_cost > scene.budget_vnd:
        violations.append(f"budget_exceeded:{total_cost}>{scene.budget_vnd}")
    if scene.target_energy_centi_kwh is not None and total_energy < scene.target_energy_centi_kwh:
        violations.append(f"target_unmet:{total_energy}<{scene.target_energy_centi_kwh}")
    if claimed_energy_centi_kwh is not None and claimed_energy_centi_kwh != total_energy:
        violations.append(f"forged_energy:{claimed_energy_centi_kwh}!={total_energy}")
    if claimed_cost_vnd is not None and claimed_cost_vnd != total_cost:
        violations.append(f"forged_cost:{claimed_cost_vnd}!={total_cost}")

    return len(violations) == 0, violations


# ---------------------------------------------------------------------------
# Hand-solved mathematical control fixtures (required by §5.2 & T05)
# ---------------------------------------------------------------------------
def build_hand_solved_controls() -> dict[str, tuple[OracleScene, dict]]:
    """Three mathematically hand-solved exact controls with known optima."""
    # Control 1: Classic Greedy counterexample (A=9, B=6, C=6; edges AB & AC; budget 2 panels -> opt B+C = 12)
    # Panel size 1000x1000 mm, gap 100 mm, usable [0, 3000] x [0, 2000]
    # B: [100, 1100] x [200, 1200], C: [1400, 2400] x [200, 1200] (gap 300 mm >= 100 mm -> compatible!)
    # A: [750, 1750] x [200, 1200] (overlaps BOTH B and C!)
    c1 = OracleScene(
        case_id="ctrl_01_greedy_counterexample",
        usable_rects=(IntRect(0, 0, 3000, 2000),),
        forbidden_rects=(),
        gap_mm=100,
        budget_vnd=2_000_000,
        candidates=(
            OracleCandidate("A_center_high", IntRect(750, 200, 1750, 1200), energy_centi_kwh=900, cost_vnd=1_000_000),
            OracleCandidate("B_left_med", IntRect(100, 200, 1100, 1200), energy_centi_kwh=600, cost_vnd=1_000_000),
            OracleCandidate("C_right_med", IntRect(1400, 200, 2400, 1200), energy_centi_kwh=600, cost_vnd=1_000_000),
        ),
    )

    # Control 2: Disjoint equal-cost grid (6 non-overlapping panels, budget 3 -> exact top-3 sort == oracle)
    cands_c2 = tuple(
        OracleCandidate(
            f"G_{i}",
            IntRect(200 + i * 1200, 200, 1100 + i * 1200, 1800),
            energy_centi_kwh=e,
            cost_vnd=1_000_000,
        )
        for i, e in enumerate([500, 820, 610, 950, 740, 880])
    )
    c2 = OracleScene(
        case_id="ctrl_02_disjoint_exact_sort",
        usable_rects=(IntRect(0, 0, 8000, 2200),),
        forbidden_rects=(),
        gap_mm=100,
        budget_vnd=3_000_000,
        candidates=cands_c2,
    )

    # Control 3: Boundary & infeasibility controls (zero budget => EMPTY_FEASIBLE; hole excludes center panel)
    c3 = OracleScene(
        case_id="ctrl_03_hole_and_exact_gap_boundary",
        usable_rects=(IntRect(0, 0, 5000, 3000),),
        forbidden_rects=(IntRect(2000, 1000, 3000, 2000),),  # central courtyard hole
        gap_mm=100,
        budget_vnd=3_000_000,
        candidates=(
            OracleCandidate("P_in_hole", IntRect(2100, 1100, 2900, 1900), energy_centi_kwh=999, cost_vnd=1_000_000),
            OracleCandidate("P_left", IntRect(200, 500, 1200, 2000), energy_centi_kwh=700, cost_vnd=1_000_000),
            # Exact gap = 100 mm from P_left (1300 - 1200 = 100 >= 100 -> COMPATIBLE!)
            OracleCandidate("P_exact_gap", IntRect(1300, 500, 1900, 2000), energy_centi_kwh=650, cost_vnd=1_000_000),
            # Gap = 99 mm from P_exact_gap? No, place right of hole at x=3100; conflict with P_right_close (gap 99 mm)
            OracleCandidate("P_right_a", IntRect(3100, 500, 4000, 2000), energy_centi_kwh=800, cost_vnd=1_000_000),
            OracleCandidate("P_right_too_close", IntRect(4099, 500, 4900, 2000), energy_centi_kwh=750, cost_vnd=1_000_000),
        ),
    )

    return {
        c1.case_id: (c1, {"expected_energy_centi_kwh": 1200, "expected_ids": ("B_left_med", "C_right_med"), "greedy_energy_centi_kwh": 900}),
        c2.case_id: (c2, {"expected_energy_centi_kwh": 950 + 880 + 820, "expected_ids": ("G_1", "G_3", "G_5")}),
        c3.case_id: (c3, {"expected_energy_centi_kwh": 800 + 700 + 650, "expected_ids": ("P_exact_gap", "P_left", "P_right_a"), "ineligible_ids": ("P_in_hole",)}),
    }
