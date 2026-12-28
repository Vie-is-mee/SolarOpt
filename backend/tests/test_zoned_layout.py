"""Safety and installation regressions on segmented roofs, including the final solver path."""
from itertools import combinations
import re
from time import perf_counter

import pytest
from shapely.geometry import box

from app.schemas import DesignRequest, PanelSpec, ProjectConfig, RectObstacle, VerifyRequest
from app.services.design_policy import capacity
from app.services.electrical import _serpentine
from app.services.geometry import build_context, fire_keepout, installable_regions, panel_shape
from app.services.layout_search import _loose, search_layouts, SHADING_LIMITS
from app.services.optimizer import generate_design
from app.services.roof_templates import generate_faces
from app.services.row_layout import arrange_rows, clusters, grid_cell


def shelves(**options):
    # Three 2.15 m strips. The middle strip starts halfway through a portrait pitch.
    cfg = ProjectConfig(roof_width_m=5.1, roof_height_m=8.85, setback_m=.2,
                        panel_gap_m=.1, obstacle_clearance_m=.1, budget_vnd=1e9, **options)
    obstacles = [RectObstacle(id=str(i), x=0, y=y, width_m=5.1, depth_m=.8, height_m=0)
                 for i, y in enumerate((2.45, 5.6))]
    return DesignRequest(config=cfg, panel=PanelSpec(width_m=1, height_m=2), obstacles=obstacles,
                         objective='max_energy')


def check(req, design):
    from app.services.verifier import verify_design
    verified = verify_design(VerifyRequest(config=req.config, obstacles=req.obstacles, panel=req.panel, design=design))
    assert verified.valid, [c for c in verified.checks if c.status == 'FAIL']
    panels, cfg = design.panels, req.config
    assert len(panels) == len({p.id for p in panels}) <= capacity(req)
    ctx = build_context(cfg, req.obstacles, None)
    regions = dict((s.id, r) for s, r in installable_regions(ctx.surfaces, cfg.setback_m+cfg.layout_edge_reserve_m))
    shapes = []
    for p in panels:
        assert re.fullmatch('[gt][0-9]+r[0-9]+c[0-9]+', p.id)
        assert p.shading_loss_pct <= SHADING_LIMITS[req.objective]
        shape = panel_shape(p.x, p.y, p.width_m, p.height_m, p.rotation_deg)
        assert regions[p.face_id].covers(shape) and ctx.usable_roof.covers(shape)
        if ctx.obstacle_union is not None:
            assert shape.intersection(ctx.obstacle_union).area < 1e-8
        shapes.append(shape)
    for a, b in combinations(shapes, 2):
        assert a.distance(b) + 3e-6 >= cfg.panel_gap_m
        assert a.intersection(b).area == 0
    for face in {p.face_id for p in panels}:
        assert len({round(p.rotation_deg % 90, 5) for p in panels if p.face_id == face}) == 1
    chosen, = [t for t in design.layout_trials if t.selected]
    if chosen.cluster_count:
        assert chosen.cluster_count == len(list(clusters(panels)))
        assert chosen.single_panel_count == len(_loose(panels))
        assert chosen.panel_count == len(panels)
        assert chosen.annual_energy_kwh == design.metrics.annual_energy_kwh
    return chosen


def test_independent_phases_gap_setback_budget_and_locked_direction():
    req = shelves(layout_angle_deg=0)
    req.config.budget_vnd = req.panel.price_vnd*11
    old = generate_design(req, zoned=False)
    new = generate_design(req)
    trial = check(req, new)
    assert len(old.panels) < len(new.panels) == 11
    assert trial.cluster_count == 3 and trial.baseline_panel_count == len(old.panels)
    assert {p.rotation_deg for p in new.panels} == {0}
    assert any(f'thêm {11-len(old.panels)} tấm' in w and '3 cụm' in w for w in new.warnings)
    assert _serpentine(new.panels)[1] == 3
    assert generate_design(req) == new


def test_clean_roof_is_identical_even_with_limited_budget():
    req = shelves()
    req.obstacles = []
    req.config.budget_vnd = 7*req.panel.price_vnd
    assert generate_design(req) == generate_design(req, zoned=False)


def test_installable_top_keeps_its_own_reserve_and_base_rows():
    cfg = ProjectConfig(roof_width_m=10, roof_height_m=8, budget_vnd=1e9)
    obj = RectObstacle(id='stair', x=1, y=1, width_m=4.6, depth_m=3, height_m=2.7, top_installable=True)
    req = DesignRequest(config=cfg, panel=PanelSpec(), obstacles=[obj])
    result = generate_design(req)
    check(req, result)
    assert {p.face_id for p in result.panels} == {'top-stair', 'base'}
    assert len([p for p in result.panels if p.face_id == 'base']) >= 11


