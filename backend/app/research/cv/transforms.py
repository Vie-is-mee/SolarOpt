"""Geospatial & image coordinate transforms, EXIF-once decode, calibration, and 3D plane math.

Conventions (explicit, never silently altered):
- Image pixel frame: x right, y down, origin upper-left.
  Continuous pixel edges span [0, W] x [0, H]; pixel centers are at (i + 0.5, j + 0.5).
- World / drawing frame: x right, y up, metric units 'm' ONLY after verified calibration.
- Geographic bearing: 0° = North, 90° = East, 180° = South, 270° = West (clockwise).
  `north_rotation_deg` is the geographic bearing of the drawing's +Y axis (matches app/services/geometry.py).
- 3D roof plane: z(x, y) = z0 + gx * (x - x0) + gy * (y - y0), where (gx, gy) points uphill / -tan(tilt) downhill.
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from app.research.contracts import (
    MAX_DECODED_PIXELS,
    MAX_IMAGE_BYTES,
    MAX_IMAGE_CHANNELS,
    Calibration,
    ControlPointPair,
    PixelFrame,
)


# ---------------------------------------------------------------------------
# 2x3 Affine algebra (homogeneous 3x3 internally for exact composition/inversion)
# ---------------------------------------------------------------------------
def affine_to_3x3(m: list[list[float]] | np.ndarray) -> np.ndarray:
    arr = np.asarray(m, dtype=np.float64)
    if arr.shape != (2, 3):
        raise ValueError(f"Expected 2x3 affine matrix, got shape {arr.shape}.")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Affine matrix contains non-finite values.")
    out = np.eye(3, dtype=np.float64)
    out[:2, :] = arr
    return out


def compose_affine(*matrices: list[list[float]] | np.ndarray) -> np.ndarray:
    """Compose 2x3 affine transforms right-to-left: compose(B, A)(x) = B(A(x))."""
    result = np.eye(3, dtype=np.float64)
    for m in matrices:
        result = result @ affine_to_3x3(m)
    return result[:2, :]


def invert_affine(m: list[list[float]] | np.ndarray) -> np.ndarray:
    """Exact inverse of an invertible 2x3 affine transform."""
    h = affine_to_3x3(m)
    det = float(h[0, 0] * h[1, 1] - h[0, 1] * h[1, 0])
    if abs(det) < 1e-18:
        raise ValueError(f"Cannot invert singular affine matrix (det={det}).")
    inv = np.linalg.inv(h)
    return inv[:2, :]


def apply_affine(m: list[list[float]] | np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Apply 2x3 affine matrix to (N, 2) points."""
    arr = np.asarray(pts, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 2:
        raise ValueError(f"Expected (N, 2) points, got {arr.shape}.")
    if not np.all(np.isfinite(arr)):
        raise ValueError("Input points contain non-finite values.")
    mat = np.asarray(m, dtype=np.float64)
    if mat.shape != (2, 3):
        raise ValueError(f"Expected 2x3 affine matrix, got {mat.shape}.")
    return arr @ mat[:, :2].T + mat[:, 2]


def pixel_centers_to_edges(pts: np.ndarray) -> np.ndarray:
    """Convert 0-based pixel index coordinates (i, j) to continuous center coordinates (i+0.5, j+0.5)."""
    arr = np.asarray(pts, dtype=np.float64)
    return arr + 0.5


def pixel_edges_to_index(pts: np.ndarray) -> np.ndarray:
    """Convert continuous edge-space coordinates [0, W] x [0, H] to discrete pixel indices floor(x)."""
    arr = np.asarray(pts, dtype=np.float64)
    return np.floor(arr).astype(np.int64)


# ---------------------------------------------------------------------------
# EXIF-once safe image decode + explicit transform chain
# ---------------------------------------------------------------------------
def exif_orientation_affine(orientation: int, raw_w: int, raw_h: int) -> tuple[np.ndarray, int, int]:
    """Return exact 2x3 affine mapping raw pixel-edge coords [0, raw_w]x[0, raw_h] -> oriented coords.

    Matches PIL.ImageOps.exif_transpose pixel-edge geometry for all 8 EXIF orientations.
    """
    w, h = float(raw_w), float(raw_h)
    if orientation == 1:
        return np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]), raw_w, raw_h
    if orientation == 2:  # horizontal flip
        return np.array([[-1.0, 0.0, w], [0.0, 1.0, 0.0]]), raw_w, raw_h
    if orientation == 3:  # 180°
        return np.array([[-1.0, 0.0, w], [0.0, -1.0, h]]), raw_w, raw_h
    if orientation == 4:  # vertical flip
        return np.array([[1.0, 0.0, 0.0], [0.0, -1.0, h]]), raw_w, raw_h
    if orientation == 5:  # transpose (x<->y)
        return np.array([[0.0, 1.0, 0.0], [1.0, 0.0, 0.0]]), raw_h, raw_w
    if orientation == 6:  # 90° CW: (x, y) -> (h - y, x)
        return np.array([[0.0, -1.0, h], [1.0, 0.0, 0.0]]), raw_h, raw_w
    if orientation == 7:  # transverse: (x, y) -> (h - y, w - x)
        return np.array([[0.0, -1.0, h], [-1.0, 0.0, w]]), raw_h, raw_w
    if orientation == 8:  # 90° CCW: (x, y) -> (y, w - x)
        return np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, w]]), raw_h, raw_w
    raise ValueError(f"Unsupported EXIF orientation: {orientation}")


