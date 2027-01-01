"""Plain roof shapes for outlines close to a rectangle: every face falls towards its own eave.

The free split follows the slope maps pixel by pixel, so a hipped roof comes back with stepped folds.
Here the folds are straight by construction and only the ridge ends move.
"""
from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import Polygon

from app.services.roof_fit import _surface_ok, tidy_junctions

RECTANGLE = .86                                 # share of the smallest rectangle an outline must fill
SLACK = .06                                     # how much worse than the free split a plain shape may explain the slopes
SIMPLER = .02                                   # further slack for every face the plain shape saves
KINDS = ("shed", "gable", "half_hip_left", "half_hip_right", "hip", "pyramid")


def _parts(shape):
    return [p for p in getattr(shape, 'geoms', [shape]) if p.geom_type == 'Polygon' and p.area > .05]


def _unit_faces(kind, z):
    """Faces of a plain roof on the unit square."""
    p, q, r, s = _ends(kind, z)
    left, right = (p, q), (r, s)
    faces = [[(0, 0), (1, 0), right, left], [(1, 1), (0, 1), left, right]]
    if p > 0:
        faces.append([(0, 1), (0, 0), left])
    if r < 1:
        faces.append([(1, 0), (1, 1), right])
    return [np.array(f, float) for f in faces]


def _continuous(outline, faces, points, vectors):
    """Planes that meet along every shared edge and follow the measured slopes as closely as that allows."""
    count = len(faces)
    constraints, target, weights = [], [], []
    for i, face in enumerate(faces):
        keep = shapely.contains_xy(face.buffer(-.3),*points.T)
        if keep.sum()<4: keep = shapely.contains_xy(face,*points.T)
        if keep.sum()<3: raise ValueError('Insufficient slope evidence')
        measured = np.median(vectors[keep],axis=0)
        for axis in (0,1):
            row = np.zeros(count*3); row[3*i+axis]=1
            weights.append(row*math.sqrt(face.area)); target.append(-measured[axis]*math.sqrt(face.area))
        for j, other in enumerate(faces[:i]):
            for line in getattr(edge:=face.boundary.intersection(other.boundary),'geoms',[edge]):
                if line.geom_type!='LineString' or line.length<.05: continue
                for x,y in np.asarray(line.coords)[[0,-1]]:
                    row=np.zeros(count*3); row[i*3:i*3+3]=(x,y,1); row[j*3:j*3+3]=(-x,-y,-1); constraints.append(row)
    gauge=np.zeros(count*3); gauge[2]=1.; constraints.append(gauge)
    _,singular,vh = np.linalg.svd(np.asarray(constraints),full_matrices=True)
    null = vh[int((singular>max(1.,singular[0])*1e-10).sum()):].T
    planes = (null@np.linalg.lstsq(np.asarray(weights)@null,target,rcond=None)[0]).reshape(-1,3)
    pieces = [(face,*plane) for face,plane in zip(faces,planes)]
    pieces,_ = tidy_junctions(outline,pieces,.05)
    if not _surface_ok(outline,pieces): raise ValueError('Discontinuous candidate')
    low=min(a*x+b*y+c for face,a,b,c in pieces for x,y in face.exterior.coords)
    answer=[]
    for face,a,b,c in pieces:
        v=-np.array([a,b]); tilt=float(np.linalg.norm(v))
        if tilt>math.tan(math.radians(65)): raise ValueError('Unstable pitch fit')
        answer.append((face,v/tilt if tilt>.03 else None,tilt if tilt>.03 else 0.,max(0.,a*face.centroid.x+b*face.centroid.y+c-low)))
    return answer


def _corners(outline):
    return np.array(outline.minimum_rotated_rectangle.exterior.coords[:-1])


def _ends(kind, z):
    p, q, r, s = z
    return {"gable": (0, q, 1, s), "half_hip_left": (p, q, 1, s), "half_hip_right": (0, q, r, s), "pyramid": (p, q, p, q)}.get(kind, (p, q, r, s))


def _sides(kind, z, u, v):
    """Face of every point of the unit square: 0 low v, 1 high v, 2 low u, 3 high u."""
    if kind == "shed":
        return np.zeros(len(u), int)
    p, q, r, s = _ends(kind, z)
    ridge = q + np.clip((u - p) / max(r - p, 1e-9), 0, 1) * (s - q)
    face = (v > ridge).astype(int)
    if p > 0:
        face[(u < p) & (v * p > u * q) & ((1 - v) * p > u * (1 - q))] = 2
    if r < 1:
        face[(u > r) & (v * (1 - r) > (1 - u) * s) & ((1 - v) * (1 - r) > (1 - u) * (1 - s))] = 3
    return face


