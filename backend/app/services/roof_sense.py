"""Reads one straight-down picture of a house: roof planes, objects on the roof, trees, neighbours and their heights.

The network (ml/roofsense) learned from Dutch aerial photos paired with laser scans and from satellite pictures of
Asian, African, European and American cities with roofs drawn by hand. From a single picture it estimates where each
roof ends, which way each spot of it slopes and how high things stand.
Everything it returns is an estimate for the engineer to look over, never a measurement.
"""
from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path
from threading import RLock

import cv2
import numpy as np
import shapely
from pydantic import Field
from shapely.affinity import translate
from shapely.geometry import Polygon

from app.schemas import NormalizedPoint, StrictModel
from app.services.roof_planes import split_sense
from app.services.roof_kind import roof_kind

MODEL = Path(os.getenv("ROOFSENSE_MODEL", Path(__file__).resolve().parents[2] / "models" / "roofsense.onnx"))
MPP, SIDE = .3, 320            # what the network was trained on: 0.3 m per pixel, 96 m across
MAX_SHIFT_M = 9.
_lock = RLock()


class HouseOutline(StrictModel):
    id: str = Field(max_length=60)
    ring: list[NormalizedPoint] = Field(min_length=3, max_length=200)


class ReadRequest(StrictModel):
    image_data_url: str = Field(max_length=18_000_000)
    width_m: float = Field(gt=20, le=260, description="Ground covered by the square picture")
    # All outlines in image percent, origin top left. The picture is turned so the roof's walls run along its edges.
    roof: list[NormalizedPoint] = Field(default_factory=list, max_length=200)
    houses: list[HouseOutline] = Field(default_factory=list, max_length=120)
    at: NormalizedPoint | None = Field(default=None, description="A spot on the house whose outline is wanted")


class RoofKindAnswer(StrictModel):
    id: str
    label: str
    sure: bool
    alternatives: list[str] = Field(default_factory=list)


class ReadFace(StrictModel):
    polygon: list[NormalizedPoint]
    tilt_deg: float = Field(ge=0, le=90)
    downhill_deg: float = Field(ge=0, le=360)
    height_above_eave_m: float = Field(ge=0)


class ReadObject(StrictModel):
    x_pct: float
    y_pct: float
    width_pct: float = Field(gt=0)
    depth_pct: float = Field(gt=0)
    rotation_deg: float
    area_m2: float = Field(ge=0)
    height_m: float | None
    confidence: float = Field(ge=0, le=1)
    kind: str = "other"
    height_assumed: bool = True
    label: str | None = None
    shape: str = "rect"
    polygon: list[NormalizedPoint] | None = None
    kind_sure: bool | None = None
    kind_margin: float | None = Field(default=None, ge=0, le=1)
    decision_score: float | None = None
    height_from: str | None = None
    observation: str | None = None


class ReadAnswer(StrictModel):
    faces: list[ReadFace]
    objects: list[ReadObject]
    houses: list[dict]
    trees: list[dict]
    roof_kind: RoofKindAnswer | None = None
    roof_height_m: float | None
    roof_seen: float | None
    outline: list[NormalizedPoint] | None
    shift_m: dict[str, float]
    notes: list[str]


def available() -> bool:
    return MODEL.is_file()


@lru_cache(maxsize=1)
def _net():
    return cv2.dnn.readNetFromONNX(str(MODEL))


def _forward(rgb):
    with _lock:
        net = _net()
        net.setInput(rgb.transpose(2, 0, 1)[None].astype(np.float32))
        return net.forward()[0].transpose(1, 2, 0).copy()


def _views(rgb):
    """Average over the picture and its half turn; the slope vectors turn with it."""
    out = _forward(rgb)
    turned = np.rot90(_forward(np.ascontiguousarray(np.rot90(rgb, 2))), 2).copy()
    turned[..., 4:6] *= -1
    return (out + turned) / 2


