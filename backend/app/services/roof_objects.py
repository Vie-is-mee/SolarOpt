"""Compact roof features at several brightness levels, in ground metres."""
from __future__ import annotations

import cv2
import numpy as np
from shapely.geometry import Polygon, box

from app.services.object_kinds import infer_kind


def _pct(coords, n):
    return [{"x": round(float(x) / n * 100, 4), "y": round(float(y) / n * 100, 4)} for x, y in coords]


def _regions(channel, inside, scale, levels):
    # A closed level contour can survive a change of roofing colour nearby.
    bridge = np.ones((2 * round(.25 * scale) + 1,) * 2, np.uint8)
    for level in levels:
        for sign in (1, -1):
            mask = (channel > level if sign > 0 else channel < level).astype(np.uint8)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, bridge) & inside
            for c in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
                x, y, w, h = cv2.boundingRect(c)
                if (x == 0) + (y == 0) + (x + w == len(mask)) + (y + h == len(mask)) > 1:
                    continue
                area = cv2.contourArea(c)
                if not .28 <= area / scale**2 <= 40:
                    continue
                rect = cv2.minAreaRect(c)
                w, h = sorted(rect[1])
                if w < .36 * scale or h >= 5 * w or area < .62 * w * h:
                    continue
                yield c, rect, sign, area / (w * h)


def _shadow(gray, rim, center, background):
    # A cast shadow darkens one side. A dark outline wraps around the top.
    y, x = np.nonzero(rim & (gray < background - 32))
    if len(x) < .12 * rim.sum():
        return False
    dx, dy = x - center[0], y - center[1]
    length = np.maximum(1, np.hypot(dx, dy))
    return np.hypot((dx / length).mean(), (dy / length).mean()) > .55


def find_objects(image: np.ndarray, width_m: float, roof: list[dict], latitude: float | None = None,
                 longitude: float | None = None, object_map: np.ndarray | None = None) -> dict:
    """The sun elevation is unknown even with coordinates. Leave heights unset."""
    empty = {"objects": [], "notes": []}
    if len(roof) < 3 or width_m <= 0:
        return empty
    n = min(len(image), 800, max(1, round(width_m * 8)))
    scale = n / width_m
    boundary = Polygon([(p["x"] * n / 100, p["y"] * n / 100) for p in roof]).buffer(0)
    boundary = boundary.intersection(box(0, 0, n, n))
    if boundary.area < 2 * scale**2:
        return empty
    inside = np.zeros((n, n), np.uint8)
    for part in getattr(boundary, "geoms", [boundary]):
        if part.geom_type == "Polygon":
            cv2.fillPoly(inside, [np.int32(np.round(np.array(part.exterior.coords) - .5))], 1)
    core = cv2.erode(inside, np.ones((2 * round(.3 * scale) + 1,) * 2, np.uint8))
    small = cv2.resize(image, (n, n), interpolation=cv2.INTER_AREA)
    smooth = cv2.GaussianBlur(small, (5, 5), .85)
    gray = cv2.cvtColor(smooth, cv2.COLOR_BGR2GRAY)
    sat = cv2.cvtColor(smooth, cv2.COLOR_BGR2HSV)[..., 1]
    prob = None if object_map is None else cv2.resize(object_map.astype(np.float32), (n, n))
    pad = max(2, round(.48 * scale))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * pad + 1,) * 2)
    candidates = []
    for channel, levels in ((gray, range(24, 245, 14)), (sat, range(30, 211, 24))):
        for c, rect, sign, fill in _regions(channel, inside, scale, levels):
            if not core[c[:, 0, 1], c[:, 0, 0]].all():
                continue
            x, y, w, h = cv2.boundingRect(c)
            x0, y0 = max(0, x - pad), max(0, y - pad)
            roi = np.s_[y0:y+h+pad, x0:x+w+pad]
            blob = np.zeros_like(gray[roi])
            cv2.drawContours(blob, [c - (x0, y0)], 0, 1, -1)
            rim = (cv2.dilate(blob, kernel) & inside[roi] & (1 - blob)).astype(bool)
            if rim.sum() < 8:
                continue
            body = blob.astype(bool)
            inner, outer = channel[roi][body], channel[roi][rim]
            tone = float(np.median(inner))
            contrast = sign * (tone - np.median(outer))
            light = float(np.median(gray[roi][body]))
            around = gray[roi][rim]
            background = np.median(around)
            delta = light - background
            model = prob is not None and prob[roi][body].mean() >= .5
            area = np.prod(rect[1]) / scale**2
            edge = np.percentile(sign * (tone - outer), 80)
            strength = .65 * contrast + .35 * edge
            if contrast < 20 or abs(delta) < 18 or strength < (25 if model else 35):
                continue
            center = rect[0][0] - x0, rect[0][1] - y0
            shadow = delta > 0 and _shadow(gray[roi], rim, center, background)
            if not model:
                # Small specks on weathered roofs need stronger evidence.
                if area < 7 and (fill < .74 or (not shadow and abs(delta) < 85)):
                    continue
                if area >= 7 and not shadow and edge < 55:
                    continue
                if contrast < 2 * np.median(np.abs(inner - tone)):
                    continue
            score = .36 + min(.4, (strength - 32) / 160) + .25 * (fill - .6) + .12 * shadow + .14 * model
            if score < .38:
                continue
            # The bounding box can include a large strip of the adjacent roof.
            corners = cv2.boxPoints(rect) if area <= 40 else cv2.approxPolyDP(c, .2 * scale, True)[:, 0]
            if len(corners) < 3:
                continue
            shape = Polygon(corners + .5).buffer(0)
            # Dark cores lose a blurred edge to the brighter background.
            if delta < 0 and shape.area < 30 * scale**2:
                shape = shape.buffer(.16 * scale, join_style=2)
            shape = shape.intersection(boundary)
            if shape.geom_type != "Polygon" or not .4 <= shape.area / scale**2 <= 40:
                continue
            seen = ["contrast"] + (["shadow"] if shadow else []) + (["model"] if model else [])
            kind = "Tấm tối" if delta < 0 else "Hộp sáng"
            if shadow and .72 < fill < .86 and min(rect[1]) > .8 * max(rect[1]) and area < 6:
                kind = "Bồn nước"
            candidates.append((float(score), shape, kind, seen, delta < 0))
    objects, kept = [], []
    tops = [p for _, p, _, seen, _ in candidates if "shadow" in seen]
    for score, shape, kind, seen, dark in sorted(candidates, key=lambda a: -a[0]):
        if dark and "model" not in seen and any(shape.distance(p) < .35 * scale for p in tops):
            continue
        if any(shape.intersection(p).area > .35 * min(p.area, shape.area) for p in kept):
            continue
        kept.append(shape)
        objects.append(dict(ring=_pct(list(shape.exterior.coords)[:-1], n), kind_guess=kind, kind=infer_kind(kind),
                            height_m=None, height_from="guess", score=round(min(score, .98), 3), seen_by=seen))
    return {"objects": objects[:30], "notes": ["Chưa biết góc nắng để ước tính chiều cao."] if objects else []}


