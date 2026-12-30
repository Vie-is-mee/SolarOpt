"""A fixed, stratified Dutch development bench; these are not Vietnamese scores."""
from __future__ import annotations

import argparse
import gc
import json
import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.affinity import affine_transform, scale, translate
from shapely.geometry import Polygon, Point
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[2]
for directory in (ROOT, ROOT / 'backend'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
from ml.roofdetail.labels import make, _mask
from ml.roofdetail.spec import GSD, OBJECT, ROOF, STEP, bit

SEED = 41029
GROUPS = ('flat', 'shed', 'gable', 'hip_or_more', 'several_levels')


def _polygon(item):
    return item if hasattr(item, 'intersection') else item[0]


def _matches(truth, predicted, threshold=.5, object_rule=False):
    if not truth or not predicted:
        return []
    ious = np.zeros((len(truth), len(predicted)), float)
    eligible = np.zeros_like(ious, bool)
    for i, a in enumerate(truth):
        for j, b in enumerate(predicted):
            inter = a.intersection(b).area
            union = a.area + b.area - inter
            ious[i, j] = inter / union if union else 0
            eligible[i, j] = ious[i, j] >= threshold
            if object_rule and a.area:
                eligible[i, j] |= .4 <= b.area / a.area <= 2.5 and a.covers(b.centroid)
    # Cardinality comes first, so a generous prediction can never count twice.
    rows, columns = linear_sum_assignment(-(eligible * (min(ious.shape) + 1) + ious))
    return [(int(i), int(j), float(ious[i, j])) for i, j in zip(rows, columns) if eligible[i, j]]


def _ratios(tp, n_true, n_pred):
    precision = tp / n_pred if n_pred else float(n_true == 0)
    recall = tp / n_true if n_true else 1.
    return dict(precision=precision, recall=recall, f1=2 * tp / (n_true + n_pred) if n_true + n_pred else 1.)


def score_planes(truth, predicted):
    """One-to-one IoU >= .5; tuples are (polygon, downhill unit, tan[, height])."""
    a, b = [_polygon(p) for p in truth], [_polygon(p) for p in predicted]
    matches = _matches(a, b)
    area = sum(p.area for p in a)
    right = sum(a[i].intersection(b[j]).area for i, j, _ in matches)
    pitch, direction = [], []
    for i, j, _ in matches:
        if hasattr(truth[i], 'intersection') or hasattr(predicted[j], 'intersection'):
            continue
        da, ta = truth[i][1:3]
        db, tb = predicted[j][1:3]
        if ta > math.tan(math.radians(3)):
            pitch.append(abs(math.degrees(math.atan(ta) - math.atan(tb))))
            if da is not None:
                direction.append(math.degrees(math.acos(np.clip(np.dot(da, db), -1, 1))) if db is not None else 180.)
    return dict(_ratios(len(matches), len(a), len(b)), true=len(a), predicted=len(b), tp=len(matches),
                true_area=area, right_area=right, area_right_pct=100 * right / area if area else 100.,
                pitch_errors=pitch, direction_errors=direction, exact_count=int(len(a) == len(b)), houses=1)


def score_objects(truth, predicted, roof_area, known=None):
    """Unknown ground is removed before detection matching and false-alarm counting."""
    a, b = [_polygon(p) for p in truth], [_polygon(p) for p in predicted]
    if known is not None:
        a = [p.intersection(known) for p in a]
        b = [p.intersection(known) for p in b]
        a, b = [p for p in a if p.area > 0], [p for p in b if p.area > 0]
    matches = _matches(a, b, .3, True)
    found = {i for i, _, _ in matches}
    totals, hits = [0, 0, 0], [0, 0, 0]
    for i, p in enumerate(a):
        k = 0 if p.area < 2 else 1 if p.area <= 8 else 2
        totals[k] += 1
        hits[k] += i in found
    return dict(_ratios(len(matches), len(a), len(b)), true=len(a), predicted=len(b), tp=len(matches),
                roof_area=roof_area, false_alarms=len(b) - len(matches),
                false_per_100m2=100 * (len(b) - len(matches)) / roof_area if roof_area else 0.,
                size_true=totals, size_found=hits, recall_by_size=[h / t if t else None for h, t in zip(hits, totals)])


def _components(mask, gsd=GSD):
    result = []
    contours, hierarchy = cv2.findContours(mask.astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None:
        return result
    for i, contour in enumerate(contours):
        if len(contour) >= 3 and hierarchy[0, i, 3] == -1:
            holes = [(c[:, 0] + .5) * gsd for j, c in enumerate(contours) if hierarchy[0, j, 3] == i and len(c) >= 3]
            p = Polygon((contour[:, 0] + .5) * gsd, holes).buffer(0)
            if p.area >= .05:
                result.append(p)
    return result


def _sum(rows, objects=False):
    keys = ('true', 'predicted', 'tp') + (('roof_area', 'false_alarms') if objects else ('true_area', 'right_area', 'exact_count', 'houses'))
    out = {k: sum(row[k] for row in rows) for k in keys}
    out.update(_ratios(out['tp'], out['true'], out['predicted']))
    if objects:
        out['false_per_100m2'] = 100 * out['false_alarms'] / out['roof_area'] if out['roof_area'] else 0.
        out['size_true'] = [sum(r['size_true'][k] for r in rows) for k in range(3)]
        out['size_found'] = [sum(r['size_found'][k] for r in rows) for k in range(3)]
        out['recall_by_size'] = [h / t if t else None for h, t in zip(out['size_found'], out['size_true'])]
    else:
        out['area_right_pct'] = 100 * out['right_area'] / out['true_area'] if out['true_area'] else None
        out['exact_count_share'] = out['exact_count'] / out['houses'] if out['houses'] else None
        for kind in ('pitch', 'direction'):
            errors = [e for row in rows for e in row[kind + '_errors']]
            out['median_' + kind + '_error_deg'] = float(np.median(errors)) if errors else None
    return out


def _group(house, data):
    p = [p for p in house['planes'] if p['polygon'].area * GSD ** 2 >= 4] or house['planes']
    x0, y0, x1, y1 = house['polygon'].bounds
    roi = np.s_[max(0, int(y0)):math.ceil(y1) + 1, max(0, int(x0)):math.ceil(x1) + 1]
    ids = data['plane'][roi]
    step = (data['house'][roi] == house['id']) & (data['flags'][roi] & bit(STEP) != 0)
    significant = np.isin(ids, [v['id'] for v in p])
    for axis in (0, 1):
        edge = step & significant & np.roll(significant, -1, axis) & (ids != np.roll(ids, -1, axis))
        edge[(-1,) if axis == 0 else (slice(None), -1)] = False
        if np.count_nonzero(edge) * GSD >= 1:
            return 'several_levels'
    if all(np.linalg.norm(v['slope']) < math.tan(math.radians(3)) for v in p):
        return 'flat'
    return 'shed' if len(p) == 1 else 'gable' if len(p) == 2 else 'hip_or_more'


def _laser_vectors(area, data):
    with np.load(area / 'laser.npz') as source:
        z = source['dsm'].astype(np.float32)
    valid = np.isfinite(z).astype(np.float32)
    smooth = cv2.GaussianBlur(np.nan_to_num(z), (7, 7), 1.1) / np.maximum(.001, cv2.GaussianBlur(valid, (7, 7), 1.1))
    cell = data['area'].get('span', 320) / z.shape[1]
    return np.stack((-cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3) / (8 * cell),
                     -cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3) / (8 * cell)), -1), valid > .5


