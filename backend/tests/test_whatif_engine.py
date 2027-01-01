from itertools import combinations
from math import hypot

import pytest

from app.services.advisor.scenarios import consumption
from app.services.geometry import obstacle_polygon, roof_polygon
from app.services.selfuse import daytime_share
from app.services.whatif import baselines, engine
from app.services.whatif.models import Change, Idea, Pick, Tested as Result
from scripts.neu_ma.cases import CASES
from scripts.neu_ma import score as benchmark


def idea(n, *changes, low=0, high=0):
    return Idea(id=f"N{n}", title="Thử thay đổi", evidence="Kiểm tra tại chỗ",
                cost_low_vnd=low, cost_high_vnd=high, changes=list(changes))


def chosen(*ideas):
    return [Pick(idea_id=i.id, pitch=i.title) for i in ideas]


def request_for(index):
    return CASES[index].dossier.request.model_copy(deep=True)


def test_whatif_uses_actual_array_power_at_the_price_break():
    req = request_for(0)
    req.obstacles = []
    req.config = req.config.model_copy(update={"roof_width_m": 10, "roof_height_m": 8, "layout_angle_deg": 0})
    req.panel.power_w = 500.04
    req.customer = req.customer.model_copy(update={
        "monthly_kwh": 1200, "tariff": "residential", "daytime_share_pct": 70,
        "capex_million_per_kwp": None, "budget_vnd": 61_000_000,
    })
    result = engine.best_outcome(req)
    # The displayed 5.000 kWp rounds down from 5.0004. It qualifies for the >5 kWp tier.
    assert result.panel_count == 10
    assert result.investment_vnd == pytest.approx(60_004_800)


def test_zero_is_an_option_and_no_payback():
    req = request_for(0)
    req.customer.budget_vnd = 1
    base, results = engine.run_ideas(req, [idea(1, Change(kind="remove_obstacle", obstacle_id="b1"))])
    assert base.payback_years is None
    assert not any(base.model_dump(exclude={"payback_years"}).values())
    assert results[0].status == "no_gain"
    req.customer.budget_vnd = 100e6
    req.customer.capex_million_per_kwp = 150
    assert engine.best_outcome(req) == base


def test_errors_order_dedup_costs_and_deadline(monkeypatch):
    req = request_for(0)
    before = req.model_dump()
    remove = Change(kind="remove_obstacle", obstacle_id="c1")
    calls = []
    original = engine._evaluate

    def count(*args):
        calls.append(args[1])
        return original(*args)

    monkeypatch.setattr(engine, "_evaluate", count)
    ideas = [idea(1, Change(kind="move_obstacle", obstacle_id="missing")),
             idea(2, remove, low=100, high=200),
             idea(3, Change(kind="lower_obstacle", obstacle_id="b1", new_height_m=2)),
             idea(4, remove, high=300)]
    base, tested = engine.run_ideas(req, ideas)
    assert [t.idea_id for t in tested] == [i.id for i in ideas]
    assert [t.status for t in tested] == ["rejected", "ok", "rejected", "ok"]
    assert tested[0].reason and "thấp hơn" in tested[2].reason
    assert calls.count([remove]) == 1
    a, b = tested[1], tested[3]
    assert a.outcome == b.outcome
    assert a.delta_panels == a.outcome.panel_count - base.panel_count
    assert a.delta_energy_kwh == a.outcome.annual_energy_kwh - base.annual_energy_kwh
    assert a.delta_saving_vnd == a.outcome.annual_saving_vnd - base.annual_saving_vnd
    assert a.delta_npv_vnd == a.outcome.npv_vnd - base.npv_vnd
    assert a.net_low_vnd == a.delta_npv_vnd - 200
    assert a.net_high_vnd == a.delta_npv_vnd - 100
    assert b.net_low_vnd == a.delta_npv_vnd - 300
    assert all(t.status == "not_run" for t in engine.run_ideas(req, ideas, time_budget_s=0)[1])
    assert req.model_dump() == before


