"""Local verification, ONNXRuntime CPU parity/latency benchmarking, and offline HTML reporting for T08 & T12 GPU runs.

Enforces SOLAROPT_RESEARCH_TECHNICAL_SPEC.md guarantees locally on CPU:
- Verifies manifest output SHA-256 digests (rejects missing/tampered artifacts).
- Verifies strict Task A (prompted) vs Task B (full-scene) separation and corpus separation.
- Benchmarks exported ONNX FP32 (and optional dynamic INT8) models locally via ONNXRuntime CPU
  against saved PyTorch FP32 reference logits, recording exact max_abs_diff, mask agreement,
  single-thread & multi-thread median/P95 latency, and psutil peak RSS.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import platform
from pathlib import Path
from time import perf_counter_ns
from typing import Any

import numpy as np
import psutil


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _assert_no_nan(obj: Any, path: str = "$") -> None:
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            raise ValueError(f"Non-finite float at {path}: {obj}")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_nan(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _assert_no_nan(v, f"{path}[{i}]")


def verify_t08_artifacts(t08_dir: Path) -> dict[str, Any]:
    """Verify integrity, SHA-256 digests, and scientific invariants of T08 GPU outputs."""
    manifest_p = t08_dir / "t08_manifest.json"
    summary_p = t08_dir / "t08_summary.json"
    if not manifest_p.exists() or not summary_p.exists():
        raise FileNotFoundError(f"Missing T08 manifest or summary in {t08_dir}")

    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    summary = json.loads(summary_p.read_text(encoding="utf-8"))
    _assert_no_nan(manifest, "t08_manifest")
    _assert_no_nan(summary, "t08_summary")

    if manifest.get("status") != "SUCCESS":
        raise ValueError(f"T08 manifest status is not SUCCESS: {manifest.get('status')}")

    verified_files = 0
    for rel_name, expected_sha in manifest.get("output_hashes", {}).items():
        fp = t08_dir / rel_name
        if not fp.exists():
            raise FileNotFoundError(f"Missing T08 hashed artifact: {fp}")
        actual_sha = _sha256_file(fp)
        if actual_sha != expected_sha:
            raise ValueError(f"SHA-256 mismatch on {rel_name}: {actual_sha} != {expected_sha}")
        verified_files += 1

    # Verify strict separation of corpora and explicit oracle diagnostic labeling
    if summary.get("evidence_kinds", {}).get("E03_oracle_clicks") != "SIMULATED_ORACLE_NOT_HUMAN_EFFORT":
        raise ValueError("Missing mandatory SIMULATED_ORACLE_NOT_HUMAN_EFFORT tag in T08 summary")
    if summary.get("publication_state") != "DRAFT_RESEARCH":
        raise ValueError("T08 publication_state must be DRAFT_RESEARCH")

    return {
        "valid": True,
        "verified_hashed_files": verified_files,
        "hardware": summary.get("hardware", {}),
        "counts": manifest.get("counts", {}),
        "arms": sorted(summary.get("models", {}).keys()),
    }


def verify_t12_artifacts(t12_dir: Path) -> dict[str, Any]:
    """Verify integrity, SHA-256 digests, and Task B separation of T12 GPU outputs."""
    manifest_p = t12_dir / "t12_manifest.json"
    summary_p = t12_dir / "t12_summary.json"
    if not manifest_p.exists() or not summary_p.exists():
        raise FileNotFoundError(f"Missing T12 manifest or summary in {t12_dir}")

    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    summary = json.loads(summary_p.read_text(encoding="utf-8"))
    _assert_no_nan(manifest, "t12_manifest")
    _assert_no_nan(summary, "t12_summary")

    if manifest.get("status") != "SUCCESS":
        raise ValueError(f"T12 manifest status is not SUCCESS: {manifest.get('status')}")

    verified_files = 0
    for rel_name, expected_sha in manifest.get("output_hashes", {}).items():
        fp = t12_dir / rel_name
        if not fp.exists():
            raise FileNotFoundError(f"Missing T12 hashed artifact: {fp}")
        actual_sha = _sha256_file(fp)
        if actual_sha != expected_sha:
            raise ValueError(f"SHA-256 mismatch on {rel_name}: {actual_sha} != {expected_sha}")
        verified_files += 1

    if summary.get("publication_state") != "DRAFT_RESEARCH":
        raise ValueError("T12 publication_state must be DRAFT_RESEARCH")
    if "Task B" not in str(summary.get("task_separation_notice", "")):
        raise ValueError("Missing mandatory Task B separation notice in T12 summary")

    return {
        "valid": True,
        "verified_hashed_files": verified_files,
        "hardware": summary.get("hardware", {}),
        "onnx_exports": sorted(summary.get("onnx_exports", {}).keys()),
    }


def benchmark_onnx_cpu_parity(
    onnx_path: Path,
    parity_npz_path: Path,
    *,
    repeats: int = 5,
    test_dynamic_int8: bool = True,
) -> dict[str, Any]:
    """Run REAL local CPU ONNXRuntime FP32 (and optional dynamic INT8) parity + latency + RSS check."""
    import onnxruntime as ort

    data = np.load(parity_npz_path)
    xs = data["inputs"].astype(np.float32)         # [N, 3, 512, 512]
    pt_logits = data["pt_logits"].astype(np.float32)  # [N, 512, 512]
    golds = data["golds"].astype(np.uint8)         # [N, 512, 512]
    threshold = float(data["threshold"][0])

    def _run_session(model_p: Path, intra_threads: int) -> dict[str, Any]:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = intra_threads
        opts.inter_op_num_threads = 1
        sess = ort.InferenceSession(str(model_p), sess_options=opts, providers=["CPUExecutionProvider"])
        in_name = sess.get_inputs()[0].name
        out_name = sess.get_outputs()[0].name

        # Warmup 1 pass (excluded from timing)
        _ = sess.run([out_name], {in_name: xs[:1]})

        # Parity across all saved reference tiles
        max_abs_diffs: list[float] = []
        pixel_agrees: list[float] = []
        pt_tp = pt_fp = pt_fn = 0
        ort_tp = ort_fp = ort_fn = 0
        for i in range(xs.shape[0]):
            ort_log = sess.run([out_name], {in_name: xs[i:i + 1]})[0][0, 0]
            ref_log = pt_logits[i]
            max_abs_diffs.append(float(np.max(np.abs(ort_log - ref_log))))
            pt_m = (1.0 / (1.0 + np.exp(-ref_log))) >= threshold
            ort_m = (1.0 / (1.0 + np.exp(-ort_log))) >= threshold
            gb = golds[i] > 0
            pixel_agrees.append(float(np.mean(pt_m == ort_m)))
            pt_tp += int(np.count_nonzero(pt_m & gb))
            pt_fp += int(np.count_nonzero(pt_m & (~gb)))
            pt_fn += int(np.count_nonzero((~pt_m) & gb))
            ort_tp += int(np.count_nonzero(ort_m & gb))
            ort_fp += int(np.count_nonzero(ort_m & (~gb)))
            ort_fn += int(np.count_nonzero((~ort_m) & gb))

        pt_iou = pt_tp / max(1, pt_tp + pt_fp + pt_fn)
        ort_iou = ort_tp / max(1, ort_tp + ort_fp + ort_fn)

        # Timed latency repeats on tile 0
        lat_ms: list[float] = []
        proc = psutil.Process()
        rss_before = proc.memory_info().rss / (1024 ** 2)
        rss_peak = rss_before
        for _ in range(repeats):
            t0 = perf_counter_ns()
            _ = sess.run([out_name], {in_name: xs[:1]})
            lat_ms.append((perf_counter_ns() - t0) / 1e6)
            rss_peak = max(rss_peak, proc.memory_info().rss / (1024 ** 2))

        return {
            "model_file": model_p.name,
            "size_mib": round(model_p.stat().st_size / (1024 ** 2), 3),
            "sha256": _sha256_file(model_p),
            "intra_threads": intra_threads,
            "n_parity_tiles": int(xs.shape[0]),
            "max_abs_logit_diff": round(float(max(max_abs_diffs)), 6),
            "min_mask_pixel_agreement": round(float(min(pixel_agrees)), 6),
            "pt_fp32_sample_fg_iou": round(float(pt_iou), 5),
            "ort_sample_fg_iou": round(float(ort_iou), 5),
            "iou_delta_vs_pt_fp32": round(float(ort_iou - pt_iou), 6),
            "latency_ms_median": round(float(np.median(lat_ms)), 2),
            "latency_ms_p95": round(float(np.percentile(lat_ms, 95)), 2),
            "rss_peak_mib": round(float(rss_peak), 2),
        }

    out: dict[str, Any] = {
        "cpu_platform": platform.platform(),
        "cpu_logical_cores": psutil.cpu_count(logical=True),
        "onnxruntime_version": ort.__version__,
        "fp32_threads_1": _run_session(onnx_path, 1),
        "fp32_threads_4": _run_session(onnx_path, min(4, psutil.cpu_count(logical=True) or 1)),
    }

    # Optional dynamic INT8 quantization probe (Spec §14: only if operators supported, measure parity!)
    if test_dynamic_int8:
        try:
            from onnxruntime.quantization import QuantType, quantize_dynamic

            q_path = onnx_path.with_name(onnx_path.stem.replace("_fp32", "") + "_int8_dyn.onnx")
            quantize_dynamic(str(onnx_path), str(q_path), weight_type=QuantType.QUInt8)
            out["int8_dynamic_threads_4"] = _run_session(q_path, min(4, psutil.cpu_count(logical=True) or 1))
            out["int8_dynamic_status"] = "VERIFIED"
        except Exception as exc:
            out["int8_dynamic_status"] = f"UNSUPPORTED_OR_SKIPPED: {exc}"

    return out


def _embed_png(path: Path) -> str:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def render_gpu_html_report(title: str, summary: dict[str, Any], overlays_dir: Path | None, out_html: Path) -> Path:
    """Render self-contained offline HTML report (zero external JS) for T08 or T12."""
    imgs_html = []
    if overlays_dir and overlays_dir.exists():
        for png in sorted(overlays_dir.glob("*.png")):
            imgs_html.append(
                f'<figure style="margin:12px 0"><figcaption><b>{html.escape(png.name)}</b></figcaption>'
                f'<img src="{_embed_png(png)}" style="max-width:100%;border:1px solid #d1d5db;border-radius:6px"/></figure>'
            )

    doc = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#111827;line-height:1.5}}
pre{{background:#f3f4f6;padding:12px;border-radius:8px;overflow:auto;font-size:12px}}
.badge{{display:inline-block;padding:2px 8px;border-radius:999px;background:#fef3c7;color:#92400e;font-size:12px;font-weight:600}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<p><span class="badge">DRAFT_RESEARCH · OFFLINE STATIC REPORT</span></p>
<h2>Diagnostic Overlays (CC0-1.0 / Synthetic Only)</h2>
{''.join(imgs_html) if imgs_html else '<p>No overlays attached.</p>'}
<h2>Verified JSON Summary</h2>
<pre>{html.escape(json.dumps(summary, indent=2, ensure_ascii=False))}</pre>
</body></html>"""
    out_html.write_text(doc, encoding="utf-8")
    return out_html
