"""Mask, vector, boundary, topology, and cluster-bootstrap metrics for CV track (§6)."""
from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np
from shapely.geometry import Polygon


def mask_iou_dice(pred: np.ndarray, gold: np.ndarray) -> dict[str, float | bool | None]:
    """Compute IoU, Dice, precision, recall, area relative error on boolean/uint8 masks.

    - Positive cases (gold_pixels > 0): empty/failed pred -> IoU=0.0, Dice=0.0.
    - Negative cases (gold_pixels == 0): IoU/Dice are None (NOT 1.0!), report fp_pixels & empty_correct.
    """
    p = np.asarray(pred, dtype=bool)
    g = np.asarray(gold, dtype=bool)
    if p.shape != g.shape:
        raise ValueError(f"Mask shape mismatch: pred={p.shape} vs gold={g.shape}")
    g_sum = int(np.count_nonzero(g))
    p_sum = int(np.count_nonzero(p))
    if g_sum == 0:
        return {
            "is_positive": False,
            "iou": None,
            "dice": None,
            "precision": None,
            "recall": None,
            "area_rel_error": None,
            "fp_pixels": p_sum,
            "fp_area_frac": float(p_sum / max(1, p.size)),
            "empty_correct": p_sum == 0,
        }
    inter = int(np.count_nonzero(p & g))
    union = int(np.count_nonzero(p | g))
    iou = float(inter / union) if union > 0 else 0.0
    dice = float(2 * inter / (p_sum + g_sum)) if (p_sum + g_sum) > 0 else 0.0
    prec = float(inter / p_sum) if p_sum > 0 else 0.0
    rec = float(inter / g_sum)
    area_rel_err = float(abs(p_sum - g_sum) / g_sum)
    return {
        "is_positive": True,
        "iou": iou,
        "dice": dice,
        "precision": prec,
        "recall": rec,
        "area_rel_error": area_rel_err,
        "fp_pixels": None,
        "fp_area_frac": None,
        "empty_correct": None,
    }


def _extract_boundary(mask: np.ndarray) -> np.ndarray:
    """1-pixel inner morphological boundary of a binary mask."""
    u8 = (np.asarray(mask, dtype=bool)).astype(np.uint8)
    if not np.any(u8):
        return np.zeros_like(u8, dtype=bool)
    kernel = np.ones((3, 3), dtype=np.uint8)
    eroded = cv2.erode(u8, kernel, iterations=1)
    return (u8 - eroded) > 0


def boundary_metrics(
    pred: np.ndarray,
    gold: np.ndarray,
    tolerances_px: tuple[int, ...] = (1, 2, 4),
) -> dict[str, float | None]:
    """Boundary F1 at declared pixel tolerances + symmetric Hausdorff95 in px.

    Empty predicted boundary on a positive gold case yields F1=0.0 and hausdorff95_px=None.
    """
    b_pred = _extract_boundary(pred)
    b_gold = _extract_boundary(gold)
    n_pred = int(np.count_nonzero(b_pred))
    n_gold = int(np.count_nonzero(b_gold))

    out: dict[str, float | None] = {}
    if n_gold == 0:
        for tol in tolerances_px:
            out[f"bf1_{tol}px"] = None
        out["hausdorff95_px"] = None
        return out
    if n_pred == 0:
        for tol in tolerances_px:
            out[f"bf1_{tol}px"] = 0.0
        out["hausdorff95_px"] = None
        return out

    # Distance from any pixel to nearest gold/pred boundary pixel
    dt_to_gold = cv2.distanceTransform((~b_gold).astype(np.uint8), cv2.DIST_L2, 5)
    dt_to_pred = cv2.distanceTransform((~b_pred).astype(np.uint8), cv2.DIST_L2, 5)

    d_p2g = dt_to_gold[b_pred]
    d_g2p = dt_to_pred[b_gold]

    for tol in tolerances_px:
        prec = float(np.mean(d_p2g <= float(tol)))
        rec = float(np.mean(d_g2p <= float(tol)))
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        out[f"bf1_{tol}px"] = f1

    hd95 = float(max(np.percentile(d_p2g, 95), np.percentile(d_g2p, 95)))
    out["hausdorff95_px"] = hd95
    return out


