"""Bounded rectangle packing on fragmented, flush-mounted roof faces.

Only local axes and their quarter-turn are used. Integer masks make trying
different first blocks cheap and deterministic, with no second solver.
"""
import math
from time import perf_counter

import numpy as np
import shapely
from shapely.affinity import rotate

from app.schemas import CandidatePanel, DesignResult, VerifyRequest
from app.services.design_policy import capacity, robust_positions, select_for_target
from app.services.energy import summarize
from app.services.geometry import (_parts, contour_angle, footprint_dims, own_grid,
                                   panel_shape, panel_shapes, row_spacing, TOP_PREFIX)
from app.services.layout_search import LOOSE, SHADING_LIMITS, _placement, same_position, score
from app.services.row_layout import clusters, grid_cell
from app.services.verifier import verify_design

# Costs are fractions of an unshaded module's annual score, not a VND quote.
# Each extra start needs rail ends and a cable run. A single also loses the
# shared clamps (the same 60% penalty as the one-grid search).
START_COST = .22
SINGLE_COST = LOOSE
MIN_GAIN = .05             # avoid extra installation work for marginal yield
MAX_SECONDS = 1.8
MAX_AREA_PANELS = 240      # keep industrial roofs on the vectorised grid path
MAX_POSITIONS = 1800       # before filtering, across both orientations and all faces
MAX_STARTS = 24            # deterministic alternative first blocks
MAX_BLOCKS = 9000          # prevent quadratic growth on long narrow strips
MAX_BLOCK_SIDE = 32
INSET = .000003            # round stored drawing coordinates inwards


