"""Close-up roof proposals; the trained model is optional and never kept resident."""
from __future__ import annotations

import importlib.util
import math
import os
from pathlib import Path

import cv2
import numpy as np
from shapely.geometry import Polygon

from app.services.object_kinds import ROOF_KINDS

# The model contract is shared with training rather than copied into serving code.
_contract = next(p for root in (Path(__file__).resolve().parents[2], Path(__file__).resolve().parents[3])
                 if (p := root / 'ml' / 'roofdetail' / 'spec.py').is_file())
_module = importlib.util.spec_from_file_location('roofdetail_spec', _contract)
spec = importlib.util.module_from_spec(_module)
_module.loader.exec_module(spec)
MODEL = Path(os.getenv('ROOFDETAIL_MODEL', Path(__file__).resolve().parents[2] / 'models' / 'roofdetail.onnx'))


def available():
    return MODEL.is_file()


def _forward(net, rgb):
    net.setInput(rgb.transpose(2, 0, 1)[None].astype(np.float32))
    output = net.forward()
    if output.shape != (1, spec.N_CHANNELS, spec.SIZE, spec.SIZE) or not np.isfinite(output).all():
        raise ValueError('The roofdetail model returned invalid maps')
    return output[0].transpose(1, 2, 0).copy()


def _views(net, rgb):
    out = _forward(net, rgb)
    turned = np.rot90(_forward(net, np.ascontiguousarray(np.rot90(rgb, 2))), 2).copy()
    turned[..., spec.SLOPE_X:spec.SLOPE_Y + 1] *= -1
    out += turned
    out *= .5
    return out


def read_maps(image, width_m, outline):
    """Return (maps, origin right/down in metres), always at the contract's 0.15 m."""
    from app.services import roof_sense
    if not available() or image is None or outline.is_empty:
        return None
    x0, y0, x1, y1 = outline.bounds
    n = max(spec.SIZE, int(math.ceil((max(x1 - x0, y1 - y0) + 1.2) / spec.GSD)))
    if max(x1 - x0, y1 - y0) > 50:
        n = max(n, spec.SIZE + 1)
    origin = np.array(((x0 + x1) / 2, (y0 + y1) / 2)) - n * spec.GSD / 2
    total, seen = np.zeros((n, n, spec.N_CHANNELS), np.float32), np.zeros((n, n, 1), np.float32)
    stride = spec.SIZE - 64
    starts = sorted({min(i, n - spec.SIZE) for i in range(0, n, stride)})
    ramp = np.minimum(np.arange(1, spec.SIZE + 1), np.arange(spec.SIZE, 0, -1)).clip(max=32) / 32
    weight = np.outer(ramp, ramp)[..., None].astype(np.float32)
    net = None
    # The old reader clears its cache under this same lock, so two networks cannot coexist.
    with roof_sense._lock:
        try:
            roof_sense._net.cache_clear()
            net = cv2.dnn.readNetFromONNX(str(MODEL))
            source_scale = image.shape[0] / width_m
            for y in starts:
                for x in starts:
                    matrix = np.array(((spec.GSD * source_scale, 0, (origin[0] + x * spec.GSD) * source_scale),
                                       (0, spec.GSD * source_scale, (origin[1] + y * spec.GSD) * source_scale)), np.float32)
                    crop = cv2.warpAffine(image, matrix, (spec.SIZE, spec.SIZE), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT_101)
                    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
                    total[y:y + spec.SIZE, x:x + spec.SIZE] += _views(net, rgb) * weight
                    seen[y:y + spec.SIZE, x:x + spec.SIZE] += weight
        finally:
            del net
    total /= seen
    for channel in spec.LOGITS:
        total[..., channel] = 1 / (1 + np.exp(-np.clip(total[..., channel], -30, 30)))
    return total, origin


def _inside(outline, origin, n):
    mask = np.zeros((n, n), np.uint8)
    for part in getattr(outline, 'geoms', [outline]):
        if part.geom_type != 'Polygon':
            continue
        ring = np.int32(np.round((np.asarray(part.exterior.coords) - origin) / spec.GSD - .5))
        cv2.fillPoly(mask, [ring], 1)
        for hole in part.interiors:
            cv2.fillPoly(mask, [np.int32(np.round((np.asarray(hole.coords) - origin) / spec.GSD - .5))], 0)
    return mask