@pytest.mark.parametrize("business", [False, True])
def test_load_is_conserved_and_interpolated_on_same_curve(business):
    req = request_for(0)
    if business:
        req.customer.tariff = "business"
        req.customer.business_price_vnd_kwh = 3000
    req.customer.daytime_share_pct = 20
    before = req.model_dump()
    cons = consumption(req)
    night = cons.annual_kwh - cons.daytime_kwh_year
    knots = [daytime_share(p) for p in ("away_day", "home_day", "shop")]
    shares = sorted([21, 22, 30, 33, 34, 38, 42, 55, 65, 90, 100, *knots])
    changes = [Change(kind="load_shift", shift_kwh_year=cons.annual_kwh*(s-20)/100) for s in shares]
    changes.append(Change(kind="load_shift", shift_kwh_year=night+1))
    base, tested = engine.run_ideas(req, [idea(i, c) for i, c in enumerate(changes)])
    assert base == engine.run_ideas(req, [])[0] == engine.best_outcome(req)
    assert base.npv_vnd > 0 and 0 < base.payback_years <= req.finance.years
    assert tested[-1].status == "rejected" and "ban đêm" in tested[-1].reason
    values = [base.npv_vnd]
    for c, r in zip(changes[:-1], tested[:-1]):
        state, _ = engine._apply(req, [c])
        after = consumption(state)
        assert after.annual_kwh == cons.annual_kwh
        assert after.daytime_kwh_year == pytest.approx(cons.daytime_kwh_year+c.shift_kwh_year)
        assert state.customer.monthly_bill_vnd == req.customer.monthly_bill_vnd
        assert r.outcome == engine.best_outcome(state)
        assert 0 < r.outcome.payback_years <= req.finance.years
        values.append(r.outcome.npv_vnd)
    assert values == sorted(values)
    assert values[0] < values[1] < values[2]
    assert req.model_dump() == before


def test_polygon_move_checks_real_footprint_and_opening():
    req = request_for(2)
    obj = req.obstacles[0]
    obj.shape, obj.rotation_deg = "rect", 19
    before = req.model_dump()
    roof = roof_polygon(req.config)
    assert len(roof.interiors) == 1
    candidates = list(engine._positions(req, obj))
    assert len(candidates) >= 4
    for moved in candidates:
        assert hypot(moved.x-obj.x, moved.y-obj.y) > .3
        assert moved.model_dump(exclude={"x", "y"}) == obj.model_dump(exclude={"x", "y"})
        shape = obstacle_polygon(moved)
        assert roof.covers(shape)
        assert all(shape.intersection(obstacle_polygon(o)).area == 0 for o in req.obstacles[1:])
    _, (r,) = engine.run_ideas(req, [idea(1, Change(kind="move_obstacle", obstacle_id=obj.id))])
    assert r.moved_to[obj.id] in [(p.x, p.y) for p in candidates]
    assert r.outcome.npv_vnd == max(engine.best_outcome(
        req.model_copy(update={"obstacles": [p, *req.obstacles[1:]]})).npv_vnd for p in candidates)
    assert req.model_dump() == before


def test_eight_sites_and_no_available_space():
    req = request_for(0)
    req.obstacles = [req.obstacles[1]]
    obj = req.obstacles[0]
    assert len(list(engine._positions(req, obj))) == 8
    obj.x = obj.y = 0
    obj.width_m, obj.depth_m = req.config.roof_width_m, req.config.roof_height_m
    _, (r,) = engine.run_ideas(req, [idea(1, Change(kind="move_obstacle", obstacle_id=obj.id))])
    assert r.status == "rejected" and "chỗ trống" in r.reason


def test_budget_lower_scope_and_combination():
    req = request_for(2)
    before = req.model_dump()
    cut, budget = [idea(i, f.change()) for i, f in enumerate(CASES[2].truth[:2])]
    bad = [idea(i+2, Change(kind=k, obstacle_id="x"))
           for i, k in enumerate(("remove_obstacle", "move_obstacle", "panels_on_top"))]
    base, results = engine.run_ideas(req, [cut, budget, *bad])
    assert all(t.status == "rejected" and "trên mái" in t.reason for t in results[2:])
    assert results[0].delta_npv_vnd > 0
    assert req.customer.budget_vnd < results[1].outcome.investment_vnd <= budget.changes[0].budget_vnd
    result = engine.combine(req, [cut, budget], base)
    assert result.idea_id == "GOP" and result.status == "ok"
    assert result.outcome == engine.run_ideas(req, [idea(7, *cut.changes, *budget.changes)])[1][0].outcome
    assert engine.combine(req, [cut, bad[0]], base) is None
    assert engine.combine(req, [budget, idea(9, Change(kind="budget", budget_vnd=99e6))], base) is None
    assert engine.combine(req, [cut, budget, *bad], base) is None
    assert req.model_dump() == before
    req.obstacles[2].base_elevation_m = 5
    state, _ = engine._apply(req, [Change(kind="lower_obstacle", obstacle_id="x", new_height_m=3)])
    tree = state.obstacles[2]
    assert tree.clear_height_m == tree.base_elevation_m == tree.height_m == 3


