"""Independent synthetic rooftop image renderer and prompt generator for D2 GeoRoof-PromptBench.

STRICT SEPARATION:
- Does NOT import app/services/roof_extract.py or any segmentation code.
- Gold binary masks are rasterized analytically from exact world-plane geometry BEFORE any
  photometric effects (textures, shadows, JPEG compression, blur, noise).
- Neighboring distracting roofs are rendered in the same crop to test single-target selection.
- Frozen prompt files (GT_BOX, JITTER_BOX) are derived strictly from target bbox + seeded jitter
  and stored separately from gold masks.
"""
from __future__ import annotations

import hashlib
import io
import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from PIL import Image

from app.research.contracts import PixelFrame, PromptSpec, sha256_canonical


@dataclass(frozen=True)
class RenderedSyntheticCase:
    case_id: str
    family_id: str
    split: str
    stratum: str
    image_bytes: bytes
    media_type: str
    width_px: int
    height_px: int
    gsd_m_per_px: float
    gold_mask: np.ndarray            # uint8 (H, W) values in {0, 1}
    gold_outer_px: list[tuple[float, float]]
    gold_holes_px: list[list[tuple[float, float]]]
    frame: PixelFrame
    prompts: list[PromptSpec]
    metadata: dict[str, Any]


def _world_to_pixel_affine(
    world_bounds: tuple[float, float, float, float],
    gsd_m_per_px: float,
    margin_px: int,
) -> tuple[np.ndarray, int, int]:
    """Build exact 2x3 affine mapping world XY (x right, y up) -> image pixel-edge XY (x right, y down)."""
    minx, miny, maxx, maxy = world_bounds
    roof_w_px = (maxx - minx) / gsd_m_per_px
    roof_h_px = (maxy - miny) / gsd_m_per_px
    img_w = int(max(256, min(768, math.ceil(roof_w_px + 2 * margin_px))))
    img_h = int(max(256, min(768, math.ceil(roof_h_px + 2 * margin_px))))
    # Center roof in image canvas
    cx_w = (minx + maxx) / 2.0
    cy_w = (miny + maxy) / 2.0
    scale = 1.0 / gsd_m_per_px
    # Ensure roof fits inside canvas with at least 24 px margin
    max_scale = min((img_w - 48) / max(maxx - minx, 1e-6), (img_h - 48) / max(maxy - miny, 1e-6))
    if scale > max_scale:
        scale = max_scale
    tx = img_w / 2.0 - scale * cx_w
    ty = img_h / 2.0 + scale * cy_w
    # x_px = scale * x_m + tx ; y_px = -scale * y_m + ty
    aff = np.array([[scale, 0.0, tx], [0.0, -scale, ty]], dtype=np.float64)
    return aff, img_w, img_h


