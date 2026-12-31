"""Paired RoofSense geometry and footprint checks on Dutch labels, not field measurements."""
import argparse
import gc
import json
import math
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import shapely
from shapely.affinity import affine_transform

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'backend')]
from app.schemas import PanelSpec, ProjectConfig
from app.services import roof_sense
from app.services.geometry import panel_shapes
from app.services.roof_planes import _seat_vectors, split_sense
from ml.roofdetail import bench
from ml.roofdetail.planes_before import DIRECTIONS, split_planes
from ml.roofdetail.spec import GSD


def _baseline(outline, points, slopes):
    # Preserve the serving-time angle refit used before switching splitters.
    faces = []
    for polygon, k, pitch in split_planes(outline, points, slopes):
        direction = None
        if k is not None:
            direction = DIRECTIONS[k]
            core = shapely.contains_xy(polygon.buffer(-.6), *points.T)
            if core.any():
                vector = np.median(slopes[core], axis=0)
                if vector @ direction > 0:
                    pitch = float(np.linalg.norm(vector))
                    direction = vector / pitch
        faces.append((polygon, direction, pitch))
    return [(*f, z) for f, z in zip(faces, _seat_vectors(faces))] or [(outline, None, 0., 0.)]


def _probes(poly, panel):
    # Fixed plan footprints. Candidate positions overlap and are never a panel count.
    x0, y0, x1, y1 = poly.bounds
    x, y = np.mgrid[x0:x1:max(.5, (x1-x0)/60), y0:y1:max(.5, (y1-y0)/60)].reshape(2, -1)
    keep = shapely.contains_xy(poly, x, y)
    walls = np.diff(np.asarray(max(bench._parts(poly), key=lambda p: p.area).exterior.coords), axis=0)
    vote = np.linalg.norm(walls, axis=1) @ np.exp(4j * np.arctan2(walls[:, 1], walls[:, 0]))
    angle = math.degrees(np.angle(vote)) / 4
    w, h = panel.width_m, panel.height_m
    return np.concatenate([panel_shapes(x[keep]-w/2, y[keep]-h/2, w, h, angle+a) for a in (0, 90)])


def _fits(faces, probes, setback):
    ok = np.zeros(len(probes), bool)
    for shape, *_ in faces:
        region = shape.buffer(-setback, join_style=2)
        shapely.prepare(region)
        ok |= shapely.covers(region, probes)
    return ok


def _grids(data, h):
    image, origin, side = bench._network_crop(data, h, True)
    maps = roof_sense.read_maps(image, side)
    y, x = bench._sample_pixels(data, h)
    yield 'map', np.c_[x+.5, -y-.5] * GSD, bench._photo_pixels(data, h, y, x, origin, image, maps)
    # One translation per building, no per-plane parallax correction on the native grid.
    z = data['bare'][y, x] - h['ground']
    level = np.median(z[np.isfinite(z)]) if np.isfinite(z).any() else 0.
    dx, dy = (np.subtract(h['shift'], origin) * GSD + np.asarray(h['k']) * level)
    scale = side / len(maps)
    a = GSD / scale
    shape = affine_transform(h['polygon'], [a, 0, 0, a, dx/scale, dy/scale])
    mask = roof_sense._fill(shape, len(maps))
    if mask.sum() > 300:
        mask = cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8))
    y, x = np.nonzero(mask)
    yield 'native', np.c_[(x+.5)*scale-dx, dy-(y+.5)*scale], maps[y, x]


def _measure(h, data, panel, setback):
    outline, truth = bench._metres(h['polygon']), bench._truth(h)
    probes = _probes(outline, panel)
    expected = _fits(truth, probes, setback)
    parts = [p for p in bench._parts(outline) if p.area >= 4]
    for grid, points, values in _grids(data, h):
        vectors = values[:, 4:6] * (1, -1)
        for method in ('old', 'fusion'):
            start = time.perf_counter()
            faces = []
            for part in parts:
                take = shapely.contains_xy(part, *points.T) if len(parts) > 1 else slice(None)
                if method == 'old':
                    faces.extend(_baseline(part, points[take], vectors[take]))
                else:
                    faces.extend(split_sense(part, points[take], vectors[take], values[take, 0], values[take, 6]))
            ms = (time.perf_counter() - start) * 1000
            accepted = _fits(faces, probes, setback)
            yield dict(bench.score_planes(truth, faces), grid=grid, method=method, house=h['name'], group=h['group'],
                       ms=ms, valid=int(expected.sum()), accepted=int(accepted.sum()), correct=int((accepted & expected).sum()))


