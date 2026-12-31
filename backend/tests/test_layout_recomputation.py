"""The layout, preview and independent checks must describe the same physical panels."""
import math

import pytest
from shapely.geometry import box

from app.schemas import (DesignRequest, PanelSpec, ProjectConfig, RectObstacle, RoofFace,
                         StressPreviewRequest, SunPosition, VerifyRequest)
from app.services.design_policy import target_cents
from app.services.geometry import build_context, obstacle_seat_z, panel_shape, surface_z, surfaces
from app.services.manual_layout import evaluate_layout
from app.services.optimizer import generate_design
from app.services.stress import preview_stress
from app.services.verifier import verify_design


def _face(tilt):
    return RoofFace(id='main', elevation_m=11, tilt_deg=tilt,
                    polygon=[dict(x=x,y=y) for x,y in [(0,0),(10,0),(10,8),(0,8)]])


def _check(result, name):
    return next(c.status for c in result.checks if c.id == name)


@pytest.mark.parametrize('seam', [2.468, 2.48, 2.5])
def test_flat_and_sloped_grids_leave_the_full_gap_at_their_seam(seam):
    slope = RoofFace(id='slope', tilt_deg=25, polygon=[dict(x=x, y=y) for x, y in
                     [(seam, 0), (5.2, 0), (5.2, 5), (seam, 5)]])
    cfg = ProjectConfig(roof_width_m=5.2, roof_height_m=5, roof_faces=[slope],
                        setback_m=0, panel_gap_m=.2, layout_angle_deg=0)
    spec = PanelSpec()
    design = generate_design(DesignRequest(config=cfg, panel=spec))
    assert len(design.panels) == 8
    assert verify_design(VerifyRequest(config=cfg, panel=spec, design=design)).valid


@pytest.mark.parametrize('tilt', [0, 17])
def test_rooftop_room_displaces_only_the_covered_part_of_a_declared_face(tilt):
    cfg = ProjectConfig(roof_faces=[_face(tilt)], budget_vnd=1e9)
    room = RectObstacle(id='room', x=1, y=1, width_m=4.6, depth_m=3, height_m=2.7, top_installable=True)
    original, = surfaces(cfg)
    ctx = build_context(cfg, [room], SunPosition(altitude_deg=75, azimuth_deg=180, zenith_deg=15))
    base, top = ctx.surfaces
    assert top.id == 'top-room' and base.id == 'main'
    assert top.polygon.intersection(base.polygon).area == 0
    assert top.polygon.union(base.polygon).equals(ctx.roof)
    assert surface_z(base, 8, 7, cfg) == pytest.approx(surface_z(original, 8, 7, cfg))
    assert obstacle_seat_z(room, cfg, ctx.surfaces) == pytest.approx(11)
    assert top.elevation == pytest.approx(13.7)
    assert ctx.shadow_union is None or ctx.shadow_union.intersection(top.polygon).area < 1e-9
    spec = PanelSpec()
    design = generate_design(DesignRequest(config=cfg, panel=spec, obstacles=[room]), zoned=False)
    assert {p.face_id for p in design.panels} == {'main','top-room'}
    for p in design.panels:
        footprint = panel_shape(p.x,p.y,p.width_m,p.height_m,p.rotation_deg)
        assert (top if p.face_id == 'top-room' else base).polygon.covers(footprint)
    assert verify_design(VerifyRequest(config=cfg, panel=spec, obstacles=[room], design=design)).valid
    chosen, = [t for t in design.layout_trials if t.selected]
    assert chosen.candidate_count >= chosen.panel_count == len(design.panels)
    assert chosen.annual_energy_kwh == design.metrics.annual_energy_kwh
    assert all(t.geometry_candidate_count == t.candidate_count + t.shading_rejected_count + t.robustness_rejected_count
               for t in design.layout_trials)


def test_unavailable_top_never_opens_a_hole_in_the_obstacle_keepout():
    room = RectObstacle(id='edge', x=-3, y=1, width_m=5, depth_m=4, height_m=3, top_installable=True)
    ctx = build_context(ProjectConfig(), [room], None)
    assert [s.id for s in ctx.surfaces] == ['base']
    assert ctx.obstacle_union.covers(box(.5,2,1.5,4))


