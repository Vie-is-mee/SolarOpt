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
from shapely.affinity import affine_transform, translate
from shapely.geometry import Polygon
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[2]
for directory in (ROOT, ROOT / 'backend'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
from ml.roofdetail.labels import make, project, alignment, _parts
from ml.roofdetail.spec import GSD, OBJECT, ROOF, bit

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
    truth = [p for p in truth if _polygon(p).area >= 4]
    predicted = [p for p in predicted if _polygon(p).area >= 4]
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
    a = [p for item in truth if (p := _polygon(item)).area >= .3]
    b = [_polygon(p) for p in predicted]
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
                size_true=totals, size_found=hits, recall_by_size=[h / t if t else None for h, t in zip(hits, totals)],
                at_least_1m2=dict(true=sum(p.area >= 1 for p in a), tp=sum(a[i].area >= 1 for i in found)))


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
        out['at_least_1m2'] = {k: sum(r.get('at_least_1m2', {}).get(k, 0) for r in rows) for k in ('true', 'tp')}
        large = out['at_least_1m2']
        large['recall'] = large['tp'] / large['true'] if large['true'] else None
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
    # Short, unrelated steps around dormers do not add up to a shared level change.
    for i, a in enumerate(p):
        for b in p[:i]:
            if a.get('offset') is None or b.get('offset') is None:
                continue
            edge = a['polygon'].boundary.intersection(b['polygon'].boundary)
            length = edge.length * GSD
            if length < 2 - 1e-6:
                continue
            n = max(8, math.ceil(length / .25))
            xy = np.array([edge.interpolate((k + .5) / n, normalized=True).coords[0] for k in range(n)])
            dz = a['offset'] - b['offset'] - xy @ (a['slope'] - b['slope']) * GSD
            if abs(np.median(dz)) > .4 and np.mean(abs(dz) > .4) * length >= 2 - 1e-6:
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


def _sample(data, count, all_houses):
    """Largest-remainder allocation keeps a common roof type common in the sample."""
    grouped = {g: [] for g in GROUPS}
    for h in data['houses']:
        if h['known'] and h['polygon'].area * GSD**2 >= 30 and any(p['polygon'].area * GSD**2 >= 4 for p in h['planes']):
            h['group'] = _group(h, data)
            grouped[h['group']].append(h)
    sizes = np.array([len(v) for v in grouped.values()])
    target = sizes.sum() if all_houses else min(count, sizes.sum())
    quota = sizes * target / max(1, sizes.sum())
    take = np.floor(quota).astype(int)
    take[np.argsort(take - quota, kind='stable')[:target-take.sum()]] += 1
    rng = np.random.default_rng(SEED)
    chosen = []
    for houses, n in zip(grouped.values(), take):
        houses.sort(key=lambda h: h['name'])
        chosen.extend(houses[i] for i in sorted(rng.choice(len(houses), n, replace=False)))
    return chosen, {g: len(v) for g, v in grouped.items()}


def _metres(shape):
    return affine_transform(shape, [GSD, 0, 0, -GSD, 0, 0])


def _truth(house):
    truth = []
    for p in house['planes']:
        shape = _metres(p['polygon'])
        if shape.area < 4:
            continue
        v = p['slope'] * (1, -1)
        t = float(np.linalg.norm(v))
        truth.append((shape, v / t if t > 1e-6 else None, t, 0))
    return truth


def _sample_pixels(data, h):
    x0, y0, x1, y1 = h['polygon'].bounds
    mask = data['house'][int(y0):math.ceil(y1)+1, int(x0):math.ceil(x1)+1] == h['id']
    yy, xx = np.nonzero(cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8), borderValue=0))
    if len(xx) > 5000:
        keep = np.linspace(0, len(xx)-1, 5000).astype(int)
        yy, xx = yy[keep], xx[keep]
    return yy + int(y0), xx + int(x0)


def _photo_pixels(data, h, yy, xx, origin, image, maps):
    # All sources use the same map-frame truth. Sample the photo where each point projects.
    ox, oy = origin
    z = np.nan_to_num(data['bare'][yy, xx] - h['ground']) / GSD
    mx = xx + .5 + h['shift'][0] + h['k'][0] * z - ox
    my = yy + .5 + h['shift'][1] + h['k'][1] * z - oy
    mx = np.clip((mx * maps.shape[1] / len(image)).astype(int), 0, maps.shape[1]-1)
    my = np.clip((my * maps.shape[0] / len(image)).astype(int), 0, maps.shape[0]-1)
    return maps[my, mx]