def _crop(image, x, y, side):
    h, w = image.shape[:2]
    roi = image[max(0, y):min(h, y + side), max(0, x):min(w, x + side)]
    return cv2.copyMakeBorder(roi, max(0, -y), max(0, y + side - h), max(0, -x), max(0, x + side - w), cv2.BORDER_REFLECT_101)


def _network_crop(data, house, old):
    p = house['polygon']
    side_m = max(96. if old else 57.6, (max(p.bounds[2] - p.bounds[0], p.bounds[3] - p.bounds[1]) + 16) * GSD)
    side = math.ceil(side_m / GSD)
    cx, cy = p.centroid.coords[0]
    x, y = round(cx - side / 2), round(cy - side / 2)
    image = _crop(data['image'], x, y, side)
    return image, (x, y), side_m


def _detail_maps(image, model):
    net = cv2.dnn.readNetFromONNX(str(model))
    n = len(image)
    out = np.zeros((n, n, 12), np.float32)
    seen = np.zeros((n, n, 1), np.float32)
    starts = sorted({min(i, max(0, n - 384)) for i in range(0, n, 320)})
    for y in starts:
        for x in starts:
            crop = image[y:y + 384, x:x + 384]
            net.setInput(cv2.dnn.blobFromImage(cv2.resize(crop, (384, 384)), swapRB=True))
            maps = net.forward()[0].transpose(1, 2, 0)
            if crop.shape[:2] != (384, 384):
                maps = cv2.resize(maps, crop.shape[1::-1])
            out[y:y + len(crop), x:x + crop.shape[1]] += maps
            seen[y:y + len(crop), x:x + crop.shape[1]] += 1
    out /= np.maximum(1, seen)
    for k in (0, 1, 2, 5, 6, 7, 8, 9, 10, 11):
        out[..., k] = 1 / (1 + np.exp(-np.clip(out[..., k], -30, 30)))
    return out