def test_manual_move_projects_before_checking_edges_and_recomputes_area():
    spec = PanelSpec(width_m=1, height_m=2)
    cfg = ProjectConfig(layout_angle_deg=0, budget_vnd=spec.price_vnd)
    old = generate_design(DesignRequest(config=cfg, panel=spec))
    old.panels[0].x, old.panels[0].y = 2, -.2
    slope = cfg.model_copy(update={'roof_tilt_deg': 60, 'setback_m': .1})
    evaluated = evaluate_layout(VerifyRequest(config=slope, panel=spec, design=old))
    new = evaluated['design']
    p, = new.panels
    assert p.y + p.height_m/2 == pytest.approx(.8)
    assert p.height_m == pytest.approx(1)
    assert evaluated['verification'].valid
    assert new.metrics.usable_area_m2 == pytest.approx(9.8*7.8)
    assert new.metrics.area_upper_bound_panels == 76
    assert old.layout_trials and not new.layout_trials
    assert not any('Đã so sánh' in w for w in new.warnings)


def test_manual_edit_refreshes_robust_checks_and_warnings():
    cfg = ProjectConfig(geometry_confirmed=True, budget_vnd=10_000_000)
    spec = PanelSpec()
    old = generate_design(DesignRequest(config=cfg, panel=spec, objective='robust'))
    assert all(c.status == 'PASS' for c in old.robustness_checks)
    old.panels[0].x = -3
    new = evaluate_layout(VerifyRequest(config=cfg, panel=spec, design=old))['design']
    assert all(c.status == 'FAIL' for c in new.robustness_checks)
    assert [w for w in new.warnings if w.startswith('Dự phòng:')][0].startswith('Dự phòng: 0/8')


def test_manual_target_is_measured_before_display_rounding():
    spec = PanelSpec(power_w=1000)
    cfg = ProjectConfig(annual_irradiance_kwh_m2=100.06, performance_ratio=1,
                        target_energy_kwh_year=100.07, budget_vnd=spec.price_vnd)
    old = generate_design(DesignRequest(config=cfg, panel=spec, objective='min_cost'))
    assert old.metrics.annual_energy_kwh == 100.1 and not old.target_met
    fail = evaluate_layout(VerifyRequest(config=cfg, panel=spec, design=old))
    assert not fail['design'].target_met and _check(fail['verification'], 'energy_target') == 'FAIL'
    updated = cfg.model_copy(update={'target_energy_kwh_year':100.06})
    ok = evaluate_layout(VerifyRequest(config=updated, panel=spec, design=old))
    assert ok['design'].target_met and _check(ok['verification'], 'energy_target') == 'PASS'
    assert ok['design'].target_energy_kwh_year == 100.06
    assert not any('Chưa đáp ứng' in w for w in ok['design'].warnings)
    assert target_cents(1e-12) == 1
    assert target_cents(.07) == 7 and target_cents(math.nextafter(.07, 1)) == 8


@pytest.mark.parametrize('options', [{'roof_tilt_deg':30}, {'mounting':'tilted_rack', 'rack_tilt_deg':25}])
@pytest.mark.parametrize('scenario', ['base', 'panel1', 'irr15'])
def test_preview_preserves_projected_dimensions_and_goal(options, scenario):
    spec = PanelSpec()
    cfg = ProjectConfig(**options, target_energy_kwh_year=1000, budget_vnd=spec.price_vnd*2)
    design = generate_design(DesignRequest(config=cfg, panel=spec, objective='min_cost'))
    chosen, = [t for t in design.layout_trials if t.selected]
    assert chosen.candidate_count >= chosen.panel_count == len(design.panels) == 2
    assert chosen.target_met and chosen.annual_energy_kwh == design.metrics.annual_energy_kwh
    before = design.model_dump()
    preview = preview_stress(StressPreviewRequest(config=cfg, panel=spec, design=design,
                             scenario_id=scenario, date='2026-06-21', hour_local=12))
    scale = 1.01 if scenario == 'panel1' else 1
    after = preview['design']
    assert design.model_dump() == before
    for p, q in zip(design.panels, after.panels, strict=True):
        assert (q.width_m, q.height_m) == pytest.approx((p.width_m*scale, p.height_m*scale))
    assert after.metrics.annual_energy_kwh == preview['result'].annual_energy_kwh
    assert sum(after.monthly_energy_kwh) == pytest.approx(after.metrics.annual_energy_kwh, abs=.7)
    result = verify_design(VerifyRequest(config=preview['config'], panel=preview['panel'], design=after))
    assert _check(result, 'result_consistency') == 'PASS'
    assert after.target_met == (_check(result, 'energy_target') == 'PASS')