def objects(maps, origin, outline, width_m):
    """Separate object interiors by rim, then return conservative boxes or round tanks."""
    mask = _inside(outline, origin, len(maps))
    inside = cv2.erode(mask, np.ones((3, 3), np.uint8)).astype(bool)
    body = (maps[..., spec.OBJECT] >= .6) & inside & (maps[..., spec.ROOF] >= .5)
    seeds = (body & (maps[..., spec.RIM] < .45)).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(seeds)
    found = []
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] * spec.GSD ** 2 < .15:
            continue
        core = labels == i
        ys, xs = np.nonzero(core)
        confidence = float(maps[..., spec.OBJECT][core].mean())
        kinds = np.array([maps[..., k][core].mean() for k in spec.KINDS])
        channel = spec.KINDS[int(kinds.argmax())]
        known_kind = kinds.max() >= .6 and (len(kinds) < 2 or np.partition(kinds, -2)[-1] - np.partition(kinds, -2)[-2] >= .1)
        mapping = {spec.TANK: ('tank', 'Bồn nước', 1.6), spec.SOLAR_PANEL: ('other', 'Tấm pin mặt trời', .1),
                   spec.SKYLIGHT: ('skylight', 'Giếng trời', .4), spec.STRUCTURE: ('stair', 'Khối tum trên mái', 2.7),
                   spec.EQUIPMENT: ('other', 'Thiết bị trên mái', None)}
        kind, label, height = mapping[channel] if known_kind else ('other', 'Vật trên mái', None)
        if kind not in ROOF_KINDS:
            kind = 'other'
        rectangle = cv2.minAreaRect(np.stack((xs + .5, ys + .5), 1).astype(np.float32))
        center, (w, h), angle = rectangle
        w, h = (w + 1) * spec.GSD, (h + 1) * spec.GSD
        cx, cy = origin + np.asarray(center) * spec.GSD
        shape = Polygon(cv2.boxPoints((tuple(origin + np.asarray(center) * spec.GSD), (w, h), angle)))
        if shape.is_empty or not outline.buffer(.02).covers(shape) or not .15 <= shape.area <= min(80., outline.area * .5):
            continue
        round_tank = kind == 'tank' and min(w, h) / max(w, h) > .75
        if round_tank:
            w = h = max(w, h)
            if not outline.buffer(.02).covers(Polygon(((cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2), (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)))):
                continue
        found.append({'x_pct': round((cx - w / 2) / width_m * 100, 4), 'y_pct': round((cy - h / 2) / width_m * 100, 4),
                      'width_pct': round(w / width_m * 100, 4), 'depth_pct': round(h / width_m * 100, 4),
                      'rotation_deg': 0. if round_tank else round(-float(angle), 2), 'area_m2': round(w * h, 3),
                      'height_m': height, 'height_assumed': True, 'kind': kind, 'label': label,
                      'shape': 'ellipse' if round_tank else 'rect', 'confidence': round(confidence, 3)})
    return sorted(found, key=lambda o: -o['confidence'])[:30]


def read_roof(image, width_m, outline):
    """Return (planes in Cartesian metres, objects, mean roof probability), or None."""
    from app.services.roof_planes import split_roof
    result = read_maps(image, width_m, outline)
    if result is None:
        return None
    maps, origin = result
    mask = _inside(outline, origin, len(maps)).astype(bool)
    valid = mask & (maps[..., spec.ROOF] >= .5)
    if not valid.any():
        return [], [], 0.
    # Sample before nonzero so a large roof does not allocate two full coordinate arrays.
    stride = max(1, int(math.ceil(math.sqrt(valid.size / 12000))))
    yy, xx = np.nonzero(valid[::stride, ::stride])
    yy, xx = yy * stride, xx * stride
    points = (np.stack((xx + .5, yy + .5), 1) * spec.GSD + origin) * (1, -1)
    values = maps[yy, xx]
    cartesian = Polygon([(x, -y) for x, y in outline.exterior.coords], [[(x, -y) for x, y in ring.coords] for ring in outline.interiors])
    planes = split_roof(cartesian, points, values[:, spec.SLOPE_X:spec.SLOPE_Y + 1] * (1, -1),
                        fold=values[:, spec.FOLD], step=values[:, spec.STEP], weight=values[:, spec.ROOF])
    return planes, objects(maps, origin, outline, width_m), float(maps[..., spec.ROOF][mask].mean())
