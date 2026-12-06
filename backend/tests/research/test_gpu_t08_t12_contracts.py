"""Contract & integrity tests for T08/T12 GPU artifacts and local CPU ONNXRuntime verification."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from app.research.cv.gpu_artifacts import (
    benchmark_onnx_cpu_parity,
    render_gpu_html_report,
    verify_t08_artifacts,
    verify_t12_artifacts,
)

pytestmark = pytest.mark.research


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_verify_t08_rejects_tampered_sha_and_missing_oracle_label(tmp_path: Path):
    rows = tmp_path / "e08_nacala_rows.csv"
    rows.write_text("case_id,vector_iou\nnacala_000,0.91\n", encoding="utf-8")

    summary = {
        "publication_state": "DRAFT_RESEARCH",
        "evidence_kinds": {"E03_oracle_clicks": "SIMULATED_ORACLE_NOT_HUMAN_EFFORT"},
        "models": {"A1_grabcut_f13": {}, "A3_sam21_tiny": {}},
        "hardware": {"device_name": "Tesla T4"},
    }
    summary_p = tmp_path / "t08_summary.json"
    summary_p.write_text(json.dumps(summary), encoding="utf-8")

    manifest = {
        "status": "SUCCESS",
        "counts": {"nacala_eligible": 50},
        "output_hashes": {
            "e08_nacala_rows.csv": _sha(rows),
            "t08_summary.json": _sha(summary_p),
        },
    }
    manifest_p = tmp_path / "t08_manifest.json"
    manifest_p.write_text(json.dumps(manifest), encoding="utf-8")

    ok = verify_t08_artifacts(tmp_path)
    assert ok["valid"] is True
    assert ok["verified_hashed_files"] == 2

    # Tamper CSV -> MUST fail SHA-256 verification
    rows.write_text("case_id,vector_iou\nnacala_000,0.99\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_t08_artifacts(tmp_path)

    # Restore CSV, strip SIMULATED_ORACLE tag -> MUST fail scientific label check
    rows.write_text("case_id,vector_iou\nnacala_000,0.91\n", encoding="utf-8")
    summary["evidence_kinds"]["E03_oracle_clicks"] = "HUMAN_EFFORT"
    summary_p.write_text(json.dumps(summary), encoding="utf-8")
    manifest["output_hashes"]["t08_summary.json"] = _sha(summary_p)
    manifest_p.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="SIMULATED_ORACLE_NOT_HUMAN_EFFORT"):
        verify_t08_artifacts(tmp_path)


def test_verify_t12_rejects_missing_task_b_separation_and_renders_offline_html(tmp_path: Path):
    summary = {
        "publication_state": "DRAFT_RESEARCH",
        "task_separation_notice": "Task B (Full-Scene Semantic Building/Roof Segmentation, zero prompts).",
        "onnx_exports": {"dubai_mobilenetv3_fp32": {}},
        "hardware": {"device_name": "Tesla T4"},
    }
    summary_p = tmp_path / "t12_summary.json"
    summary_p.write_text(json.dumps(summary), encoding="utf-8")
    manifest = {
        "status": "SUCCESS",
        "output_hashes": {"t12_summary.json": _sha(summary_p)},
    }
    (tmp_path / "t12_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    ok = verify_t12_artifacts(tmp_path)
    assert ok["valid"] is True

    html_p = render_gpu_html_report("T12 Smoke", summary, None, tmp_path / "report.html")
    text = html_p.read_text(encoding="utf-8")
    assert "DRAFT_RESEARCH" in text and "<script" not in text

    # Missing Task B label must raise
    summary["task_separation_notice"] = "Generic segmentation"
    summary_p.write_text(json.dumps(summary), encoding="utf-8")
    manifest["output_hashes"]["t12_summary.json"] = _sha(summary_p)
    (tmp_path / "t12_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="Task B"):
        verify_t12_artifacts(tmp_path)


def test_downloaded_real_t08_and_t12_gpu_artifacts_if_present():
    """Verify actual Kaggle T4 GPU artifacts and local CPU ONNXRuntime parity when present locally."""
    repo_root = Path(__file__).resolve().parents[3]
    t08_dir = repo_root / "output" / "research" / "t08_kaggle_gpu" / "t08_outputs"
    t12_dir = repo_root / "output" / "research" / "t12_kaggle_gpu" / "t12_outputs"

    if t08_dir.exists() and (t08_dir / "t08_manifest.json").exists():
        res08 = verify_t08_artifacts(t08_dir)
        assert res08["valid"] is True
        assert "A1_grabcut_f13" in res08["arms"]
        assert "A3_sam21_tiny" in res08["arms"]

    if t12_dir.exists() and (t12_dir / "t12_manifest.json").exists():
        res12 = verify_t12_artifacts(t12_dir)
        assert res12["valid"] is True
        dubai_onnx = t12_dir / "exports" / "unet_mobilenetv3_dubai_fp32.onnx"
        dubai_npz = t12_dir / "exports" / "parity_dubai_samples.npz"
        if dubai_onnx.exists() and dubai_npz.exists():
            bench = benchmark_onnx_cpu_parity(dubai_onnx, dubai_npz, repeats=2, test_dynamic_int8=False)
            assert bench["fp32_threads_1"]["max_abs_logit_diff"] < 1e-2
            assert bench["fp32_threads_1"]["min_mask_pixel_agreement"] >= 0.999
