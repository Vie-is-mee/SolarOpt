"""Geometric 1-1 maximum-cardinality minimum-displacement panel matching (§7.3).

Never uses panel ID set intersection (`old_ids & new_ids`) or many-to-one matching.
Matches old and new panels strictly by world XY center, face lineage, spec revision,
physical dimensions, and canonical rotation modulo 180° (when physically symmetric).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.optimize import linear_sum_assignment

from app.research.contracts import CandidatePanel


def canonical_angle_diff_deg(a_deg: float, b_deg: float, *, symmetric_180: bool = True) -> float:
    period = 180.0 if symmetric_180 else 360.0
    half = period / 2.0
    return abs(((a_deg - b_deg + half) % period) - half)


def geometric_panels_compatible(
    old: CandidatePanel,
    new: CandidatePanel,
    *,
    center_tol_m: float = 0.02,
    dims_tol_m: float = 0.02,
    angle_tol_deg: float = 0.01,
    symmetric_180: bool = True,
) -> tuple[bool, float]:
    """Return (compatible, center_distance_m) in common world frame with explicit face lineage."""
    if old.face_id != new.face_id:
        return False, float("inf")
    if old.spec_revision != new.spec_revision:
        return False, float("inf")
    if old.mount != new.mount:
        return False, float("inf")
    if (
        abs(old.physical_dims_m[0] - new.physical_dims_m[0]) > dims_tol_m
        or abs(old.physical_dims_m[1] - new.physical_dims_m[1]) > dims_tol_m
    ):
        return False, float("inf")
    if canonical_angle_diff_deg(old.rotation_deg, new.rotation_deg, symmetric_180=symmetric_180) > angle_tol_deg:
        return False, float("inf")
    dist = math.hypot(old.center_xy_m[0] - new.center_xy_m[0], old.center_xy_m[1] - new.center_xy_m[1])
    if dist > center_tol_m + 1e-12:
        return False, float("inf")
    return True, dist


@dataclass(frozen=True)
class GeometricMatchReport:
    old_count: int
    new_count: int
    matched_count: int
    still_eligible_old_count: int | None
    matched_pairs: list[tuple[str, str, float]]   # (old_id, new_id, displacement_m)
    removed_old_ids: list[str]
    added_new_ids: list[str]
    retention_all_old: float | None
    retention_eligible_old: float | None
    jaccard: float | None
    total_operations: int
    removal_reasons: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "old_count": self.old_count,
            "new_count": self.new_count,
            "matched_count": self.matched_count,
            "still_eligible_old_count": self.still_eligible_old_count,
            "removed_count": len(self.removed_old_ids),
            "added_count": len(self.added_new_ids),
            "total_operations": self.total_operations,
            "retention_all_old": round(self.retention_all_old, 6) if self.retention_all_old is not None else None,
            "retention_eligible_old": (
                round(self.retention_eligible_old, 6) if self.retention_eligible_old is not None else None
            ),
            "jaccard": round(self.jaccard, 6) if self.jaccard is not None else None,
            "matched_pairs": [
                {"old_id": o, "new_id": n, "displacement_m": round(d, 6)} for o, n, d in self.matched_pairs
            ],
            "removed_old_ids": self.removed_old_ids,
            "added_new_ids": self.added_new_ids,
            "removal_reasons": self.removal_reasons,
        }


def match_layouts_1to1(
    old_panels: list[CandidatePanel],
    new_panels: list[CandidatePanel],
    *,
    center_tol_m: float = 0.02,
    dims_tol_m: float = 0.02,
    angle_tol_deg: float = 0.01,
    symmetric_180: bool = True,
    old_eligibility_reasons: dict[str, str] | None = None,
    budget_reduced: bool = False,
) -> GeometricMatchReport:
    """Exact 1-1 maximum-cardinality, minimum-displacement bipartite matching."""
    # Sort deterministically for stable tie-breaking
    olds = sorted(old_panels, key=lambda p: p.candidate_id)
    news = sorted(new_panels, key=lambda p: p.candidate_id)
    n_old, n_new = len(olds), len(news)

    if n_old == 0 and n_new == 0:
        return GeometricMatchReport(
            old_count=0, new_count=0, matched_count=0, still_eligible_old_count=0,
            matched_pairs=[], removed_old_ids=[], added_new_ids=[],
            retention_all_old=None, retention_eligible_old=None, jaccard=None,
            total_operations=0, removal_reasons={},
        )

    matched_pairs: list[tuple[str, str, float]] = []
    matched_old_idx: set[int] = set()
    matched_new_idx: set[int] = set()

    if n_old > 0 and n_new > 0:
        # Build augmented cost matrix: each matched edge has cost (-1000.0 + dist_m),
        # unmatched dummy assignment has cost 0.0. Minimizing total cost strictly maximizes
        # cardinality first, then minimizes total displacement!
        big_reward = 1000.0
        cost = np.full((n_old, n_new), 1e9, dtype=np.float64)
        valid_edge = np.zeros((n_old, n_new), dtype=bool)
        dists = np.full((n_old, n_new), float("inf"), dtype=np.float64)

        for i, op in enumerate(olds):
            for j, np_ in enumerate(news):
                ok, d = geometric_panels_compatible(
                    op, np_,
                    center_tol_m=center_tol_m,
                    dims_tol_m=dims_tol_m,
                    angle_tol_deg=angle_tol_deg,
                    symmetric_180=symmetric_180,
                )
                if ok:
                    valid_edge[i, j] = True
                    dists[i, j] = d
                    # Tiny deterministic index tie-breaker << 1e-9 m
                    cost[i, j] = -big_reward + d + (i * 1e-12 + j * 1e-15)

        # Augment with n_old dummy columns of cost 0 so unmatched rows don't force invalid edges
        aug = np.zeros((n_old, n_new + n_old), dtype=np.float64)
        aug[:, :n_new] = cost
        row_ind, col_ind = linear_sum_assignment(aug)
        for r, c in zip(row_ind.tolist(), col_ind.tolist()):
            if c < n_new and valid_edge[r, c]:
                matched_old_idx.add(r)
                matched_new_idx.add(c)
                matched_pairs.append((olds[r].candidate_id, news[c].candidate_id, float(dists[r, c])))

    matched_pairs.sort(key=lambda t: (t[0], t[1]))
    removed_ids = [olds[i].candidate_id for i in range(n_old) if i not in matched_old_idx]
    added_ids = [news[j].candidate_id for j in range(n_new) if j not in matched_new_idx]

    # Classify removal reasons conservatively (never guess causality if ambiguous)
    reasons: dict[str, str] = {}
    elig_count: int | None = None
    if old_eligibility_reasons is not None:
        elig_count = sum(1 for op in olds if old_eligibility_reasons.get(op.candidate_id) == "eligible")
    for oid in removed_ids:
        if old_eligibility_reasons and oid in old_eligibility_reasons:
            r = old_eligibility_reasons[oid]
            if r != "eligible":
                reasons[oid] = r
            elif budget_reduced:
                reasons[oid] = "budget"
            else:
                reasons[oid] = "optimizer_choice"
        else:
            reasons[oid] = "budget" if budget_reduced else "unknown"

    matched_n = len(matched_pairs)
    union_n = n_old + n_new - matched_n
    retention_all = (matched_n / n_old) if n_old > 0 else None
    retention_elig = (matched_n / elig_count) if (elig_count is not None and elig_count > 0) else None
    jaccard = (matched_n / union_n) if union_n > 0 else None

    return GeometricMatchReport(
        old_count=n_old,
        new_count=n_new,
        matched_count=matched_n,
        still_eligible_old_count=elig_count,
        matched_pairs=matched_pairs,
        removed_old_ids=removed_ids,
        added_new_ids=added_ids,
        retention_all_old=retention_all,
        retention_eligible_old=retention_elig,
        jaccard=jaccard,
        total_operations=len(removed_ids) + len(added_ids),
        removal_reasons=reasons,
    )