def crop_affine(x0: float, y0: float) -> np.ndarray:
    """Oriented pixel frame -> cropped frame starting at (x0, y0)."""
    return np.array([[1.0, 0.0, -float(x0)], [0.0, 1.0, -float(y0)]], dtype=np.float64)


def letterbox_affine(
    src_w: int,
    src_h: int,
    dst_w: int,
    dst_h: int,
) -> tuple[np.ndarray, float, float, float]:
    """Aspect-preserving isotropic resize + centered padding affine (crop -> model input).

    Returns (2x3 affine, scale, pad_x, pad_y).
    """
    if min(src_w, src_h, dst_w, dst_h) <= 0:
        raise ValueError("Image dimensions must be strictly positive.")
    scale = min(dst_w / float(src_w), dst_h / float(src_h))
    new_w = src_w * scale
    new_h = src_h * scale
    pad_x = (dst_w - new_w) / 2.0
    pad_y = (dst_h - new_h) / 2.0
    mat = np.array([[scale, 0.0, pad_x], [0.0, scale, pad_y]], dtype=np.float64)
    return mat, scale, pad_x, pad_y


@dataclass(frozen=True)
class DecodedImage:
    rgb: np.ndarray          # uint8 (H, W, 3) oriented RGB array
    frame: PixelFrame


