"""Seeded offline comparison. Run from backend with PYTHONPATH including '.'."""
import argparse
import random
from time import perf_counter

from app.schemas import DesignRequest, PanelSpec, ProjectConfig, RectObstacle, VerifyRequest
from app.services.energy import EnergyContext
from app.services.geometry import build_context, installable_regions
from app.services.layout_search import _GRID_CACHE
from app.services.optimizer import generate_design
from app.services.roof_templates import generate_faces
from app.services.row_layout import clusters
from app.services.verifier import verify_design
from app.services.zoned_layout import _conflicts, _face, _sweeps

SEED = 28012026


def ring(points):
    return [dict(x=x, y=y) for x, y in points]


def cases(seed=SEED):
    rng = random.Random(seed)
    for kind, widths, heights, number in [
        ('Phố', (4, 5.8), (11, 17), 4), ('Chữ L', (7, 11), (9, 14), 3),
        ('Hai triền', (9, 12), (7, 10), 3), ('Xưởng PCCC', (41, 46), (8, 12), 3),
        ('Trống', (5, 12), (8, 15), 0),
    ]:
        for i in range(4):
            w, h = (round(rng.uniform(*bounds), 2) for bounds in (widths, heights))
            polygon = ring([(0, 0), (w, 0), (w, .48*h), (.58*w, .48*h), (.58*w, h), (0, h)])
            cfg = ProjectConfig(roof_width_m=w, roof_height_m=h, budget_vnd=1e10,
                                roof_polygon=polygon if kind == 'Chữ L' else [],
                                fire_code=kind == 'Xưởng PCCC', geometry_confirmed=True)
            if kind == 'Hai triền':
                faces, _ = generate_faces(cfg, 'gable', 'x', rng.uniform(1, 2))
                cfg = cfg.model_copy(update={'roof_faces': faces})
            obstacles = []
            for j in range(number):
                width, depth = rng.uniform(.65, 1.55), rng.uniform(.7, 1.65)
                y = j*h/number + rng.uniform(.1, h/number-depth-.1)
                end = .58*w if kind == 'Chữ L' and y+depth > .48*h else w
                obstacles.append(RectObstacle(id=f'o{j}', kind='stair' if j == 0 else 'tank',
                                              x=rng.uniform(.1, end-width-.1), y=y, width_m=width,
                                              depth_m=depth, height_m=rng.uniform(.6, 2.5)))
            yield f'{kind} {i+1}', DesignRequest(config=cfg, panel=PanelSpec(), obstacles=obstacles,
                                                objective='max_energy')


def measure(req, zoned):
    _GRID_CACHE.clear()
    start = perf_counter()
    result = generate_design(req, zoned=zoned)
    elapsed = perf_counter()-start
    if result.panels:
        check = verify_design(VerifyRequest(config=req.config, panel=req.panel, obstacles=req.obstacles, design=result))
        assert check.valid, [c for c in check.checks if c.status == 'FAIL']
    return result, elapsed


def free_reference(req, design, shaded=False):
    """A feasible count without rail penalties, not an upper bound.

    Sweep individual positions from each corner, in both axis orders. These
    generated cases have orthogonal axes and setbacks larger than half a gap.
    """
    cfg = req.config
    ctx = build_context(cfg, req.obstacles, None)
    energy = EnergyContext(cfg, req.obstacles, ctx, None if shaded else [])
    total = 0
    for face, area in installable_regions(ctx.surfaces, cfg.setback_m+cfg.layout_edge_reserve_m):
        old = [p for p in design.panels if p.face_id == face.id]
        cells, _ = _face(req, ctx, energy, face, area, [], None, old, 0., 1400)
        conflicts = _conflicts(cells, cfg.panel_gap_m, False)
        best = len(old)
        for order in _sweeps(cells):
            count = banned = 0
            for i in order:
                if not banned & (1 << i):
                    count += 1
                    banned |= conflicts[i]
            best = max(best, count)
        total += best
    return total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--reference', action='store_true', help='Đo thêm cách đặt rời có và không lọc bóng')
    reference = parser.parse_args().reference
    start = perf_counter()
    print(f'Seed {SEED}. Thời gian tính phương án (s), dùng chung bóng giờ, cache lưới trống.')
    print('Mái          | Tấm cũ → mới | kWh cũ → mới     | Cụm | Lẻ | Giây cũ → mới'
          + (' | Đặt rời, lọc bóng / bỏ bóng' if reference else ''))
    for name, req in cases():
        EnergyContext(req.config, req.obstacles)
        old, t0 = measure(req, False)
        new, t1 = measure(req, True)
        a, b = old.metrics, new.metrics
        assert b.annual_energy_kwh >= a.annual_energy_kwh
        if not req.obstacles:
            assert new == old
        groups = list(clusters(new.panels))
        singles = sum(len(g) == 1 for g in groups)
        extra = ''
        if reference:
            shaded = free_reference(req, new, shaded=True)
            extra = f' | {shaded:4} / {max(shaded, free_reference(req, new)):4}'
        print(f'{name:12} | {a.panel_count:4} → {b.panel_count:4} | '
              f'{a.annual_energy_kwh:7.0f} → {b.annual_energy_kwh:7.0f} | {len(groups):3} | '
              f'{singles:2} | {t0:.3f} → {t1:.3f}{extra}', flush=True)
    print(f'Tổng thời gian gồm tạo bóng và kiểm tra: {perf_counter()-start:.2f} s')


if __name__ == '__main__':
    main()