def _measurements(data, h, sources, laser):
    from app.services.roof_sense import read_maps
    yy, xx = _sample_pixels(data, h)
    points = np.c_[(xx+.5)*GSD, -(yy+.5)*GSD]
    for source in sources:
        if source == 'exact':
            yield source, points, data['slope'][yy, xx].astype(np.float32) * (1, -1), {}
        elif source == 'laser':
            grid, valid = laser
            ratio = GSD / data['area'].get('span', 320) * len(grid)
            lx = np.clip(((xx+.5) * ratio).astype(int), 0, len(grid)-1)
            ly = np.clip(((yy+.5) * ratio).astype(int), 0, len(grid)-1)
            height = data['rise'][yy, xx] + data['bare'][yy, xx] - h['ground']
            ok = valid[ly, lx] & np.isfinite(height)
            yield source, points[ok], grid[ly[ok], lx[ok]] * (1, -1), dict(height=height[ok])
        else:
            old = source == 'roofsense'
            image, origin, side_m = _network_crop(data, h, old)
            maps = read_maps(image, side_m) if old else _detail_maps(image, source)
            values = _photo_pixels(data, h, yy, xx, origin, image, maps)
            vectors = values[:, 4:6] if old else values[:, 3:5]
            extra = (dict(roof=values[:, 0], height=values[:, 6]) if old else
                     dict(fold=values[:, 1], step=values[:, 2], weight=values[:, 0]))
            yield source, points, vectors * (1, -1), extra


def _split(method, outline, points, vectors, extra):
    from ml.roofdetail.planes_before import split_planes, seat_planes, DIRECTIONS
    from app.services.roof_planes import split_roof, split_sense
    from shapely import contains_xy
    found = []
    parts = _parts(outline)
    for part in parts:
        if part.area < 4:
            continue
        keep = contains_xy(part, *points.T) if len(parts) > 1 else slice(None)
        if method == 'old':
            old = split_planes(part, points[keep], vectors[keep])
            planes = [(p, None if k is None else DIRECTIONS[k], t, z) for (p, k, t), z in zip(old, seat_planes(old))]
        elif method == 'choice':
            from app.services.roof_choice import choose_roof
            planes=choose_roof(part,points[keep],vectors[keep],extra.get('roof',np.ones(len(points)))[keep],extra.get('height',np.full(len(points),np.nan))[keep])['faces']
        elif 'roof' in extra:
            planes = split_sense(part, points[keep], vectors[keep], extra['roof'][keep], extra['height'][keep])
            if method == 'tidy':
                from app.services.roof_planes import tidy_sense
                planes = tidy_sense(part,planes,points[keep],vectors[keep],extra['roof'][keep])
        else:
            kwargs = {k: a[keep] for k, a in extra.items() if method != 'no_height' or k != 'height'}
            planes = split_roof(part, points[keep], vectors[keep], **kwargs)
        found.extend(p for p in (planes or [(part, None, 0., 0.)]) if p[0].area >= 4)
    return found


def _pack(rows):
    return dict(total=_sum(rows), groups={g: _sum([r for r in rows if r['group'] == g]) for g in GROUPS}, houses=rows)