def safe_decode_image_bytes(
    raw_bytes: bytes,
    *,
    frame_id: str,
    max_bytes: int = MAX_IMAGE_BYTES,
    max_pixels: int = MAX_DECODED_PIXELS,
    crop_xyxy: tuple[int, int, int, int] | None = None,
    letterbox_size: tuple[int, int] | None = None,
) -> DecodedImage:
    """Validate encoded size and decoded pixel dimensions BEFORE decoding; apply EXIF once."""
    if len(raw_bytes) == 0:
        raise ValueError("Empty image payload.")
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Image payload {len(raw_bytes)} bytes exceeds limit {max_bytes}.")

    prev_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                raw_w, raw_h = img.size
                if raw_w <= 0 or raw_h <= 0:
                    raise ValueError("Non-positive image dimensions.")
                if raw_w * raw_h > max_pixels:
                    raise ValueError(f"Image {raw_w}x{raw_h} ({raw_w * raw_h} px) exceeds {max_pixels} px decompression cap.")
                bands = len(img.getbands())
                if bands > MAX_IMAGE_CHANNELS:
                    raise ValueError(f"Image has {bands} channels; max allowed is {MAX_IMAGE_CHANNELS}.")
                exif = img.getexif()
                orientation = int(exif.get(274, 1)) if exif else 1
                if orientation not in range(1, 9):
                    orientation = 1
                raw_to_oriented, orient_w, orient_h = exif_orientation_affine(orientation, raw_w, raw_h)
                oriented = ImageOps.exif_transpose(img).convert("RGB")
                if oriented.size != (orient_w, orient_h):
                    raise RuntimeError("EXIF orientation transform size mismatch.")
                rgb = np.asarray(oriented, dtype=np.uint8)
        except Image.DecompressionBombError as exc:
            raise ValueError(f"Image exceeds {max_pixels} px decompression cap.") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max_pixels

    oriented_to_crop = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    cur_w, cur_h = orient_w, orient_h
    if crop_xyxy is not None:
        x0, y0, x1, y1 = crop_xyxy
        if not (0 <= x0 < x1 <= orient_w and 0 <= y0 < y1 <= orient_h):
            raise ValueError(f"Crop {crop_xyxy} out of bounds for oriented image ({orient_w}, {orient_h}).")
        oriented_to_crop = crop_affine(x0, y0)
        rgb = rgb[y0:y1, x0:x1].copy()
        cur_w, cur_h = x1 - x0, y1 - y0

    crop_to_model = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    if letterbox_size is not None:
        dst_w, dst_h = letterbox_size
        crop_to_model, _, _, _ = letterbox_affine(cur_w, cur_h, dst_w, dst_h)

    frame = PixelFrame(
        frame_id=frame_id,
        width_px=orient_w,
        height_px=orient_h,
        exif_orientation_applied=orientation,
        raw_to_oriented=raw_to_oriented.tolist(),
        oriented_to_crop=oriented_to_crop.tolist(),
        crop_to_model=crop_to_model.tolist(),
    )
    return DecodedImage(rgb=rgb, frame=frame)


def frame_raw_to_model(frame: PixelFrame) -> np.ndarray:
    """Full composed 2x3 affine: raw -> oriented -> crop -> model."""
    return compose_affine(frame.crop_to_model, frame.oriented_to_crop, frame.raw_to_oriented)


def frame_model_to_raw(frame: PixelFrame) -> np.ndarray:
    """Exact inverse 2x3 affine: model -> crop -> oriented -> raw."""
    return invert_affine(frame_raw_to_model(frame))


# ---------------------------------------------------------------------------
# GeoTIFF affine parsing via tifffile (handles standard tiepoint/scale AND rotated ModelTransformation)
# ---------------------------------------------------------------------------
def geotiff_pixel_to_geo_affine(geotiff_metadata: dict[str, Any]) -> tuple[np.ndarray, int | None]:
    """Build exact 2x3 pixel -> geographic/projected affine from tifffile geotiff_metadata.

    Supports both ModelTransformation (rotated/sheared rasters) and ModelTiepoint + ModelPixelScale.
    Does NOT silently swap lon/lat axes (always x=lon/easting, y=lat/northing).
    """
    epsg = None
    for key in ("ProjectedCSTypeGeoKey", "GeographicTypeGeoKey"):
        val = geotiff_metadata.get(key)
        if val is not None:
            epsg = int(val)
            break

    if "ModelTransformation" in geotiff_metadata:
        mt = np.asarray(geotiff_metadata["ModelTransformation"], dtype=np.float64).reshape(4, 4)
        aff = np.array([
            [mt[0, 0], mt[0, 1], mt[0, 3]],
            [mt[1, 0], mt[1, 1], mt[1, 3]],
        ], dtype=np.float64)
        return aff, epsg

    scale = geotiff_metadata.get("ModelPixelScale")
    tie = geotiff_metadata.get("ModelTiepoint")
    if scale is None or tie is None or len(scale) < 2 or len(tie) < 6:
        raise ValueError("GeoTIFF metadata missing both ModelTransformation and ModelTiepoint/ModelPixelScale.")
    sx, sy = float(scale[0]), float(scale[1])
    if sx <= 0 or sy <= 0:
        raise ValueError(f"Invalid GeoTIFF pixel scale: {(sx, sy)}")
    i0, j0, _, x0, y0, _ = [float(v) for v in tie[:6]]
    # x = x0 + (px - i0) * sx ; y = y0 - (py - j0) * sy  (north-up standard GeoTIFF)
    aff = np.array([
        [sx, 0.0, x0 - i0 * sx],
        [0.0, -sy, y0 + j0 * sy],
    ], dtype=np.float64)
    return aff, epsg