def _merge_fragments(labels, rim, gsd):
    """Join nearby incomplete pieces only when they still make one compact body."""
    ids = [int(i) for i in np.unique(labels) if i]
    kernel = np.ones((3, 3), np.uint8)
    def profile(core):
        yy, xx = np.nonzero(core)
        rect = cv2.minAreaRect(np.c_[xx, yy].astype(np.float32))
        sides = np.asarray(rect[1]) + 1
        fill = core.sum() / np.prod(sides)
        inner = cv2.erode(core.astype(np.uint8), kernel).astype(bool)
        boundary = core & ~inner
        closed = inner.any() and np.mean(rim[boundary] >= .6) >= .75 and rim[inner].mean() < .3
        round_body = max(sides) / min(sides) <= 1.3 and fill >= .7
        return sides, fill, closed, round_body
    for pos, i in enumerate(ids):
        if not (labels == i).any():
            continue
        for j in ids[pos+1:]:
            a, b = labels == i, labels == j
            if not b.any() or not np.any(cv2.dilate(a.astype(np.uint8), np.ones((5, 5), np.uint8)) & b):
                continue
            # Complete neighbouring rims and two round tops are evidence of separate tanks.
            sa, fa, ca, ra = profile(a); sb, fb, cb, rb = profile(b)
            if (ca and cb) or (ra and rb and min(a.sum(), b.sum()) >= .5 * max(a.sum(), b.sum())):
                continue
            distance = cv2.distanceTransform((~a).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
            if (float(distance[b].min()) - 1) * gsd >= .3 - 1e-6:
                continue
            joined = cv2.morphologyEx((a | b).astype(np.uint8), cv2.MORPH_CLOSE, kernel).astype(bool)
            sides, fill, _, _ = profile(joined)
            if max(sides) > 4 * min(sides) or fill < .72 or cv2.connectedComponents(joined.astype(np.uint8))[0] != 2:
                continue
            # Fill only the small bridge; a third object's pixels keep their owner.
            labels[(joined & ((labels == 0) | a | b))] = i
    return labels


def from_maps(maps, origin, outline, width_m, *, threshold=.72):
    """Read calibrated probabilities; rim-separated instances keep their measured outline."""
    from scipy.ndimage import distance_transform_edt
    from shapely.geometry import Point
    from shapely.affinity import affine_transform
    from shapely.ops import unary_union
    from app.services.roof_detail import spec, _inside
    mask = _inside(outline, origin, len(maps)).astype(bool)
    body = mask & (maps[..., spec.ROOF] >= .5) & (maps[..., spec.OBJECT] >= .5)
    seeds = body.copy()
    body_count, body_labels = cv2.connectedComponents(body.astype(np.uint8))
    for body_id in range(1, body_count):
        component = body_labels == body_id
        boundary = component & ~cv2.erode(component.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        # An isolated internal stripe is not evidence of two object outlines.
        if np.mean(maps[..., spec.RIM][boundary] >= .6) >= .5:
            seeds[component] &= maps[..., spec.RIM][component] < .6
    count, labels, stats, _ = cv2.connectedComponentsWithStats(seeds.astype(np.uint8))
    if count <= 1:
        return []
    # Discard specks before growing rims, so map noise cannot create new instances.
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] < 3:
            labels[labels == i] = 0
    if not labels.any():
        return []
    _, nearest = distance_transform_edt(labels == 0, return_indices=True)
    labels = np.where(body, labels[tuple(nearest)], 0)
    labels = _merge_fragments(labels, maps[..., spec.RIM], spec.GSD)
    distance = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 3) * spec.GSD
    hazard = np.maximum(maps[..., spec.FOLD], maps[..., spec.STEP])
    mapping = {spec.TANK: ('tank', 'Bồn nước', 1.6), spec.SOLAR_PANEL: ('other', 'Tấm pin mặt trời', .1),
               spec.SKYLIGHT: ('skylight', 'Giếng trời', .0), spec.STRUCTURE: ('stair', 'Khối tum trên mái', 2.7),
               spec.EQUIPMENT: ('other', 'Thiết bị trên mái', None)}
    found = []
    for i in range(1, count):
        core = labels == i
        area = core.sum() * spec.GSD ** 2
        if not .3 <= area <= min(80., outline.area * .6):
            continue
        eroded = cv2.erode(core.astype(np.uint8), np.ones((3,3), np.uint8)).astype(bool)
        boundary = core & ~eroded
        inner = eroded if eroded.any() else core
        mean = float(maps[..., spec.OBJECT][core].mean())
        rim_contrast = float(maps[..., spec.RIM][boundary].mean() - maps[..., spec.RIM][inner].mean())
        near = max(0., 1. - float(np.quantile(distance[core], .2)) / .75)
        edge = float(np.quantile(hazard[core], .8))
        decision = mean + .1 * max(0., rim_contrast) - .15 * edge - .12 * near - .04 * (area < .6)
        if decision < threshold:
            continue
        kinds = np.array([maps[..., k][core].mean() for k in spec.KINDS])
        order = np.argsort(kinds); margin = float(kinds[order[-1]] - kinds[order[-2]])
        sure = bool(kinds[order[-1]] >= .6 and margin >= .1)
        kind, label, height = mapping[spec.KINDS[order[-1]]] if sure else ('other','Vật trên mái',None)
        ys, xs = np.nonzero(core)
        contours, _ = cv2.findContours(core.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        contour = max(contours, key=cv2.contourArea)[:,0].astype(float) + .5
        if len(contour) < 3:
            continue
        runs = []
        for y in np.unique(ys):
            row = np.flatnonzero(core[y])
            cuts = np.r_[0, np.flatnonzero(np.diff(row)>1)+1, len(row)]
            runs.extend(box(row[a], y, row[b-1]+1, y+1) for a,b in zip(cuts[:-1],cuts[1:]))
        measured = unary_union(runs)
        if measured.geom_type != 'Polygon':
            continue
        rect = cv2.minAreaRect(np.c_[xs+.5,ys+.5].astype(np.float32))
        center, dimensions, angle = rect
        dimensions = np.asarray(dimensions) + 1
        rectangle = Polygon(cv2.boxPoints((center, tuple(dimensions), angle)))
        ratio = measured.intersection(rectangle).area / measured.union(rectangle).area
        circle = Point(*center).buffer(float(max(dimensions))/2, quad_segs=24)
        circle_iou = measured.intersection(circle).area / measured.union(circle).area
        shape = 'ellipse' if circle_iou >= .85 and abs(circle.area / measured.area-1)<.1 else 'rect' if ratio >= .85 and abs(rectangle.area/measured.area-1)<.1 else 'polygon'
        geometry = circle if shape == 'ellipse' else rectangle if shape == 'rect' else measured.simplify(.1, preserve_topology=True)
        geometry = affine_transform(geometry, [spec.GSD,0,0,spec.GSD,*origin]).intersection(outline)
        if geometry.geom_type != 'Polygon' or geometry.area < .3:
            continue
        width, depth = dimensions * spec.GSD
        cx, cy = np.asarray(origin) + np.asarray(center) * spec.GSD
        found.append(dict(x_pct=round((cx-width/2)/width_m*100,4), y_pct=round((cy-depth/2)/width_m*100,4),
                          width_pct=round(width/width_m*100,4), depth_pct=round(depth/width_m*100,4),
                          rotation_deg=0. if shape=='ellipse' else round(-float(angle),2), area_m2=round(geometry.area,3),
                          height_m=height, height_assumed=True, height_from='assumed', kind=kind, label=label, shape=shape,
                          polygon=[dict(x=round(x/width_m*100,4),y=round(y/width_m*100,4)) for x,y in list(geometry.exterior.coords)[:-1]],
                          kind_sure=sure, kind_margin=round(margin,3), confidence=round(mean,3), decision_score=round(decision,3),
                          observation='Chiều cao là giả định theo loại vật, có thể sửa.' if height is not None else 'Chưa biết chiều cao.'))
    return sorted(found,key=lambda o:-o['decision_score'])[:100]
