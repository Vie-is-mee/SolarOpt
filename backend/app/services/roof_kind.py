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
            if len(a) > 3 and len(b) > 3 and abs(za - zb) > .5:
                jumps.append((i, j))
    if jumps:
        kind, sure = 'multi', True
    elif not nonflat.any():
        kind, sure = ('flat', True) if len(faces) == 1 else ('multi', False)
    elif len(faces) == 1:
        kind, sure = 'shed', pitch[0] > 4
    else:
        vectors = slopes[nonflat] / np.linalg.norm(slopes[nonflat], axis=1)[:, None]
        axial = np.abs(vectors @ vectors[0]) > math.cos(math.radians(15))
        opposite = len(vectors) == 2 and vectors[0] @ vectors[1] < -math.cos(math.radians(20))
        concave = outline.area / max(outline.convex_hull.area, 1e-9) < .9
        if len(faces) == 2 and opposite:
            kind, sure = 'gable', bool(abs(pitch[0] - pitch[1]) < 25)
        elif axial.all():
            same = []
            for i, j in joins:
                if nonflat[i] and nonflat[j]:
                    same.append(slopes[i] @ slopes[j] > 0)
            levels = len(np.unique(np.round(pitch[nonflat] / 5)))
            if len(faces) >= 5 and levels >= 3 and same and sum(same) >= len(same) / 2:
                kind, sure = 'curved', True
            elif len(faces) >= 4 and same and not any(same):
                kind, sure = 'sawtooth', True
            elif len(faces) >= 3 and same and any(same):
                kind, sure = 'gambrel', len(faces) == 4
            else:
                kind, sure = 'odd', False
        elif concave and len(faces) >= 3:
            kind, sure = 'cross', len(faces) <= 8
        elif len(faces) in (3, 4) and len(vectors) == len(faces):
            balanced = np.linalg.norm(np.average(vectors, axis=0, weights=[p[0].area for p in faces])) < .55
            kind, sure = ('hip', True) if balanced else ('odd', False)
    return {'id': kind, 'label': LABELS[kind], 'sure': bool(sure)}