def _measure_area(args, area):
    if args.planes == 'old':
        from ml.roofdetail.planes_before import split_planes, DIRECTIONS
    else:
        from app.services.roof_planes import split_roof
    from app.services.roof_sense import read_maps, available
    from app.services.roof_objects import find_objects
    details = []
    data = make(area, 'Actueel_orthoHR.jpg')
    grouped = {k: [] for k in GROUPS}
    for house in data['houses']:
        if house['known'] and house['polygon'].area * GSD ** 2 >= 30:
            group = _group(house, data)
            house['group'] = group
            grouped[group].append(house)
    rng = np.random.default_rng(SEED)
    chosen = []
    for group in GROUPS:
        houses = sorted(grouped[group], key=lambda h: h['name'])
        if not args.all and len(houses) > args.per_group:
            houses = [houses[i] for i in sorted(rng.choice(len(houses), args.per_group, replace=False))]
        chosen.extend(houses)
    laser, laser_valid = _laser_vectors(area, data) if args.slopes == 'laser' else (None, None)
    area_planes, area_objects = [], []
    for house in chosen:
        shape = house['polygon']
        mask = (data['house'] == house['id']) & (data['known'] & bit(ROOF) != 0)
        yy, xx = np.nonzero(cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8)))
        if len(xx) > 5000:
            keep = np.linspace(0, len(xx) - 1, 5000).astype(int)
            yy, xx = yy[keep], xx[keep]
        points = np.c_[(xx + .5) * GSD, -(yy + .5) * GSD]
        outline = affine_transform(shape, [GSD, 0, 0, -GSD, 0, 0])
        oldmaps = detailmaps = None
        if args.slopes != 'laser' or args.objects != 'contrast':
            old = args.slopes == 'roofsense' or args.objects == 'roofsense'
            image, (ox, oy), side_m = _network_crop(data, house, old)
            if old:
                oldmaps = read_maps(image, side_m)
            custom = [p for p in (args.slopes, args.objects) if p not in ('laser', 'contrast', 'roofsense')]
            for model in set(custom):
                maps = _detail_maps(image, model)
                if args.slopes == model:
                    detailmaps = maps
                if args.objects == model:
                    objectmaps = maps
        if args.slopes == 'laser':
            dx, dy = house['shift']
            lx = np.clip(((xx - dx + .5) * GSD / data['area'].get('span', 320) * laser.shape[1]).astype(int), 0, laser.shape[1] - 1)
            ly = np.clip(((yy - dy + .5) * GSD / data['area'].get('span', 320) * laser.shape[0]).astype(int), 0, laser.shape[0] - 1)
            vectors = laser[ly, lx] * (1, -1)
            valid = laser_valid[ly, lx]
            points, vectors = points[valid], vectors[valid]
        else:
            maps = oldmaps if args.slopes == 'roofsense' else detailmaps
            mx = np.clip(((xx - ox + .5) * maps.shape[1] / len(image)).astype(int), 0, maps.shape[1] - 1)
            my = np.clip(((yy - oy + .5) * maps.shape[0] / len(image)).astype(int), 0, maps.shape[0] - 1)
            vectors = maps[my, mx, 4:6] if args.slopes == 'roofsense' else maps[my, mx, 3:5]
            vectors = vectors * (1, -1)
        if args.planes == 'old':
            found = split_planes(outline, points, vectors)
            predicted = [(p, None if k is None else DIRECTIONS[k], t, 0) for p, k, t in found] or [(outline, None, 0., 0.)]
        else:
            extra = {} if args.slopes in ('laser', 'roofsense') else dict(fold=detailmaps[my, mx, 1], step=detailmaps[my, mx, 2], weight=detailmaps[my, mx, 0])
            predicted = split_roof(outline, points, vectors, **extra)
        truth = []
        for p in house['planes']:
            v = p['slope'] * (1, -1)
            t = float(np.linalg.norm(v))
            truth.append((affine_transform(p['polygon'], [GSD, 0, 0, -GSD, 0, 0]), v / t if t > 1e-6 else None, t, 0))
        measured = score_planes(truth, predicted)
        measured['group'] = house['group']
        area_planes.append(measured)
        # Score object detection in the same photo coordinate system as the labels.
        object_known = mask & (data['known'] & bit(OBJECT) != 0)
        real = _components(object_known & (data['flags'] & bit(OBJECT) != 0))
        known_polygons = unary_union(_components(object_known))
        crop_x, crop_y, crop_w, crop_h = cv2.boundingRect(mask.astype(np.uint8))
        if args.objects == 'contrast':
            side = max(crop_w, crop_h) + 20
            ox, oy = crop_x - 10, crop_y - 10
            image = _crop(data['image'], ox, oy, side)
            roof = [dict(x=(x - ox) / side * 100, y=(y - oy) / side * 100) for x, y in max(getattr(shape, 'geoms', [shape]), key=lambda p: p.area).exterior.coords[:-1]]
            detected = find_objects(image, side * GSD, roof)['objects']
            objects = [Polygon([((p['x'] / 100 * side + ox) * GSD, (p['y'] / 100 * side + oy) * GSD) for p in o['ring']]) for o in detected]
        else:
            maps = oldmaps if args.objects == 'roofsense' else objectmaps
            prob = cv2.resize(maps[..., 2 if args.objects == 'roofsense' else 5], (len(image), len(image)))
            local = (prob > .5).astype(np.uint8)
            objects = [translate(p, ox * GSD, oy * GSD) for p in _components(local)]
        scored_objects = score_objects(real, objects, float(mask.sum()) * GSD ** 2, known_polygons)
        area_objects.append(scored_objects)
        details.append(dict(area=area.name, house=house['name'], group=house['group'], planes=measured, objects=scored_objects))
    summary = dict(area=area.name, available_by_group={k: len(v) for k, v in grouped.items()}, planes=_sum(area_planes), objects=_sum(area_objects, True),
                   groups={k: _sum([r for r in area_planes if r['group'] == k]) for k in GROUPS})
    return area_planes, area_objects, summary, details