def _cost(kind, z, u, v, slopes, size, out):
    face = _sides(kind, z, u, v)
    total = 0.
    for k in range(1 if kind == "shed" else 4):
        keep = face == k
        if not keep.any():
            continue
        along = float(np.median(slopes[keep] @ out[k]))
        if along < .05:
            return 9.
        total += np.minimum(np.linalg.norm(slopes[keep] - along * out[k], axis=1) / size[keep], 1.5).sum()
    return total / len(u)


def _free_cost(free, points, slopes, size):
    total, count = 0., 0
    for shape, direction, tan, *_ in free:
        keep = shapely.contains_xy(shape, *points.T)
        fall = np.zeros(2) if direction is None else np.asarray(direction) * tan
        total += np.minimum(np.linalg.norm(slopes[keep] - fall, axis=1) / size[keep], 1.5).sum()
        count += keep.sum()
    return total / max(1, count)


def fit_clean(outline, points, slopes, free, slack=SLACK, simpler=SIMPLER):
    """The simplest plain roof that explains the slopes about as well as the free split, or the free split itself."""
    points, slopes = np.asarray(points, float).reshape(-1, 2), np.asarray(slopes, float).reshape(-1, 2)
    if len(free) < 2 or outline.geom_type != "Polygon" or outline.interiors or len(points) < 40 or outline.area < RECTANGLE * outline.minimum_rotated_rectangle.area:
        return free
    length = np.linalg.norm(slopes, axis=1)
    # Decks, terraces and broken slopes are real: a plain shape has one pitched cover.
    if np.median(length) < .12 or sum(p.area for p, d, t, *_ in free if d is None or t < .08) > .12 * outline.area:
        return free
    if len(points) > 1500:
        take = np.linspace(0, len(points) - 1, 1500).astype(int)
        points, slopes, length = points[take], slopes[take], length[take]
    size, ring = np.maximum(.25, length), _corners(outline)
    best = None
    for turn in (0, 1, 2, 3):
        a, b, _, d = np.roll(ring, -turn, axis=0)
        x, y = b - a, d - a
        width, depth = np.linalg.norm(x), np.linalg.norm(y)
        u, v = (points - a) @ x / width ** 2, (points - a) @ y / depth ** 2
        out = np.array([-y / depth, y / depth, -x / width, x / width])
        for kind in KINDS:
            if kind != "shed" and turn > 1:
                continue
            grid = [(.5, .5, .5, .5)] if kind == "shed" else [(p, q, 1 - p, q) for p in ((.5,) if kind in ("gable", "pyramid") else (.15, .3, .42)) for q in (.35, .5, .65)]
            value, z = min((_cost(kind, z, u, v, slopes, size, out), z) for z in grid)
            if value >= 9:
                continue
            z = np.array(z)
            for step in () if kind == "shed" else (.08, .04, .02, .01):
                for _ in range(2):
                    for i in range(4):
                        for sign in (-step, step):
                            trial = z.copy()
                            trial[i] += sign
                            if not .06 <= trial[i] <= .94 or kind != "pyramid" and trial[2] - trial[0] < .08:
                                continue
                            got = _cost(kind, trial, u, v, slopes, size, out)
                            if got < value:
                                value, z = got, trial
            faces = {"shed": 1, "gable": 2, "half_hip_left": 3, "half_hip_right": 3}.get(kind, 4)
            rank = value + simpler * faces
            if best is None or rank < best[0]:
                best = rank, value, kind, np.array(_ends(kind, z)), a, x, y, faces
    if best is None:
        return free
    _, value, kind, z, a, x, y, faces = best
    if value > _free_cost(free, points, slopes, size) + slack + simpler * max(0, len(free) - faces):
        return free
    if kind == "shed":
        shapes = [outline]
    else:
        flat = _unit_faces(kind, z)
        shapes = [p for f in flat for p in _parts(Polygon(a + f[:, :1] * x + f[:, 1:] * y).intersection(outline)) if p.area > .5]
    try:
        return _continuous(outline, shapes, points, slopes)
    except (ValueError, np.linalg.LinAlgError):
        return free