def test_opening_in_polygon_can_take_both_orientations_and_reserve():
    def points(shape):
        return [dict(x=x, y=y) for x, y in list(shape.exterior.coords)[:-1]]
    cfg = ProjectConfig(roof_width_m=3.8, roof_height_m=6.7, roof_polygon=points(box(0, 0, 3.8, 6.7)),
                        roof_openings=[points(box(.1, 2.75, 3.7, 3.1)), points(box(.1, 4.85, 3.7, 5.05))],
                        setback_m=.2, layout_edge_reserve_m=.1, panel_gap_m=.08)
    req = DesignRequest(config=cfg, panel=PanelSpec(width_m=1, height_m=2))
    old = generate_design(req, zoned=False)
    result = generate_design(req)
    assert check(req, result).cluster_count
    assert len(result.panels) > len(old.panels)
    assert {p.rotation_deg for p in result.panels} == {0, 90}


def test_gable_and_real_shading_repair():
    from scripts.measure_zoned_layout import cases
    req = next(r for name, r in cases() if name == 'Hai triền 2')
    old = generate_design(req, zoned=False)
    result = generate_design(req)
    assert check(req, result).cluster_count
    assert len(result.panels) > len(old.panels)
    assert {p.face_id for p in result.panels} == {'gable-0', 'gable-1'}
    assert any(p.shading_loss_pct > 0 for p in result.panels)
    req.previous_panels = result.panels
    req.minimal_repair_weight = 2000
    repaired = generate_design(req)
    check(req, repaired)
    assert repaired.metrics.preserved_panel_count == len(result.panels)


def test_lock_on_both_slopes():
    req = shelves(layout_angle_deg=90)
    req.config.roof_faces = generate_faces(req.config, 'gable', 'x', 1.2)[0]
    result = generate_design(req)
    check(req, result)
    assert {p.rotation_deg for p in result.panels} == {90}


def test_cost_target_that_one_grid_misses():
    req = shelves(layout_angle_deg=0, target_energy_kwh_year=7400)
    req.objective = 'min_cost'
    assert not generate_design(req, zoned=False).target_met
    result = generate_design(req)
    assert check(req, result).cluster_count
    assert result.target_met and len(result.panels) == 10


def test_cache_is_neutral_across_objectives_and_robust_scenarios():
    from scripts.measure_zoned_layout import cases
    from app.services.layout_search import _GRID_CACHE
    req = next(r for name, r in cases() if name == 'Phố 1')
    for goal in ('max_energy', 'durability', 'balanced', 'robust'):
        req.objective = goal
        result = generate_design(req)
        check(req, result)
        if goal == 'robust':
            assert all(c.status != 'FAIL' for c in result.robustness_checks
                       if c.id in ('base', 'roof2', 'panel1', 'setback', 'budget'))
        _GRID_CACHE.clear()
        assert result == generate_design(req)


def test_fire_exit_and_breaks_remain_clear():
    from scripts.measure_zoned_layout import cases
    req = next(r for name, r in cases() if name == 'Xưởng PCCC 4')
    result = generate_design(req)
    check(req, result)
    forbidden = fire_keepout(req.config, req.obstacles)
    assert all(panel_shape(p.x, p.y, p.width_m, p.height_m, p.rotation_deg).intersection(forbidden).area < 1e-8
               for p in result.panels)


def test_row_and_loose_counts_do_not_merge_cluster_ids():
    req = shelves(layout_angle_deg=0)
    panels = generate_design(req).panels
    groups = list(clusters(panels))
    assert len(groups) == 3
    assert len(_loose([g[0] for g in groups])) == 3
    selected = [p for g in groups for p in g[:2]]
    arranged, _ = arrange_rows(req, panels, selected)
    assert len(arranged) == 6 and len({grid_cell(p)[0] for p in arranged}) == 3


@pytest.mark.parametrize('mounting', ['tracker', 'tilted_rack'])
def test_row_pitch_mountings_keep_legacy_layout(mounting):
    req = shelves(mounting=mounting)
    assert generate_design(req) == generate_design(req, zoned=False)


def test_time_limit_and_fallback(monkeypatch):
    from app.services import zoned_layout
    req = shelves(layout_angle_deg=0)
    ctx = build_context(req.config, req.obstacles, None)
    old = search_layouts(req, ctx, [], zoned=False)
    start = perf_counter()
    new = search_layouts(req, ctx, [], budget_seconds=2)
    assert len(new[0]) > len(old[0]) and perf_counter()-start < 2.1
    monkeypatch.setattr(zoned_layout, 'MAX_SECONDS', 0)
    assert search_layouts(req, ctx, []) == old


def test_verifier_veto_keeps_the_complete_grid(monkeypatch):
    from app.services import zoned_layout
    req = shelves(layout_angle_deg=0)
    expected = generate_design(req, zoned=False)
    calls = []
    def reject(*args):
        calls.append(True)
        return False
    monkeypatch.setattr(zoned_layout, '_verified', reject)
    assert generate_design(req) == expected
    assert calls

