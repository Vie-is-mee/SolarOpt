"""T04 tests: CV metrics, raw vs vector GrabCut adapter parity, negative controls, and real OpenCV E02 smoke."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.research.contracts import PixelFrame, PromptSpec
from app.research.cv.adapters import BBoxFillSegmenter, LegacyGrabCutSegmenter
from app.research.cv.benchmark import run_e02_prompt_benchmark
from app.research.cv.metrics import (
    boundary_metrics,
    cluster_bootstrap_paired,
    mask_iou_dice,
    vector_topology_summary,
)
from app.research.cv.synth_renderer import render_synthetic_roof_image
from app.research.cv.transforms import safe_decode_image_bytes

pytestmark = pytest.mark.research


def test_cv_metrics_positive_failure_and_negative_separation():
    gold = np.zeros((40, 40), dtype=np.uint8)
    gold[10:30, 10:30] = 1
    empty = np.zeros_like(gold)

    # Empty prediction on positive roof -> IoU=0, Dice=0, BF1=0, HD95=None
    m_empty = mask_iou_dice(empty, gold)
    assert m_empty["is_positive"] is True
    assert m_empty["iou"] == 0.0 and m_empty["dice"] == 0.0
    b_empty = boundary_metrics(empty, gold, (1, 2, 4))
    assert b_empty["bf1_1px"] == 0.0 and b_empty["hausdorff95_px"] is None

    # Exact match -> IoU=1, BF1=1, HD95=0
    m_exact = mask_iou_dice(gold, gold)
    assert m_exact["iou"] == 1.0 and m_exact["dice"] == 1.0 and m_exact["area_rel_error"] == 0.0
    b_exact = boundary_metrics(gold, gold, (1, 2))
    assert b_exact["bf1_1px"] == 1.0 and b_exact["hausdorff95_px"] == 0.0

    # Negative no-roof case -> IoU/Dice MUST be None (never 1.0!), empty_correct reported
    m_neg_ok = mask_iou_dice(empty, empty)
    assert m_neg_ok["is_positive"] is False
    assert m_neg_ok["iou"] is None and m_neg_ok["empty_correct"] is True and m_neg_ok["fp_pixels"] == 0

    pred_fp = np.zeros_like(gold)
    pred_fp[5:15, 5:15] = 1
    m_neg_fp = mask_iou_dice(pred_fp, empty)
    assert m_neg_fp["iou"] is None and m_neg_fp["empty_correct"] is False and m_neg_fp["fp_pixels"] == 100


def test_vector_topology_rejects_bowtie_and_tracks_holes():
    bowtie = [(0.0, 0.0), (20.0, 20.0), (20.0, 0.0), (0.0, 20.0)]
    t_bad = vector_topology_summary([bowtie], [], gold_hole_count=0)
    assert not t_bad["topology_valid"]

    outer = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0)]
    hole = [(15.0, 15.0), (25.0, 15.0), (25.0, 25.0), (15.0, 25.0)]
    t_ok = vector_topology_summary([outer], [hole], gold_hole_count=1)
    assert t_ok["topology_valid"] and t_ok["hole_recall"] == 1.0 and t_ok["missing_holes"] == 0


def test_real_opencv_grabcut_beats_or_matches_bbox_on_rotated_roof_without_gt_seeds():
    # Rotated roof where axis-aligned bbox includes substantial background triangles
    case = render_synthetic_roof_image(
        case_id="unit_rot",
        family_id="fam_rot",
        split="dev",
        stratum="rotated_rect",
        outer_ring_m=[(5.0, 1.0), (13.0, 5.0), (10.0, 11.0), (2.0, 7.0)],
        holes_m=[],
        gsd_m_per_px=0.05,
        seed=42,
        low_contrast=False,
        add_neighbor_roof=False,
        add_shadow=False,
        jpeg_quality=100,
    )
    decoded = safe_decode_image_bytes(case.image_bytes, frame_id=case.frame.frame_id)
    gt_prompt = next(p for p in case.prompts if p.protocol == "GT_BOX")

    a0 = BBoxFillSegmenter().segment(decoded.rgb, gt_prompt, case.frame)
    a1 = LegacyGrabCutSegmenter(regularize="none").segment(decoded.rgb, gt_prompt, case.frame)
    assert a0.result.status == "OK" and a1.result.status == "OK"
    assert a1.result.topology_valid is True
    # Raw mask and vector mask are both captured and non-empty
    assert np.any(a1.raw_mask) and np.any(a1.vector_mask)
    iou_a0 = mask_iou_dice(a0.vector_mask, case.gold_mask)["iou"]
    iou_a1 = mask_iou_dice(a1.vector_mask, case.gold_mask)["iou"]
    assert iou_a1 > iou_a0, f"Expected GrabCut ({iou_a1:.3f}) > BBox ({iou_a0:.3f}) on clean rotated roof"


def test_cluster_bootstrap_deterministic_and_grouped_by_family():
    deltas = {f"fam_{i}": [0.05 + 0.01 * i, 0.06 + 0.01 * i] for i in range(6)}
    b1 = cluster_bootstrap_paired(deltas, resamples=500, seed=123)
    b2 = cluster_bootstrap_paired(deltas, resamples=500, seed=123)
    assert b1 == b2
    assert b1["n_families"] == 6 and b1["ci95_low"] < b1["mean"] < b1["ci95_high"]


def test_e02_runner_produces_paired_rows_and_separates_negatives(tmp_path: Path):
    pb_manifest = Path(__file__).resolve().parents[3] / "data" / "research" / "georoof_promptbench_v1" / "manifest.jsonl"
    if not pb_manifest.exists():
        pytest.skip("georoof_promptbench_v1 not yet generated")
    out_dir = tmp_path / "e02_dev_smoke"
    summary = run_e02_prompt_benchmark(pb_manifest, out_dir, splits=("dev",), save_overlays=True)
    assert summary["n_positive_cases"] == 8
    assert summary["n_negative_controls"] == 2
    assert (out_dir / "rows.csv").exists()
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "run_manifest.json").exists()
    # Every positive case has 3 prompts * 3 arms = 9 rows -> 72 rows total
    assert summary["n_rows_scored"] == 8 * 3 * 3
    assert len(summary["negative_controls"]) == 2 * 1 * 3


def test_f13_refine_band_preserves_jpeg_soft_edge_gain_and_avoids_aerial_shatter():
    import base64
    import io
    import math
    import cv2
    from PIL import Image, ImageDraw, ImageFilter
    from shapely.geometry import Polygon
    from app.services.roof_extract import TraceRequest, _simplify_valid_outline, data_url, extract_roof

    # 1. High-res JPEG soft-edge angled roof (c1de1b7 use case): must still keep IoU >= 0.96
    w, h = 600, 500
    im = Image.new("RGB", (w, h), "#465460")
    cx, cy, a = w / 2, h / 2, math.radians(18)
    corners = [
        (cx + dx * math.cos(a) - dy * math.sin(a), cy + dx * math.sin(a) + dy * math.cos(a))
        for dx, dy in [(-180, -90), (180, -90), (180, 90), (-180, 90)]
    ]
    ImageDraw.Draw(im).polygon(corners, fill="#a05a46")
    rng = np.random.default_rng(7)
    arr = np.clip(np.array(im, dtype=np.int16) + rng.integers(-12, 13, (h, w, 3)), 0, 255).astype(np.uint8)
    im = Image.fromarray(arr).filter(ImageFilter.GaussianBlur(2.5))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=55)
    url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    rect = [
        max(1.0, (min(xs) - 16) / w * 100.0),
        max(1.0, (min(ys) - 16) / h * 100.0),
        min(98.0, (max(xs) - min(xs) + 32) / w * 100.0),
        min(98.0, (max(ys) - min(ys) + 32) / h * 100.0),
    ]
    res1 = extract_roof(TraceRequest(image_data_url=url, method="grabcut", rect=rect, straighten=False))
    res2 = extract_roof(TraceRequest(image_data_url=url, method="grabcut", rect=rect, straighten=False))
    assert res1["polygon_image_pct"] == res2["polygon_image_pct"]  # determinism
    gold = np.zeros((h, w), np.uint8)
    cv2.fillPoly(gold, [np.int32(corners)], 1)
    pred = np.zeros((h, w), np.uint8)
    pts = np.int32([[p["x"] * w / 100.0, p["y"] * h / 100.0] for p in res1["polygon_image_pct"]])
    cv2.fillPoly(pred, [pts], 1)
    jpeg_iou = mask_iou_dice(pred, gold)["iou"]
    assert jpeg_iou >= 0.96, f"Expected soft-edge JPEG IoU >= 0.96, got {jpeg_iou:.4f}"

    # 2. Crowded aerial roof with identically coloured neighbouring roof in the 3*band outer ring
    ch, cw = 220, 220
    scene = np.full((ch, cw, 3), (65, 78, 70), dtype=np.uint8)
    rng2 = np.random.default_rng(19)
    # Target corrugated-like roof + noisy texture + dark ridge shadow
    cv2.rectangle(scene, (55, 60), (145, 160), (150, 155, 162), -1)
    cv2.rectangle(scene, (95, 60), (112, 160), (88, 92, 98), -1)
    # Adjacent roof of identical colour only 10 px away (falls inside 3*band ring!)
    cv2.rectangle(scene, (155, 45), (210, 175), (150, 155, 162), -1)
    cv2.rectangle(scene, (10, 50), (45, 165), (148, 154, 160), -1)
    scene = np.clip(scene.astype(np.int16) + rng2.integers(-18, 19, scene.shape), 0, 255).astype(np.uint8)
    gold_a = np.zeros((ch, cw), np.uint8)
    cv2.rectangle(gold_a, (55, 60), (145, 160), 1, -1)
    req_a = TraceRequest(
        image_data_url=data_url(scene),
        method="grabcut",
        rect=[52 / cw * 100, 57 / ch * 100, 96 / cw * 100, 106 / ch * 100],
        straighten=False,
    )
    out_a = extract_roof(req_a)
    pts_a = [(p["x"] * cw / 100.0, p["y"] * ch / 100.0) for p in out_a["polygon_image_pct"]]
    assert Polygon(pts_a).is_valid
    pred_a = np.zeros((ch, cw), np.uint8)
    cv2.fillPoly(pred_a, [np.int32(pts_a)], 1)
    aerial_iou = mask_iou_dice(pred_a, gold_a)["iou"]
    assert aerial_iou >= 0.85, f"Expected crowded aerial roof IoU >= 0.85 without shatter, got {aerial_iou:.4f}"

    # 3. _simplify_valid_outline recovers a valid simple polygon when coarse DP would pinch
    pinch = np.zeros((160, 160), np.uint8)
    cv2.rectangle(pinch, (20, 20), (75, 140), 1, -1)
    cv2.rectangle(pinch, (85, 20), (140, 140), 1, -1)
    cv2.rectangle(pinch, (73, 78), (87, 82), 1, -1)  # 5px narrow bridge between wings
    cnts, _ = cv2.findContours(pinch, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    approx = _simplify_valid_outline(cnts[0], 0.02 * cv2.arcLength(cnts[0], True))
    assert len(approx) >= 3 and Polygon(approx).is_valid