@pytest.mark.parametrize("index,fact", [(4, 1), (5, 0)])
def test_top_and_mounting_change_actual_layout(index, fact):
    req = request_for(index)
    before = req.model_dump()
    change = CASES[index].truth[fact].change()
    state, _ = engine._apply(req, [change])
    assert state.config.fire_code == req.config.fire_code
    assert state.config.obstacle_clearance_m == req.config.obstacle_clearance_m
    assert state.config.setback_m == req.config.setback_m
    if index == 4:
        assert state.obstacles[1].top_installable and state.config.fire_code
    else:
        assert state.config.mounting == "flush" != req.config.mounting
    _, (tested,) = engine.run_ideas(req, [idea(1, change)])
    assert tested.delta_panels > 0 and tested.status == "ok"
    assert req.model_dump() == before


def test_score_mixed_idea_real_cost_combination_and_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmark, "CACHE", tmp_path)
    case = CASES[0]
    benchmark.verify(case)
    remove, shift = [f.change() for f in case.truth[:2]]
    good = idea(1, remove, high=999e6)
    partial = idea(2, shift, Change(kind="move_obstacle", obstacle_id="b1"))
    excess = idea(3, Change(kind="load_shift", shift_kwh_year=521))
    proposals = [good, partial, excess]
    result = benchmark.score(case, proposals, chosen(*proposals))
    assert (result["picks"], result["valid"], result["invalid"]) == (3, 1, 2)
    _, (r,) = engine.run_ideas(case.dossier.request, [good])
    assert result["value_vnd"] == round(r.delta_npv_vnd - case.truth[0].cost_vnd)
    assert result["best_possible_vnd"] >= result["value_vnd"] > 0
    assert benchmark.score(case, proposals, chosen(partial))["value_vnd"] == 0
    smaller = idea(4, Change(kind="load_shift", shift_kwh_year=100))
    pair = [good, smaller]
    joined = engine.combine(case.dossier.request, pair, engine.best_outcome(case.dossier.request))
    assert benchmark.score(case, pair, chosen(*pair))["value_vnd"] == round(joined.delta_npv_vnd-300_000)
    monkeypatch.setattr(engine, "combine", lambda *a: pytest.fail("Cache miss"))
    assert benchmark.score(case, proposals, chosen(*proposals)) == result


def test_baselines_rank_non_overlapping_gains():
    case = CASES[2]
    assert {i.changes[0].obstacle_id for i in baselines.ablation(case.dossier)} == {"a", "k"}
    assert any(i.changes[0].kind == "lower_obstacle" for i in baselines.rules(case.dossier))
    ideas = [idea(i, Change(kind="remove_obstacle", obstacle_id=k)) for i, k in enumerate("aabced")]
    rows = [Result(idea_id=i.id, status="ok", net_low_vnd=v) for i, v in zip(ideas, [6, 9, 0, 2, 4, 7])]
    assert [p.idea_id for p in baselines.pick(ideas, rows)] == ["N1", "N5", "N4"]


def test_surveys_and_limits():
    assert len(CASES) == 7
    for case in CASES:
        req = case.dossier.request
        assert req.customer.budget_vnd and req.customer.monthly_bill_vnd
        assert 150 <= len(case.dossier.field_notes.split()) <= 400
        assert 3 <= len(req.obstacles) <= 9
        roof = roof_polygon(req.config)
        shapes = [obstacle_polygon(o) for o in req.obstacles]
        assert all(roof.covers(s) for s, o in zip(shapes, req.obstacles) if o.scope == "roof")
        assert all(a.intersection(b).area == 0 for a, b in combinations(shapes, 2))
        assert 2 <= sum(f.feasible for f in case.truth) <= 4
        assert sum(not f.feasible for f in case.truth) >= 2
        for f in case.truth:
            if not f.feasible:
                continue
            change = f.change()
            assert f.accepts(change)
            if f.kind == "lower_obstacle":
                assert not f.accepts(change.model_copy(update={"new_height_m": f.min_height_m-.1}))
            if f.kind == "budget":
                assert not f.accepts(change.model_copy(update={"budget_vnd": f.max_budget_vnd+1}))
                assert not f.accepts(change.model_copy(update={"budget_vnd": req.customer.budget_vnd}))
            if f.kind == "mounting":
                assert not f.accepts(change.model_copy(update={"mounting": req.config.mounting}))


def test_shift_requires_bill_and_cannot_exceed_night():
    req = request_for(0)
    change = Change(kind="load_shift", shift_kwh_year=1)
    req.customer.daytime_share_pct = 100
    with pytest.raises(ValueError, match="ban đêm"):
        engine._apply(req, [change])
    req.customer.monthly_kwh = req.customer.monthly_bill_vnd = None
    with pytest.raises(ValueError, match="hóa đơn"):
        engine._apply(req, [change])