def read_geotiff_frame(path: Path, *, frame_id: str) -> PixelFrame:
    """Read GeoTIFF dimensions and georeferencing affine without loading full raster if unnecessary."""
    import tifffile

    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        h, w = int(page.imagelength), int(page.imagewidth)
        meta = tif.geotiff_metadata or {}
    aff, epsg = geotiff_pixel_to_geo_affine(meta)
    return PixelFrame(
        frame_id=frame_id,
        width_px=w,
        height_px=h,
        crs_epsg=epsg,
        pixel_to_geo=aff.tolist(),
    )


# ---------------------------------------------------------------------------
# Metric calibration: isotropic similarity & conditioned planar homography
# ---------------------------------------------------------------------------
def fit_measured_similarity(
    points: list[ControlPointPair],
    *,
    calibration_id: str,
    max_check_rmse_m: float = 0.25,
    confirmation_state: str = "UNCONFIRMED_DRAFT",
    source: str = "REFERENCE",
) -> Calibration:
    """Fit an isotropic 2D similarity transform (uniform scale + rotation + reflection-free or y-flip).

    Explicitly flips image y-down to world y-up so handedness stays right-handed (det > 0 in world XY).
    Never applies anisotropic X/Y stretching!
    Requires >= 2 non-coincident control points.
    """
    controls = [p for p in points if p.role == "control"]
    checks = [p for p in points if p.role == "independent_check"]
    if len(controls) < 2:
        raise ValueError("MEASURED_SIMILARITY requires at least 2 control points.")

    # Flip image y -> -y so both frames are right-handed before Umeyama isotropic fit
    src = np.array([[p.image_xy_px[0], -p.image_xy_px[1]] for p in controls], dtype=np.float64)
    dst = np.array([[p.world_xy_m[0], p.world_xy_m[1]] for p in controls], dtype=np.float64)

    src_mean = src.mean(axis=0)
    dst_mean = dst.mean(axis=0)
    src_c = src - src_mean
    dst_c = dst - dst_mean

    src_var = float(np.sum(src_c ** 2))
    if src_var < 1e-9:
        raise ValueError("Control points are coincident / degenerate.")

    cov = (dst_c.T @ src_c) / len(controls)
    u, s_vals, vt = np.linalg.svd(cov)
    d = np.eye(2, dtype=np.float64)
    if np.linalg.det(u @ vt) < 0:
        d[1, 1] = -1.0
    rot = u @ d @ vt
    scale = float(np.sum(s_vals * np.diag(d)) / (src_var / len(controls)))
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError(f"Degenerate or non-positive similarity scale: {scale}")

    # Map original (x_px, y_px) -> (x_px, -y_px) -> scale * rot @ p + t
    flip = np.array([[1.0, 0.0], [0.0, -1.0]], dtype=np.float64)
    linear = scale * (rot @ flip)
    t = dst_mean - scale * (rot @ src_mean)
    mat = np.hstack([linear, t.reshape(2, 1)])

    ctrl_pred = apply_affine(mat, np.array([p.image_xy_px for p in controls], dtype=np.float64))
    ctrl_rmse = float(np.sqrt(np.mean(np.sum((ctrl_pred - dst) ** 2, axis=1))))

    check_rmse = None
    if checks:
        chk_src = np.array([p.image_xy_px for p in checks], dtype=np.float64)
        chk_dst = np.array([p.world_xy_m for p in checks], dtype=np.float64)
        chk_pred = apply_affine(mat, chk_src)
        check_rmse = float(np.sqrt(np.mean(np.sum((chk_pred - chk_dst) ** 2, axis=1))))
        if check_rmse > max_check_rmse_m:
            raise ValueError(
                f"Independent check residual RMSE {check_rmse:.4f} m exceeds threshold {max_check_rmse_m:.4f} m."
            )

    return Calibration(
        calibration_id=calibration_id,
        mode="MEASURED_SIMILARITY",
        control_points=points,
        transform_matrix=mat.tolist(),
        scale_m_per_px=scale,
        control_residual_rmse_m=ctrl_rmse,
        check_residual_rmse_m=check_rmse,
        confirmation_state=confirmation_state,
        source=source,
    )


