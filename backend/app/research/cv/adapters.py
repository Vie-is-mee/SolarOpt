"""Prompt-conditioned CV segmenter adapters (dependency injection interface).

- A0_bbox_fill: deterministic bounding-box fill baseline (non-model control).
- A1_legacy_grabcut: invokes production app.services.roof_extract.extract_roof verbatim
  for vectorized output AND captures pre-vectorization raw mask via roof_extract's exact
  GrabCut + _refine_band + _tidy_mask steps with identical RNG seed (0).
- A1_legacy_grabcut_ortho: same legacy GrabCut with regularize='orthogonal'.

NEVER uses ground-truth polygons as seeds or selects masks by IoU against gold.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from time import perf_counter_ns
from typing import Literal

import cv2
import numpy as np

from app.research.contracts import MaskResult, PixelFrame, PromptSpec, sha256_bytes
from app.research.cv.metrics import rasterize_vector_polygons
from app.services import roof_extract as legacy_re


@dataclass(frozen=True)
class SegmentationOutput:
    result: MaskResult
    raw_mask: np.ndarray      # uint8 (H, W) in {0, 1}
    vector_mask: np.ndarray   # uint8 (H, W) in {0, 1}


class Segmenter(ABC):
    arm_id: str
    model_revision: str

    @abstractmethod
    def segment(
        self,
        rgb: np.ndarray,
        prompt: PromptSpec,
        frame: PixelFrame,
        *,
        budget_s: float = 30.0,
    ) -> SegmentationOutput:
        """Run segmentation strictly from image pixels and frozen prompt (zero gold access)."""


class BBoxFillSegmenter(Segmenter):
    """A0: Rectangular mask fill inside prompt.box_xyxy_px (non-model baseline)."""

    def __init__(self) -> None:
        self.arm_id = "A0_bbox_fill"
        self.model_revision = "bbox_fill_v1"

    def segment(
        self,
        rgb: np.ndarray,
        prompt: PromptSpec,
        frame: PixelFrame,
        *,
        budget_s: float = 30.0,
    ) -> SegmentationOutput:
        t0 = perf_counter_ns()
        h, w = rgb.shape[:2]
        mask = np.zeros((h, w), dtype=np.uint8)
        if prompt.box_xyxy_px is None:
            elapsed_ms = (perf_counter_ns() - t0) / 1e6
            res = MaskResult(
                case_id=prompt.case_id,
                arm_id=self.arm_id,
                frame_id=frame.frame_id,
                width_px=w,
                height_px=h,
                status="FAILED",
                failure_reason="Missing box_xyxy_px prompt for BBoxFillSegmenter.",
                topology_valid=False,
                model_revision=self.model_revision,
                timings_ms={"total_ms": round(elapsed_ms, 3)},
            )
            return SegmentationOutput(res, mask, mask.copy())

        x0, y0, x1, y1 = prompt.box_xyxy_px
        ix0, iy0 = max(0, int(round(x0))), max(0, int(round(y0)))
        ix1, iy1 = min(w, int(round(x1))), min(h, int(round(y1)))
        mask[iy0:iy1, ix0:ix1] = 1
        outer = [(float(ix0), float(iy0)), (float(ix1), float(iy0)), (float(ix1), float(iy1)), (float(ix0), float(iy1))]
        vec_mask = rasterize_vector_polygons(w, h, [outer], [])
        elapsed_ms = (perf_counter_ns() - t0) / 1e6

        res = MaskResult(
            case_id=prompt.case_id,
            arm_id=self.arm_id,
            frame_id=frame.frame_id,
            width_px=w,
            height_px=h,
            status="OK" if np.any(mask) else "EMPTY",
            raw_mask_sha256=sha256_bytes(mask.tobytes()),
            vector_mask_sha256=sha256_bytes(vec_mask.tobytes()),
            outer_polygons_px=[outer],
            hole_polygons_px=[],
            topology_valid=True,
            model_revision=self.model_revision,
            timings_ms={"total_ms": round(elapsed_ms, 3)},
        )
        return SegmentationOutput(res, mask, vec_mask)


def _prompt_to_trace_request(
    bgr: np.ndarray,
    prompt: PromptSpec,
    regularize: Literal["none", "orthogonal", "rectangle"] = "none",
) -> legacy_re.TraceRequest:
    """Translate frozen PromptSpec into production TraceRequest using percentages (no gold)."""
    h, w = bgr.shape[:2]
    if prompt.box_xyxy_px is None:
        raise ValueError("LegacyGrabCutSegmenter requires a box_xyxy_px prompt.")
    x0, y0, x1, y1 = prompt.box_xyxy_px
    # Clamp strictly inside [0, 100] with at least 1% extent per TraceRequest validation
    left = max(0.0, min(98.5, x0 / w * 100.0))
    top = max(0.0, min(98.5, y0 / h * 100.0))
    rw = max(1.0, min(100.0 - left, (x1 - x0) / w * 100.0))
    rh = max(1.0, min(100.0 - top, (y1 - y0) / h * 100.0))

    fg = [{"x": max(0.0, min(100.0, p.x_px / w * 100.0)), "y": max(0.0, min(100.0, p.y_px / h * 100.0))}
          for p in prompt.points if p.label == 1]
    bg = [{"x": max(0.0, min(100.0, p.x_px / w * 100.0)), "y": max(0.0, min(100.0, p.y_px / h * 100.0))}
          for p in prompt.points if p.label == 0]

    return legacy_re.TraceRequest(
        image_data_url=legacy_re.data_url(bgr, ".png"),
        method="grabcut",
        rect=[left, top, rw, rh],
        foreground=fg,
        background=bg,
        regularize=regularize,
        straighten=False,
    )


def _capture_raw_grabcut_mask(bgr: np.ndarray, req: legacy_re.TraceRequest) -> np.ndarray:
    """Capture pre-vectorization raw binary mask using roof_extract's exact internal stages.

    Runs on the same decoded image resolution and RNG seed (0) as extract_roof() without modifying
    production code; resizes back with nearest-neighbor ONLY if decode_image thumbnailed (>1200 px).
    """
    orig_h, orig_w = bgr.shape[:2]
    image = legacy_re.decode_image(req.image_data_url)
    h, w = image.shape[:2]
    cv2.setRNGSeed(0)
    x, y, rw, rh = req.rect
    x0, y0 = max(1, int(x * w / 100)), max(1, int(y * h / 100))
    x1, y1 = min(w - 1, int((x + rw) * w / 100)), min(h - 1, int((y + rh) * h / 100))
    mask = np.zeros((h, w), np.uint8)
    mask[y0:y1, x0:x1] = cv2.GC_PR_FGD
    legacy_re._paint(mask, req.foreground, req.keep_strokes, cv2.GC_FGD, w, h)
    legacy_re._paint(mask, req.background, req.drop_strokes, cv2.GC_BGD, w, h)
    cv2.grabCut(image, mask, None, np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64), 4, cv2.GC_INIT_WITH_MASK)
    refined = legacy_re._refine_band(
        image,
        np.uint8((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)),
        (req.foreground, req.keep_strokes),
        (req.background, req.drop_strokes),
        w,
        h,
    )
    notes: list[str] = []
    tidy = legacy_re._tidy_mask(refined, [*req.background, *(p for s in req.drop_strokes for p in s.points)], w, h, notes)
    if (h, w) != (orig_h, orig_w):
        tidy = cv2.resize(tidy, (orig_w, orig_h), interpolation=cv2.INTER_NEAREST)
    return (tidy > 0).astype(np.uint8)


class LegacyGrabCutSegmenter(Segmenter):
    """A1: Wraps production extract_roof(TraceRequest) verbatim, recording both raw and vector masks."""

    def __init__(self, *, regularize: Literal["none", "orthogonal", "rectangle"] = "none", arm_id: str | None = None) -> None:
        self.regularize = regularize
        self.arm_id = arm_id or ("A1_legacy_grabcut" if regularize == "none" else f"A1_legacy_grabcut_{regularize}")
        self.model_revision = f"opencv_{cv2.__version__}_roof_extract_reg_{regularize}"

    def segment(
        self,
        rgb: np.ndarray,
        prompt: PromptSpec,
        frame: PixelFrame,
        *,
        budget_s: float = 30.0,
    ) -> SegmentationOutput:
        t0 = perf_counter_ns()
        h, w = rgb.shape[:2]
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        empty = np.zeros((h, w), dtype=np.uint8)

        try:
            t_enc0 = perf_counter_ns()
            req = _prompt_to_trace_request(bgr, prompt, regularize=self.regularize)
            encode_ms = (perf_counter_ns() - t_enc0) / 1e6

            # 1. Production extract_roof verbatim (vectorized polygon + holes)
            t_ext0 = perf_counter_ns()
            out = legacy_re.extract_roof(req)
            extract_ms = (perf_counter_ns() - t_ext0) / 1e6

            # 2. Raw pre-vectorization binary mask (measured separately, not added to extract_roof latency)
            t_raw0 = perf_counter_ns()
            try:
                raw_mask = _capture_raw_grabcut_mask(bgr, req)
            except Exception:
                raw_mask = empty.copy()
            raw_capture_ms = (perf_counter_ns() - t_raw0) / 1e6

            outer_px = [(float(p["x"] * w / 100.0), float(p["y"] * h / 100.0)) for p in out["polygon_image_pct"]]
            holes_px = [
                [(float(p["x"] * w / 100.0), float(p["y"] * h / 100.0)) for p in ring]
                for ring in out.get("openings_image_pct", [])
            ]
            vec_mask = rasterize_vector_polygons(w, h, [outer_px], holes_px)
            total_ms = encode_ms + extract_ms

            res = MaskResult(
                case_id=prompt.case_id,
                arm_id=self.arm_id,
                frame_id=frame.frame_id,
                width_px=w,
                height_px=h,
                status="OK" if np.any(vec_mask) else "EMPTY",
                raw_mask_sha256=sha256_bytes(raw_mask.tobytes()),
                vector_mask_sha256=sha256_bytes(vec_mask.tobytes()),
                outer_polygons_px=[outer_px],
                hole_polygons_px=holes_px,
                discarded_region_count=int(out.get("discarded_regions", 0)),
                topology_valid=True,
                topology_notes=list(out.get("notes", [])),
                model_revision=self.model_revision,
                timings_ms={
                    "encode_ms": round(encode_ms, 3),
                    "extract_roof_ms": round(extract_ms, 3),
                    "raw_capture_overhead_ms": round(raw_capture_ms, 3),
                    "total_ms": round(total_ms, 3),
                },
            )
            return SegmentationOutput(res, raw_mask, vec_mask)
        except Exception as exc:
            elapsed_ms = (perf_counter_ns() - t0) / 1e6
            res = MaskResult(
                case_id=prompt.case_id,
                arm_id=self.arm_id,
                frame_id=frame.frame_id,
                width_px=w,
                height_px=h,
                status="FAILED",
                failure_reason=str(exc),
                raw_mask_sha256=sha256_bytes(empty.tobytes()),
                vector_mask_sha256=sha256_bytes(empty.tobytes()),
                topology_valid=False,
                model_revision=self.model_revision,
                timings_ms={"total_ms": round(elapsed_ms, 3)},
            )
            return SegmentationOutput(res, empty, empty.copy())


def render_cv_overlay(
    rgb: np.ndarray,
    gold_mask: np.ndarray,
    pred_mask: np.ndarray,
    prompt_box_xyxy: tuple[float, float, float, float] | None = None,
) -> np.ndarray:
    """Render RGB visual overlay: green=gold contour, orange=pred contour, yellow=prompt box."""
    vis = rgb.copy()
    if prompt_box_xyxy is not None:
        x0, y0, x1, y1 = [int(round(v)) for v in prompt_box_xyxy]
        cv2.rectangle(vis, (x0, y0), (x1, y1), (245, 210, 40), 1)
    for mask, color in ((gold_mask, (70, 215, 85)), (pred_mask, (240, 125, 30))):
        u8 = (np.asarray(mask, dtype=bool)).astype(np.uint8)
        contours, _ = cv2.findContours(u8, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(vis, contours, -1, color, 1)
    return vis