def run(args):
    from app.services.roof_sense import available
    if (args.slopes == 'roofsense' or args.objects == 'roofsense') and not available():
        raise RuntimeError('The requested roofsense model is missing; no substitute scores were produced.')
    all_plane, all_object, areas, details = [], [], [], []
    start = time.monotonic()
    for area in sorted(Path(args.data).iterdir()):
        if not area.is_dir() or not (area / 'planes.json').is_file():
            continue
        area_planes, area_objects, summary, rows = _measure_area(args, area)
        areas.append(summary)
        all_plane.extend(area_planes)
        all_object.extend(area_objects)
        details.extend(rows)
        print(json.dumps(dict(area=area.name, houses=len(area_planes), planes=summary['planes'], objects=summary['objects'], region='Netherlands, not Vietnam'), ensure_ascii=False), flush=True)
        gc.collect()
    result = dict(seed=SEED, choices=vars(args), region='Netherlands; not measured accuracy on Vietnamese roofs. Real laser labels only; not pasted accuracy.',
                  areas=areas, total=dict(planes=_sum(all_plane), objects=_sum(all_object, True)),
                  groups={k: _sum([r for r in all_plane if r['group'] == k]) for k in GROUPS}, houses=details, seconds=time.monotonic() - start)
    if not all_plane:
        raise RuntimeError('No houses with a known photo fit and >=30 m2; no success score written.')
    Path(args.out).mkdir(parents=True, exist_ok=True)
    label = '_'.join(Path(s).stem.replace('.', '_') for s in (args.planes, args.slopes, args.objects))
    path = Path(args.out) / ('bench_' + label + '.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps(dict(total=result['total'], seconds=result['seconds'], output=str(path), region=result['region']), ensure_ascii=False))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--planes', choices=('old', 'new'), default='new')
    parser.add_argument('--slopes', default='laser')
    parser.add_argument('--objects', default='roofsense')
    parser.add_argument('--data', default='lab/dev')
    parser.add_argument('--out', default='var')
    parser.add_argument('--per-group', type=int, default=2)
    parser.add_argument('--all', action='store_true')
    args = parser.parse_args()
    if args.per_group < 1:
        parser.error('--per-group must be positive')
    run(args)


if __name__ == '__main__':
    main()