def _transform_ring(aff: np.ndarray, ring: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = np.asarray(ring, dtype=np.float64)
    mapped = pts @ aff[:, :2].T + aff[:, 2]
    return [(float(x), float(y)) for x, y in mapped]


def _rasterize_polygon_exact(
    w: int,
    h: int,
    outer_px: list[tuple[float, float]],
    holes_px: list[list[tuple[float, float]]],
    supersample: int = 2,
) -> np.ndarray:
    """Analytical rasterization with 2x supersampling threshold >= 0.5 for exact gold mask."""
    sw, sh = w * supersample, h * supersample
    hi = np.zeros((sh, sw), dtype=np.uint8)
    outer_pts = np.rint(np.asarray(outer_px, dtype=np.float64) * supersample).astype(np.int32)
    cv2.fillPoly(hi, [outer_pts], 1)
    for hole in holes_px:
        h_pts = np.rint(np.asarray(hole, dtype=np.float64) * supersample).astype(np.int32)
        cv2.fillPoly(hi, [h_pts], 0)
    if supersample == 1:
        return hi
    pooled = hi.reshape(h, supersample, w, supersample).mean(axis=(1, 3))
    return (pooled >= 0.5).astype(np.uint8)


def _deterministic_seed(case_id: str, tag: str) -> int:
    digest = hashlib.sha256(f"{case_id}:{tag}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big")


def _make_prompts(
    case_id: str,
    frame_id: str,
    gold_mask: np.ndarray,
    w: int,
    h: int,
    *,
    is_negative: bool = False,
) -> list[PromptSpec]:
    """Generate frozen GT_BOX (+3px) and JITTER_BOX prompts strictly clipped to image bounds."""
    if is_negative:
        # Negative no-roof image: central synthetic box prompt for negative-control testing
        bx0, by0, bx1, by1 = w * 0.25, h * 0.25, w * 0.75, h * 0.75
        return [
            PromptSpec(
                case_id=case_id,
                instance_id=f"{case_id}_neg",
                frame_id=frame_id,
                protocol="JITTER_BOX",
                box_xyxy_px=(bx0, by0, bx1, by1),
                generation_source="synthetic_negative_control",
                seed=_deterministic_seed(case_id, "neg"),
            )
        ]

    ys, xs = np.nonzero(gold_mask)
    if len(xs) == 0:
        raise ValueError(f"Positive synthetic case {case_id} produced an empty gold mask.")
    x0, y0 = float(xs.min()), float(ys.min())
    x1, y1 = float(xs.max() + 1), float(ys.max() + 1)
    bw, bh = x1 - x0, y1 - y0
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0

    # 1. GT_BOX (+3px margin matching legacy Nacala protocol)
    gt_box = (
        max(1.0, x0 - 3.0),
        max(1.0, y0 - 3.0),
        min(float(w - 1), x1 + 3.0),
        min(float(h - 1), y1 + 3.0),
    )
    prompts = [
        PromptSpec(
            case_id=case_id,
            instance_id=f"{case_id}_gt_box",
            frame_id=frame_id,
            protocol="GT_BOX",
            box_xyxy_px=gt_box,
            generation_source="gold_bbox_plus_3px",
            seed=_deterministic_seed(case_id, "gt_box"),
        )
    ]

    # 2. Deterministic JITTER_BOX variants (mild and hard)
    jitter_specs = [
        ("jitter_mild", 0.10, 1.10),
        ("jitter_hard", 0.20, 0.85),
    ]
    for jname, max_shift, scale_f in jitter_specs:
        jseed = _deterministic_seed(case_id, jname)
        rng = np.random.Generator(np.random.PCG64(jseed))
        dx = float(rng.choice([-1.0, 1.0])) * max_shift * bw
        dy = float(rng.choice([-1.0, 1.0])) * max_shift * bh
        nw, nh = max(8.0, bw * scale_f), max(8.0, bh * scale_f)
        jx0 = max(1.0, min(float(w - 9), cx + dx - nw / 2.0))
        jy0 = max(1.0, min(float(h - 9), cy + dy - nh / 2.0))
        jx1 = max(jx0 + 4.0, min(float(w - 1), cx + dx + nw / 2.0))
        jy1 = max(jy0 + 4.0, min(float(h - 1), cy + dy + nh / 2.0))
        prompts.append(
            PromptSpec(
                case_id=case_id,
                instance_id=f"{case_id}_{jname}",
                frame_id=frame_id,
                protocol="JITTER_BOX",
                box_xyxy_px=(jx0, jy0, jx1, jy1),
                generation_source=f"seeded_{jname}",
                seed=jseed,
            )
        )
    return prompts


def render_synthetic_roof_image(
    *,
    case_id: str,
    family_id: str,
    split: str,
    stratum: str,
    outer_ring_m: list[tuple[float, float]],
    holes_m: list[list[tuple[float, float]]],
    gsd_m_per_px: float,
    seed: int,
    low_contrast: bool = False,
    add_neighbor_roof: bool = True,
    add_shadow: bool = True,
    blur_sigma: float = 0.0,
    jpeg_quality: int = 95,
    texture_kind: str = "corrugated",
) -> RenderedSyntheticCase:
    """Render a synthetic overhead rooftop image with exact analytical gold mask and frozen prompts."""
    rng = np.random.Generator(np.random.PCG64(seed))
    pts_m = np.asarray(outer_ring_m, dtype=np.float64)
    bounds = (
        float(pts_m[:, 0].min()),
        float(pts_m[:, 1].min()),
        float(pts_m[:, 0].max()),
        float(pts_m[:, 1].max()),
    )
    margin_px = int(rng.integers(48, 84))
    aff_w2p, w, h = _world_to_pixel_affine(bounds, gsd_m_per_px, margin_px)
    actual_gsd = float(1.0 / abs(aff_w2p[0, 0]))

    outer_px = _transform_ring(aff_w2p, outer_ring_m)
    holes_px = [_transform_ring(aff_w2p, hr) for hr in holes_m]

    # Exact analytical gold mask BEFORE any photometric effects
    gold_mask = _rasterize_polygon_exact(w, h, outer_px, holes_px, supersample=2)

    # Render textured background (ground / road / vegetation)
    if low_contrast:
        bg_base = np.array([118, 122, 116], dtype=np.float32)
        roof_base = np.array([142, 146, 144], dtype=np.float32)
    else:
        bg_palettes = [
            np.array([72, 92, 68], dtype=np.float32),
            np.array([96, 92, 85], dtype=np.float32),
            np.array([62, 76, 82], dtype=np.float32),
        ]
        roof_palettes = [
            np.array([168, 88, 66], dtype=np.float32),   # terracotta / red metal
            np.array([78, 122, 166], dtype=np.float32),  # blue corrugated steel
            np.array([186, 184, 174], dtype=np.float32), # light concrete
            np.array([145, 160, 142], dtype=np.float32), # green metal
        ]
        bg_base = bg_palettes[int(rng.integers(0, len(bg_palettes)))]
        roof_base = roof_palettes[int(rng.integers(0, len(roof_palettes)))]

    canvas = np.broadcast_to(bg_base, (h, w, 3)).astype(np.float32).copy()
    bg_noise = rng.normal(0.0, 9.0, size=(h, w, 3)).astype(np.float32)
    canvas += bg_noise

    # Optional distracting nearby neighbor roof outside target bbox
    if add_neighbor_roof:
        ys, xs = np.nonzero(gold_mask)
        gx1 = int(xs.max())
        if gx1 + 40 < w:
            nx0 = min(w - 30, gx1 + int(rng.integers(14, 28)))
            ny0 = max(10, int(ys.min()))
            ny1 = min(h - 10, int(ys.max()))
            nx1 = min(w - 6, nx0 + int(rng.integers(30, 60)))
            if nx1 > nx0 + 8 and ny1 > ny0 + 8:
                n_col = roof_base * rng.uniform(0.75, 1.15)
                canvas[ny0:ny1, nx0:nx1] = n_col + rng.normal(0.0, 5.0, size=(ny1 - ny0, nx1 - nx0, 3))

    # Render roof texture on supersampled/pixel mask
    roof_tex = np.broadcast_to(roof_base, (h, w, 3)).astype(np.float32).copy()
    if texture_kind == "corrugated":
        yy, xx = np.mgrid[0:h, 0:w]
        stripes = 10.0 * np.sin((xx * 0.8 + yy * 0.2))
        roof_tex += stripes[:, :, None]
    elif texture_kind == "tiled":
        yy, xx = np.mgrid[0:h, 0:w]
        grid = ((xx % 10 == 0) | (yy % 8 == 0)).astype(np.float32) * -14.0
        roof_tex += grid[:, :, None]
    roof_tex += rng.normal(0.0, 6.0, size=(h, w, 3)).astype(np.float32)

    # Decorative cast shadow (does NOT alter gold_mask!)
    if add_shadow:
        shift_x, shift_y = int(rng.integers(8, 18)), int(rng.integers(8, 18))
        sh_mask = np.zeros_like(gold_mask)
        sh_mask[shift_y:, shift_x:] = gold_mask[: h - shift_y, : w - shift_x]
        cast_on_bg = (sh_mask == 1) & (gold_mask == 0)
        canvas[cast_on_bg] *= 0.58

    # Composite roof onto canvas (holes stay dark courtyard/ground)
    fg = gold_mask == 1
    canvas[fg] = roof_tex[fg]

    # Darken interior holes slightly for courtyard realism
    for hole in holes_px:
        hm = _rasterize_polygon_exact(w, h, hole, [], supersample=1)
        canvas[hm == 1] = bg_base * 0.65 + rng.normal(0.0, 6.0, size=(int(hm.sum()), 3))

    rgb = np.clip(canvas, 0, 255).astype(np.uint8)
    if blur_sigma > 0.0:
        k = max(3, int(round(blur_sigma * 4)) | 1)
        rgb = cv2.GaussianBlur(rgb, (k, k), blur_sigma)

    # Encode JPEG (or PNG if quality==100)
    buf = io.BytesIO()
    if jpeg_quality >= 100:
        Image.fromarray(rgb, mode="RGB").save(buf, format="PNG")
        media_type = "image/png"
    else:
        Image.fromarray(rgb, mode="RGB").save(buf, format="JPEG", quality=jpeg_quality)
        media_type = "image/jpeg"
    img_bytes = buf.getvalue()

    frame_id = f"{case_id}_frame"
    pixel_to_world = np.linalg.inv(np.vstack([aff_w2p, [0.0, 0.0, 1.0]]))[:2, :]
    frame = PixelFrame(
        frame_id=frame_id,
        width_px=w,
        height_px=h,
        gsd_m_per_px=actual_gsd,
        pixel_to_geo=pixel_to_world.tolist(),
    )
    prompts = _make_prompts(case_id, frame_id, gold_mask, w, h, is_negative=False)

    return RenderedSyntheticCase(
        case_id=case_id,
        family_id=family_id,
        split=split,
        stratum=stratum,
        image_bytes=img_bytes,
        media_type=media_type,
        width_px=w,
        height_px=h,
        gsd_m_per_px=actual_gsd,
        gold_mask=gold_mask,
        gold_outer_px=outer_px,
        gold_holes_px=holes_px,
        frame=frame,
        prompts=prompts,
        metadata={
            "gsd_m_per_px": actual_gsd,
            "low_contrast": low_contrast,
            "add_neighbor_roof": add_neighbor_roof,
            "add_shadow": add_shadow,
            "blur_sigma": blur_sigma,
            "jpeg_quality": jpeg_quality,
            "texture_kind": texture_kind,
            "world_to_pixel": aff_w2p.tolist(),
            "occlusion_policy": "FULL_OUTLINE",
            "has_holes": len(holes_m) > 0,
        },
    )


def render_negative_no_roof_case(*, case_id: str, family_id: str, split: str, seed: int) -> RenderedSyntheticCase:
    """Negative control image with ground/road texture and ZERO roofs (gold mask all zeros)."""
    rng = np.random.Generator(np.random.PCG64(seed))
    w, h = 320, 320
    bg = np.broadcast_to(np.array([82, 94, 78], dtype=np.float32), (h, w, 3)).copy()
    bg += rng.normal(0.0, 10.0, size=(h, w, 3)).astype(np.float32)
    # Add road stripe
    bg[140:180, :] = np.array([105, 105, 108], dtype=np.float32) + rng.normal(0.0, 5.0, size=(40, w, 3))
    rgb = np.clip(bg, 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(buf, format="JPEG", quality=85)
    gold_mask = np.zeros((h, w), dtype=np.uint8)
    frame = PixelFrame(frame_id=f"{case_id}_frame", width_px=w, height_px=h, gsd_m_per_px=0.1)
    prompts = _make_prompts(case_id, frame.frame_id, gold_mask, w, h, is_negative=True)
    return RenderedSyntheticCase(
        case_id=case_id,
        family_id=family_id,
        split=split,
        stratum="negative_no_roof",
        image_bytes=buf.getvalue(),
        media_type="image/jpeg",
        width_px=w,
        height_px=h,
        gsd_m_per_px=0.1,
        gold_mask=gold_mask,
        gold_outer_px=[],
        gold_holes_px=[],
        frame=frame,
        prompts=prompts,
        metadata={"is_negative_control": True, "occlusion_policy": "EMPTY"},
    )
