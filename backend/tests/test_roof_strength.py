import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.services.roof_strength import (StrengthRequest, deflection, member_suction, moment,
                                        push_coefficient, screen_strength, section)


def example(count=20, **changes):
    panels = [dict(id=str(i), x=.5+i%4*1.2, y=.5+i//4*2.35, width_m=1.134, height_m=2.278,
                   annual_energy_kwh=800, shading_loss_pct=0) for i in range(count)]
    metrics = dict(panel_count=count, peak_power_kwp=count*.58, annual_energy_kwh=count*800,
                   annual_energy_mwh=count*.8, estimated_cost_vnd=count*2200000,
                   average_shading_loss_pct=0, roof_utilization_pct=60)
    measured = dict(roof_type="metal_purlin", purlin_shape="C", purlin_height_mm=100, purlin_width_mm=50,
                    purlin_lip_mm=15, purlin_thickness_mm=1.8, purlin_span_m=4, purlin_spacing_m=1,
                    corrosion="none", existing_load="none", sag_rods=False, purlin_continuous=False)
    return StrengthRequest(config=dict(roof_width_m=5.8, roof_height_m=14, roof_tilt_deg=10, roof_elevation_m=6),
                           panel={}, panel_mass_kg=28, design=dict(panels=panels, metrics=metrics),
                           survey=dict(roof_material="metal", purlin="steel", wind_zone="II", foot_capacity_kn=2),
                           measured=measured | changes)


def test_lipped_channel():
    # Web 2*100³/12 + two flanges 2*48*(2³/12+2*49²)
    # + two returns 2*2*(13³/12+13*41.5²) = 718012 mm4. Divide by 50.
    a, ix, iy, _, wx, _ = section("C", 100, 50, 15, 2)
    assert (a, ix, wx) == pytest.approx((444, 718012, 14360.24))
    assert iy == pytest.approx(156864.973)
    assert section("Z", 100, 50, 15, 2)[3] > 0


def test_box():
    # (40*80³ - 37.2*77.2³)/12 = 280357.758 mm4. Divide by 40.
    assert section("box", 80, 40, 0, 1.4)[4] == pytest.approx(7008.944)


def test_uniform():
    # 0.8 kPa over 1.25 m gives 1 kN/m = 1 N/mm. M = 1*4²/8 = 2 kNm.
    assert moment(.8*1.25, 4) == pytest.approx(2e6)
    r = screen_strength(example(purlin_spacing_m=1.25, sag_rods=True))
    assert r.loads["down_full_kpa"] > r.loads["down_reduced_kpa"]


def test_sag():
    # 5*1*4000⁴/(384*200000*10⁶) = 50/3 mm.
    assert deflection(1, 4, 200000, 1e6) == pytest.approx(50/3)


def test_direction():
    def ratio(n=20, **kw):
        return screen_strength(example(n, **kw)).utilisation.bending_down.ratio
    assert ratio(purlin_span_m=5) > ratio() > ratio(purlin_thickness_mm=2.5)
    assert ratio(2) > ratio(1)


def test_order_and_zones():
    req = example()
    a = screen_strength(req)
    req.design.panels.reverse()
    assert a == screen_strength(req)
    assert len(a.per_panel) == 20 and len({v.ratio for v in a.per_panel}) == 2
    assert a.max_purlin_span_m < 4 and a.verdict == "near_limit"
    assert a.suggestions[1].ratio < a.ratio_high


def test_partial():
    for m in ({}, {"roof_type": "unknown"}, {"roof_type": "metal_purlin"}):
        r = screen_strength(StrengthRequest(config={}, panel={}, measured=m))
        assert r.verdict != "enough" and r.ratio_high > r.ratio_low > 0
        swings = [v.swing for v in r.measure_next]
        assert swings == sorted(swings, reverse=True)
    assert screen_strength(example(0)).verdict != "enough"
    assert screen_strength(example(purlin_span_m=1.5)).verdict == "enough"


def test_stop_and_slab():
    r = screen_strength(example(sag_mm=30, corrosion="deep", leak=True, cracked_weld=True))
    assert sum(x.startswith("Dừng") for x in r.warning_signs) == 4 and r.verdict != "enough"
    r = screen_strength(StrengthRequest(config={}, panel={}, measured={"roof_type": "slab"}))
    assert r.verdict == "unknown" and r.utilisation.bending_down is None and r.max_panels is None
    assert "cốt thép" in r.headline