def read_maps(image_bgr, width_m):
    """Maps at 0.3 m per pixel: roof, tree, object, border (0..1), slope right, slope down, height (m), house outline (0..1)."""
    n = max(SIDE, int(round(width_m / MPP)))
    rgb = cv2.cvtColor(cv2.resize(image_bgr, (n, n), interpolation=cv2.INTER_AREA if image_bgr.shape[0] > n else cv2.INTER_CUBIC), cv2.COLOR_BGR2RGB)
    starts = sorted({min(i, n - SIDE) for i in range(0, n, SIDE - 64)}) if n > SIDE else [0]
    ramp = np.minimum(np.arange(1, SIDE + 1), np.arange(SIDE, 0, -1)).clip(max=48) / 48
    weight = np.outer(ramp, ramp)[..., None].astype(np.float32)
    total, seen = np.zeros((n, n, 8), np.float32), np.zeros((n, n, 1), np.float32)
    # Hold the lock across one read_maps call so concurrent callers cannot evict _net mid-run.
    with _lock:
        try:
            for y in starts:
                for x in starts:
                    total[y:y + SIDE, x:x + SIDE] += _views(rgb[y:y + SIDE, x:x + SIDE]) * weight
                    seen[y:y + SIDE, x:x + SIDE] += weight
        finally:
            _net.cache_clear()
    m = total / seen
    for k in (0, 1, 2, 3, 7):
        m[..., k] = 1 / (1 + np.exp(-np.clip(m[..., k], -30, 30)))
    m[..., 6] = np.expm1(np.clip(m[..., 6], 0, 5))
    return m


def _fill(shape_px, n):
    mask = np.zeros((n, n), np.uint8)
    for g in getattr(shape_px, "geoms", [shape_px]):
        if g.geom_type == "Polygon" and not g.is_empty:
            cv2.fillPoly(mask, [np.int32(np.round(np.array(g.exterior.coords) - .5))], 1)
    return mask.astype(bool)


def _polygon(points, n):
    p = Polygon([(q.x * n / 100, q.y * n / 100) for q in points])
    p = p if p.is_valid else p.buffer(0)
    return max(p.geoms, key=lambda g: g.area) if p.geom_type == "MultiPolygon" else p


def _pct(coords, n):
    return [{"x": round(float(x) / n * 100, 4), "y": round(float(y) / n * 100, 4)} for x, y in coords]


def map_shift(roof, footprints):
    """How far mapped outlines sit from the roofs in the picture (pixels right, down): map and picture were tied to
    the ground separately and disagree by metres in most places, by the same amount for a whole street."""
    n = roof.shape[0]
    want = _fill(shapely.MultiPolygon([p for p in footprints if p.geom_type == "Polygon" and not p.is_empty]), n).astype(np.float32)
    if want.sum() < 400:
        return 0., 0.
    pull = np.fft.irfft2(np.fft.rfft2(roof - .4) * np.conj(np.fft.rfft2(want)), s=roof.shape)
    r = int(MAX_SHIFT_M / MPP)
    window = np.roll(pull, (r, r), (0, 1))[:2 * r + 1, :2 * r + 1]
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    window = window - want.sum() * .004 * np.hypot(xx, yy)        # nearer is likelier
    y, x = np.unravel_index(int(window.argmax()), window.shape)
    gain = (window[y, x] - window[r, r]) / want.sum()
    return (float(x - r), float(y - r)) if gain > .03 else (0., 0.)


