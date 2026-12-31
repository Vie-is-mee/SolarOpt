"""Turns "the N best positions" into rows an installer would lay.

On an evenly lit roof the N highest-yield positions form an arbitrary patch: energy barely differs from place to place.
Among position sets of the same size this looks for full, straight-edged rows and accepts them only when the yearly
energy stays within MAX_LOSS of the optimum. Positions come from the grid already checked, so nothing here can
break a clearance.
"""
import re
from collections import defaultdict

import numpy as np

from app.services.design_policy import meets_target

MAX_LOSS = .01
_CELL = re.compile(r'^(.*)r(\d+)c(\d+)$')


def grid_cell(p):
    match = _CELL.fullmatch(p.id)
    if match:
        return (p.face_id, match[1]), int(match[2]), int(match[3])
    return None


def clusters(panels):
    """Four-connected components. Identical row numbers on different grids never share rails."""
    at = {grid_cell(p): p for p in panels}
    for key in list(at):
        if key not in at:
            continue
        group, row, col = key
        todo, block = [(row, col)], []
        while todo:
            r, c = todo.pop()
            p = at.pop((group, r, c), None)
            if p is not None:
                block.append(p)
                todo.extend(((r-1, c), (r+1, c), (r, c-1), (r, c+1)))
        yield block


def corners(mask):
    """Corners of the outline of a set of cells: 4 for a rectangle, 2 more for every step."""
    m = np.pad(mask.astype(np.int8), 1)
    s = m[:-1, :-1] + m[1:, :-1] + m[:-1, 1:] + m[1:, 1:]
    diagonal = (s == 2) & (m[:-1, :-1] == m[1:, 1:])
    return int(((s == 1) | (s == 3)).sum() + 2 * diagonal.sum())


def _blocks(energy, have, count):
    """Candidate masks of exactly `count` cells: consecutive lines, each filled across the same span."""
    lines, width = have.shape
    spans = [(0, width)] if width > 48 or lines > 48 else [(a, b) for a in range(width) for b in range(a + 1, width + 1)]
    found = []
    for a, b in spans:
        total = np.concatenate([[0], np.cumsum(have[:, a:b].sum(1))])
        power = np.concatenate([[0], np.cumsum((energy * have)[:, a:b].sum(1))])
        for i in range(lines):
            j = int(np.searchsorted(total, total[i] + count))      # first line count reaching the number wanted
            if j > lines:
                break
            if total[i + 1] == total[i]:
                continue
            found.append((power[j] - power[i], a, b, i, j, int(total[j] - total[i] - count)))
    out = []
    # Trimming the last line only lowers the energy a little, so ranking by the full block keeps the useful ones.
    full = [f for f in found if f[2] - f[1] == width]
    ranked = sorted(found, key=lambda f: -f[0] / (total_cells(have, f)))[:80]
    for _, a, b, i, j, extra in full + ranked:
        mask = np.zeros_like(have)
        mask[i:j, a:b] = have[i:j, a:b]
        for line in ({i, j - 1} if extra else {i}):
            cells = np.flatnonzero(mask[line])
            if extra >= len(cells) and extra:
                continue
            for cut in ((cells[:extra], cells[len(cells) - extra:], np.r_[cells[:extra // 2], cells[len(cells) - (extra - extra // 2):]])
                        if extra else (cells[:0],)):
                m = mask.copy()
                m[line, cut] = False
                out.append((m, b - a == width))
    return out


def total_cells(have, f):
    _, a, b, i, j, _ = f
    return max(1, int(have[i:j, a:b].sum()))


def _best_block(cells, count):
    """`cells`: {(row, col): candidate}. Straightest block of `count` cells, or None."""
    rows, cols = sorted({r for r, _ in cells}), sorted({c for _, c in cells})
    r0, c0 = rows[0], cols[0]
    energy = np.zeros((rows[-1] - r0 + 1, cols[-1] - c0 + 1))
    have, central = np.zeros(energy.shape, bool), np.zeros(energy.shape)
    for (r, c), p in cells.items():
        energy[r - r0, c - c0], have[r - r0, c - c0], central[r - r0, c - c0] = p.annual_energy_kwh, True, getattr(p, 'placement', None) or 0
    best = np.sort(energy[have])[::-1][:count].sum()
    options = []
    for turned in (False, True):
        e, h = (energy.T, have.T) if turned else (energy, have)
        for mask, full in _blocks(e, h, count):
            m = mask.T if turned else mask
            got = float(energy[m].sum())
            loss = 1 - got / best if best else 0
            if loss <= MAX_LOSS * 2:
                # A full-width row reads as one array; a step in the outline costs as much as 0.1 % of energy,
                # and a block pushed into a corner of the roof up to 2 % against one in the middle.
                options.append((corners(m) * .001 + (0 if full else .004) + loss + .02 * (1 - float(central[m].mean())), -got, len(options), m))
    if not options:
        return None
    m = min(options)[3]
    return [p for (r, c), p in cells.items() if m[r - r0, c - c0]]


def arrange_rows(req, candidates, selected):
    """(panels, share of yearly energy given up). Returns the input unchanged when rows would cost too much."""
    count = len(selected)
    if count < 4 or count >= len(candidates) or req.previous_panels:
        return selected, 0.
    groups = defaultdict(dict)
    for p in candidates:
        found = _CELL.match(p.id)
        if not found:
            return selected, 0.
        groups[(found[1], p.face_id)][int(found[2]), int(found[3])] = p
    optimum = sum(p.annual_energy_kwh for p in selected)
    key = lambda p: (_CELL.match(p.id)[1], p.face_id)
    wanted = defaultdict(int)
    for p in selected:
        wanted[key(p)] += 1
    # Second opinion: fill the best-lit face completely before starting the next one.
    filled, left = {}, count
    for k in sorted(groups, key=lambda k: -np.mean([p.annual_energy_kwh for p in groups[k].values()])):
        take = min(left, len(groups[k]))
        if take:
            filled[k] = take
        left -= take
    choices = []
    # A multi-grid packing has already paid for each separate set of rails.
    # Keep each chosen grid's allocation when straightening its rows.
    multiple = len({tag for tag, _ in groups if tag.startswith("g")}) > 1
    plans = (dict(wanted),) if multiple else (filled, dict(wanted))
    for plan in plans:
        panels, steps = [], 0
        for k, n in plan.items():
            block = list(groups[k].values()) if n == len(groups[k]) else _best_block(groups[k], n)
            if block is None:
                break
            panels += block
            steps += 1
        else:
            loss = 1 - sum(p.annual_energy_kwh for p in panels) / optimum if optimum else 0
            if len(panels) == count and loss <= MAX_LOSS:
                choices.append((steps, loss, len(choices), panels))
    if not choices:
        return selected, 0.
    _, loss, _, panels = min(choices)
    if req.objective == 'min_cost' and req.config.target_energy_kwh_year:
        need = req.config.target_energy_kwh_year
        if meets_target(selected, need) and not meets_target(panels, need):
            return selected, 0.
    return panels, max(0., loss)