def test_wood_and_api():
    req = example(roof_type="metal_wood", purlin_shape="wood", wood_group="III")
    req.survey.purlin = "wood"
    response = TestClient(app).post("/api/site/strength", json=req.model_dump(mode="json"))
    assert response.status_code == 200
    assert response.json()["utilisation"]["bending_down"]["limit"] == 10


@pytest.mark.parametrize("bad", [-1, 0, 100, float("nan"), float("inf"), True])
def test_validation(bad):
    with pytest.raises(ValidationError, match="Kiểm tra đơn vị"):
        example(purlin_span_m=bad)


def test_swing_is_recomputed_in_percentage_points():
    result = screen_strength(example(purlin_span_m=None, purlin_thickness_mm=None))
    item = next(v for v in result.measure_next if v.field == "purlin_span_m")
    subs = [screen_strength(example(purlin_span_m=length, purlin_thickness_mm=None))
            for length in (3.0, 3.75, 4.5)]
    avg_width = sum(s.ratio_high-s.ratio_low for s in subs)/len(subs)
    expected = ((result.ratio_high-result.ratio_low)-avg_width)*100
    assert item.swing == pytest.approx(expected, abs=.01)
    assert result.max_panels is None


def test_recheck_support_and_wind():
    result = screen_strength(example())
    assert result.suggestions[-1].ratio == pytest.approx(screen_strength(example(purlin_span_m=2)).ratio_high)
    assert result.max_panels == 0
    assert result.max_extra_load_kg_m2 == 0
    assert result.utilisation.bending_up.ratio == result.utilisation.bending_up.now_ratio
    assert any(v.reason == "edge_wind" for v in result.per_panel)
    assert not any(word in result.model_dump_json().lower() for word in ("an toàn", "đảm bảo", "100%"))


def test_unknown_slab_above_reference():
    result = screen_strength(StrengthRequest(config={}, panel={"width_m": 1, "height_m": 1},
                                             panel_mass_kg=80, measured={"roof_type": "slab"}))
    assert result.loads["reference_ratio"] > 1 and "vượt" in result.headline
    assert result.verdict == "unknown"


def test_c100_hand_check():
    # Outside dimensions, sharp corners. Web 1.8*100³/12, flanges
    # 2*48.2*1.8*(49.1²+1.8²/12), lips 2*1.8*13.2*(41.6²+13.2²/12).
    # Ix = 651297 mm4, W = Ix/50 = 13.026 cm³ gross (roughly 12 cm³).
    # Flat roof, G = .06 + .00040104*7850*.00981 + 14*.00981 = .22822 kPa.
    # q = (1.1G + 1.3*.30)*1 = .64105 kN/m. M = q*4²/8 = 1.2821 kNm.
    # Stress = 1.2821e6/13026 = 98.43 MPa. Sag = 5*.52822*4000⁴/(384*2e5*651297).
    req = example()
    req.config.roof_tilt_deg = 0
    req.panel_mass_kg = 11.5*req.panel.width_m*req.panel.height_m
    r = screen_strength(req)
    assert section("C", 100, 50, 15, 1.8)[4]/1000 == pytest.approx(13.026, rel=.05)
    assert moment(r.loads["down_full_kpa"], 4) == pytest.approx(1.2821e6, rel=.05)
    assert r.utilisation.bending_down.value == pytest.approx(98.43, rel=.001)
    assert r.utilisation.deflection_down.value == pytest.approx(13.517, rel=.001)


@pytest.mark.parametrize("degrees,c", [(0, 0), (5, 0), (10, .1), (15, .2), (21, .4), (30, .7), (45, .7)])
def test_push(degrees, c):
    assert push_coefficient(degrees) == pytest.approx(c)


def test_area_and_edge_fraction():
    # One end in a 0.5 m strip, A = sqrt(10) gives half the local excess.
    assert member_suction(1, "flush", 2, 10**.5/2, .5) == pytest.approx(.9+.6*.5*.25)
    assert member_suction(1, "flush", 1, .5, 2) == 1.5
    assert member_suction(1, "flush", 8, 2, 1) == .9
    assert member_suction(1, "flush", 2, 1, 0) == .9