def _axis(lo, hi, size, pitch, edges):
    """Lines of each distinct phase, starting from either side of a free edge."""
    span = hi - lo - size
    if span < -1e-8:
        return []
    spare = max(0., span) % pitch
    origins = [lo + INSET, hi - size - INSET, lo + spare / 2]
    for edge in edges:
        origins.extend((edge + INSET, edge - size - INSET))
    phases = {}
    for x in origins:
        start = lo + (x - lo) % pitch
        if start > hi - size + 1e-8:
            continue
        key = round(start, 6)
        if key not in phases:
            phases[key] = [start + i*pitch for i in range(1 + int((hi-size-start+1e-8)//pitch))]
        if len(phases) >= 16:
            break
    return list(phases.values())


def _origins(free, angle, w, h, sx, sy, limit):
    local = rotate(free, -angle, origin=(0, 0))
    left, bottom, right, top = local.bounds
    edges = []
    for part in _parts(local):
        for ring in [part.exterior, *part.interiors]:
            points = list(ring.coords)
            edges.extend((math.dist(a, b), a, b) for a, b in zip(points, points[1:]))
    # Long straight edges first, so rounded obstacles cannot consume the budget.
    points = [p for _, a, b in sorted(edges, reverse=True) for p in (a, b)]
    xs = _axis(left, right, w, sx, dict.fromkeys(p[0] for p in points))
    ys = _axis(bottom, top, h, sy, dict.fromkeys(p[1] for p in points))
    pairs = sorted((max(i, j), i+j, i, j) for i in range(len(xs)) for j in range(len(ys)))
    for _, _, i, j in pairs:
        count = len(xs[i])*len(ys[j])
        if count > limit:
            continue
        limit -= count
        yield xs[i], ys[j]


def _positions(req, surface, free, angle, baseline, limit):
    """Seed exact old positions too. Recompute their dimensions, safety and energy."""
    cfg, spec = req.config, req.panel
    dims = footprint_dims(spec.width_m, spec.height_m, angle, surface, cfg)
    if dims is None:
        return
    w, h = (round(d, 6) for d in dims) if own_grid(surface) else dims
    sx, sy = row_spacing(spec.width_m, spec.height_m, angle, surface, cfg)
    if req.objective == 'robust':
        sx += .01*w
        sy += .01*h
    co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    seen = set()
    for p in [*req.previous_panels, *baseline]:
        if p.face_id != surface.id or abs((angle-p.rotation_deg+90) % 180-90) > .001:
            continue
        x, y = p.x+p.width_m/2, p.y+p.height_m/2
        px, py = round(x-w/2, 6), round(y-h/2, 6)
        if (px, py) in seen:
            continue
        seen.add((px, py))
        u, v = x*co+y*si, y*co-x*si
        col, row = round(u/sx), round(v/sy)
        phase = (round(u-col*sx, 4), round(v-row*sy, 4))
        yield px, py, w, h, phase, row, col
        if len(seen) >= limit:
            return

    for k, (xs, ys) in enumerate(_origins(free, angle, w, h, sx, sy, limit-len(seen))):
        for row, y in enumerate(ys):
            for col, x in enumerate(xs):
                u, v = x+w/2, y+h/2
                px, py = round(u*co-v*si-w/2, 6), round(u*si+v*co-h/2, 6)
                if (px, py) not in seen:
                    seen.add((px, py))
                    yield px, py, w, h, k, row, col


def _face(req, ctx, energy, surface, region, robust, centre, baseline, main_angle, limit, stats=None):
    cfg = req.config
    if own_grid(surface) or surface.id.startswith(TOP_PREFIX):
        region = region.intersection(surface.polygon.buffer(-cfg.panel_gap_m/2, join_style=2))
    free = region.intersection(ctx.usable_roof)
    # Anchor robust rows at the stricter edges too. The scaled footprint
    # still has to pass all three exact scenario checks below.
    for scenario in robust[:2]:
        free = free.intersection(scenario.usable_roof)
    if ctx.obstacle_union is not None:
        free = free.difference(ctx.obstacle_union)
    if free.is_empty or not free.area:
        return [], []
    shapely.prepare(free)
    if cfg.layout_angle_deg is not None:
        angles = [cfg.layout_angle_deg % 180]
    else:
        lead = round(contour_angle(surface, cfg), 3) if own_grid(surface) else main_angle
        if surface.id.startswith(TOP_PREFIX) and baseline:
            lead = baseline[0].rotation_deg
        angles = [lead, (lead+90) % 180]
    panels, cells = [], []
    for angle in angles:
        positions = list(_positions(req, surface, free, angle, baseline, limit//len(angles)))
        if not positions:
            continue
        w, h = positions[0][2:4]
        xs, ys = np.array([p[:2] for p in positions]).T
        shapes = panel_shapes(xs, ys, w, h, angle)
        ok = shapely.covers(free, shapes)
        geometry_count = int(ok.sum())
        if robust:
            ok &= robust_positions(xs, ys, angle, req, robust, w, h)
        indices = np.flatnonzero(ok)
        if stats is not None:
            stats['geometry_candidate_count'] += geometry_count
            stats['robustness_rejected_count'] += geometry_count - len(indices)
        values = energy.evaluate_many(shapes[indices], req.panel.power_w, [surface]*len(indices))
        for i, value in zip(indices, values):
            if (value.mean_cover >= .55 or value.worst_cover >= .50
                    or value.loss_pct > SHADING_LIMITS[req.objective] or value.annual_kwh <= 0):
                if stats is not None:
                    stats['shading_rejected_count'] += 1
                continue
            px, py, _, _, phase, row, col = positions[i]
            p = CandidatePanel(id='', x=px, y=py, width_m=w, height_m=h, rotation_deg=angle,
                               face_id=surface.id, annual_energy_kwh=value.annual_kwh,
                               shading_loss_pct=value.loss_pct, placement=_placement(centre, px+w/2, py+h/2))
            p.preserved = any(same_position(p, old) for old in req.previous_panels)
            if score(req, p) > 0:
                panels.append(p)
                cells.append(((surface.id, angle, phase), row, col))
    return panels, cells


def _conflicts(panels, gap, robust):
    """Exact rectangle distances in the common face frame, in small batches.
    Include the shifted centres of +1% modules, as in stress.scenario_inputs.
    Different faces are checked together by the verifier before acceptance.
    """
    if not panels:
        return []
    a = math.radians(panels[0].rotation_deg)
    co, si = math.cos(a), math.sin(a)
    x, y, w, h = np.array([(p.x, p.y, p.width_m, p.height_m) for p in panels]).T
    turned = np.array([p.rotation_deg != panels[0].rotation_deg for p in panels])
    footprints = []
    for scale in ((1., 1.01) if robust else (1.,)):
        cx, cy = x+w*scale/2, y+h*scale/2
        footprints.append((cx*co+cy*si, cy*co-cx*si, np.where(turned, h, w)*scale/2,
                           np.where(turned, w, h)*scale/2))
    out = []
    for i in range(0, len(panels), 64):
        batch = slice(i, i+64)
        hit = False
        for u, v, du, dv in footprints:
            dx = np.maximum(0., np.abs(u[batch, None]-u)-du[batch, None]-du)
            dy = np.maximum(0., np.abs(v[batch, None]-v)-dv[batch, None]-dv)
            # Same coordinate-rounding tolerance as verifier.py.
            hit = hit | (dx*dx+dy*dy < (gap-3e-6)**2)
        out.extend(int.from_bytes(row.tobytes(), 'little') for row in np.packbits(hit, axis=1, bitorder='little'))
    return out


def _blocks(cells, weights, count):
    """Each cell starts a row, a column and rectangles with the widest common span."""
    at = {key: i for i, key in enumerate(cells)}
    for grid, r, c in cells:
        width, rows = min(count, MAX_BLOCK_SIDE), []
        while width and len(rows) < min(count, MAX_BLOCK_SIDE):
            line = []
            for x in range(c, c+width):
                j = at.get((grid, r+len(rows), x))
                if j is None:
                    break
                line.append(j)
            if not line:
                break
            rows.append(line)
            width = min(len(line), count//len(rows))
            # A perpendicular block can cut off the far end of a long row.
            # Keep shorter prefixes so the remainder still gets shared rails.
            spans = range(1, width+1) if len(rows) == 1 else ((1, width) if width > 1 else (1,))
            for span in spans:
                ids = tuple(j for row in rows for j in row[:span])
                yield sum(weights[j] for j in ids), sum(1 << j for j in ids), ids


def _sweeps(panels):
    """Try filling from the eaves too, before a central block can split a narrow strip."""
    bounds = []
    for p in panels:
        a = math.radians(p.rotation_deg)
        c, s = abs(math.cos(a)), abs(math.sin(a))
        x, y = p.x+p.width_m/2, p.y+p.height_m/2
        w, h = (c*p.width_m+s*p.height_m)/2, (s*p.width_m+c*p.height_m)/2
        bounds.append((x-w, y-h, -x-w, -y-h))
    for u in (0, 2):
        for v in (1, 3):
            for first, second in ((u, v), (v, u)):
                yield sorted(range(len(bounds)), key=lambda i: (bounds[i][first], bounds[i][second]))


def _packings(panels, cells, conflicts, weights, baseline, count, deadline):
    blocks = []
    for block in _blocks(cells, weights, count):
        blocks.append(block)
        if len(blocks) >= MAX_BLOCKS:
            break
    blocks.sort(key=lambda b: (-b[0], -len(b[2])))
    incumbent = {(p.face_id, p.rotation_deg, p.x, p.y) for p in baseline}
    keep = [i for i, p in enumerate(panels) if p.preserved]
    fill = [i for i, p in enumerate(panels) if (p.face_id, p.rotation_deg, p.x, p.y) in incumbent]
    starts = [(), fill]
    if keep:
        starts.append(keep)
    # Diversify by position and orientation, instead of retrying tiny phase shifts.
    used = set()
    for _, _, ids in blocks:
        p = panels[ids[0]]
        key = (p.face_id, p.rotation_deg, round(p.x), round(p.y))
        if key not in used:
            starts.append(ids)
            used.add(key)
        if len(used) >= MAX_STARTS:
            break
    tried = set()
    for seed in [*starts, *_sweeps(panels)]:
        if perf_counter() >= deadline:
            return
        chosen, banned = [], 0
        for j in seed:
            if len(chosen) < count and not banned & (1 << j):
                chosen.append(j)
                banned |= conflicts[j]
        for _, mask, ids in blocks:
            if len(chosen) == count:
                break
            if mask & banned or len(chosen)+len(ids) > count:
                continue
            for j in ids:
                if not banned & (1 << j):
                    chosen.append(j)
                    banned |= conflicts[j]
        key = tuple(sorted(chosen))
        if key not in tried:
            tried.add(key)
            yield [panels[i] for i in chosen]


def _quality(req, panels, unit):
    blocks = list(clusters(panels))
    singles = sum(len(b) == 1 for b in blocks)
    penalty = START_COST*max(0, len(blocks)-1) + SINGLE_COST*singles
    return sum(score(req, p) for p in panels)-penalty*unit, len(blocks), singles


def _verified(req, ctx, energy, panels):
    design = DesignResult(panels=panels, metrics=summarize(req.config, req.panel, panels, ctx.roof.area),
                          objective=req.objective, solver_status='FEASIBLE')
    check = VerifyRequest(config=req.config, panel=req.panel, obstacles=req.obstacles, design=design, sun=req.sun)
    if not verify_design(check, energy_context=energy).valid:
        return False
    if req.objective == 'robust' and len({p.face_id for p in panels}) > 1:
        # Cross-face gaps can shrink as well, particularly at a grouped seam.
        shapes = [panel_shape(p.x, p.y, p.width_m*1.01, p.height_m*1.01, p.rotation_deg)
                  for p in panels]
        i, j = shapely.STRtree(shapes).query(shapes, predicate='dwithin', distance=req.config.panel_gap_m-3e-6)
        if (i != j).any():
            return False
    return True


def improve_layout(req, ctx, energy, regions, robust, centres, baseline, trial, deadline):
    cfg, spec = req.config, req.panel
    count = capacity(req)
    deadline = min(deadline, perf_counter()+MAX_SECONDS)
    cost = req.objective == 'min_cost'
    if (not count or not regions or len(regions) > 8 or perf_counter() >= deadline
            or ctx.roof.area > MAX_AREA_PANELS*spec.width_m*spec.height_m
            or (len(baseline) >= count and not cost and not req.previous_panels)):
        return None
    if cost:
        old, met = select_for_target(req, baseline)
        if met and len(old) <= 1:
            return None
    else:
        old = sorted(baseline, key=lambda p: -score(req, p))[:count]
        met = False
    # Even a different solver tie-break or row arrangement cannot beat this energy bound.
    bound = sum(sorted((p.annual_energy_kwh for p in baseline), reverse=True)[:len(old)])
    unit = max(energy.annual.values(), default=0)*spec.power_w/1000*cfg.performance_ratio*100
    old_quality = _quality(req, old, unit)[0]
    preserved = sum(p.preserved for p in old)
    panels, cells, conflicts = [], [], []
    stats = dict(geometry_candidate_count=0, robustness_rejected_count=0, shading_rejected_count=0)
    for surface, region in regions:
        if perf_counter() >= deadline:
            return None
        on_face = [p for p in baseline if p.face_id == surface.id]
        found, keys = _face(req, ctx, energy, surface, region, robust, centres[surface.id],
                            on_face, trial['angle_deg'], MAX_POSITIONS//len(regions), stats)
        conflicts.extend(mask << len(panels) for mask in _conflicts(found, cfg.panel_gap_m, bool(robust)))
        panels.extend(found)
        cells.extend(keys)
    if not panels or perf_counter() >= deadline:
        return None
    groups = {}
    min_row = min(row for _, row, _ in cells)
    min_col = min(col for _, _, col in cells)
    for p, (grid, row, col) in zip(panels, cells):
        tag = groups.setdefault(grid, len(groups))
        p.id = f'g{tag}r{row-min_row}c{col-min_col}'
    weights = [score(req, p) for p in panels]
    best = best_rank = None
    for chosen in _packings(panels, cells, conflicts, weights, old, min(count, len(panels)), deadline):
        if cost:
            chosen, reached = select_for_target(req, chosen)
            if not reached or (met and len(chosen) > len(old)):
                continue
        else:
            # Do not let a profitable large block subsidise a shaded,
            # unprofitable standalone module elsewhere on the roof.
            chosen = [p for block in clusters(chosen) for p in block
                      if len(block) > 1 or p.preserved or score(req, p) > (START_COST+SINGLE_COST)*unit]
        kwh = sum(p.annual_energy_kwh for p in chosen)
        kept = sum(p.preserved for p in chosen)
        if kept < preserved or (cost and met and len(chosen) == len(old) and kept == preserved):
            continue
        quality, n, singles = _quality(req, chosen, unit)
        if not cost:
            gain = len(chosen) > len(old) and kwh >= bound*(1+MIN_GAIN)
            repair = kept > preserved and len(chosen) >= len(old) and kwh >= bound
            if not (gain or repair) or quality <= old_quality:
                continue
        rank = (-len(chosen) if cost else 0, quality, kept, -singles, -n, kwh)
        if best_rank is None or rank > best_rank:
            best_rank, best = rank, (chosen, n, singles, kwh)
    if best is None or perf_counter() >= deadline:
        return None
    chosen, n, singles, kwh = best
    result = []
    for k, block in enumerate(sorted(clusters(chosen), key=len, reverse=True)):
        coordinates = [grid_cell(p)[1:] for p in block]
        r0, c0 = map(min, zip(*coordinates))
        for (r, c), p in sorted(zip(coordinates, block)):
            result.append(p.model_copy(update={'id': f'g{k}r{r-r0}c{c-c0}'}))
    if not _verified(req, ctx, energy, result) or perf_counter() >= deadline:
        return None
    # The legacy UI has room for one angle/offset. Report the largest
    # block's origin relative to the same roof anchor as the coarse grids.
    main = result[0]
    angle = main.rotation_deg
    a = math.radians(angle)
    x, y = main.x+main.width_m/2, main.y+main.height_m/2
    left, bottom, _, _ = rotate(ctx.roof, -angle, origin=(0, 0)).bounds
    margin = cfg.setback_m + cfg.layout_edge_reserve_m
    scale = 1.01 if robust else 1.
    ox = (x*math.cos(a)+y*math.sin(a)-main.width_m/2-left-margin) % (main.width_m*scale+cfg.panel_gap_m)
    oy = (y*math.cos(a)-x*math.sin(a)-main.height_m/2-bottom-margin) % (main.height_m*scale+cfg.panel_gap_m)
    return result, dict(search_stage='refined', angle_deg=main.rotation_deg,
                        offset_x_m=round(ox, 4), offset_y_m=round(oy, 4), candidate_count=len(panels),
                        **stats, target_met=True if cost else None,
                        panel_count=len(result), annual_energy_kwh=round(kwh, 1),
                        objective_score=-len(result)*spec.price_vnd if cost else sum(score(req, p) for p in result)/100,
                        selected=True,
                        cluster_count=n, single_panel_count=singles, baseline_panel_count=len(old))

