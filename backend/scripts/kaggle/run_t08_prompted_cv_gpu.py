"""SolarOpt T08 GPU Benchmark (E03 Prompt Sensitivity/Oracle Clicks & E08 Multi-Site Model Comparison).

Runs on Kaggle Tesla T4 GPU (CUDA CC 7.5) with strict adherence to SOLAROPT_RESEARCH_TECHNICAL_SPEC.md:
- Matched prompts & identical crops across ALL arms (A0 BBox, A1 GrabCut post-F13, A2 GrabCut+Points,
  A3 Meta SAM2.1-Hiera-Tiny [Apache-2.0], A4 Meta SAM-ViT-Base [Apache-2.0], A4 SlimSAM-50 [Apache-2.0]).
- Multi-mask selection uses model-predicted argmax IoU score (tie: smallest index), NEVER ground truth.
- Separate raw mask IoU vs vectorized polygon IoU (RETR_CCOMP + DP simplify, zero silent buffer(0)).
- Separate GPU encoder_ms vs per-prompt decoder_ms with torch.cuda.synchronize() (no warm-embedding cheating).
- FP32 vs FP16 autocast parity check on Tesla T4 (no BF16 assumption).
- Strictly separated evaluation corpora (NEVER mixed):
    1. E08_nacala: D0 pinned Nacala test/01 (CC0-1.0, 50 eligible roofs, historical replay)
    2. E08_dubai_real: D2 external real MBRSC Dubai Aerial Imagery (CC0-1.0, 8 geographic tiles)
    3. E03_georoof_d2: D2 synthetic georoof_promptbench_v1 (24 families + 2 separate negative controls)
- Oracle-click diagnostic explicitly labeled SIMULATED_ORACLE_NOT_HUMAN_EFFORT.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
import os
import platform
import subprocess
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter_ns
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps


def _ensure_deps() -> None:
    """Install/upgrade minimal required packages on Kaggle GPU if missing."""
    pkgs = []
    try:
        import shapely  # noqa: F401
    except ImportError:
        pkgs.append("shapely>=2.0.0")
    try:
        import tifffile  # noqa: F401
    except ImportError:
        pkgs.append("tifffile>=2024.0")
    need_tf_upgrade = False
    try:
        import transformers
        from transformers import Sam2Model, Sam2Processor  # noqa: F401
    except Exception:
        need_tf_upgrade = True
    if need_tf_upgrade:
        pkgs.append("transformers>=4.56.0")
        pkgs.append("accelerate>=0.34.0")
    if pkgs:
        print(f"[T08] Installing/upgrading packages: {pkgs}", flush=True)
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", *pkgs])


_ensure_deps()

import shapely
from shapely.geometry import Polygon
import tifffile
import torch
import transformers
from huggingface_hub import HfApi, hf_hub_download
from pydantic import BaseModel, ConfigDict, Field
from transformers import Sam2Model, Sam2Processor, SamModel, SamProcessor


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_input_file(roots: list[Path], filename: str) -> Path:
    for r in roots:
        if not r.exists():
            continue
        hits = list(r.rglob(filename))
        if hits:
            return sorted(hits)[0]
    raise FileNotFoundError(f"Could not locate {filename} under {[str(r) for r in roots]}")


def install_app_shims(bundle_root: Path) -> tuple[Any, Any]:
    """Load exact production roof_extract.py (post-F13) & research metrics.py with minimal app.* shim."""
    roof_extract_path = find_input_file([bundle_root], "roof_extract.py")
    metrics_path = find_input_file([bundle_root], "metrics.py")

    app_mod = types.ModuleType("app")
    schemas_mod = types.ModuleType("app.schemas")
    services_mod = types.ModuleType("app.services")
    vision_mod = types.ModuleType("app.services.vision")

    class StrictModel(BaseModel):
        model_config = ConfigDict(extra="forbid")

    class NormalizedPoint(StrictModel):
        x: float = Field(ge=0, le=100)
        y: float = Field(ge=0, le=100)

    class VisionError(Exception):
        def __init__(self, message: str, status: int = 400):
            super().__init__(message)
            self.status = status

    def _image(data: bytes, mime: str) -> bytes:
        with Image.open(io.BytesIO(data)) as source:
            img = ImageOps.exif_transpose(source).convert("RGB")
            img.thumbnail((1600, 1600))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=85)
            return out.getvalue()

    schemas_mod.StrictModel = StrictModel
    schemas_mod.NormalizedPoint = NormalizedPoint
    vision_mod.VisionError = VisionError
    vision_mod._image = _image

    sys.modules["app"] = app_mod
    sys.modules["app.schemas"] = schemas_mod
    sys.modules["app.services"] = services_mod
    sys.modules["app.services.vision"] = vision_mod

    import importlib.util

    def _load(name: str, p: Path):
        spec = importlib.util.spec_from_file_location(name, str(p))
        mod = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    roof_extract = _load("solaropt_roof_extract", roof_extract_path)
    roof_extract.BrushStroke.model_rebuild()
    roof_extract.TraceRequest.model_rebuild()
    metrics = _load("solaropt_metrics", metrics_path)
    return roof_extract, metrics


# ---------------------------------------------------------------------------
# Topology-preserving mask -> vector polygonizer (common across all neural arms)
# ---------------------------------------------------------------------------
def vectorize_binary_mask(
    mask: np.ndarray,
    *,
    dp_frac: float = 0.003,
    min_outer_area_px: float = 16.0,
    min_hole_area_px: float = 16.0,
) -> tuple[np.ndarray, list[list[tuple[float, float]]], list[list[tuple[float, float]]], bool]:
    """Convert raw binary mask to valid outer + hole polygons via RETR_CCOMP without silent buffer(0)."""
    u8 = (np.asarray(mask, dtype=bool)).astype(np.uint8)
    h, w = u8.shape[:2]
    if int(np.count_nonzero(u8)) < int(min_outer_area_px):
        return np.zeros((h, w), dtype=np.uint8), [], [], False

    contours, hierarchy = cv2.findContours(u8, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if not contours or hierarchy is None:
        return np.zeros((h, w), dtype=np.uint8), [], [], False
    hier = hierarchy[0]

    def _simplify_ring(cnt: np.ndarray) -> tuple[list[tuple[float, float]], bool]:
        perim = float(cv2.arcLength(cnt, True))
        if perim <= 0:
            return [], False
        for mult in (1.0, 0.5, 0.25, 0.0):
            eps = max(0.5, dp_frac * perim * mult) if mult > 0 else 0.0
            approx = cv2.approxPolyDP(cnt, eps, True) if eps > 0 else cnt
            pts = [(float(p[0][0]), float(p[0][1])) for p in approx]
            if len(pts) >= 3:
                poly = Polygon(pts)
                if poly.is_valid and poly.area > 0:
                    return pts, True
        pts = [(float(p[0][0]), float(p[0][1])) for p in cnt]
        if len(pts) >= 3:
            poly = Polygon(pts)
            return pts, bool(poly.is_valid and poly.area > 0)
        return [], False

    # Keep primary connected outer contours (largest component + any substantial companion >= 10% of largest)
    outer_candidates = []
    for i, cnt in enumerate(contours):
        if hier[i][3] == -1:  # top-level outer contour
            area = float(cv2.contourArea(cnt))
            if area >= min_outer_area_px:
                outer_candidates.append((area, i, cnt))
    if not outer_candidates:
        return np.zeros((h, w), dtype=np.uint8), [], [], False
    outer_candidates.sort(key=lambda t: t[0], reverse=True)
    max_area = outer_candidates[0][0]

    outers: list[list[tuple[float, float]]] = []
    holes: list[list[tuple[float, float]]] = []
    all_valid = True

    for area, i, cnt in outer_candidates:
        if area < 0.10 * max_area and len(outers) >= 1:
            continue
        ring, ok = _simplify_ring(cnt)
        if not ring:
            continue
        outers.append(ring)
        all_valid = all_valid and ok
        outer_poly = Polygon(ring) if ok else None

        child = int(hier[i][2])
        while child != -1:
            h_cnt = contours[child]
            if float(cv2.contourArea(h_cnt)) >= min_hole_area_px:
                h_ring, h_ok = _simplify_ring(h_cnt)
                if h_ring and h_ok and outer_poly is not None:
                    hp = Polygon(h_ring)
                    if outer_poly.buffer(1e-6).covers(hp):
                        holes.append(h_ring)
            child = int(hier[child][0])

    if not outers:
        return np.zeros((h, w), dtype=np.uint8), [], [], False

    vec_mask = np.zeros((h, w), dtype=np.uint8)
    for ring in outers:
        cv2.fillPoly(vec_mask, [np.rint(np.asarray(ring)).astype(np.int32)], 1)
    for hole in holes:
        cv2.fillPoly(vec_mask, [np.rint(np.asarray(hole)).astype(np.int32)], 0)
    return vec_mask, outers, holes, all_valid


# ---------------------------------------------------------------------------
# Deterministic prompt jitter & simulated oracle click generator (Spec §4)
# ---------------------------------------------------------------------------
def deterministic_jitter_box(
    box_xyxy: tuple[float, float, float, float],
    width_px: int,
    height_px: int,
    case_id: str,
    level: str,
    variant: int,
    max_shift_frac: float = 0.15,
    scale_range: tuple[float, float] = (0.85, 1.15),
) -> tuple[float, float, float, float]:
    """Deterministic SHA-256 seeded box jitter clipped to image bounds (identical across arms)."""
    seed_bytes = hashlib.sha256(f"{case_id}|{level}|{variant}".encode("utf-8")).digest()
    rng = np.random.default_rng(int.from_bytes(seed_bytes[:8], "big"))
    x0, y0, x1, y1 = box_xyxy
    bw = max(4.0, x1 - x0)
    bh = max(4.0, y1 - y0)
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)

    dx = float(rng.uniform(-max_shift_frac, max_shift_frac)) * bw
    dy = float(rng.uniform(-max_shift_frac, max_shift_frac)) * bh
    sx = float(rng.uniform(scale_range[0], scale_range[1]))
    sy = float(rng.uniform(scale_range[0], scale_range[1]))

    nw = max(6.0, bw * sx)
    nh = max(6.0, bh * sy)
    nx0 = max(1.0, min(float(width_px - 6), cx + dx - 0.5 * nw))
    ny0 = max(1.0, min(float(height_px - 6), cy + dy - 0.5 * nh))
    nx1 = max(nx0 + 4.0, min(float(width_px - 1), nx0 + nw))
    ny1 = max(ny0 + 4.0, min(float(height_px - 1), ny0 + nh))
    return (round(nx0, 2), round(ny0, 2), round(nx1, 2), round(ny1, 2))


def next_oracle_click(pred_mask: np.ndarray, gold_mask: np.ndarray) -> tuple[int, int, int] | None:
    """SIMULATED_ORACLE: center of largest connected FN (+1) or FP (0) component via distance transform (tie: y, x)."""
    p = np.asarray(pred_mask, dtype=bool)
    g = np.asarray(gold_mask, dtype=bool)
    fn = (g & (~p)).astype(np.uint8)
    fp = (p & (~g)).astype(np.uint8)

    best_area = 0
    best_mask: np.ndarray | None = None
    best_label = 1

    for err_map, lbl in ((fn, 1), (fp, 0)):
        if int(np.count_nonzero(err_map)) == 0:
            continue
        n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(err_map, connectivity=8)
        for cid in range(1, n_cc):
            area = int(stats[cid, cv2.CC_STAT_AREA])
            if area > best_area:
                best_area = area
                best_mask = (labels == cid).astype(np.uint8)
                best_label = lbl

    if best_mask is None or best_area < 4:
        return None
    dist = cv2.distanceTransform(best_mask, cv2.DIST_L2, 5)
    max_val = float(dist.max())
    ys, xs = np.where(dist >= max_val - 1e-6)
    # Deterministic tie-break: smallest y, then smallest x
    order = np.lexsort((xs, ys))
    cy = int(ys[order[0]])
    cx = int(xs[order[0]])
    return (cx, cy, best_label)


# ---------------------------------------------------------------------------
# Unified Prompted Segmenter Wrappers (Strict Encoder/Decoder Timing Split)
# ---------------------------------------------------------------------------
class BBoxFillArm:
    arm_id = "A0_bbox_fill"
    device = "cpu"
    model_meta = {"type": "baseline", "license": "MIT", "params_m": 0.0}

    def predict(
        self,
        crop_rgb: np.ndarray,
        box_xyxy: tuple[float, float, float, float],
        points: list[tuple[int, int, int]] | None = None,
        *,
        use_fp16: bool = False,
    ) -> dict[str, Any]:
        t0 = perf_counter_ns()
        h, w = crop_rgb.shape[:2]
        x0, y0, x1, y1 = [int(round(v)) for v in box_xyxy]
        x0, x1 = max(0, min(w - 1, x0)), max(1, min(w, x1))
        y0, y1 = max(0, min(h - 1, y0)), max(1, min(h, y1))
        mask = np.zeros((h, w), dtype=np.uint8)
        mask[y0:y1, x0:x1] = 1
        vec_mask, outers, holes, topo_ok = vectorize_binary_mask(mask)
        ms = (perf_counter_ns() - t0) / 1e6
        return {
            "status": "SUCCESS",
            "raw_mask": mask,
            "vector_mask": vec_mask,
            "outers": outers,
            "holes": holes,
            "topology_valid": topo_ok,
            "encoder_ms": 0.0,
            "decoder_ms": ms,
            "total_ms": ms,
            "pred_score": 1.0,
        }


class GrabCutF13Arm:
    arm_id = "A1_grabcut_f13"
    device = "cpu"
    model_meta = {"type": "opencv_grabcut_post_f13", "license": "Apache-2.0", "params_m": 0.0}

    def __init__(self, roof_extract_mod: Any):
        self.re = roof_extract_mod

    def predict(
        self,
        crop_rgb: np.ndarray,
        box_xyxy: tuple[float, float, float, float],
        points: list[tuple[int, int, int]] | None = None,
        *,
        use_fp16: bool = False,
        seed: int = 2026,
    ) -> dict[str, Any]:
        t0 = perf_counter_ns()
        h, w = crop_rgb.shape[:2]
        crop_bgr = crop_rgb[:, :, ::-1].copy()
        x0, y0, x1, y1 = box_xyxy
        rect = [
            max(0.0, min(99.0, x0 / w * 100.0)),
            max(0.0, min(99.0, y0 / h * 100.0)),
            max(0.5, min(100.0, (x1 - x0) / w * 100.0)),
            max(0.5, min(100.0, (y1 - y0) / h * 100.0)),
        ]
        if rect[0] + rect[2] > 100.0:
            rect[2] = max(0.5, 100.0 - rect[0])
        if rect[1] + rect[3] > 100.0:
            rect[3] = max(0.5, 100.0 - rect[1])

        fg_pts = []
        bg_pts = []
        for px, py, lbl in (points or []):
            pt = {"x": max(0.0, min(100.0, px / w * 100.0)), "y": max(0.0, min(100.0, py / h * 100.0))}
            if lbl == 1:
                fg_pts.append(pt)
            else:
                bg_pts.append(pt)

        try:
            cv2.setRNGSeed(int(seed))
            req = self.re.TraceRequest(
                image_data_url=self.re.data_url(crop_bgr),
                rect=rect,
                foreground=fg_pts,
                background=bg_pts,
            )
            res = self.re.extract_roof(req)
            outer_pts = [(float(p["x"]) * w / 100.0, float(p["y"]) * h / 100.0) for p in res["polygon_image_pct"]]
            holes_pts = [
                [(float(p["x"]) * w / 100.0, float(p["y"]) * h / 100.0) for p in ring]
                for ring in res.get("openings_image_pct", [])
            ]
            vec_mask = np.zeros((h, w), dtype=np.uint8)
            cv2.fillPoly(vec_mask, [np.rint(np.asarray(outer_pts)).astype(np.int32)], 1)
            for hole in holes_pts:
                cv2.fillPoly(vec_mask, [np.rint(np.asarray(hole)).astype(np.int32)], 0)
            op = Polygon(outer_pts) if len(outer_pts) >= 3 else Polygon()
            topo_ok = bool(op.is_valid and op.area > 0)
            for hole in holes_pts:
                hp = Polygon(hole) if len(hole) >= 3 else Polygon()
                topo_ok = topo_ok and bool(hp.is_valid and hp.area > 0 and op.buffer(1e-6).covers(hp))
            ms = (perf_counter_ns() - t0) / 1e6
            return {
                "status": "SUCCESS",
                "raw_mask": vec_mask,
                "vector_mask": vec_mask,
                "outers": [outer_pts],
                "holes": holes_pts,
                "topology_valid": topo_ok,
                "encoder_ms": 0.0,
                "decoder_ms": ms,
                "total_ms": ms,
                "pred_score": 1.0,
            }
        except Exception as exc:
            ms = (perf_counter_ns() - t0) / 1e6
            return {
                "status": "FAILED",
                "error": str(exc),
                "raw_mask": np.zeros((h, w), dtype=np.uint8),
                "vector_mask": np.zeros((h, w), dtype=np.uint8),
                "outers": [],
                "holes": [],
                "topology_valid": False,
                "encoder_ms": 0.0,
                "decoder_ms": ms,
                "total_ms": ms,
                "pred_score": 0.0,
            }


def _hf_model_provenance(model_id: str) -> dict[str, Any]:
    info: dict[str, Any] = {"model_id": model_id, "revision": "unknown", "license": "unknown", "weights_sha256": None}
    try:
        api = HfApi()
        mi = api.model_info(model_id)
        info["revision"] = str(mi.sha)
        card = getattr(mi, "card_data", None)
        if card and getattr(card, "license", None):
            info["license"] = str(card.license)
        for fname in ("model.safetensors", "pytorch_model.bin"):
            try:
                local_p = Path(hf_hub_download(model_id, fname, revision=mi.sha))
                info["weights_file"] = fname
                info["weights_bytes"] = int(local_p.stat().st_size)
                info["weights_sha256"] = sha256_file(local_p)
                break
            except Exception:
                continue
    except Exception as exc:
        info["provenance_warn"] = str(exc)
    return info


class Sam2PromptArm:
    """Meta SAM 2.1 Hiera Tiny via HF transformers (Apache-2.0)."""

    def __init__(self, arm_id: str, model_id: str, device: str = "cuda"):
        self.arm_id = arm_id
        self.model_id = model_id
        self.device = device
        self.model_meta = _hf_model_provenance(model_id)
        t0 = perf_counter_ns()
        self.processor = Sam2Processor.from_pretrained(model_id)
        self.model = Sam2Model.from_pretrained(model_id).to(device).eval()
        if device.startswith("cuda"):
            torch.cuda.synchronize()
        self.model_meta["load_ms"] = round((perf_counter_ns() - t0) / 1e6, 2)
        self.model_meta["params_m"] = round(sum(p.numel() for p in self.model.parameters()) / 1e6, 3)

    @torch.inference_mode()
    def predict(
        self,
        crop_rgb: np.ndarray,
        box_xyxy: tuple[float, float, float, float],
        points: list[tuple[int, int, int]] | None = None,
        *,
        use_fp16: bool = False,
        cached_embeddings: Any = None,
    ) -> dict[str, Any]:
        h, w = crop_rgb.shape[:2]
        pil_img = Image.fromarray(crop_rgb)
        box = [float(box_xyxy[0]), float(box_xyxy[1]), float(box_xyxy[2]), float(box_xyxy[3])]

        proc_kwargs: dict[str, Any] = {
            "images": pil_img,
            "input_boxes": [[box]],  # Sam2Processor expects 3 levels: [batch, num_boxes, 4]
            "return_tensors": "pt",
        }
        if points:
            # Sam2Processor expects 4-level input_points [batch, obj, pts, 2] and 3-level input_labels [batch, obj, pts]
            proc_kwargs["input_points"] = [[[[float(px), float(py)] for px, py, _ in points]]]
            proc_kwargs["input_labels"] = [[[int(lbl) for _, _, lbl in points]]]

        try:
            inputs = self.processor(**proc_kwargs)
        except Exception:
            # Fallback only for older transformers that expected 4-level boxes (never degrade 4-level points!)
            proc_kwargs["input_boxes"] = [[[box]]]
            inputs = self.processor(**proc_kwargs)

        orig_sizes = inputs["original_sizes"]
        inputs_dev = {k: (v.to(self.device) if hasattr(v, "to") else v) for k, v in inputs.items()}

        amp_ctx = (
            torch.amp.autocast("cuda", dtype=torch.float16)
            if (use_fp16 and self.device.startswith("cuda"))
            else torch.amp.autocast("cuda", enabled=False)
        )

        # 1. Encoder pass (timed fresh unless explicitly passed for multi-click same-crop session)
        enc_ms = 0.0
        if cached_embeddings is None:
            if self.device.startswith("cuda"):
                torch.cuda.synchronize()
            te0 = perf_counter_ns()
            with amp_ctx:
                img_emb = self.model.get_image_embeddings(inputs_dev["pixel_values"])
            if self.device.startswith("cuda"):
                torch.cuda.synchronize()
            enc_ms = (perf_counter_ns() - te0) / 1e6
        else:
            img_emb = cached_embeddings

        # 2. Decoder pass
        if self.device.startswith("cuda"):
            torch.cuda.synchronize()
        td0 = perf_counter_ns()
        dec_kwargs = {k: v for k, v in inputs_dev.items() if k not in ("pixel_values", "original_sizes", "reshaped_input_sizes")}
        with amp_ctx:
            outputs = self.model(image_embeddings=img_emb, multimask_output=True, **dec_kwargs)
        if self.device.startswith("cuda"):
            torch.cuda.synchronize()

        try:
            masks_post = self.processor.post_process_masks(
                outputs.pred_masks.float().cpu(), orig_sizes
            )[0]
        except TypeError:
            masks_post = self.processor.post_process_masks(
                outputs.pred_masks.float().cpu(), orig_sizes, inputs.get("reshaped_input_sizes")
            )[0]
        # masks_post shape: [num_objects, num_masks, H, W] -> take object 0
        if masks_post.ndim == 4:
            cand_masks = masks_post[0]
        else:
            cand_masks = masks_post
        scores = outputs.iou_scores.float().cpu().reshape(-1).numpy()
        # Deterministic model-predicted argmax IoU (tie -> smallest index), NEVER ground truth!
        best_idx = int(np.argmax(scores))
        raw_mask = (cand_masks[best_idx].numpy() > 0).astype(np.uint8)
        if raw_mask.shape != (h, w):
            raw_mask = cv2.resize(raw_mask, (w, h), interpolation=cv2.INTER_NEAREST)

        vec_mask, outers, holes, topo_ok = vectorize_binary_mask(raw_mask)
        dec_ms = (perf_counter_ns() - td0) / 1e6

        return {
            "status": "SUCCESS",
            "raw_mask": raw_mask,
            "vector_mask": vec_mask,
            "outers": outers,
            "holes": holes,
            "topology_valid": topo_ok,
            "encoder_ms": enc_ms,
            "decoder_ms": dec_ms,
            "total_ms": enc_ms + dec_ms,
            "pred_score": float(scores[best_idx]),
            "embeddings": img_emb,
        }


class Sam1PromptArm:
    """Meta SAM ViT-Base or SlimSAM-50 via HF transformers (Apache-2.0)."""

    def __init__(self, arm_id: str, model_id: str, device: str = "cuda"):
        self.arm_id = arm_id
        self.model_id = model_id
        self.device = device
        self.model_meta = _hf_model_provenance(model_id)
        t0 = perf_counter_ns()
        self.processor = SamProcessor.from_pretrained(model_id)
        self.model = SamModel.from_pretrained(model_id).to(device).eval()
        if device.startswith("cuda"):
            torch.cuda.synchronize()
        self.model_meta["load_ms"] = round((perf_counter_ns() - t0) / 1e6, 2)
        self.model_meta["params_m"] = round(sum(p.numel() for p in self.model.parameters()) / 1e6, 3)

    @torch.inference_mode()
    def predict(
        self,
        crop_rgb: np.ndarray,
        box_xyxy: tuple[float, float, float, float],
        points: list[tuple[int, int, int]] | None = None,
        *,
        use_fp16: bool = False,
        cached_embeddings: Any = None,
    ) -> dict[str, Any]:
        h, w = crop_rgb.shape[:2]
        pil_img = Image.fromarray(crop_rgb)
        box = [float(box_xyxy[0]), float(box_xyxy[1]), float(box_xyxy[2]), float(box_xyxy[3])]

        proc_kwargs: dict[str, Any] = {
            "images": pil_img,
            "input_boxes": [[[box]]],
            "return_tensors": "pt",
        }
        if points:
            proc_kwargs["input_points"] = [[[[float(px), float(py)] for px, py, _ in points]]]
            proc_kwargs["input_labels"] = [[[int(lbl) for _, _, lbl in points]]]

        inputs = self.processor(**proc_kwargs)
        orig_sizes = inputs["original_sizes"]
        reshaped_sizes = inputs["reshaped_input_sizes"]
        inputs_dev = {k: (v.to(self.device) if hasattr(v, "to") else v) for k, v in inputs.items()}

        amp_ctx = (
            torch.amp.autocast("cuda", dtype=torch.float16)
            if (use_fp16 and self.device.startswith("cuda"))
            else torch.amp.autocast("cuda", enabled=False)
        )

        enc_ms = 0.0
        if cached_embeddings is None:
            if self.device.startswith("cuda"):
                torch.cuda.synchronize()
            te0 = perf_counter_ns()
            with amp_ctx:
                img_emb = self.model.get_image_embeddings(inputs_dev["pixel_values"])
            if self.device.startswith("cuda"):
                torch.cuda.synchronize()
            enc_ms = (perf_counter_ns() - te0) / 1e6
        else:
            img_emb = cached_embeddings

        if self.device.startswith("cuda"):
            torch.cuda.synchronize()
        td0 = perf_counter_ns()
        dec_kwargs = {k: v for k, v in inputs_dev.items() if k not in ("pixel_values", "original_sizes", "reshaped_input_sizes")}
        with amp_ctx:
            outputs = self.model(image_embeddings=img_emb, multimask_output=True, **dec_kwargs)
        if self.device.startswith("cuda"):
            torch.cuda.synchronize()

        masks_post = self.processor.image_processor.post_process_masks(
            outputs.pred_masks.float().cpu(), orig_sizes.cpu(), reshaped_sizes.cpu()
        )[0]
        cand_masks = masks_post[0] if masks_post.ndim == 4 else masks_post
        scores = outputs.iou_scores.float().cpu().reshape(-1).numpy()
        best_idx = int(np.argmax(scores))
        raw_mask = (cand_masks[best_idx].numpy() > 0).astype(np.uint8)
        if raw_mask.shape != (h, w):
            raw_mask = cv2.resize(raw_mask, (w, h), interpolation=cv2.INTER_NEAREST)

        vec_mask, outers, holes, topo_ok = vectorize_binary_mask(raw_mask)
        dec_ms = (perf_counter_ns() - td0) / 1e6

        return {
            "status": "SUCCESS",
            "raw_mask": raw_mask,
            "vector_mask": vec_mask,
            "outers": outers,
            "holes": holes,
            "topology_valid": topo_ok,
            "encoder_ms": enc_ms,
            "decoder_ms": dec_ms,
            "total_ms": enc_ms + dec_ms,
            "pred_score": float(scores[best_idx]),
            "embeddings": img_emb,
        }


# ---------------------------------------------------------------------------
# Dataset Loaders (Nacala CC0-1.0, Dubai CC0-1.0, D2 Synthetic)
# ---------------------------------------------------------------------------
def load_nacala_cases(bundle_root: Path) -> list[dict[str, Any]]:
    tif_path = find_input_file([bundle_root], "01.tif")
    gj_path = find_input_file([bundle_root], "01.geojson")
    with tifffile.TiffFile(tif_path) as tif:
        meta = tif.geotiff_metadata
        raw = tif.asarray()
    rgb = np.clip(raw[:, :, :3], 0, 255).astype(np.uint8)
    features = json.loads(gj_path.read_text(encoding="utf-8"))["features"]
    scale = meta["ModelPixelScale"]
    tie = meta["ModelTiepoint"]

    def _px_ring(ring):
        return np.array([[(p[0] - tie[3]) / scale[0] + tie[0], (tie[4] - p[1]) / scale[1] + tie[1]] for p in ring])

    cases = []
    for idx, feat in enumerate(features):
        geom = feat["geometry"]
        polygons = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        rings = [[_px_ring(r) for r in poly] for poly in polygons]
        pts = np.concatenate([p[0] for p in rings])
        lo, hi = np.floor(pts.min(axis=0)).astype(int), np.ceil(pts.max(axis=0)).astype(int)
        if np.any(lo < 2) or hi[0] >= rgb.shape[1] - 2 or hi[1] >= rgb.shape[0] - 2 or np.any(hi - lo < 12):
            continue
        pad = max(12, int(max(hi - lo) * 0.2))
        x0, y0 = np.maximum(lo - pad, 0)
        x1, y1 = np.minimum(hi + pad, [rgb.shape[1], rgb.shape[0]])
        crop = rgb[y0:y1, x0:x1].copy()
        ch, cw = crop.shape[:2]
        gold = np.zeros((ch, cw), dtype=np.uint8)
        gold_holes = 0
        for poly in rings:
            cv2.fillPoly(gold, [np.rint(poly[0] - [x0, y0]).astype(np.int32)], 1)
            for hole in poly[1:]:
                cv2.fillPoly(gold, [np.rint(hole - [x0, y0]).astype(np.int32)], 0)
                gold_holes += 1
        left, top = np.maximum(lo - [x0, y0] - 3, 1)
        right, bottom = np.minimum(hi - [x0, y0] + 3, [cw - 1, ch - 1])
        cases.append({
            "case_id": f"nacala_{idx:03d}",
            "group_id": "nacala_tile_01",
            "split": "legacy_replay",
            "crop_rgb": crop,
            "gold_mask": gold,
            "gold_holes": gold_holes,
            "gt_box": (float(left), float(top), float(right), float(bottom)),
            "is_positive": True,
        })
    return cases


def load_dubai_cases(dubai_root: Path, max_per_tile: int = 25) -> list[dict[str, Any]]:
    """Load real Dubai MBRSC CC0-1.0 building instances grouped strictly by geographic Tile 1..8."""
    # Building RGB in Dubai MBRSC dataset is #3C1098 -> (60, 16, 152)
    BUILDING_RGB = np.array([60, 16, 152], dtype=np.int16)
    tile_dirs = sorted(
        [p for p in dubai_root.rglob("Tile *") if p.is_dir() and (p / "images").exists()],
        key=lambda p: p.name,
    )
    cases: list[dict[str, Any]] = []

    for tile_dir in tile_dirs:
        tile_name = tile_dir.name.replace(" ", "_").lower()
        img_paths = sorted((tile_dir / "images").glob("*.jpg"))
        tile_candidates: list[dict[str, Any]] = []

        for img_p in img_paths:
            mask_p = tile_dir / "masks" / f"{img_p.stem}.png"
            if not mask_p.exists():
                continue
            rgb = np.asarray(Image.open(img_p).convert("RGB"), dtype=np.uint8)
            m_rgb = np.asarray(Image.open(mask_p).convert("RGB"), dtype=np.int16)
            bldg = (np.abs(m_rgb - BUILDING_RGB).sum(axis=-1) <= 12).astype(np.uint8)
            if int(np.count_nonzero(bldg)) < 400:
                continue

            H, W = rgb.shape[:2]
            n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(bldg, connectivity=8)
            for cid in range(1, n_cc):
                bx = int(stats[cid, cv2.CC_STAT_LEFT])
                by = int(stats[cid, cv2.CC_STAT_TOP])
                bw = int(stats[cid, cv2.CC_STAT_WIDTH])
                bh = int(stats[cid, cv2.CC_STAT_HEIGHT])
                area = int(stats[cid, cv2.CC_STAT_AREA])
                # Strict predeclared eligibility: non-border, >= 24px each side, area >= 400px, not giant merged sheet (>40% tile)
                if bx < 2 or by < 2 or (bx + bw) >= W - 2 or (by + bh) >= H - 2:
                    continue
                if bw < 24 or bh < 24 or area < 400 or area > int(0.35 * H * W):
                    continue
                pad = max(16, int(max(bw, bh) * 0.25))
                x0 = max(0, bx - pad)
                y0 = max(0, by - pad)
                x1 = min(W, bx + bw + pad)
                y1 = min(H, by + bh + pad)
                crop = rgb[y0:y1, x0:x1].copy()
                gold = (labels[y0:y1, x0:x1] == cid).astype(np.uint8)
                ch, cw = crop.shape[:2]
                left = float(max(1, bx - x0 - 3))
                top = float(max(1, by - y0 - 3))
                right = float(min(cw - 1, bx + bw - x0 + 3))
                bottom = float(min(ch - 1, by + bh - y0 + 3))
                # Count interior holes in gold mask
                cnts, hier = cv2.findContours(gold, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
                gold_holes = 0
                if hier is not None:
                    for hi_row in hier[0]:
                        if hi_row[3] != -1:
                            gold_holes += 1
                tile_candidates.append({
                    "sort_key": (-area, img_p.stem, cid),
                    "case_id": f"dubai_{tile_name}_{img_p.stem}_c{cid:03d}",
                    "group_id": tile_name,
                    "split": "external_real",
                    "crop_rgb": crop,
                    "gold_mask": gold,
                    "gold_holes": gold_holes,
                    "gt_box": (left, top, right, bottom),
                    "is_positive": True,
                    "area_px": area,
                })

        # Deterministic stratified selection across sizes (largest -> medium -> small) up to max_per_tile
        tile_candidates.sort(key=lambda d: d["sort_key"])
        if len(tile_candidates) > max_per_tile:
            idxs = np.linspace(0, len(tile_candidates) - 1, max_per_tile).round().astype(int)
            selected = [tile_candidates[i] for i in sorted(set(idxs.tolist()))]
        else:
            selected = tile_candidates
        for item in selected:
            item.pop("sort_key", None)
            cases.append(item)
    return cases


def load_d2_promptbench_cases(bundle_root: Path) -> list[dict[str, Any]]:
    manifest_path = find_input_file([bundle_root], "manifest.jsonl")
    ds_root = manifest_path.parent
    cases = []
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        img_p = ds_root / rec["asset_path"]
        mask_p = ds_root / rec["mask_ref"]
        prompt_p = ds_root / rec["prompt_ref"]
        crop = np.asarray(Image.open(img_p).convert("RGB"), dtype=np.uint8)
        gold = (np.asarray(Image.open(mask_p).convert("L"), dtype=np.uint8) > 127).astype(np.uint8)
        pjson = json.loads(prompt_p.read_text(encoding="utf-8"))
        prompt_list = pjson if isinstance(pjson, list) else [pjson]
        frozen_prompts: dict[str, tuple[float, float, float, float]] = {}
        for item in prompt_list:
            box_raw = item.get("box_xyxy_px") or item.get("gt_box_xyxy")
            if not box_raw:
                continue
            b = tuple(float(v) for v in box_raw)
            src = str(item.get("generation_source", ""))
            proto = str(item.get("protocol", ""))
            if proto == "GT_BOX" or "gold_bbox" in src:
                frozen_prompts["GT_BOX"] = b
            elif "mild" in src:
                frozen_prompts["JITTER_MILD"] = b
            elif "hard" in src:
                frozen_prompts["JITTER_HARD"] = b
            elif "negative" in src:
                frozen_prompts["NEGATIVE_BOX"] = b
            elif "GT_BOX" not in frozen_prompts:
                frozen_prompts["GT_BOX"] = b
        gt_box = frozen_prompts.get("GT_BOX") or next(iter(frozen_prompts.values()))
        is_pos = int(np.count_nonzero(gold)) > 0
        cnts, hier = cv2.findContours(gold, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        gold_holes = sum(1 for row in (hier[0] if hier is not None else []) if row[3] != -1)
        cases.append({
            "case_id": str(rec["case_id"]),
            "group_id": str(rec["family_id"]),
            "split": str(rec["split"]),
            "crop_rgb": crop,
            "gold_mask": gold,
            "gold_holes": gold_holes,
            "gt_box": gt_box,
            "frozen_prompts": frozen_prompts,
            "is_positive": is_pos,
        })
    return cases


# ---------------------------------------------------------------------------
# Scoring, Bootstrap CI, and Overlay Rendering
# ---------------------------------------------------------------------------
def score_prediction(metrics_mod: Any, pred: dict[str, Any], gold: np.ndarray, gold_holes: int) -> dict[str, Any]:
    raw_m = metrics_mod.mask_iou_dice(pred["raw_mask"], gold)
    vec_m = metrics_mod.mask_iou_dice(pred["vector_mask"], gold)
    raw_b = metrics_mod.boundary_metrics(pred["raw_mask"], gold, (1, 2, 4))
    vec_b = metrics_mod.boundary_metrics(pred["vector_mask"], gold, (1, 2, 4))
    hole_recall = None
    if gold_holes > 0:
        hole_recall = min(1.0, len(pred.get("holes", [])) / float(gold_holes))
    return {
        "status": pred["status"],
        "error": str(pred.get("error", ""))[:180],
        "is_positive": bool(raw_m["is_positive"]),
        "raw_iou": round(float(raw_m["iou"]), 5) if raw_m["iou"] is not None else None,
        "raw_dice": round(float(raw_m["dice"]), 5) if raw_m["dice"] is not None else None,
        "vector_iou": round(float(vec_m["iou"]), 5) if vec_m["iou"] is not None else None,
        "vector_dice": round(float(vec_m["dice"]), 5) if vec_m["dice"] is not None else None,
        "bf1_1px": round(float(vec_b["bf1_1px"]), 5) if vec_b["bf1_1px"] is not None else None,
        "bf1_2px": round(float(vec_b["bf1_2px"]), 5) if vec_b["bf1_2px"] is not None else None,
        "bf1_4px": round(float(vec_b["bf1_4px"]), 5) if vec_b["bf1_4px"] is not None else None,
        "hd95_px": round(float(vec_b["hausdorff95_px"]), 3) if vec_b["hausdorff95_px"] is not None else None,
        "fp_area_frac": round(float(vec_m["fp_area_frac"]), 5) if vec_m["fp_area_frac"] is not None else None,
        "empty_correct": vec_m["empty_correct"],
        "topology_valid": bool(pred["topology_valid"]),
        "vertex_count": sum(len(r) for r in pred.get("outers", [])) + sum(len(r) for r in pred.get("holes", [])),
        "hole_recall": round(float(hole_recall), 4) if hole_recall is not None else None,
        "encoder_ms": round(float(pred["encoder_ms"]), 3),
        "decoder_ms": round(float(pred["decoder_ms"]), 3),
        "total_ms": round(float(pred["total_ms"]), 3),
        "pred_score": round(float(pred.get("pred_score", 0.0)), 4),
    }


def cluster_bootstrap_delta_ci(
    rows: list[dict[str, Any]],
    arm_a: str,
    arm_b: str,
    protocol: str,
    metric: str = "vector_iou",
    n_resamples: int = 1000,
    seed: int = 20261206,
) -> dict[str, Any]:
    """Paired cluster bootstrap CI of (arm_a - arm_b) grouped by independent group_id."""
    by_key_a = {(r["case_id"], r["variant"]): r for r in rows if r["arm_id"] == arm_a and r["protocol"] == protocol and r["is_positive"]}
    by_key_b = {(r["case_id"], r["variant"]): r for r in rows if r["arm_id"] == arm_b and r["protocol"] == protocol and r["is_positive"]}
    common = sorted(set(by_key_a.keys()) & set(by_key_b.keys()))
    if not common:
        return {"n_pairs": 0, "n_groups": 0, "mean_delta": None, "ci95": None}

    groups: dict[str, list[float]] = {}
    all_deltas: list[float] = []
    for k in common:
        va = by_key_a[k].get(metric)
        vb = by_key_b[k].get(metric)
        if va is None or vb is None:
            continue
        d = float(va) - float(vb)
        gid = str(by_key_a[k]["group_id"])
        groups.setdefault(gid, []).append(d)
        all_deltas.append(d)

    g_keys = sorted(groups.keys())
    g_means = np.array([float(np.mean(groups[g])) for g in g_keys], dtype=np.float64)
    rng = np.random.default_rng(seed)
    boots = []
    for _ in range(n_resamples):
        idx = rng.integers(0, len(g_keys), size=len(g_keys))
        boots.append(float(np.mean(g_means[idx])))
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return {
        "n_pairs": len(all_deltas),
        "n_groups": len(g_keys),
        "mean_delta_obs": round(float(np.mean(all_deltas)), 5),
        "mean_delta_group_macro": round(float(np.mean(g_means)), 5),
        "ci95_group_bootstrap": [round(float(lo), 5), round(float(hi), 5)],
        "wins_a_gt_b": int(sum(d > 1e-6 for d in all_deltas)),
        "losses_a_lt_b": int(sum(d < -1e-6 for d in all_deltas)),
    }


def summarize_track(rows: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    protocols = sorted({r["protocol"] for r in rows})
    arms = sorted({r["arm_id"] for r in rows})
    for proto in protocols:
        out[proto] = {}
        for arm in arms:
            sub = [r for r in rows if r["protocol"] == proto and r["arm_id"] == arm and r["is_positive"]]
            if not sub:
                continue
            v_ious = [float(r["vector_iou"]) for r in sub if r["vector_iou"] is not None]
            r_ious = [float(r["raw_iou"]) for r in sub if r["raw_iou"] is not None]
            bf2 = [float(r["bf1_2px"]) for r in sub if r["bf1_2px"] is not None]
            hd95 = [float(r["hd95_px"]) for r in sub if r["hd95_px"] is not None]
            enc = [float(r["encoder_ms"]) for r in sub]
            dec = [float(r["decoder_ms"]) for r in sub]
            tot = [float(r["total_ms"]) for r in sub]
            # Per-group macro
            g_map: dict[str, list[float]] = {}
            for r in sub:
                if r["vector_iou"] is not None:
                    g_map.setdefault(str(r["group_id"]), []).append(float(r["vector_iou"]))
            per_group = {g: round(float(np.mean(vals)), 5) for g, vals in sorted(g_map.items())}
            out[proto][arm] = {
                "n_scored": len(sub),
                "n_completed": sum(r["status"] == "SUCCESS" for r in sub),
                "n_failed": sum(r["status"] != "SUCCESS" for r in sub),
                "raw_mean_iou": round(float(np.mean(r_ious)), 5) if r_ious else None,
                "vector_mean_iou": round(float(np.mean(v_ious)), 5) if v_ious else None,
                "vector_median_iou": round(float(np.median(v_ious)), 5) if v_ious else None,
                "vector_p10_iou": round(float(np.percentile(v_ious, 10)), 5) if v_ious else None,
                "iou_ge_075_count": int(sum(v >= 0.75 for v in v_ious)),
                "iou_ge_075_rate": round(float(np.mean([v >= 0.75 for v in v_ious])), 4) if v_ious else None,
                "bf1_2px_mean": round(float(np.mean(bf2)), 5) if bf2 else None,
                "hd95_px_median": round(float(np.median(hd95)), 3) if hd95 else None,
                "topology_valid_rate": round(float(np.mean([bool(r["topology_valid"]) for r in sub])), 4),
                "encoder_ms_median": round(float(np.median(enc)), 2),
                "decoder_ms_median": round(float(np.median(dec)), 2),
                "total_ms_median": round(float(np.median(tot)), 2),
                "group_macro_vector_iou": round(float(np.mean(list(per_group.values()))), 5) if per_group else None,
                "per_group_vector_iou": per_group,
            }
    return out


def save_overlay_panel(
    crop_rgb: np.ndarray,
    gold: np.ndarray,
    box_xyxy: tuple[float, float, float, float],
    grabcut_mask: np.ndarray,
    sam2_mask: np.ndarray,
    title: str,
    out_path: Path,
) -> None:
    """Save 3-panel visual comparison: Prompt+Gold | GrabCut F13 | SAM2.1-Tiny."""
    def _draw(img: np.ndarray, mask: np.ndarray, color: tuple[int, int, int], label: str) -> np.ndarray:
        canvas = img.copy()
        ov = canvas.copy()
        ov[mask > 0] = color
        canvas = cv2.addWeighted(ov, 0.42, canvas, 0.58, 0)
        x0, y0, x1, y1 = [int(round(v)) for v in box_xyxy]
        cv2.rectangle(canvas, (x0, y0), (x1, y1), (255, 220, 0), 2)
        h, w = canvas.shape[:2]
        scale = max(1, int(round(256 / max(h, w, 1))))
        if max(h, w) < 180:
            canvas = cv2.resize(canvas, (w * scale, h * scale), interpolation=cv2.INTER_NEAREST)
        else:
            s = 256.0 / max(h, w)
            canvas = cv2.resize(canvas, (max(64, int(w * s)), max(64, int(h * s))), interpolation=cv2.INTER_AREA)
        bar = np.full((26, canvas.shape[1], 3), 24, dtype=np.uint8)
        cv2.putText(bar, label[:34], (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (240, 240, 240), 1, cv2.LINE_AA)
        return np.vstack([bar, canvas])

    p1 = _draw(crop_rgb, gold, (34, 197, 94), f"Gold | {title}")
    p2 = _draw(crop_rgb, grabcut_mask, (245, 158, 11), "A1 GrabCut F13")
    p3 = _draw(crop_rgb, sam2_mask, (59, 130, 246), "A3 SAM2.1-Tiny")
    h_max = max(p1.shape[0], p2.shape[0], p3.shape[0])
    panels = []
    for p in (p1, p2, p3):
        if p.shape[0] < h_max:
            pad = np.full((h_max - p.shape[0], p.shape[1], 3), 24, dtype=np.uint8)
            p = np.vstack([p, pad])
        panels.append(p)
    combined = np.hstack(panels)
    Image.fromarray(combined).save(out_path)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    keys = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def main() -> None:
    started = utc_now()
    out_dir = Path("/kaggle/working/t08_outputs")
    ov_dir = out_dir / "overlays"
    ov_dir.mkdir(parents=True, exist_ok=True)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    gpu_info: dict[str, Any] = {"cuda_available": torch.cuda.is_available()}
    if torch.cuda.is_available():
        prop = torch.cuda.get_device_properties(0)
        gpu_info.update({
            "device_name": prop.name,
            "compute_capability": f"{prop.major}.{prop.minor}",
            "total_vram_mib": round(prop.total_memory / (1024 ** 2), 1),
            "torch_cuda_version": torch.version.cuda,
        })
    print(f"[T08] Hardware: {gpu_info}", flush=True)

    # Locate mounted inputs defensively
    input_root = Path("/kaggle/input")
    bundle_roots = [p for p in input_root.iterdir() if "solaropt" in p.name.lower()] if input_root.exists() else []
    dubai_roots = [p for p in input_root.iterdir() if "aerial" in p.name.lower() or "semantic" in p.name.lower()] if input_root.exists() else []
    bundle_root = bundle_roots[0] if bundle_roots else input_root
    dubai_root = dubai_roots[0] if dubai_roots else input_root

    roof_extract_mod, metrics_mod = install_app_shims(bundle_root)
    print("[T08] Loaded exact post-F13 roof_extract.py & metrics.py", flush=True)

    # Build arms & verify EVERY arm (including GrabCut F13) with a 96x96 smoke crop
    arms: list[Any] = [BBoxFillArm(), GrabCutF13Arm(roof_extract_mod)]
    all_neural_specs = [
        ("A3_sam21_tiny", "facebook/sam2.1-hiera-tiny", Sam2PromptArm),
        ("A4_sam_vit_b", "facebook/sam-vit-base", Sam1PromptArm),
        ("A4_slimsam_50", "Zigeng/SlimSAM-uniform-50", Sam1PromptArm),
    ]
    env_arms = os.environ.get("T08_NEURAL_ARMS", "").strip()
    if env_arms:
        wanted = {x.strip() for x in env_arms.split(",") if x.strip()}
        neural_specs = [s for s in all_neural_specs if s[0] in wanted]
    elif not device.startswith("cuda"):
        # On CPU, default to SAM2.1-Hiera-Tiny + SlimSAM-50 (ViT-Base is ~30s/crop on CPU)
        neural_specs = [s for s in all_neural_specs if s[0] in ("A3_sam21_tiny", "A4_slimsam_50")]
    else:
        neural_specs = all_neural_specs

    model_load_errors: dict[str, str] = {}
    dummy_img = np.full((96, 96, 3), 120, dtype=np.uint8)
    dummy_img[24:72, 24:72] = [180, 90, 80]

    # Hard smoke-test GrabCut F13 before running any corpus so shim bugs fail fast!
    gc_smoke = arms[1].predict(dummy_img, (20.0, 20.0, 76.0, 76.0))
    if gc_smoke["status"] != "SUCCESS":
        raise RuntimeError(f"GrabCutF13Arm failed startup smoke test: {gc_smoke.get('error')}")
    gc_smoke_pt = arms[1].predict(dummy_img, (20.0, 20.0, 76.0, 76.0), points=[(48, 48, 1), (8, 8, 0)])
    if gc_smoke_pt["status"] != "SUCCESS":
        raise RuntimeError(f"GrabCutF13Arm point smoke test failed: {gc_smoke_pt.get('error')}")
    print(f"[T08] Verified A1_grabcut_f13 smoke test: {gc_smoke['total_ms']:.1f} ms", flush=True)

    for arm_id, model_id, cls in neural_specs:
        try:
            print(f"[T08] Loading {arm_id} ({model_id}) on {device}...", flush=True)
            arm = cls(arm_id, model_id, device=device)
            smoke = arm.predict(dummy_img, (20.0, 20.0, 76.0, 76.0))
            assert smoke["status"] == "SUCCESS"
            smoke_click = arm.predict(dummy_img, (20.0, 20.0, 76.0, 76.0), points=[(48, 48, 1)])
            assert smoke_click["status"] == "SUCCESS"
            arms.append(arm)
            print(f"[T08] Verified {arm_id}: params={arm.model_meta.get('params_m')}M, smoke_ms={smoke['total_ms']:.1f}", flush=True)
        except Exception as exc:
            print(f"[T08] WARN could not load {arm_id} ({model_id}): {exc}", flush=True)
            model_load_errors[arm_id] = str(exc)

    arm_by_id = {a.arm_id: a for a in arms}
    sam2_arm = arm_by_id.get("A3_sam21_tiny")

    # Load all three separated corpora
    nacala_cases = load_nacala_cases(bundle_root)
    dubai_cases = load_dubai_cases(dubai_root, max_per_tile=25)
    d2_cases = load_d2_promptbench_cases(bundle_root)
    print(f"[T08] Corpora loaded: nacala={len(nacala_cases)}, dubai={len(dubai_cases)}, d2={len(d2_cases)}", flush=True)

    # -----------------------------------------------------------------------
    # 0. T4 FP32 vs FP16 Autocast Numeric Parity Check on D2 dev (Spec §4)
    # -----------------------------------------------------------------------
    fp16_parity: dict[str, Any] = {}
    d2_dev = [c for c in d2_cases if c["split"] == "dev" and c["is_positive"]]
    if device.startswith("cuda"):
        for arm in arms:
            if not hasattr(arm, "model"):
                continue
            deltas = []
            px_disagree = []
            ms_32 = []
            ms_16 = []
            for c in d2_dev:
                r32 = arm.predict(c["crop_rgb"], c["gt_box"], use_fp16=False)
                r16 = arm.predict(c["crop_rgb"], c["gt_box"], use_fp16=True)
                i32 = float(metrics_mod.mask_iou_dice(r32["raw_mask"], c["gold_mask"])["iou"])
                i16 = float(metrics_mod.mask_iou_dice(r16["raw_mask"], c["gold_mask"])["iou"])
                deltas.append(abs(i32 - i16))
                px_disagree.append(float(np.mean(r32["raw_mask"] != r16["raw_mask"])))
                ms_32.append(r32["total_ms"])
                ms_16.append(r16["total_ms"])
            fp16_parity[arm.arm_id] = {
                "n_dev_cases": len(d2_dev),
                "max_abs_iou_delta": round(float(max(deltas)), 6) if deltas else None,
                "mean_abs_iou_delta": round(float(np.mean(deltas)), 6) if deltas else None,
                "mean_pixel_disagreement": round(float(np.mean(px_disagree)), 6) if px_disagree else None,
                "fp32_median_ms": round(float(np.median(ms_32)), 2) if ms_32 else None,
                "fp16_median_ms": round(float(np.median(ms_16)), 2) if ms_16 else None,
                "t4_bf16_used": False,
            }
    else:
        fp16_parity = {"status": "SKIPPED_CPU_ONLY_FP32_EXACT"}
    print(f"[T08] FP32 vs FP16 parity: {json.dumps(fp16_parity)}", flush=True)

    # Track peak VRAM cleanly from fresh reset before main benchmarks
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()

    # -----------------------------------------------------------------------
    # 1. Track 1: E08 Nacala Historical Replay (50 eligible roofs, CC0-1.0)
    # -----------------------------------------------------------------------
    print("[T08] Running Track 1: E08 Nacala (GT_BOX + JITTER_BOX)...", flush=True)
    nacala_rows: list[dict[str, Any]] = []
    nacala_preds_cache: dict[tuple[str, str], np.ndarray] = {}

    for idx, c in enumerate(nacala_cases):
        h, w = c["crop_rgb"].shape[:2]
        prompts = [
            ("GT_BOX", 0, c["gt_box"]),
            ("JITTER_BOX", 0, deterministic_jitter_box(c["gt_box"], w, h, c["case_id"], "jitter15", 0, 0.15, (0.85, 1.15))),
            ("JITTER_BOX", 1, deterministic_jitter_box(c["gt_box"], w, h, c["case_id"], "jitter15", 1, 0.15, (0.85, 1.15))),
        ]
        # Reuse identical-crop image embeddings across prompts while recording honest fresh_encoder_ms on every row
        crop_emb_cache: dict[str, tuple[Any, float]] = {}
        for proto, var, box in prompts:
            for arm in arms:
                if isinstance(arm, GrabCutF13Arm):
                    pred = arm.predict(c["crop_rgb"], box, seed=2026 + idx * 10 + var)
                elif hasattr(arm, "model"):
                    cached = crop_emb_cache.get(arm.arm_id)
                    if cached is None:
                        pred = arm.predict(c["crop_rgb"], box, use_fp16=False)
                        crop_emb_cache[arm.arm_id] = (pred.get("embeddings"), float(pred["encoder_ms"]))
                    else:
                        emb, fresh_enc_ms = cached
                        pred = arm.predict(c["crop_rgb"], box, use_fp16=False, cached_embeddings=emb)
                        pred["encoder_ms"] = fresh_enc_ms
                        pred["total_ms"] = fresh_enc_ms + float(pred["decoder_ms"])
                else:
                    pred = arm.predict(c["crop_rgb"], box, use_fp16=False)
                sc = score_prediction(metrics_mod, pred, c["gold_mask"], c["gold_holes"])
                nacala_rows.append({
                    "corpus": "E08_nacala",
                    "case_id": c["case_id"],
                    "group_id": c["group_id"],
                    "split": c["split"],
                    "protocol": proto,
                    "variant": var,
                    "arm_id": arm.arm_id,
                    **sc,
                })
                if proto == "GT_BOX" and arm.arm_id in ("A1_grabcut_f13", "A3_sam21_tiny"):
                    nacala_preds_cache[(c["case_id"], arm.arm_id)] = pred["vector_mask"]

    # Save 3 diagnostic Nacala overlays (worst GrabCut, median, worst SAM2.1)
    if sam2_arm is not None:
        g_rows = sorted([r for r in nacala_rows if r["protocol"] == "GT_BOX" and r["arm_id"] == "A1_grabcut_f13"], key=lambda r: r["vector_iou"] or 0.0)
        s_rows = sorted([r for r in nacala_rows if r["protocol"] == "GT_BOX" and r["arm_id"] == "A3_sam21_tiny"], key=lambda r: r["vector_iou"] or 0.0)
        picks = [
            ("nacala_worst_grabcut", g_rows[0]["case_id"]),
            ("nacala_median_grabcut", g_rows[len(g_rows) // 2]["case_id"]),
            ("nacala_worst_sam21", s_rows[0]["case_id"]),
        ]
        cmap = {c["case_id"]: c for c in nacala_cases}
        for tag, cid in picks:
            c = cmap[cid]
            save_overlay_panel(
                c["crop_rgb"], c["gold_mask"], c["gt_box"],
                nacala_preds_cache[(cid, "A1_grabcut_f13")],
                nacala_preds_cache[(cid, "A3_sam21_tiny")],
                cid, ov_dir / f"{tag}.png",
            )

    # -----------------------------------------------------------------------
    # 2. Track 2: E08 External Real Dubai MBRSC (CC0-1.0, 8 Geographic Tiles)
    # -----------------------------------------------------------------------
    print(f"[T08] Running Track 2: E08 Dubai External Real ({len(dubai_cases)} instances across 8 tiles)...", flush=True)
    dubai_rows: list[dict[str, Any]] = []
    dubai_preds_cache: dict[tuple[str, str], np.ndarray] = {}

    for idx, c in enumerate(dubai_cases):
        h, w = c["crop_rgb"].shape[:2]
        prompts = [
            ("GT_BOX", 0, c["gt_box"]),
            ("JITTER_BOX", 0, deterministic_jitter_box(c["gt_box"], w, h, c["case_id"], "jitter15", 0, 0.15, (0.85, 1.15))),
        ]
        crop_emb_cache: dict[str, tuple[Any, float]] = {}
        for proto, var, box in prompts:
            for arm in arms:
                if isinstance(arm, GrabCutF13Arm):
                    pred = arm.predict(c["crop_rgb"], box, seed=5000 + idx * 10 + var)
                elif hasattr(arm, "model"):
                    cached = crop_emb_cache.get(arm.arm_id)
                    if cached is None:
                        pred = arm.predict(c["crop_rgb"], box, use_fp16=False)
                        crop_emb_cache[arm.arm_id] = (pred.get("embeddings"), float(pred["encoder_ms"]))
                    else:
                        emb, fresh_enc_ms = cached
                        pred = arm.predict(c["crop_rgb"], box, use_fp16=False, cached_embeddings=emb)
                        pred["encoder_ms"] = fresh_enc_ms
                        pred["total_ms"] = fresh_enc_ms + float(pred["decoder_ms"])
                else:
                    pred = arm.predict(c["crop_rgb"], box, use_fp16=False)
                sc = score_prediction(metrics_mod, pred, c["gold_mask"], c["gold_holes"])
                dubai_rows.append({
                    "corpus": "E08_dubai_real",
                    "case_id": c["case_id"],
                    "group_id": c["group_id"],
                    "split": c["split"],
                    "protocol": proto,
                    "variant": var,
                    "arm_id": arm.arm_id,
                    **sc,
                })
                if proto == "GT_BOX" and arm.arm_id in ("A1_grabcut_f13", "A3_sam21_tiny"):
                    dubai_preds_cache[(c["case_id"], arm.arm_id)] = pred["vector_mask"]
        if (idx + 1) % 40 == 0:
            print(f"  Dubai progress: {idx + 1}/{len(dubai_cases)}", flush=True)

    if sam2_arm is not None and dubai_rows:
        g_rows = sorted([r for r in dubai_rows if r["protocol"] == "GT_BOX" and r["arm_id"] == "A1_grabcut_f13"], key=lambda r: r["vector_iou"] or 0.0)
        s_rows = sorted([r for r in dubai_rows if r["protocol"] == "GT_BOX" and r["arm_id"] == "A3_sam21_tiny"], key=lambda r: r["vector_iou"] or 0.0)
        dmap = {c["case_id"]: c for c in dubai_cases}
        for tag, cid in [
            ("dubai_worst_grabcut", g_rows[0]["case_id"]),
            ("dubai_median_sam21", s_rows[len(s_rows) // 2]["case_id"]),
            ("dubai_worst_sam21", s_rows[0]["case_id"]),
        ]:
            c = dmap[cid]
            save_overlay_panel(
                c["crop_rgb"], c["gold_mask"], c["gt_box"],
                dubai_preds_cache[(cid, "A1_grabcut_f13")],
                dubai_preds_cache[(cid, "A3_sam21_tiny")],
                cid[:22], ov_dir / f"{tag}.png",
            )

    # -----------------------------------------------------------------------
    # 3. Track 3: E03 Synthetic GeoRoof-PromptBench v1 (Prompt Sensitivity + Negative Controls)
    # -----------------------------------------------------------------------
    print(f"[T08] Running Track 3: E03 D2 Synthetic ({len(d2_cases)} cases incl. negatives)...", flush=True)
    d2_rows: list[dict[str, Any]] = []
    d2_negative_rows: list[dict[str, Any]] = []

    for idx, c in enumerate(d2_cases):
        h, w = c["crop_rgb"].shape[:2]
        if not c["is_positive"]:
            # Negative control evaluated separately (NEVER mixed into positive roof IoU)
            for arm in arms:
                pred = arm.predict(c["crop_rgb"], c["gt_box"], use_fp16=False) if not isinstance(arm, GrabCutF13Arm) else arm.predict(c["crop_rgb"], c["gt_box"], seed=8000 + idx)
                sc = score_prediction(metrics_mod, pred, c["gold_mask"], 0)
                d2_negative_rows.append({"case_id": c["case_id"], "arm_id": arm.arm_id, **sc})
            continue

        fp = c.get("frozen_prompts", {})
        prompts = [
            ("GT_BOX", 0, fp.get("GT_BOX", c["gt_box"])),
            ("JITTER_MILD", 0, fp.get("JITTER_MILD", deterministic_jitter_box(c["gt_box"], w, h, c["case_id"], "mild10", 0, 0.10, (0.90, 1.10)))),
            ("JITTER_HARD", 0, fp.get("JITTER_HARD", deterministic_jitter_box(c["gt_box"], w, h, c["case_id"], "severe20", 0, 0.20, (0.80, 1.20)))),
        ]
        crop_emb_cache: dict[str, tuple[Any, float]] = {}
        for proto, var, box in prompts:
            for arm in arms:
                if isinstance(arm, GrabCutF13Arm):
                    pred = arm.predict(c["crop_rgb"], box, seed=7000 + idx * 10 + var)
                elif hasattr(arm, "model"):
                    cached = crop_emb_cache.get(arm.arm_id)
                    if cached is None:
                        pred = arm.predict(c["crop_rgb"], box, use_fp16=False)
                        crop_emb_cache[arm.arm_id] = (pred.get("embeddings"), float(pred["encoder_ms"]))
                    else:
                        emb, fresh_enc_ms = cached
                        pred = arm.predict(c["crop_rgb"], box, use_fp16=False, cached_embeddings=emb)
                        pred["encoder_ms"] = fresh_enc_ms
                        pred["total_ms"] = fresh_enc_ms + float(pred["decoder_ms"])
                else:
                    pred = arm.predict(c["crop_rgb"], box, use_fp16=False)
                sc = score_prediction(metrics_mod, pred, c["gold_mask"], c["gold_holes"])
                d2_rows.append({
                    "corpus": "E03_georoof_d2",
                    "case_id": c["case_id"],
                    "group_id": c["group_id"],
                    "split": c["split"],
                    "protocol": proto,
                    "variant": var,
                    "arm_id": arm.arm_id,
                    **sc,
                })

    # -----------------------------------------------------------------------
    # 4. Track 4: E03 Simulated Oracle-Click Diagnostic (0 -> 1 -> 3 -> 5 clicks from JITTER_BOX)
    # -----------------------------------------------------------------------
    print("[T08] Running Track 4: E03 SIMULATED_ORACLE_CLICK diagnostic (Nacala 50 + D2 24)...", flush=True)
    click_rows: list[dict[str, Any]] = []
    click_arms = [a for a in arms if a.arm_id != "A0_bbox_fill"]

    for corpus_tag, corpus_cases, shift, srange in [
        ("nacala_cc0", nacala_cases, 0.15, (0.85, 1.15)),
        ("d2_synthetic", [c for c in d2_cases if c["is_positive"]], 0.20, (0.80, 1.20)),
    ]:
        for idx, c in enumerate(corpus_cases):
            h, w = c["crop_rgb"].shape[:2]
            jbox = deterministic_jitter_box(c["gt_box"], w, h, c["case_id"], "oracle_start", 0, shift, srange)
            for arm in click_arms:
                pts: list[tuple[int, int, int]] = []
                cached_emb = None
                cur_pred = None
                for step_k in range(6):  # 0 (box only), 1, 2, 3, 4, 5 clicks
                    if isinstance(arm, GrabCutF13Arm):
                        cur_pred = arm.predict(c["crop_rgb"], jbox, points=pts, seed=9000 + idx * 10 + step_k)
                    else:
                        cur_pred = arm.predict(c["crop_rgb"], jbox, points=pts if pts else None, use_fp16=False, cached_embeddings=cached_emb)
                        cached_emb = cur_pred.get("embeddings")
                    if step_k in (0, 1, 3, 5):
                        sc = score_prediction(metrics_mod, cur_pred, c["gold_mask"], c["gold_holes"])
                        click_rows.append({
                            "corpus": corpus_tag,
                            "diagnostic_label": "SIMULATED_ORACLE_NOT_HUMAN_EFFORT",
                            "case_id": c["case_id"],
                            "group_id": c["group_id"],
                            "arm_id": arm.arm_id,
                            "n_clicks": step_k,
                            **sc,
                        })
                    if step_k < 5:
                        nxt = next_oracle_click(cur_pred["vector_mask"], c["gold_mask"])
                        if nxt is None:
                            # Already exact -> keep remaining checkpoints constant
                            for rem in (1, 3, 5):
                                if rem > step_k:
                                    sc = score_prediction(metrics_mod, cur_pred, c["gold_mask"], c["gold_holes"])
                                    click_rows.append({
                                        "corpus": corpus_tag,
                                        "diagnostic_label": "SIMULATED_ORACLE_NOT_HUMAN_EFFORT",
                                        "case_id": c["case_id"],
                                        "group_id": c["group_id"],
                                        "arm_id": arm.arm_id,
                                        "n_clicks": rem,
                                        **sc,
                                    })
                            break
                        pts.append(nxt)

    # Summarize oracle clicks
    click_summary: dict[str, Any] = {}
    for corpus_tag in ("nacala_cc0", "d2_synthetic"):
        click_summary[corpus_tag] = {}
        for arm in click_arms:
            click_summary[corpus_tag][arm.arm_id] = {}
            for k in (0, 1, 3, 5):
                sub = [r for r in click_rows if r["corpus"] == corpus_tag and r["arm_id"] == arm.arm_id and r["n_clicks"] == k]
                vals = [float(r["vector_iou"]) for r in sub if r["vector_iou"] is not None]
                click_summary[corpus_tag][arm.arm_id][f"clicks_{k}"] = {
                    "n": len(sub),
                    "vector_mean_iou": round(float(np.mean(vals)), 5) if vals else None,
                    "iou_ge_075_rate": round(float(np.mean([v >= 0.75 for v in vals])), 4) if vals else None,
                    "decoder_ms_median": round(float(np.median([r["decoder_ms"] for r in sub])), 2) if sub else None,
                }

    peak_vram = {}
    if torch.cuda.is_available():
        peak_vram = {
            "max_memory_allocated_mib": round(torch.cuda.max_memory_allocated() / (1024 ** 2), 2),
            "max_memory_reserved_mib": round(torch.cuda.max_memory_reserved() / (1024 ** 2), 2),
        }

    # Bootstrap paired CIs across arms (SAM2.1-Tiny vs GrabCut F13, SlimSAM-50 vs GrabCut F13, SAM2.1 vs SlimSAM)
    paired_cis: dict[str, Any] = {}
    if sam2_arm is not None:
        paired_cis.update({
            "dubai_gt_box_sam21_vs_grabcut": cluster_bootstrap_delta_ci(dubai_rows, "A3_sam21_tiny", "A1_grabcut_f13", "GT_BOX"),
            "dubai_jitter_sam21_vs_grabcut": cluster_bootstrap_delta_ci(dubai_rows, "A3_sam21_tiny", "A1_grabcut_f13", "JITTER_BOX"),
            "d2_gt_box_sam21_vs_grabcut": cluster_bootstrap_delta_ci(d2_rows, "A3_sam21_tiny", "A1_grabcut_f13", "GT_BOX"),
            "d2_jitter_hard_sam21_vs_grabcut": cluster_bootstrap_delta_ci(d2_rows, "A3_sam21_tiny", "A1_grabcut_f13", "JITTER_HARD"),
            "nacala_gt_box_sam21_vs_grabcut": cluster_bootstrap_delta_ci(nacala_rows, "A3_sam21_tiny", "A1_grabcut_f13", "GT_BOX"),
            "nacala_jitter_sam21_vs_grabcut": cluster_bootstrap_delta_ci(nacala_rows, "A3_sam21_tiny", "A1_grabcut_f13", "JITTER_BOX"),
        })
    if "A4_slimsam_50" in arm_by_id:
        paired_cis.update({
            "dubai_gt_box_slimsam_vs_grabcut": cluster_bootstrap_delta_ci(dubai_rows, "A4_slimsam_50", "A1_grabcut_f13", "GT_BOX"),
            "dubai_jitter_slimsam_vs_grabcut": cluster_bootstrap_delta_ci(dubai_rows, "A4_slimsam_50", "A1_grabcut_f13", "JITTER_BOX"),
            "nacala_gt_box_slimsam_vs_grabcut": cluster_bootstrap_delta_ci(nacala_rows, "A4_slimsam_50", "A1_grabcut_f13", "GT_BOX"),
            "nacala_jitter_slimsam_vs_grabcut": cluster_bootstrap_delta_ci(nacala_rows, "A4_slimsam_50", "A1_grabcut_f13", "JITTER_BOX"),
        })
    if sam2_arm is not None and "A4_slimsam_50" in arm_by_id:
        paired_cis.update({
            "dubai_gt_box_sam21_vs_slimsam": cluster_bootstrap_delta_ci(dubai_rows, "A3_sam21_tiny", "A4_slimsam_50", "GT_BOX"),
            "dubai_jitter_sam21_vs_slimsam": cluster_bootstrap_delta_ci(dubai_rows, "A3_sam21_tiny", "A4_slimsam_50", "JITTER_BOX"),
            "d2_jitter_hard_sam21_vs_slimsam": cluster_bootstrap_delta_ci(d2_rows, "A3_sam21_tiny", "A4_slimsam_50", "JITTER_HARD"),
            "nacala_gt_box_sam21_vs_slimsam": cluster_bootstrap_delta_ci(nacala_rows, "A3_sam21_tiny", "A4_slimsam_50", "GT_BOX"),
        })

    # Persist CSVs & JSON summaries
    write_csv(out_dir / "e08_nacala_rows.csv", nacala_rows)
    write_csv(out_dir / "e08_dubai_rows.csv", dubai_rows)
    write_csv(out_dir / "e03_d2_rows.csv", d2_rows)
    write_csv(out_dir / "e03_oracle_clicks_rows.csv", click_rows)
    (out_dir / "t08_fp16_parity.json").write_text(json.dumps(fp16_parity, indent=2), encoding="utf-8")

    hw_tag = "REAL_GPU" if device.startswith("cuda") else "REAL_CPU"
    summary = {
        "task": "T08",
        "experiments": ["E03", "E08"],
        "publication_state": "DRAFT_RESEARCH",
        "evidence_kinds": {
            "E08_nacala": f"REPLAY_{hw_tag}",
            "E08_dubai_real": hw_tag,
            "E03_georoof_d2": "SYNTHETIC_REAL_ALGORITHM",
            "E03_oracle_clicks": "SIMULATED_ORACLE_NOT_HUMAN_EFFORT",
        },
        "hardware": {**gpu_info, **peak_vram},
        "models": {a.arm_id: a.model_meta for a in arms},
        "model_load_errors": model_load_errors,
        "fp32_vs_fp16_parity_t4": fp16_parity,
        "E08_nacala_summary": summarize_track(nacala_rows),
        "E08_dubai_real_summary": summarize_track(dubai_rows),
        "E03_d2_synthetic_summary": summarize_track(d2_rows),
        "E03_d2_negative_controls": d2_negative_rows,
        "E03_oracle_click_diagnostic": click_summary,
        "paired_cluster_bootstrap_cis": paired_cis,
        "caveats": [
            "Prompted segmentation (Task A) uses target bounding boxes; NEVER compare Task A IoU directly to full-scene automatic detection (Task B).",
            "Foundation models (SAM 2.1, SAM ViT-B, SlimSAM) have unknown pretraining overlap with public aerial corpora; disclose pretraining contamination unknown.",
            "Dubai MBRSC labels (#3C1098) are CC0-1.0 building semantic masks; connected components approximate individual roofs and may merge touching buildings.",
            "Oracle-click diagnostics are SIMULATED_ORACLE_NOT_HUMAN_EFFORT and do not measure real human interaction time.",
            "Pixel IoU does not equal physical meter accuracy, roof pitch/height, or structural/PCCC certification.",
        ],
    }
    (out_dir / "t08_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    manifest = {
        "run_id": f"t08_e03_e08_kaggle_{'gpu' if device.startswith('cuda') else 'cpu'}",
        "started_at_utc": started,
        "ended_at_utc": utc_now(),
        "status": "SUCCESS",
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "versions": {
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "cv2": cv2.__version__,
            "shapely": shapely.__version__,
            "numpy": np.__version__,
        },
        "hardware": {**gpu_info, **peak_vram},
        "counts": {
            "nacala_eligible": len(nacala_cases),
            "dubai_eligible": len(dubai_cases),
            "dubai_tiles": len({c["group_id"] for c in dubai_cases}),
            "d2_total": len(d2_cases),
            "d2_negative": len([c for c in d2_cases if not c["is_positive"]]),
        },
        "output_hashes": {
            p.name: sha256_file(p)
            for p in sorted(out_dir.glob("*"))
            if p.is_file()
        },
    }
    (out_dir / "t08_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("[T08] COMPLETE! Summary written to /kaggle/working/t08_outputs/t08_summary.json", flush=True)


if __name__ == "__main__":
    main()
