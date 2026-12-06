"""E02 Prompt-Conditioned CV Benchmark Runner (offline, real OpenCV inference).

Enforces:
- Inference phase receives ONLY stripped records (images + frozen prompts + transforms);
  gold masks and gold polygons are loaded strictly in the separate scoring phase.
- Identical prompts and crops across all arms.
- Failures counted as IoU=0 in intent-to-evaluate means; completion rate reported separately.
- Negative no-roof controls scored separately (never mixed into positive roof IoU).
- Saves per-case CSV, summary JSON, RunManifest, and visual PNG overlays.
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from app.research.contracts import (
    PixelFrame,
    PromptSpec,
    RunManifest,
    canonical_json,
    sha256_bytes,
    sha256_canonical,
    utc_now,
)
from app.research.cv.adapters import (
    BBoxFillSegmenter,
    LegacyGrabCutSegmenter,
    SegmentationOutput,
    Segmenter,
    render_cv_overlay,
)
from app.research.cv.metrics import (
    boundary_metrics,
    cluster_bootstrap_paired,
    mask_iou_dice,
    vector_topology_summary,
)
from app.research.cv.transforms import safe_decode_image_bytes
from app.research.registry import load_manifest_jsonl, safe_resolve_under


def build_default_e02_arms() -> list[Segmenter]:
    return [
        BBoxFillSegmenter(),
        LegacyGrabCutSegmenter(regularize="none", arm_id="A1_legacy_grabcut"),
        LegacyGrabCutSegmenter(regularize="orthogonal", arm_id="A1_legacy_grabcut_ortho"),
    ]


def _load_gold_mask(path: Path) -> np.ndarray:
    with Image.open(path) as img:
        return (np.asarray(img.convert("L"), dtype=np.uint8) >= 128).astype(np.uint8)


def _summarize_arm(rows: list[dict[str, Any]], arm_id: str, protocol: str) -> dict[str, Any]:
    sub = [r for r in rows if r["arm_id"] == arm_id and r["protocol"] == protocol]
    n = len(sub)
    if n == 0:
        return {"n_scored": 0}
    raw_ious = [float(r["raw_iou"]) for r in sub]
    vec_ious = [float(r["vector_iou"]) for r in sub]
    vec_dices = [float(r["vector_dice"]) for r in sub]
    bf1_2 = [float(r["vector_bf1_2px"]) for r in sub]
    hd95s = [float(r["vector_hd95_px"]) for r in sub if r["vector_hd95_px"] is not None]
    times = [float(r["total_ms"]) for r in sub]
    completed = sum(1 for r in sub if r["status"] == "OK")
    failed = sum(1 for r in sub if r["status"] != "OK")
    topo_ok = sum(1 for r in sub if r["topology_valid"])
    return {
        "n_scored": n,
        "n_completed": completed,
        "n_failed": failed,
        "completion_rate": round(completed / n, 4),
        "topology_valid_rate": round(topo_ok / n, 4),
        "raw_iou_mean": round(float(np.mean(raw_ious)), 5),
        "raw_iou_median": round(float(np.median(raw_ious)), 5),
        "vector_iou_mean": round(float(np.mean(vec_ious)), 5),
        "vector_iou_median": round(float(np.median(vec_ious)), 5),
        "vector_iou_p10": round(float(np.percentile(vec_ious, 10)), 5),
        "vector_iou_ge_075_count": sum(v >= 0.75 for v in vec_ious),
        "vector_dice_mean": round(float(np.mean(vec_dices)), 5),
        "vector_bf1_2px_mean": round(float(np.mean(bf1_2)), 5),
        "vector_hd95_px_median": round(float(np.median(hd95s)), 3) if hd95s else None,
        "vector_hd95_available_n": len(hd95s),
        "latency_ms_median": round(float(np.median(times)), 3),
        "latency_ms_p95": round(float(np.percentile(times, 95)), 3),
    }


def run_e02_prompt_benchmark(
    manifest_path: Path,
    out_dir: Path,
    *,
    splits: tuple[str, ...] = ("dev", "test_id", "test_ood"),
    arms: list[Segmenter] | None = None,
    save_overlays: bool = True,
    code_sha: str = "research-local",
    env_hash: str | None = None,
    seed: int = 20261206,
) -> dict[str, Any]:
    """Run paired E02 prompt-conditioned CV benchmark (raw mask & vector mask separate)."""
    started = utc_now()
    records, dataset_sha = load_manifest_jsonl(manifest_path)
    data_root = manifest_path.parent
    segmenters = arms or build_default_e02_arms()

    out_dir.mkdir(parents=True, exist_ok=True)
    overlays_dir = out_dir / "overlays"
    if save_overlays:
        overlays_dir.mkdir(parents=True, exist_ok=True)

    selected_recs = [r for r in records if r.split in splits]
    eligible_recs = [r for r in selected_recs if r.eligible]
    excluded_recs = [r for r in selected_recs if not r.eligible]
    neg_recs = [r for r in excluded_recs if r.stratum == "negative_no_roof"]

    # -----------------------------------------------------------------------
    # PHASE 1: Pure inference (reads ONLY stripped records: image + prompt + frame)
    # -----------------------------------------------------------------------
    predictions: dict[tuple[str, str, str], SegmentationOutput] = {}
    prompt_lookup: dict[tuple[str, str], PromptSpec] = {}
    rgb_cache: dict[str, np.ndarray] = {}

    for rec in eligible_recs + neg_recs:
        stripped = rec.strip_labels_for_inference()
        assert stripped["mask_ref"] is None and stripped["gold_ref"] is None
        img_path = safe_resolve_under(data_root, stripped["asset_path"])
        prompt_path = safe_resolve_under(data_root, stripped["prompt_ref"])
        trans_path = safe_resolve_under(data_root, stripped["transform_ref"])

        decoded = safe_decode_image_bytes(img_path.read_bytes(), frame_id=f"{rec.case_id}_dec")
        frame = PixelFrame.model_validate(json.loads(trans_path.read_text(encoding="utf-8")))
        prompts = [PromptSpec.model_validate(p) for p in json.loads(prompt_path.read_text(encoding="utf-8"))]
        rgb_cache[rec.case_id] = decoded.rgb

        for prompt in prompts:
            prompt_lookup[(rec.case_id, prompt.instance_id)] = prompt
            for seg in segmenters:
                out = seg.segment(decoded.rgb, prompt, frame)
                predictions[(rec.case_id, prompt.instance_id, seg.arm_id)] = out

    # -----------------------------------------------------------------------
    # PHASE 2: Independent scoring (reads gold ONLY after inference is frozen)
    # -----------------------------------------------------------------------
    rows: list[dict[str, Any]] = []
    status_counts: dict[str, int] = {}

    for rec in eligible_recs:
        gold_mask = _load_gold_mask(safe_resolve_under(data_root, rec.mask_ref))
        gold_meta = json.loads(safe_resolve_under(data_root, rec.gold_ref).read_text(encoding="utf-8"))
        gold_hole_count = len(gold_meta.get("holes_px", []))
        case_prompts = [p for (cid, _), p in prompt_lookup.items() if cid == rec.case_id]

        for prompt in case_prompts:
            for seg in segmenters:
                pred_out = predictions[(rec.case_id, prompt.instance_id, seg.arm_id)]
                status = pred_out.result.status
                status_counts[status] = status_counts.get(status, 0) + 1

                raw_m = mask_iou_dice(pred_out.raw_mask, gold_mask)
                vec_m = mask_iou_dice(pred_out.vector_mask, gold_mask)
                vec_b = boundary_metrics(pred_out.vector_mask, gold_mask, (1, 2, 4))
                topo = vector_topology_summary(
                    pred_out.result.outer_polygons_px,
                    pred_out.result.hole_polygons_px,
                    gold_hole_count,
                )

                # Failed predictions score 0.0 in intent-to-evaluate metrics
                if status != "OK":
                    raw_iou, vec_iou, vec_dice = 0.0, 0.0, 0.0
                    bf1_1, bf1_2, bf1_4, hd95 = 0.0, 0.0, 0.0, None
                else:
                    raw_iou = float(raw_m["iou"])
                    vec_iou = float(vec_m["iou"])
                    vec_dice = float(vec_m["dice"])
                    bf1_1 = float(vec_b["bf1_1px"])
                    bf1_2 = float(vec_b["bf1_2px"])
                    bf1_4 = float(vec_b["bf1_4px"])
                    hd95 = vec_b["hausdorff95_px"]

                overlay_rel = None
                if save_overlays and prompt.protocol == "GT_BOX":
                    ov = render_cv_overlay(rgb_cache[rec.case_id], gold_mask, pred_out.vector_mask, prompt.box_xyxy_px)
                    ov_name = f"{rec.case_id}_{seg.arm_id}_gtbox.png"
                    Image.fromarray(ov, mode="RGB").save(overlays_dir / ov_name)
                    overlay_rel = f"overlays/{ov_name}"

                rows.append({
                    "case_id": rec.case_id,
                    "family_id": rec.family_id,
                    "split": rec.split,
                    "stratum": rec.stratum,
                    "prompt_instance_id": prompt.instance_id,
                    "protocol": prompt.protocol,
                    "prompt_source": prompt.generation_source,
                    "prompt_hash": prompt.prompt_hash,
                    "arm_id": seg.arm_id,
                    "status": status,
                    "failure_reason": pred_out.result.failure_reason or "",
                    "raw_iou": round(raw_iou, 5),
                    "vector_iou": round(vec_iou, 5),
                    "vector_dice": round(vec_dice, 5),
                    "vector_area_rel_err": round(float(vec_m["area_rel_error"]), 5) if status == "OK" else 1.0,
                    "vector_bf1_1px": round(bf1_1, 5),
                    "vector_bf1_2px": round(bf1_2, 5),
                    "vector_bf1_4px": round(bf1_4, 5),
                    "vector_hd95_px": round(float(hd95), 3) if hd95 is not None else None,
                    "topology_valid": topo["topology_valid"],
                    "vertex_count": topo["vertex_count"],
                    "gold_hole_count": gold_hole_count,
                    "pred_hole_count": topo["pred_hole_count"],
                    "hole_recall": topo["hole_recall"],
                    "discarded_regions": pred_out.result.discarded_region_count,
                    "total_ms": pred_out.result.timings_ms.get("total_ms", 0.0),
                    "overlay_path": overlay_rel or "",
                })

    # Score negative no-roof controls separately (NEVER inside positive IoU means!)
    negative_rows: list[dict[str, Any]] = []
    for rec in neg_recs:
        gold_mask = _load_gold_mask(safe_resolve_under(data_root, rec.mask_ref))
        case_prompts = [p for (cid, _), p in prompt_lookup.items() if cid == rec.case_id]
        for prompt in case_prompts:
            for seg in segmenters:
                pred_out = predictions[(rec.case_id, prompt.instance_id, seg.arm_id)]
                nm = mask_iou_dice(pred_out.vector_mask, gold_mask)
                negative_rows.append({
                    "case_id": rec.case_id,
                    "arm_id": seg.arm_id,
                    "status": pred_out.result.status,
                    "fp_pixels": nm["fp_pixels"],
                    "fp_area_frac": round(float(nm["fp_area_frac"]), 5),
                    "empty_correct": nm["empty_correct"],
                })

    # Per-arm & per-protocol summary + paired family-clustered bootstrap (A1 - A0)
    protocols = sorted({r["protocol"] for r in rows})
    by_arm_protocol: dict[str, dict[str, Any]] = {}
    for seg in segmenters:
        by_arm_protocol[seg.arm_id] = {
            proto: _summarize_arm(rows, seg.arm_id, proto) for proto in protocols
        }

    paired_deltas: dict[str, Any] = {}
    arm_ids = [s.arm_id for s in segmenters]
    if "A0_bbox_fill" in arm_ids and "A1_legacy_grabcut" in arm_ids:
        for proto in protocols:
            by_key = {(r["case_id"], r["prompt_instance_id"], r["arm_id"]): r for r in rows if r["protocol"] == proto}
            fam_deltas: dict[str, list[float]] = {}
            for r in rows:
                if r["protocol"] == proto and r["arm_id"] == "A1_legacy_grabcut":
                    base = by_key[(r["case_id"], r["prompt_instance_id"], "A0_bbox_fill")]
                    fam_deltas.setdefault(r["family_id"], []).append(r["vector_iou"] - base["vector_iou"])
            paired_deltas[f"A1_minus_A0_{proto}"] = cluster_bootstrap_paired(fam_deltas, resamples=1000, seed=seed)

    # Atomic CSV and JSON writes
    csv_path = out_dir / "rows.csv"
    if rows:
        tmp_csv = out_dir / "rows.csv.tmp"
        with tmp_csv.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        os.replace(tmp_csv, csv_path)

    summary = {
        "experiment": "E02",
        "splits": list(splits),
        "evidence_kind": "SYNTHETIC_REAL_ALGORITHM",
        "dataset_sha256": dataset_sha,
        "n_positive_cases": len(eligible_recs),
        "n_negative_controls": len(neg_recs),
        "n_rows_scored": len(rows),
        "by_arm_protocol": by_arm_protocol,
        "paired_bootstrap_family_clustered": paired_deltas,
        "negative_controls": negative_rows,
        "caveats": [
            "Synthetic rendered overhead rooftops (D2 GeoRoof-PromptBench); NOT real drone/satellite accuracy.",
            "GT_BOX and JITTER_BOX are prompt-assisted protocols, NOT full-scene automatic roof detection.",
            "Failed extractions are scored as IoU=0.0 in intent-to-evaluate summaries.",
        ],
    }
    summary_path = out_dir / "summary.json"
    summary_bytes = (json.dumps(summary, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    tmp_sum = out_dir / "summary.json.tmp"
    tmp_sum.write_bytes(summary_bytes)
    os.replace(tmp_sum, summary_path)

    ended = utc_now()
    manifest = RunManifest(
        run_id=f"e02_{'_'.join(splits)}_{seed}",
        experiment="E02",
        split=",".join(splits),
        started_at_utc=started,
        ended_at_utc=ended,
        code_sha=code_sha,
        env_hash=env_hash or sha256_canonical({"cv2": "runtime"}),
        config_hash=sha256_canonical({"splits": list(splits), "arms": arm_ids, "seed": seed}),
        dataset_sha=dataset_sha,
        arms=arm_ids,
        seeds=[seed],
        actual_backend="opencv_cpu",
        evidence_kind="SYNTHETIC_REAL_ALGORITHM",
        rights_status="APPROVED_SYNTHETIC",
        status="SUCCESS",
        n_requested=len(selected_recs),
        n_excluded_predeclared=len(excluded_recs),
        n_eligible=len(eligible_recs),
        n_completed=len(eligible_recs),
        n_failed=0,
        n_scored=len(rows),
        status_counts=status_counts,
        output_hashes={
            "summary.json": sha256_bytes(summary_bytes),
            "rows.csv": sha256_bytes(csv_path.read_bytes()) if csv_path.exists() else "",
        },
    )
    manifest_out = out_dir / "run_manifest.json"
    manifest_out.write_text(canonical_json(manifest.model_dump(mode="python")), encoding="utf-8")
    return summary