def test_rack_and_existing_warning():
    req = example()
    r = screen_strength(req)
    assert "124%" in r.headline and "123,9%" not in r.headline and "kỹ sư" in r.warning_signs[0]
    assert r.loads["wind_up_kpa"] > r.loads["purlin_up_kpa"]
    req.config.roof_tilt_deg = 0
    flush = screen_strength(req)
    req.config.mounting = "tilted_rack"
    rack = screen_strength(req)
    assert rack.utilisation.bending_up.now_ratio == flush.utilisation.bending_up.ratio
    assert rack.utilisation.bending_up.added > .03 and rack.verdict == "too_weak"


@pytest.mark.parametrize("h,b,lip,t,length,step,old,braced,down", [
    (100, 50, 15, 1.8, 4, 1, 123.94, 98.41, 83.78),
    (150, 50, 20, 2, 6, 1.2, 190.64, 149.38, 152.04),
    (200, 50, 20, 2, 7, 1.2, 239.17, 183.92, 224.29),
    (80, 40, 0, 1.4, 3, .9, 118.23, 95.03, 64.82),
    (100, 50, 0, 1.8, 4, 1, 111.43, 89.37, 65.24),
])
def test_common_roofs(h, b, lip, t, length, step, old, braced, down):
    req = example(purlin_shape="C" if lip else "box", purlin_height_mm=h, purlin_width_mm=b,
                  purlin_lip_mm=lip, purlin_thickness_mm=t, purlin_span_m=length, purlin_spacing_m=step)
    req.survey.terrain = "B"
    req.panel_mass_kg = 11.5*req.panel.width_m*req.panel.height_m
    for rods, expected in [(False, old), (True, braced)]:
        req.measured.sag_rods = rods
        r = screen_strength(req)
        assert r.loads["pv_kg_m2"] == pytest.approx(14)
        assert max(c.now_ratio for _, c in r.utilisation)*100 == pytest.approx(expected, abs=.01)
        assert r.utilisation.bending_up.added == 0
        assert all(c.added == c.ratio-c.now_ratio for _, c in r.utilisation)
        assert max(p.ratio for p in r.per_panel) == r.ratio_high
        assert all(f.ratio < r.ratio_high for f in r.suggestions)
        if not rods:
            assert r.utilisation.bending_down.ratio*100 == pytest.approx(down, abs=.01)
        if down > 100:
            assert r.verdict == "too_weak" and "uốn xuống" in r.headline.lower()
        else:
            assert r.verdict == ("enough" if rods else "near_limit")


def test_weak_roofs_blocked():
    for req in (example(purlin_shape="box", purlin_height_mm=60, purlin_width_mm=30, purlin_lip_mm=0,
                        purlin_thickness_mm=1.2, purlin_spacing_m=1.2),
                example(purlin_thickness_mm=1.5, purlin_span_m=6)):
        assert screen_strength(req).verdict == "too_weak"
    rust = screen_strength(example(corrosion="deep"))
    assert rust.verdict == "needs_measure" and any("rỉ sâu" in w for w in rust.warning_signs)


def test_capacity_and_fixes():
    req = example(sag_rods=True)
    r = screen_strength(req)
    assert r.max_extra_load_kg_m2 > 0
    req.panel_mass_kg += r.max_extra_load_kg_m2*req.panel.width_m*req.panel.height_m
    assert screen_strength(req).ratio_high == pytest.approx(1, abs=.00001)
    base = screen_strength(example())
    for fix, change in zip(base.suggestions, [dict(purlin_spacing_m=.5), dict(sag_rods=True),
                                               dict(purlin_span_m=2)], strict=True):
        assert fix.ratio == pytest.approx(screen_strength(example(**change)).ratio_high)


def test_wind_dominates_both_combinations():
    import math

    req = example(sag_rods=True)
    req.config.roof_tilt_deg = 30
    r = screen_strength(req)
    _, ix, iy, _, wx, wy = section("C", 100, 50, 15, 1.8)
    g = r.loads["dead_kpa"] + .00981*r.loads["pv_kg_m2"]
    pressure = .7*1.2*.95*.904
    normal = math.sqrt(3)/2
    stress = 2e6*((1.1*g*normal+pressure)/wx+1.1*g*.25/wy)
    sag = 5*4000**4/(384*200000)*math.hypot((g*normal+pressure/1.2)/ix, g*.25/iy)
    assert r.utilisation.bending_down.value == pytest.approx(stress)
    assert r.utilisation.deflection_down.value == pytest.approx(sag)


