"""Conservative shape names from fitted roof planes; these say nothing about roof covering."""
from __future__ import annotations

import math
import numpy as np

LABELS = {'flat': 'Mái bằng', 'shed': 'Mái một dốc', 'gable': 'Mái chữ A',
          'hip': 'Mái bốn dốc', 'gambrel': 'Mái gãy', 'cross': 'Mái chữ L, chữ T',
          'sawtooth': 'Mái răng cưa', 'curved': 'Mái vòm', 'multi': 'Mái nhiều tầng',
          'odd': 'Mái dạng tự do'}


def roof_kind(planes, outline):
    """Return {id, label, sure}; equal-height joins distinguish folds from separate decks."""
    faces = [p for p in planes if p[0].area > .01]
    kind, sure = 'odd', False
    if not faces:
        return {'id': kind, 'label': LABELS[kind], 'sure': sure}
    slopes = np.array([np.zeros(2) if p[1] is None else np.asarray(p[1]) * p[2] for p in faces])
    pitch = np.degrees(np.arctan(np.linalg.norm(slopes, axis=1)))
    nonflat = pitch > 2.5
    joins, jumps = [], []
    for i, a in enumerate(faces):
        for j in range(i):
            b = faces[j]
            edge = a[0].boundary.intersection(b[0].boundary)
            if edge.length < .3:
                continue
            c = edge.interpolate(.5, normalized=True)
            qa, qb = a[0].centroid, b[0].centroid
            za = (a[3] if len(a) > 3 else 0.) - (np.array((c.x, c.y)) - (qa.x, qa.y)) @ slopes[i]
            zb = (b[3] if len(b) > 3 else 0.) - (np.array((c.x, c.y)) - (qb.x, qb.y)) @ slopes[j]
            joins.append((i, j))
            if edge.length >= 2 and len(a) > 3 and len(b) > 3 and abs(za - zb) > .5:
                jumps.append((i, j))
    if jumps:
        kind, sure = 'multi', True
    elif not nonflat.any():
        kind, sure = ('flat', True) if len(faces) == 1 else ('multi', False)
    elif len(faces) == 1:
        kind, sure = 'shed', pitch[0] > 4
    else:
        vectors = slopes[nonflat] / np.linalg.norm(slopes[nonflat], axis=1)[:, None]
        # A low annex can obscure the dominant ridge, especially on concave outlines.
        areas = np.array([p[0].area for p in faces])
        main = np.argsort(-areas * np.sin(np.radians(pitch)))[:2]
        i, j = main
        axial = np.abs(vectors @ vectors[np.argmax(areas[nonflat])]) > math.cos(math.radians(15))
        opposite = slopes[i] @ slopes[j] < -math.cos(math.radians(20)) * np.linalg.norm(slopes[i]) * np.linalg.norm(slopes[j])
        across = np.subtract(faces[i][0].centroid.coords[0], faces[j][0].centroid.coords[0])
        ridge = ((max(i, j), min(i, j)) in joins and opposite and across @ slopes[i] > 0 > across @ slopes[j])
        secondary = np.delete(pitch, main)
        concave = outline.area / max(outline.convex_hull.area, 1e-9) < .9
        if ridge and nonflat[main].all() and (not len(secondary) or
                (areas[main].sum() >= .8 * areas.sum() and secondary.max() < .25 * pitch[main].min())):
            kind, sure = 'gable', len(faces) == 2 and abs(pitch[i] - pitch[j]) < 25
        elif axial.all():
            same = []
            for i, j in joins:
                if nonflat[i] and nonflat[j]:
                    same.append(slopes[i] @ slopes[j] > 0)
            levels = len(np.unique(np.round(pitch[nonflat] / 5)))
            if len(vectors) >= 5 and levels >= 3 and len(same) >= len(vectors) - 1 and sum(same) >= len(same) / 2:
                kind, sure = 'curved', True
            elif len(vectors) >= 4 and len(same) >= len(vectors) - 1 and not any(same):
                kind, sure = 'sawtooth', True
            elif len(vectors) >= 3 and same and any(same) and not all(same) and levels >= 2:
                kind, sure = 'gambrel', len(faces) == 4 and sum(same) == 2 and len(same) == 3
            else:
                kind, sure = 'odd', False
        elif concave and len(vectors) >= 3:
            kind, sure = 'cross', 4 <= len(vectors) == len(faces) <= 8 and pitch.min() >= .4 * pitch.max()
        elif len(faces) in (3, 4) and len(vectors) == len(faces) and pitch.min() >= .4 * pitch.max():
            balanced = np.linalg.norm(np.average(vectors, axis=0, weights=areas)) < .55
            kind, sure = ('hip', True) if balanced else ('odd', False)
    return {'id': kind, 'label': LABELS[kind], 'sure': bool(sure)}