def _summary(rows):
    total = bench._sum(rows)
    valid, accepted, correct = (sum(r[k] for r in rows) for k in ('valid', 'accepted', 'correct'))
    return dict(total, probes=dict(bench._ratios(correct, valid, accepted), valid=valid, accepted=accepted, correct=correct),
                ms_p50=float(np.median([r['ms'] for r in rows])), ms_p95=float(np.percentile([r['ms'] for r in rows], 95)),
                groups={g: bench._sum([r for r in rows if r['group'] == g]) for g in bench.GROUPS})


def _report(rows):
    return {grid: {m: _summary([r for r in rows if r['grid'] == grid and r['method'] == m]) for m in ('old', 'fusion')}
            for grid in ('map', 'native')}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data', type=Path, default=ROOT / 'lab/dev')
    ap.add_argument('--out', type=Path, default=ROOT / 'var/sense-bench.json')
    ap.add_argument('--all', action='store_true', help='Use all three samples of 16, 24 and 20 houses per area')
    ap.add_argument('--photo', choices=['Actueel_orthoHR.jpg', '2023_orthoHR.jpg'], default='Actueel_orthoHR.jpg')
    args = ap.parse_args()
    cv2.setNumThreads(2)
    started = time.perf_counter()
    panel = PanelSpec()
    setback = ProjectConfig.model_fields['setback_m'].default
    region = 'Netherlands, not Vietnam. Geometry only, no field installation or obstacle assessment.'
    print(region, flush=True)
    rows = []
    for area in sorted(args.data.iterdir()):
        if not (area / 'planes.json').is_file():
            continue
        data = bench.make(area, args.photo, map_frame=True)
        pilot, _ = bench._sample(data, 16, False)
        names = {h['name'] for h in pilot}
        check, _ = bench._sample(dict(houses=[h for h in data['houses'] if h['name'] not in names]), 24, False)
        names.update(h['name'] for h in check)
        extra, _ = bench._sample(dict(houses=[h for h in data['houses'] if h['name'] not in names]), 20, False)
        local = []
        for split, houses in [('pilot', pilot), ('check', check), ('extra', extra)]:
            if not args.all and houses:
                houses = [houses[i] for i in np.random.default_rng(bench.SEED).choice(len(houses), min(len(houses), 4), replace=False)]
            for h in houses:
                local.extend(dict(row, split=split, area=area.name) for row in _measure(h, data, panel, setback))
        del data, pilot, check, extra, houses
        gc.collect()
        rows.extend(local)
        print(area.name, {k: [round(v['f1'], 4) for v in pair.values()] for k, pair in _report(local).items()}, flush=True)
    splits = ('pilot', 'check', 'extra')
    sets = [{r['house'] for r in rows if r['split'] == split} for split in splits]
    if not all(sets) or len(set.union(*sets)) != sum(map(len, sets)):
        raise ValueError('Expected three nonempty disjoint groups of buildings')
    results = {s: _report([r for r in rows if r['split'] == s]) for s in splits}
    result = dict(region=region, photo=args.photo, seed=bench.SEED, panel_m=[panel.width_m, panel.height_m],
                  setback_m=setback, results=results, rows=rows, seconds=time.perf_counter()-started)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, allow_nan=False, indent=2), encoding='utf-8')
    print('F1 old / fusion', {s: {k: [round(v['f1'], 4) for v in pair.values()] for k, pair in d.items()}
                              for s, d in results.items()}, round(result['seconds'], 1), 's', args.out)


if __name__ == '__main__':
    main()