def test_small_increase_on_overloaded_member():
    req = example(1, purlin_span_m=6, purlin_thickness_mm=1.5)
    req.panel.width_m = req.panel.height_m = 1
    req.panel_mass_kg = 1
    r = screen_strength(req)
    assert 0 < r.utilisation.bending_down.added < .03
    assert r.verdict == "near_limit"
    req.panel_mass_kg = 28
    assert screen_strength(req).verdict == "too_weak"


def test_unmeasured_metal_roof_caps_range_and_picks_one_measurement():
    bare_req = example(20)
    bare_req.measured = type(bare_req.measured)(roof_type="metal_purlin")
    for req in (StrengthRequest(config={}, panel={}, measured={"roof_type": "metal_purlin"}), bare_req):
        r = screen_strength(req)
        assert r.verdict == "needs_measure"
        assert 0 < r.ratio_low < r.ratio_high <= 3.0
        assert len(r.measure_next) == 1
        assert r.measure_next[0].swing > 0
        assert "chưa đủ số đo để kết luận" in r.headline.lower()
        assert r.measure_next[0].label.lower() in r.headline.lower()
        assert "%" not in r.headline
        assert "–" not in r.headline and "—" not in r.headline
        assert any("giả định" in note.lower() for note in r.assumptions)


def test_four_headline_types_and_plain_vietnamese():
    r_need = screen_strength(StrengthRequest(config={}, panel={}, measured={"roof_type": "metal_purlin"}))
    assert r_need.verdict == "needs_measure"
    assert r_need.headline.startswith("Chưa đủ số đo để kết luận.")
    assert "trước." in r_need.headline.lower()

    r_ok = screen_strength(example(20, purlin_span_m=1.5))
    assert r_ok.verdict == "enough"
    assert r_ok.headline.startswith("Mái chịu được 20 tấm, chỗ căng nhất dùng ")
    assert r_ok.headline.endswith("% sức chịu.")

    req_weak = example(20, roof_type="metal_wood", purlin_shape="wood", wood_group="III",
                       purlin_height_mm=120, purlin_width_mm=60, purlin_span_m=2.8, purlin_spacing_m=1.5,
                       existing_load="ceiling", sag_rods=True)
    req_weak.survey.purlin = "wood"
    req_weak.config.roof_tilt_deg = 0
    req_weak.panel_mass_kg = 95
    r_weak = screen_strength(req_weak)
    assert r_weak.verdict == "too_weak"
    assert r_weak.max_panels is not None and 0 < r_weak.max_panels < 20
    assert r_weak.headline.startswith("Không nên lắp 20 tấm:")
    assert f"Tối đa {r_weak.max_panels} tấm." in r_weak.headline

    req_feet = example(20, purlin_span_m=1.0, purlin_height_mm=150, purlin_width_mm=60,
                       purlin_thickness_mm=2.5, sag_rods=True)
    req_feet.config.roof_tilt_deg = 0
    req_feet.config.roof_elevation_m = 30
    req_feet.config.mounting = "tilted_rack"
    req_feet.survey.foot_capacity_kn = 0.5
    r_feet = screen_strength(req_feet)
    assert r_feet.verdict == "too_weak"
    assert r_feet.utilisation.feet_pullout.now_ratio == 0
    assert r_feet.headline.startswith("Không nên lắp 20 tấm:")
    assert "0%" not in r_feet.headline and "0,0%" not in r_feet.headline
    assert "trước lắp" not in r_feet.headline.lower()

    r_stop = screen_strength(example(cracked_weld=True))
    assert r_stop.verdict == "needs_measure"
    assert r_stop.headline.startswith("Dừng lắp:")
    assert "hư hỏng" in r_stop.headline.lower() and "kiểm tra tại chỗ" in r_stop.headline.lower()

    for res in (r_need, r_ok, r_weak, r_feet, r_stop):
        assert "–" not in res.headline and "—" not in res.headline
        assert ",0%" not in res.headline and ".0%" not in res.headline
        assert not any(word in res.headline.lower() for word in ("an toàn", "đảm bảo", "100%"))