def _objects(m, roof_px, n):
    """Things standing on the roof, as boxes along the walls (tilted only when that fits clearly better)."""
    inside = cv2.erode(_fill(roof_px, n).astype(np.uint8), np.ones((3, 3), np.uint8))
    inside = inside.astype(bool)
    k = 4                                               # finer grid: an air conditioner is three pixels wide
    prob = cv2.resize(m[..., 2] * inside, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    height = m[..., 6]
    count, labels, stats, _ = cv2.connectedComponentsWithStats((prob > .5).astype(np.uint8))
    out = []
    for i in range(1, count):
        area = stats[i, 4] * (MPP / k) ** 2
        if area < .6 or area > .5 * roof_px.area * MPP ** 2:
            continue
        ys, xs = np.nonzero(labels == i)
        pts = np.stack([xs, ys], 1).astype(np.float32)
        x0, x1 = np.percentile(xs, (2, 98)); y0, y1 = np.percentile(ys, (2, 98))
        box, angle = ((x0 + x1) / 2, (y0 + y1) / 2, x1 - x0 + 1, y1 - y0 + 1), 0.
        (cx, cy), (w, h), a = cv2.minAreaRect(pts)
        if w * h < .72 * box[2] * box[3]:
            box, angle = (cx, cy, w, h), (a + 45) % 90 - 45
            if (a - angle) % 180 > 1:
                box = (cx, cy, h, w)
        cx, cy, w, h = (v / k for v in box)
        core = cv2.resize((labels == i).astype(np.uint8), (n, n), interpolation=cv2.INTER_AREA) > 0
        around = cv2.dilate(core.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool) & inside & (m[..., 2] < .3)
        top = float(np.percentile(height[core], 80)) if core.any() else 0.
        rise = top - float(np.median(height[around])) if around.sum() > 5 else 1.
        out.append({"x_pct": round((cx - w / 2) / n * 100, 3), "y_pct": round((cy - h / 2) / n * 100, 3), "width_pct": round(w / n * 100, 3), "depth_pct": round(h / n * 100, 3),
                    "rotation_deg": round(-float(angle), 1), "area_m2": round(w * h * MPP ** 2, 2), "height_m": round(float(np.clip(rise, .4, 3.5)), 1),
                    "confidence": round(float(prob[labels == i].mean()), 2)})
    return sorted(({**o, "kind": "other", "height_assumed": True} for o in out if o["confidence"] >= .5), key=lambda o: -o["confidence"])[:30]


def _trees(m, keep_out, n):
    """Crowns: a tree mask split at its thickest points, each with the height seen under it."""
    mask = ((m[..., 1] > .5) & (m[..., 1] > m[..., 0]) & ~keep_out).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    # A crown is highest in the middle, so height helps to part two crowns that touch.
    rise = cv2.GaussianBlur(m[..., 6], (0, 0), 2)
    reach = cv2.GaussianBlur(cv2.distanceTransform(mask, cv2.DIST_L2, 5), (0, 0), 1.2) * (.6 + .4 * rise / (rise[mask > 0].max() if mask.any() else 1))
    distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    out = []
    while len(out) < 60:
        _, best, _, (x, y) = cv2.minMaxLoc(reach)
        radius = float(distance[max(0, y - 1):y + 2, max(0, x - 1):x + 2].max()) * MPP
        if best <= 0 or radius < .8:
            break
        radius = min(radius * 1.12, 8.)
        cv2.circle(reach, (x, y), max(2, int(radius * 1.35 / MPP)), 0, -1)
        spot = np.zeros((n, n), np.uint8); cv2.circle(spot, (x, y), max(1, int(radius * .7 / MPP)), 1, -1)
        height = float(np.percentile(m[..., 6][(spot > 0) & (mask > 0)], 75))
        out.append({"x_pct": round(x / n * 100, 3), "y_pct": round(y / n * 100, 3), "crown_diameter_m": round(radius * 2, 1), "height_m": round(float(np.clip(height, 2., 35.)), 1)})
    return out


def _separate(m):
    """One number per house. Roofs standing wall to wall are one blob in the roof map, so houses start as the parts well
    inside their outlines and then grow back over them."""
    roof = m[..., 0] > .5
    seeds = (roof & (m[..., 7] < .4)).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(seeds, connectivity=4)
    small = stats[:, 4] * MPP ** 2 < 2.5
    small[0] = False
    labels[small[labels]] = 0
    if not labels.any():
        return labels
    away, nearest = cv2.distanceTransformWithLabels((labels == 0).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    owner = np.zeros(nearest.max() + 1, np.int32)
    owner[nearest[labels > 0]] = labels[labels > 0]
    return np.where(roof & (away < 4), owner[nearest], 0)


def _ring(mask):
    """The outline of a mask in pixels: a rectangle only when the mask really is one, otherwise its own corners."""
    contours = cv2.findContours(cv2.resize(mask.astype(np.uint8), None, fx=3, fy=3, interpolation=cv2.INTER_NEAREST), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    whole = Polygon((contour[:, 0] + .5) / 3) if len(contour) > 3 else None
    if whole is None:
        return None
    whole = whole if whole.is_valid else whole.buffer(0)
    box = Polygon(cv2.boxPoints(cv2.minAreaRect(contour)) / 3)
    if box.is_valid and box.area > 0 and whole.intersection(box).area / whole.union(box).area > .86:
        # A roof cut by the edge of the picture: its rectangle may reach past that edge.
        box = box.intersection(shapely.box(0, 0, mask.shape[1], mask.shape[0]))
        return box if box.geom_type == "Polygon" else None
    shape = whole.simplify(.7 / MPP)
    shape = max(shape.geoms, key=lambda g: g.area) if shape.geom_type == "MultiPolygon" else shape
    return Polygon(shape.exterior) if shape.geom_type == "Polygon" and not shape.is_empty else None


def _beside(shape, own):
    """A neighbour never covers the roof being designed: the overlap is cut off, and a house that is mostly overlap is
    the same house drawn twice."""
    if own is None:
        return shape
    rest = shape.difference(own.buffer(.3 / MPP, join_style=2))
    rest = max(rest.geoms, key=lambda g: g.area) if rest.geom_type == "MultiPolygon" else rest
    return Polygon(rest.exterior) if rest.geom_type == "Polygon" and rest.area > .55 * shape.area else None


def _houses(m, footprints, shift, keep_out, n, own=None):
    """Mapped neighbours moved onto their roofs, then roofs the map does not know, each with its own outline."""
    roof, out, taken = m[..., 0], [], keep_out.copy()
    # Inside counts for a fit, and so does an outline running along the edge.
    pull = roof - .5
    for ident, shape in footprints:
        shape = translate(shape, *shift)
        best, at = -9., (0, 0)
        for dy in range(-5, 6):
            for dx in range(-5, 6):
                moved = _fill(translate(shape, dx, dy), n)
                if not moved.any():
                    continue
                rim = moved & ~cv2.erode(moved.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
                fit = float(pull[moved].mean()) + .5 * float(m[..., 7][rim].mean()) - .006 * math.hypot(dx, dy)
                if fit > best:
                    best, at = fit, (dx, dy)
        shape = _beside(translate(shape, *at), own)
        if shape is None or not (inside := _fill(shape, n)).any():
            continue
        taken |= cv2.dilate(inside.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
        out.append({"id": ident, "ring": _pct(shape.exterior.coords[:-1], n), "height_m": _storeys(m, inside), "seen": round(float(roof[inside].mean()), 2)})
    labels = np.where(taken, 0, _separate(m))
    for i in np.unique(labels)[1:]:
        # Cutting away known houses can leave slivers and loose bits: only a compact piece is a house.
        part = cv2.morphologyEx((labels == i).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        if part.sum() * MPP ** 2 < 14:
            continue
        shape = _ring(part)
        shape = shape and shape.is_valid and _beside(shape, own) or None
        if shape is None or shape.area * MPP ** 2 < 14:
            continue
        inside = part > 0
        out.append({"id": None, "ring": _pct(shape.exterior.coords[:-1], n), "height_m": _storeys(m, inside), "seen": round(float(roof[inside].mean()), 2)})
    return out


def _house_at(m, at, n):
    """Outline of the house under a spot, or the nearest one within 3 m."""
    labels = _separate(m)
    x, y = at.x * n / 100, at.y * n / 100
    yy, xx = np.nonzero(labels)
    if not len(xx):
        return None
    away = np.hypot(xx + .5 - x, yy + .5 - y)
    if away.min() > 3 / MPP:
        return None
    k = away.argmin()
    shape = _ring(labels == labels[yy[k], xx[k]])
    return None if shape is None or shape.area * MPP ** 2 < 8 else _pct(shape.exterior.coords[:-1], n)


def _storeys(m, inside):
    return round(float(np.clip(np.median(m[..., 6][inside]), 2.5, 200)), 1)


def read_picture(image_bgr, req: ReadRequest, maps=read_maps) -> dict:
    old_available = maps is not read_maps or available()
    m = maps(image_bgr, req.width_m) if old_available else np.zeros((max(SIDE, round(req.width_m / MPP)),) * 2 + (8,), np.float32)
    n = m.shape[0]
    scale = req.width_m / n                               # metres per pixel of the maps
    footprints = [(h.id, p) for h in req.houses if (p := _polygon(h.ring, n)).geom_type == "Polygon" and p.area > 20]
    shift = map_shift(m[..., 0], [p for _, p in footprints])
    result = {"faces": [], "objects": [], "roof_height_m": None, "roof_seen": None, "outline": _house_at(m, req.at, n) if req.at else None, "roof_kind": None}
    keep_out, own = np.zeros((n, n), bool), None
    selected = req.roof or [NormalizedPoint(**p) for p in result["outline"] or []]
    if len(selected) >= 3 and (roof_px := _polygon(selected, n)).geom_type == "Polygon" and roof_px.area > 30:
        inside, own = _fill(roof_px, n), roof_px
        keep_out = cv2.dilate(inside.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
        outline = Polygon([(x * scale, -y * scale) for x, y in roof_px.exterior.coords])
        planes = []; choice = None
        detail_note, detail_used = False, False
        if image_bgr is not None:
            from app.services import roof_detail
            if roof_detail.available():
                try:
                    detailed = roof_detail.read_roof(image_bgr, req.width_m, Polygon([(x * scale, y * scale) for x, y in roof_px.exterior.coords]))
                    if detailed is not None:
                        planes, result["objects"], result["roof_seen"] = detailed
                        detail_used = True
                except (cv2.error, ValueError, OSError, RuntimeError):
                    detail_note = True
        # Only split the coarse maps if the close-up reader did not supply the faces.
        if not detail_used and m[..., 0][inside].mean() >= .25:
            mask = cv2.erode(inside.astype(np.uint8), np.ones((3, 3), np.uint8)) if inside.sum() > 300 else inside
            ys, xs = np.nonzero(mask)
            # Drawing directions: right and up; the picture's rows run down.
            points = np.stack([(xs + .5) * scale, -(ys + .5) * scale], 1)
            values = m[ys, xs]
            from app.services import roof_choice
            if roof_choice.ENABLED:
                choice=roof_choice.choose_roof(outline,points,values[:,4:6]*(1,-1),values[:,0],values[:,6])
                planes=choice['faces']
            else:
                choice=None
                planes = split_sense(outline, points, values[:, 4:6] * (1, -1), values[:, 0], values[:, 6])
        result["roof_kind"] = roof_kind(planes, outline) if planes else None
        if not detail_used and choice is not None and result['roof_kind']:
            result['roof_kind'].update(sure=choice['sure'],alternatives=[a['kind'] for a in choice['alternatives']])
        for shape, direction, tan, seat in planes:
            # A lone flat plane keeps the old answer's empty-face convention.
            if len(planes) == 1 and tan < .001:
                continue
            result["faces"].append({"polygon": _pct([(x / scale, -y / scale) for x, y in shape.exterior.coords[:-1]], n), "tilt_deg": round(math.degrees(math.atan(tan)), 1),
                                    "downhill_deg": 180. if direction is None else round(math.degrees(math.atan2(*direction)) % 360, 1), "height_above_eave_m": round(float(seat), 2)})
        heights = m[..., 6][inside]
        result["roof_height_m"] = round(float(np.clip(np.percentile(heights, 20 if planes else 50), 2.5, 200)), 1) if old_available else None
        if result["roof_seen"] is None:
            result["roof_seen"] = round(float(m[..., 0][inside].mean()), 2)
        if not detail_used:
            result["objects"] = _objects(m, roof_px, n)
        if detail_note:
            result["detail_note"] = True
    others = [(i, p) for i, p in footprints if not keep_out[min(n - 1, max(0, int(p.centroid.y + shift[1]))), min(n - 1, max(0, int(p.centroid.x + shift[0])))]]
    houses = _houses(m, others, shift, keep_out, n, own)
    built = keep_out.copy()
    for h in houses:
        built |= _fill(Polygon([(q["x"] * n / 100, q["y"] * n / 100) for q in h["ring"]]), n)
    result.update(houses=houses, trees=_trees(m, built, n), shift_m={"right": round(shift[0] * scale, 2), "down": round(shift[1] * scale, 2)},
                  notes=["Mô hình đọc từ một ảnh chụp thẳng xuống. Hướng dốc, chiều cao và vật nhỏ là ước lượng, cần kỹ sư xem lại."])
    if result["roof_seen"] is not None and result["roof_seen"] < .25:
        result["roof_height_m"] = None
    if result.pop("detail_note", False):
        result["notes"].append("Chưa đọc được mô hình chi tiết; đang dùng đề xuất từ mô hình cũ.")
    return result