def _are_points_near_collinear(pts: np.ndarray, tol: float = 1e-4) -> bool:
    """Return True if any 3 of the first 4 points are nearly collinear (relative to span)."""
    span = max(float(np.ptp(pts[:, 0])), float(np.ptp(pts[:, 1])), 1e-9)
    norm_pts = (pts - pts.mean(axis=0)) / span
    n = len(norm_pts)
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                a, b, c = norm_pts[i], norm_pts[j], norm_pts[k]
                area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
                if area2 < tol:
                    return True
    return False


def apply_homography(h: list[list[float]] | np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Apply 3x3 planar homography to (N, 2) points; reject points at infinity."""
    hm = np.asarray(h, dtype=np.float64)
    if hm.shape != (3, 3):
        raise ValueError(f"Expected 3x3 homography, got {hm.shape}.")
    arr = np.asarray(pts, dtype=np.float64)
    ones = np.ones((arr.shape[0], 1), dtype=np.float64)
    hom = np.hstack([arr, ones]) @ hm.T
    w = hom[:, 2]
    if np.any(np.abs(w) < 1e-12):
        raise ValueError("Homography maps point onto line at infinity.")
    return hom[:, :2] / w[:, None]


def fit_planar_homography(
    points: list[ControlPointPair],
    *,
    calibration_id: str,
    max_condition_number: float = 1e6,
    max_check_rmse_m: float = 0.25,
    confirmation_state: str = "UNCONFIRMED_DRAFT",
    source: str = "REFERENCE",
) -> Calibration:
    """Fit normalized DLT planar homography from >=4 non-collinear coplanar control points + holdout check."""
    controls = [p for p in points if p.role == "control"]
    checks = [p for p in points if p.role == "independent_check"]
    if len(controls) < 4:
        raise ValueError("PLANAR_HOMOGRAPHY requires at least 4 coplanar control points.")
    if len(checks) < 1:
        raise ValueError("PLANAR_HOMOGRAPHY requires at least 1 independent holdout check point.")

    src = np.array([p.image_xy_px for p in controls], dtype=np.float64)
    dst = np.array([p.world_xy_m for p in controls], dtype=np.float64)

    if _are_points_near_collinear(src) or _are_points_near_collinear(dst):
        raise ValueError("Rejected ill-conditioned homography: control points are collinear or near-collinear.")

    def _norm_mat(p: np.ndarray) -> np.ndarray:
        mean = p.mean(axis=0)
        d = np.mean(np.linalg.norm(p - mean, axis=1))
        s = math.sqrt(2.0) / max(d, 1e-12)
        return np.array([[s, 0.0, -s * mean[0]], [0.0, s, -s * mean[1]], [0.0, 0.0, 1.0]], dtype=np.float64)

    t_src = _norm_mat(src)
    t_dst = _norm_mat(dst)
    sn = (np.hstack([src, np.ones((len(src), 1))]) @ t_src.T)[:, :2]
    dn = (np.hstack([dst, np.ones((len(dst), 1))]) @ t_dst.T)[:, :2]

    rows = []
    for (x, y), (u, v) in zip(sn, dn):
        rows.append([-x, -y, -1.0, 0.0, 0.0, 0.0, u * x, u * y, u])
        rows.append([0.0, 0.0, 0.0, -x, -y, -1.0, v * x, v * y, v])
    a_mat = np.asarray(rows, dtype=np.float64)
    _, sv, vt = np.linalg.svd(a_mat)
    if sv[-2] <= 1e-12 or (sv[0] / sv[-2]) > max_condition_number:
        raise ValueError("Rejected ill-conditioned homography (excessive condition number).")
    h_norm = vt[-1].reshape(3, 3)
    h = np.linalg.inv(t_dst) @ h_norm @ t_src
    if abs(h[2, 2]) < 1e-12:
        raise ValueError("Degenerate homography normalization.")
    h = h / h[2, 2]
    cond_h = float(np.linalg.cond(h))
    if not math.isfinite(cond_h) or cond_h > max_condition_number:
        raise ValueError(f"Rejected ill-conditioned homography matrix (cond={cond_h:.2e}).")

    ctrl_pred = apply_homography(h, src)
    ctrl_rmse = float(np.sqrt(np.mean(np.sum((ctrl_pred - dst) ** 2, axis=1))))

    chk_src = np.array([p.image_xy_px for p in checks], dtype=np.float64)
    chk_dst = np.array([p.world_xy_m for p in checks], dtype=np.float64)
    chk_pred = apply_homography(h, chk_src)
    check_rmse = float(np.sqrt(np.mean(np.sum((chk_pred - chk_dst) ** 2, axis=1))))
    if check_rmse > max_check_rmse_m:
        raise ValueError(
            f"Homography independent holdout residual {check_rmse:.4f} m exceeds {max_check_rmse_m:.4f} m "
            "(points may be off-plane or mislabeled)."
        )

    return Calibration(
        calibration_id=calibration_id,
        mode="PLANAR_HOMOGRAPHY",
        control_points=points,
        transform_matrix=h.tolist(),
        control_residual_rmse_m=ctrl_rmse,
        check_residual_rmse_m=check_rmse,
        confirmation_state=confirmation_state,
        source=source,
    )


# ---------------------------------------------------------------------------
# 3D Roof plane equation & geographic bearing helpers (aligned with geometry.py)
# ---------------------------------------------------------------------------
def plane_slopes(tilt_deg: float, azimuth_deg: float, north_rotation_deg: float = 0.0) -> tuple[float, float]:
    """Return (gx, gy) such that z(x, y) = z0 + gx*(x-x0) + gy*(y-y0).

    Matches app/services/geometry.py:slopes() exactly:
    azimuth_deg is the geographic downhill direction (0=N, 90=E, 180=S, 270=W).
    """
    bearing_rad = math.radians(azimuth_deg - north_rotation_deg)
    gradient = -math.tan(math.radians(tilt_deg))
    return gradient * math.sin(bearing_rad), gradient * math.cos(bearing_rad)


def plane_z(
    x: float,
    y: float,
    *,
    z0: float,
    x0: float,
    y0: float,
    tilt_deg: float,
    azimuth_deg: float,
    north_rotation_deg: float = 0.0,
) -> float:
    gx, gy = plane_slopes(tilt_deg, azimuth_deg, north_rotation_deg)
    return z0 + gx * (x - x0) + gy * (y - y0)


def geographic_bearing_to_drawing_unit(azimuth_deg: float, north_rotation_deg: float = 0.0) -> tuple[float, float]:
    """Unit horizontal vector (ux, uy) in drawing XY (x right, y up) pointing toward geographic bearing."""
    rad = math.radians(azimuth_deg - north_rotation_deg)
    return math.sin(rad), math.cos(rad)