def rasterize_vector_polygons(
    width_px: int,
    height_px: int,
    outer_polygons_px: list[list[tuple[float, float]]],
    hole_polygons_px: list[list[tuple[float, float]]],
) -> np.ndarray:
    """Rasterize predicted vector polygons (with holes subtracted) into original pixel frame."""
    mask = np.zeros((height_px, width_px), dtype=np.uint8)
    for ring in outer_polygons_px:
        if len(ring) >= 3:
            pts = np.rint(np.asarray(ring, dtype=np.float64)).astype(np.int32)
            cv2.fillPoly(mask, [pts], 1)
    for hole in hole_polygons_px:
        if len(hole) >= 3:
            pts = np.rint(np.asarray(hole, dtype=np.float64)).astype(np.int32)
            cv2.fillPoly(mask, [pts], 0)
    return mask


def vector_topology_summary(
    outer_polygons_px: list[list[tuple[float, float]]],
    hole_polygons_px: list[list[tuple[float, float]]],
    gold_hole_count: int,
) -> dict[str, Any]:
    """Validate ring topology without silent buffer(0) repair; report hole recall and vertex count."""
    valid_outer = True
    valid_holes = True
    outer_polys: list[Polygon] = []
    vertex_count = 0

    if not outer_polygons_px:
        valid_outer = False
    for ring in outer_polygons_px:
        vertex_count += len(ring)
        if len(ring) < 3:
            valid_outer = False
            continue
        poly = Polygon(ring)
        if not poly.is_valid or poly.area <= 0:
            valid_outer = False
        outer_polys.append(poly)

    for hole in hole_polygons_px:
        vertex_count += len(hole)
        if len(hole) < 3:
            valid_holes = False
            continue
        hpoly = Polygon(hole)
        if not hpoly.is_valid or hpoly.area <= 0:
            valid_holes = False
        elif not any(op.is_valid and op.buffer(1e-6).covers(hpoly) for op in outer_polys):
            valid_holes = False

    pred_holes = len(hole_polygons_px)
    hole_recall = None if gold_hole_count == 0 else min(1.0, pred_holes / gold_hole_count)
    extra_holes = max(0, pred_holes - gold_hole_count)
    missing_holes = max(0, gold_hole_count - pred_holes)

    return {
        "topology_valid": bool(valid_outer and valid_holes and len(outer_polys) > 0),
        "part_count": len(outer_polygons_px),
        "vertex_count": vertex_count,
        "pred_hole_count": pred_holes,
        "gold_hole_count": gold_hole_count,
        "hole_recall": hole_recall,
        "missing_holes": missing_holes,
        "extra_holes": extra_holes,
    }


def cluster_bootstrap_paired(
    deltas_by_family: dict[str, list[float]],
    *,
    resamples: int = 1000,
    seed: int = 20261206,
) -> dict[str, Any]:
    """Deterministic cluster bootstrap resampling by family_id (never treating same-family crops as independent)."""
    families = sorted(deltas_by_family.keys())
    family_means = np.array([float(np.mean(deltas_by_family[f])) for f in families], dtype=np.float64)
    n_fam = len(families)
    if n_fam == 0:
        return {"n_families": 0, "mean": None, "median": None, "ci95_low": None, "ci95_high": None}

    mean_val = float(np.mean(family_means))
    median_val = float(np.median(family_means))
    if n_fam < 2:
        return {
            "n_families": n_fam,
            "mean": mean_val,
            "median": median_val,
            "ci95_low": None,
            "ci95_high": None,
            "note": "Too few independent families for bootstrap CI.",
        }
    rng = np.random.Generator(np.random.PCG64(seed))
    idx = rng.integers(0, n_fam, size=(resamples, n_fam))
    boot_means = family_means[idx].mean(axis=1)
    lo, hi = np.percentile(boot_means, [2.5, 97.5])
    return {
        "n_families": n_fam,
        "mean": round(mean_val, 6),
        "median": round(median_val, 6),
        "ci95_low": round(float(lo), 6),
        "ci95_high": round(float(hi), 6),
        "resamples": resamples,
        "seed": seed,
    }