def _old_alignment(area, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location('labels_before', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return alignment(module.make(area))


def _network_objects(image, width_m, outline, source, maps=None, *, threshold=None):
    """Decode the instances used by each product reader, in image metres."""
    from app.services import roof_detail, roof_sense
    from app.services.roof_objects import from_maps
    from shapely.affinity import rotate, scale
    if source == 'roofsense':
        maps = roof_sense.read_maps(image, width_m) if maps is None else maps
        n = len(maps)
        roof_px = scale(outline, n / width_m, n / width_m, origin=(0, 0))
        instances = roof_sense._objects(maps, roof_px, n)
        result = []
        for o in instances:
            x, y, w, h = (o[k] * width_m / 100 for k in ('x_pct', 'y_pct', 'width_pct', 'depth_pct'))
            p = rotate(Polygon([(x, y), (x+w, y), (x+w, y+h), (x, y+h)]), -o['rotation_deg'])
            result.append((p, o['confidence']))
        return result
    if maps is None:
        model = roof_detail.MODEL
        try:
            roof_detail.MODEL = Path(source)
            output = roof_detail.read_maps(image, width_m, outline)
        finally:
            roof_detail.MODEL = model
        if output is None:
            raise RuntimeError('Requested object model is missing; no substitute scores produced.')
        maps, origin = output
    else:
        origin = np.zeros(2)
    instances = from_maps(maps, origin, outline, width_m, **({} if threshold is None else dict(threshold=threshold)))
    return [(Polygon([(p['x'] * width_m / 100, p['y'] * width_m / 100) for p in o['polygon']]),
             o['decision_score']) for o in instances]


def _object_score(data, h, source):
    from app.services.roof_sense import read_maps
    from app.services.roof_objects import find_objects
    image, (ox, oy), side_m = _network_crop(data, h, source == 'roofsense')
    side = len(image)
    mask = data['house'] == h['id']
    valid = mask & (data['known'] & bit(OBJECT) != 0)
    real = _components(valid & (data['flags'] & bit(OBJECT) != 0))
    known = unary_union(_components(valid))
    if source == 'contrast':
        p = max(_parts(h['polygon']), key=lambda p: p.area)
        roof = [dict(x=(x - ox) / side * 100, y=(y - oy) / side * 100) for x, y in p.exterior.coords[:-1]]
        detected = find_objects(image, side * GSD, roof)['objects']
        objects = [Polygon([((p['x'] / 100 * side + ox) * GSD, (p['y'] / 100 * side + oy) * GSD) for p in o['ring']]) for o in detected]
    else:
        outline = affine_transform(h['polygon'], [GSD, 0, 0, GSD, -ox*GSD, -oy*GSD])
        objects = [translate(p, ox*GSD, oy*GSD) for p, _ in _network_objects(image, side_m, outline, source)]
    return score_objects(real, objects, float(valid.sum()) * GSD**2, known)


def compare(area, sources=('exact', 'laser'), count=16, all_houses=False, before=None, *, methods=('old', 'new'), objects=None):
    """Paired scores on the same houses, map coordinates and truth polygons for every source."""
    area = Path(area)
    report = dict(area=area.name)
    if before is not None:
        report['before'] = _old_alignment(area, before)
    data = make(area, 'Actueel_orthoHR.jpg', True)
    chosen, report['available_by_group'] = _sample(data, count, all_houses)
    laser = _laser_vectors(area, data) if 'laser' in sources else None
    rows = {source: {method: [] for method in methods} for source in sources}
    if 'laser' in sources and 'new' in methods:
        rows['laser']['no_height'] = []
    for h in chosen:
        outline, truth = _metres(h['polygon']), _truth(h)
        for source, points, vectors, extra in _measurements(data, h, sources, laser):
            for method, measurements in rows[source].items():
                found = _split(method, outline, points, vectors, extra)
                scored = score_planes(truth, found)
                scored.update(house=h['name'], group=h['group'], area=area.name,
                              outline=outline.wkt, planes=[[p.wkt, None if d is None else list(map(float, d)), float(t),
                                                          None if z is None else float(z)] for p, d, t, z in found])
                measurements.append(scored)
    report['results'] = {s: {m: _pack(r) for m, r in methods.items()} for s, methods in rows.items()}
    del laser
    if before is not None or objects:
        photo = project(data)
        del data
        if before is not None:
            report['after'] = alignment(photo)
        if objects:
            projected = {h['id']: h for h in photo['houses']}
            report['objects'] = {h['name']: _object_score(photo, projected[h['id']], objects)
                                 for h in chosen if h['id'] in projected}
    return report


def _measure_area(args, area):
    count = getattr(args, 'count', 16)
    result = compare(area, (args.slopes,), count, args.all, methods=(args.planes,), objects=args.objects)
    group = result['results'][args.slopes][args.planes]
    rows, objects = group['houses'], result.get('objects', {})
    summary = dict(area=area.name, available_by_group=result['available_by_group'], planes=group['total'],
                   objects=_sum(objects.values(), True), groups=group['groups'])
    if 'no_height' in result['results'][args.slopes]:
        summary['no_height'] = result['results'][args.slopes]['no_height']
    details = [dict(area=area.name, house=r['house'], group=r['group'], planes=r,
                    objects=objects.get(r['house'])) for r in rows]
    return rows, list(objects.values()), summary, details


def _paired(args):
    from app.services.roof_sense import available
    sources = tuple(dict.fromkeys(args.slopes.split(',')))
    if 'roofsense' in sources and not available():
        raise RuntimeError('The requested roofsense model is missing; no substitute scores were produced.')
    start = time.monotonic()
    reports = []
    for area in sorted(Path(args.data).iterdir()):
        if (area / 'planes.json').is_file():
            report = compare(area, sources, args.count, args.all, args.before)
            reports.append(report)
            print(area.name, 'Netherlands, not Vietnam', report['available_by_group'],
                  {s: {m: round(v['total']['f1'], 4) for m, v in r.items()} for s, r in report['results'].items()},
                  'before', report.get('before'), 'after', report.get('after'), flush=True)
            gc.collect()
    if not reports or not any(next(iter(r['results'][sources[0]].values()))['houses'] for r in reports):
        raise RuntimeError('No eligible houses for paired evaluation.')
    total = {s: {m: _pack([h for a in reports for h in a['results'][s][m]['houses']])
                 for m in reports[0]['results'][s]} for s in sources}
    for s, methods in total.items():
        for m, v in methods.items():
            del v['houses']
            print(s, m, 'Netherlands, not Vietnam', {g: (q['true'], q['predicted'], round(q['f1'], 4))
                  for g, q in dict(total=v['total'], **v['groups']).items()})
    out = Path(args.out) / 'bench_compare.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    result = dict(region='Netherlands, not Vietnam', seed=SEED, choices=vars(args), areas=reports, total=total, seconds=time.monotonic()-start)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    print(out, round(result['seconds'], 1), 's')
    return result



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
        if 'no_height' in summary:
            print(area.name, 'Netherlands, not Vietnam; laser without height', summary['no_height']['total'], flush=True)
        gc.collect()
    result = dict(seed=SEED, choices=vars(args), region='Netherlands; not measured accuracy on Vietnamese roofs. Real laser labels only; not pasted accuracy.',
                  areas=areas, total=dict(planes=_sum(all_plane), objects=_sum(all_object, True)),
                  groups={k: _sum([r for r in all_plane if r['group'] == k]) for k in GROUPS}, houses=details, seconds=time.monotonic() - start)
    if not all_plane:
        raise RuntimeError('No houses with a known photo fit and >=30 m2; no success score written.')
    if 'no_height' in areas[0]:
        result['total']['no_height'] = _sum([r for a in areas for r in a['no_height']['houses']])
    Path(args.out).mkdir(parents=True, exist_ok=True)
    label = '_'.join(Path(s).stem.replace('.', '_') for s in (args.planes, args.slopes, args.objects))
    path = Path(args.out) / ('bench_' + label + '.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps(dict(total=result['total'], seconds=result['seconds'], output=str(path), region=result['region']), ensure_ascii=False))
    return result


def object_audit(cache, out, labels_path):
    """Frozen scores on cached Dutch dev roofs; picture labels only affect reporting."""
    import hashlib
    from shapely import wkt
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    labels = {}
    if Path(labels_path).is_file():
        entries = json.loads(Path(labels_path).read_text(encoding='utf-8'))
        labels = {e['id']: e['verdict'] for e in entries}
        if len(labels) != len(entries) or any(v not in ('real', 'not real', 'unclear') for v in labels.values()):
            raise ValueError('Picture labels need unique ids and real / not real / unclear verdicts.')
    native = out.parent / 'old_instances.json'
    old = json.loads(native.read_text(encoding='utf-8')) if native.is_file() else {}
    records, roofs = [], []
    for path in sorted(Path(cache).glob('*_object.npz')):
        with np.load(path) as d:
            image, maps, width = d['image'], d['maps'], float(d['width'])
            outline, known = wkt.loads(str(d['outline'])), wkt.loads(str(d['known']))
            truth = [wkt.loads(str(p)) for p in d['truth']]
            if path.stem not in old:
                old[path.stem] = [(p.wkt, score) for p, score in _network_objects(image, width, outline, 'roofsense')]
                native.write_text(json.dumps(old), encoding='utf-8')
            roof = dict(name=path.stem, truth=truth, known=known, area=float(d['roof_area']), objects={})
            sources = dict(old=[(wkt.loads(p), score) for p, score in old[path.stem]],
                           new=_network_objects(image, width, outline, 'cached', maps, threshold=0.))
            for source, candidates in sources.items():
                roof['objects'][source] = []
                assessed = [(p.intersection(known), score) for p, score in candidates]
                assessed = [(p, score) for p, score in assessed if not p.is_empty and p.area > 0]
                eligible = [t.intersection(known) for t in truth if t.area >= .3]
                matched = {j for _, j, _ in _matches(eligible, [p for p, _ in assessed], .3, True)}
                for j, (shape, score) in enumerate(assessed):
                    ident = source + ':' + path.stem + ':' + hashlib.sha256(shape.wkb).hexdigest()[:12]
                    roof['objects'][source].append((shape, score, ident))
                    if j not in matched:
                        records.append(dict(id=ident, roof=path.stem, network=source, score=score, polygon=shape.wkt,
                                            index=len(records), verdict=labels.get(ident)))
            roofs.append(roof)
            print(path.stem, len(records), 'unmatched so far', flush=True)
    if not roofs:
        raise RuntimeError('No cached development roofs; no success report written.')
    # Review a candidate once across every threshold, with score and network hidden.
    for page in range(math.ceil(len(records) / 16)):
        tiles = []
        for row in records[page*16:(page+1)*16]:
            with np.load(Path(cache) / (row['roof'] + '.npz')) as d:
                image = d['image']; shape = wkt.loads(row['polygon'])
            cx, cy = np.asarray(shape.centroid.coords[0]) / GSD
            radius = max(24, math.ceil(max(shape.bounds[2]-shape.bounds[0], shape.bounds[3]-shape.bounds[1]) / GSD / 2 + 8))
            x, y = round(cx)-radius, round(cy)-radius
            crop = cv2.resize(_crop(image, x, y, radius*2), (160, 160), interpolation=cv2.INTER_CUBIC)
            marked = crop.copy()
            for part in _parts(shape):
                ring = ((np.asarray(part.exterior.coords)/GSD - (x, y)) * 160/(radius*2)).astype(np.int32)
                cv2.polylines(marked, [ring], True, (0, 255, 255), 1)
            tile = np.hstack((crop, marked))
            cv2.putText(tile, str(row['index']), (4, 17), 0, .6, (255, 255, 255), 2)
            tiles.append(tile)
        tiles += [np.zeros((160, 320, 3), np.uint8)] * (16-len(tiles))
        cv2.imwrite(str(out / f'objects_{page:02d}.jpg'), np.vstack([np.hstack(tiles[i:i+4]) for i in range(0, 16, 4)]))
    (out / 'detections.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
    report = dict(region='Dutch development roofs, not measured accuracy in Vietnam', houses=len(roofs),
                  protocol='Same cached roof crops for both product instance readers. New maps are cached single-view maps; old maps use production half-turn averaging. No thresholds fitted to picture labels.',
                  size_rule='Laser truth >=0.3 m2; >=1 m2 recall separately. Unknown areas excluded. Unclear counts as not real.',
                  unmatched=len(records), unlabelled=sum(r['verdict'] is None for r in records), networks={})
    for source in ('old', 'new'):
        thresholds = sorted({0., .3, .4, .5, .55, .6, .65, .7, .72, .75, .8, .85, .9, .95, 1., 1.001} |
                            {score for r in roofs for _, score, _ in r['objects'][source]})
        curve = []
        for threshold in thresholds:
            rows, verified, missing = [], 0, 0
            for roof in roofs:
                selected = [(p, ident) for p, score, ident in roof['objects'][source] if score >= threshold]
                truth = [p.intersection(roof['known']) for p in roof['truth'] if p.area >= .3]
                truth = [p for p in truth if p.area > 0]
                matched = {j for _, j, _ in _matches(truth, [p for p, _ in selected], .3, True)}
                for j, (_, ident) in enumerate(selected):
                    if j not in matched:
                        verified += labels.get(ident) == 'real'
                        missing += ident not in labels
                rows.append(score_objects(roof['truth'], [p for p, _ in selected], roof['area'], roof['known']))
            total = _sum(rows, True)
            total.update(threshold=threshold, picture_real=verified, unlabelled=missing,
                         reviewed_precision=(total['tp']+verified)/total['predicted'] if total['predicted'] else None,
                         reviewed_false=total['false_alarms']-verified)
            curve.append(total)
        report['networks'][source] = dict(default_threshold=.5 if source == 'old' else .72, curve=curve)
    (out / 'metrics.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('houses', 'unmatched', 'unlabelled')}), flush=True)
    return report


def profile_roof(path, model):
    """Measure one serving sequence, keeping old maps alive as read_picture does."""
    import threading
    import psutil
    from shapely import wkt
    from app.services import roof_detail, roof_sense
    from app.services.roof_objects import from_maps
    process = psutil.Process(); peak = [process.memory_info().rss]; stop = threading.Event()
    def sample():
        while not stop.wait(.005):
            peak[0] = max(peak[0], process.memory_info().rss)
    with np.load(path) as d:
        image, width, outline = d['image'], float(d['width']), wkt.loads(str(d['outline']))
    roof_detail.MODEL = Path(model)
    baseline = process.memory_info().rss
    thread = threading.Thread(target=sample, daemon=True); thread.start()
    try:
        start = time.perf_counter()
        old = roof_sense.read_maps(image, width)
        first = time.perf_counter()
        new, origin = roof_detail.read_maps(image, width, outline)
        objects = from_maps(new, origin, outline, width)
        end = time.perf_counter()
        peak[0] = max(peak[0], process.memory_info().rss)
    finally:
        stop.set(); thread.join()
    memory = process.memory_info()
    peak_bytes = max(peak[0], getattr(memory, 'peak_wset', 0))
    report = dict(roof=str(path), old_seconds=first-start, new_and_objects_seconds=end-first,
                  total_seconds=end-start, baseline_mib=baseline/2**20, peak_mib=peak_bytes/2**20,
                  budget_mib=512, within_512mib=peak_bytes <= 512*2**20,
                  input_width_m=width, old_shape=list(old.shape), new_shape=list(new.shape), objects=len(objects),
                  method='Fresh process; OpenCV one thread; 5 ms RSS sampling plus Windows peak working set where available. Includes Python, imports, both maps and sequential inference. One roof, not a worst-case or concurrency guarantee.')
    print(json.dumps(report), flush=True)
    return report


def choice_audit(cache, out, data_root='lab/dev'):
    """Frozen Dutch dev cache: tune on one city, report only the other, then swap."""
    import tracemalloc
    from shapely import wkt
    from app.services.roof_choice import candidates, rank, choose_roof
    records=[]; durations=[]; files=sorted(Path(cache).glob('*.npz'))
    for path in files:
        area=path.stem.rsplit('_',1)[0]
        if area not in ('delft-0','delft-1','eindhoven-0','eindhoven-1') or not (Path(data_root)/area/'planes.json').is_file():
            raise ValueError('Choice tuning is restricted to the four lab/dev areas.')
        with np.load(path,allow_pickle=False) as d:
            outline=wkt.loads(str(d['outline'])); points=d['points']; maps=d['maps']; vectors=maps[:,4:6]*(1,-1)
            truth=[]
            for poly,vector in zip(d['polys'],d['slopes']):
                tan=float(np.linalg.norm(vector)); truth.append((wkt.loads(str(poly)),vector/tan if tan else None,tan,0.))
            start=time.perf_counter(); pool=candidates(outline,points,vectors,maps[:,0],maps[:,6]); durations.append(time.perf_counter()-start)
            if not pool: raise RuntimeError('No candidate for '+path.name)
            records.append(dict(area=area,city=area.split('-')[0],house=str(d['house']),group=str(d['group']),cache=path.name,pool=pool,truth=truth,metrics={}))
        if len(records)%20==0: print('choice cache',len(records),'roofs',flush=True)
    if {r['city'] for r in records}!={'delft','eindhoven'}: raise RuntimeError('Both fixed cities are required.')
    def measured(r,choice):
        key=next(i for i,c in enumerate(r['pool']) if c is choice)
        if key not in r['metrics']: r['metrics'][key]=score_planes(r['truth'],choice['faces'])
        return dict(r['metrics'][key],house=r['house'],group=r['group'],area=r['area'])
    def evaluate(rows,prices=None):
        return _pack([measured(r,r['pool'][0] if prices is None else rank(r['pool'],prices)[0]) for r in rows])
    folds=[]; worst=[]
    grid=[(p,q) for p in (0.,.002,.005,.01,.02,.04,.08) for q in (0.,.001,.003,.01)]
    for city in ('delft','eindhoven'):
        train=[r for r in records if r['city']==city]; test=[r for r in records if r['city']!=city]
        baseline=evaluate(train)['total']; fitted=[]
        for prices in grid:
            total=evaluate(train,prices)['total']
            safe=total['f1']>=baseline['f1'] and total['area_right_pct']>=baseline['area_right_pct']
            fitted.append(((safe,total['exact_count_share'],total['f1'],total['area_right_pct'],-sum(prices)),prices,total))
        _,prices,training=max(fitted,key=lambda item:item[0])
        free=evaluate(test); chosen=evaluate(test,prices); a,b=free['total'],chosen['total']
        accepted=b['f1']>=a['f1'] and b['area_right_pct']>=a['area_right_pct'] and b['exact_count_share']>=a['exact_count_share']+.05-1e-12
        folds.append(dict(train=city,test=test[0]['city'],prices=list(prices),training=training,free=free,choice=chosen,accepted=accepted))
        for r,old,new in zip(test,free['houses'],chosen['houses']):
            worst.append(dict(area=r['area'],house=r['house'],cache=r['cache'],group=r['group'],free_f1=old['f1'],choice_f1=new['f1'],free_area=old['area_right_pct'],choice_area=new['area_right_pct'],true=new['true'],predicted=new['predicted'],regression=new['f1']-old['f1']+(new['area_right_pct']-old['area_right_pct'])/100))
    # Python allocations are measured separately so tracing does not contaminate timings.
    with np.load(files[0],allow_pickle=False) as d:
        tracemalloc.start()
        choose_roof(wkt.loads(str(d['outline'])),d['points'],d['maps'][:,4:6]*(1,-1),d['maps'][:,0],d['maps'][:,6])
        _,peak=tracemalloc.get_traced_memory(); tracemalloc.stop()
    report=dict(region='Netherlands dev only; not measured accuracy in Vietnam',seed=SEED,protocol='Frozen var/axis cache from lab/dev, 40 fixed houses per area; old RoofSense half-turn averaged maps. City-disjoint pricing in both directions. Free split is unchanged.',houses=len(records),folds=folds,worst=sorted(worst,key=lambda r:(r['regression'],r['choice_f1'],r['choice_area']))[:10],seconds=dict(median=float(np.median(durations)),p95=float(np.percentile(durations,95)),maximum=max(durations)),python_peak_mib=peak/2**20,accepted=all(f['accepted'] for f in folds) and max(durations)<.5)
    destination=Path(out)/'roof_choice.json'; destination.parent.mkdir(parents=True,exist_ok=True)
    destination.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    for f in folds: print(f['train'],'->',f['test'],'prices',f['prices'],'free',f['free']['total'],'choice',f['choice']['total'],'accepted',f['accepted'],flush=True)
    print('choice report',destination,'seconds',report['seconds'],'peak Python MiB',report['python_peak_mib'],'accepted',report['accepted'],flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--choice-cache', help='City-disjoint clean-shape audit on frozen lab/dev caches')
    parser.add_argument('--object-cache', help='Audit cached *_object.npz development roofs only')
    parser.add_argument('--review-labels', default='var/review/labels.json')
    parser.add_argument('--profile-roof')
    parser.add_argument('--object-model', default='var/model/roofdetail.onnx')
    parser.add_argument('--planes', choices=('old', 'new', 'choice', 'tidy'), default='new')
    parser.add_argument('--slopes', default='laser')
    parser.add_argument('--objects', default='contrast')
    parser.add_argument('--data', default='lab/dev')
    parser.add_argument('--out', default='var')
    parser.add_argument('--count', type=int, default=16)
    parser.add_argument('--compare', action='store_true', help='paired old/new, comma-separated --slopes')
    parser.add_argument('--before', help='saved legacy labels.py for --compare alignment')
    parser.add_argument('--all', action='store_true')
    args = parser.parse_args()
    cv2.setNumThreads(1)
    if args.choice_cache:
        return choice_audit(args.choice_cache,args.out,args.data)
    if args.profile_roof:
        return profile_roof(args.profile_roof, args.object_model)
    if args.object_cache:
        return object_audit(args.object_cache, args.out, args.review_labels)
    if args.count < 1:
        parser.error('--count must be positive')
    if args.compare:
        return _paired(args)
    run(args)


if __name__ == '__main__':
    main()
