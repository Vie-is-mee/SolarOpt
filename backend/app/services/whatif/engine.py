"""Counterfactuals on a copy of the measured project. No model or external data."""
from __future__ import annotations

from contextlib import nullcontext
from functools import lru_cache
from math import hypot, inf
from time import monotonic

from shapely.geometry.polygon import orient

from app.schemas import DesignRequest
from app.services.advisor.models import AdvisorRequest
from app.services.advisor.scenarios import ScenarioBook, cash_flow, consumption
from app.services.geometry import obstacle_polygon, roof_polygon
from app.services.optimizer import generate_design
from app.services.selfuse import daytime_share
from .models import MAX_PICKS, NEEDS_OBSTACLE, Change, Idea, Outcome, Tested


def _zero():
    return Outcome(panel_count=0, peak_power_kwp=0, annual_energy_kwh=0, shading_loss_pct=0,
                   investment_vnd=0, annual_saving_vnd=0, payback_years=None, npv_vnd=0)


@lru_cache(maxsize=256)
def _layout(serialized: str):
    # No bills, tariff or finance in this key. Retain only metrics and 288 hourly values.
    result = generate_design(DesignRequest.model_validate_json(serialized))
    return result.metrics, result.month_hour_kwh


def _payback(endpoints, weight, kwp, energy, investment):
    """Interpolate cumulative cash when one endpoint never pays back on its own."""
    previous = -investment
    for year in range(1, endpoints[0][0].finance.years + 1):
        cumulative = 0.
        for fraction, (req, hourly) in zip((1-weight, weight), endpoints):
            # A zero-discount prefix of the existing cash flow gives cumulative cash.
            finance = req.finance.model_copy(update={"years": year, "discount_pct": 0})
            at = req.model_copy(update={"finance": finance})
            cumulative += fraction * cash_flow(at, consumption(at), kwp, energy, investment, hourly)[3]
        if cumulative >= 0:
            return year - 1 - previous / (cumulative - previous)
        previous = cumulative
    return None


def _price(book, metrics, profile):
    """Interpolate the same layout at adjacent load profiles, including the two
    daytime-demand limits. The bill and total kWh stay fixed at every knot."""
    req, cons = book.req, book.cons
    kwp, energy = metrics.peak_power_kwp, metrics.annual_energy_kwh
    investment = book.investment(kwp)
    if not cons.annual_kwh:
        return cash_flow(req, cons, kwp, energy, investment, profile)
    names = ("shop",) if req.customer.tariff == "business" else ("away_day", "home_day")
    knots = [0., *map(daytime_share, names), 100.]
    previous = None
    for pct in knots:
        customer = req.customer.model_copy(update={"daytime_share_pct": pct})
        at = req.model_copy(update={"customer": customer})
        # cash_flow falls back to the aggregate demand cap at the two extremes.
        endpoint = (at, profile if 0 < pct < 100 else None)
        current = cash_flow(at, consumption(at), kwp, energy, investment, endpoint[1])
        if previous is not None:
            # A lower-valued knot (e.g. unusually high export tariff) gives no
            # additional benefit. Keep the preceding attainable value.
            if current[3] < previous[3]:
                current, endpoint = previous, prior_endpoint
            if cons.daytime_share_pct <= pct:
                t = (cons.daytime_share_pct - left) / (pct - left)
                if t == 1:
                    return current
                saving, used, payback, npv = (a + (b - a) * t if a is not None and b is not None else None
                                              for a, b in zip(previous, current))
                if payback is None and npv > 0:
                    payback = _payback((prior_endpoint, endpoint), t, kwp, energy, investment)
                return saving, used, payback, npv
        previous, left, prior_endpoint = current, pct, endpoint
    return previous


def _check(deadline):
    if monotonic() >= deadline:
        raise TimeoutError


def best_outcome(req: AdvisorRequest, base_req=None, *, _deadline=inf) -> Outcome:
    """Compare actual max-energy layouts under all-in caps, including doing nothing."""
    book = ScenarioBook(req)
    unit = req.panel.power_w / 1000
    cap = req.customer.budget_vnd or inf
    affordable = next(n for n in range(book.area_bound, -1, -1)
                      if book.investment(n * unit) <= cap + 1e-6)
    best = _zero()
    if not affordable:
        return best
    # Area is only an upper bound. Sample fractions of the actual first layout.
    counts = [affordable]
    seen = set()
    for count in counts:
        if count in seen or not count:
            continue
        seen.add(count)
        _check(_deadline)
        config = req.config.model_copy(update={"budget_vnd": count * req.panel.price_vnd,
                                               "target_energy_kwh_year": None, "geometry_confirmed": True})
        design = DesignRequest(config=config, panel=req.panel, obstacles=req.obstacles, objective="max_energy")
        m, profile = _layout(design.model_dump_json())
        if count == affordable and m.panel_count:
            counts.extend(max(1, round(m.panel_count * f)) for f in (.35, .6, .8))
            if base_req and base_req.customer.budget_vnd and base_req.customer.budget_vnd < cap:
                counts.append(next(n for n in range(affordable, -1, -1)
                                   if book.investment(n * unit) <= base_req.customer.budget_vnd + 1e-6))
        investment = book.investment(m.peak_power_kwp)
        if not m.panel_count or investment > cap + 1e-6:
            continue
        saving, _, payback, npv = _price(book, m, profile)
        if npv > best.npv_vnd:
            best = Outcome(panel_count=m.panel_count, peak_power_kwp=m.peak_power_kwp,
                           annual_energy_kwh=m.annual_energy_kwh, shading_loss_pct=m.average_shading_loss_pct,
                           investment_vnd=investment, annual_saving_vnd=saving,
                           payback_years=payback, npv_vnd=npv)
    return best


def _anchors(poly, footprint, obj):
    """Translate each edge inward by the support distance of the actual rotated
    footprint. Intersect consecutive lines for corners, also try edge centres."""
    points = [(x - obj.x, y - obj.y) for x, y in footprint.exterior.coords]
    cx, cy = footprint.centroid.x - obj.x, footprint.centroid.y - obj.y
    ring = list(orient(poly, sign=1).exterior.coords)
    lines = []
    for (x, y), (u, v) in zip(ring, ring[1:]):
        length = hypot(u - x, v - y)
        if not length:
            continue
        a, b = (y - v) / length, (u - x) / length
        c = a*x + b*y - min(a*i + b*j for i, j in points) + 1e-7
        lines.append((a, b, c))
        mx, my = (x+u)/2 - cx, (y+v)/2 - cy
        d = c - a*mx - b*my
        yield mx + d*a, my + d*b
    for i, (a, b, c) in enumerate(lines):
        p, q, r = lines[i-1]
        det = a*q - b*p
        if abs(det) > 1e-10:
            yield (c*q - b*r)/det, (a*r - c*p)/det


def _positions(req, obj):
    roof = roof_polygon(req.config)
    others = [obstacle_polygon(o) for o in req.obstacles if o.id != obj.id]
    footprint = obstacle_polygon(obj)
    parts = [roof] if roof.geom_type == "Polygon" else roof.geoms
    seen = set()
    for part in parts:
        if part.is_empty:
            continue
        left, bottom, right, top = part.bounds
        x0, y0, x1, y1 = footprint.bounds
        # Also sample the interior if all perimeter sites are blocked.
        anchors = list(_anchors(part, footprint, obj))
        for fallback in (False, True):
            if fallback:
                if seen:
                    break
                anchors = [(obj.x+left-x0+i*(right-left-x1+x0)/8,
                            obj.y+bottom-y0+j*(top-bottom-y1+y0)/8)
                           for i in range(9) for j in range(9)]
            for x, y in anchors:
                key = round(x, 6), round(y, 6)
                if key in seen or hypot(x-obj.x, y-obj.y) <= .3:
                    continue
                moved = obj.model_copy(update={"x": x, "y": y})
                shape = obstacle_polygon(moved)
                if part.covers(shape) and all(not shape.intersects(other) or shape.touches(other) for other in others):
                    seen.add(key)
                    yield moved


def _key(change):
    return ("object", change.obstacle_id) if change.kind in NEEDS_OBSTACLE else ("setting", change.kind)


def _apply(req, changes):
    state = req.model_copy(deep=True)
    moves = []
    if len({_key(c) for c in changes}) != len(changes):
        raise ValueError("Nhiều thay đổi cùng vật hoặc cùng tham số.")
    for c in changes:
        if c.kind == "budget":
            state.customer.budget_vnd = c.budget_vnd
        elif c.kind == "mounting":
            state.config.mounting = c.mounting
        elif c.kind == "load_shift":
            cons = consumption(state)
            if not cons.annual_kwh:
                raise ValueError("Thiếu hóa đơn hoặc số kWh để xác định điện ban đêm.")
            night = cons.annual_kwh - cons.daytime_kwh_year
            if c.shift_kwh_year > night + 1e-8:
                raise ValueError(f"Chỉ có {night:g} kWh/năm dùng ban đêm.")
            state.customer.daytime_share_pct = min(100., 100*(cons.daytime_kwh_year+c.shift_kwh_year)/cons.annual_kwh)
        else:
            matches = [o for o in state.obstacles if o.id == c.obstacle_id]
            if len(matches) != 1:
                raise ValueError(f"Không xác định được duy nhất vật {c.obstacle_id}.")
            obj = matches[0]
            if c.kind != "lower_obstacle" and obj.scope != "roof":
                raise ValueError(f"{obj.label} không nằm trên mái.")
            if c.kind == "remove_obstacle":
                state.obstacles.remove(obj)
            elif c.kind == "lower_obstacle":
                if c.new_height_m >= obj.height_m:
                    raise ValueError(f"Chiều cao mới phải thấp hơn {obj.height_m:g} m.")
                obj.height_m = c.new_height_m
                obj.clear_height_m = min(obj.clear_height_m, obj.height_m)
                if obj.base_elevation_m is not None:
                    obj.base_elevation_m = min(obj.base_elevation_m, obj.height_m)
            elif c.kind == "panels_on_top":
                if not obj.height_m:
                    raise ValueError("Vật cao 0 m không có nóc riêng.")
                obj.top_installable = True
            else:
                moves.append(obj)
    return state, moves


def _evaluate(req, changes, deadline):
    state, moves = _apply(req, changes)
    moved_to = {}
    outcome = None
    # Coordinate search avoids a Cartesian product when several objects move.
    for obj in sorted(moves, key=lambda o: o.id):
        best = None
        for candidate in _positions(state, obj):
            _check(deadline)
            trial = state.model_copy(update={"obstacles": [candidate if o.id == obj.id else o for o in state.obstacles]})
            value = best_outcome(trial, req, _deadline=deadline)
            if best is None or value.npv_vnd > best.npv_vnd:
                best, position = value, (candidate.x, candidate.y)
        if best is None:
            raise ValueError(f"Không tìm được chỗ trống trên mái cách vị trí cũ của {obj.label} hơn 0,3 m.")
        obj.x, obj.y = moved_to[obj.id] = position
        outcome = best
    if outcome is None:
        outcome = best_outcome(state, req, _deadline=deadline)
    _check(deadline)
    return outcome, moved_to


def _test(req, base, identifier, changes, low, high, deadline, memo):
    try:
        changes = [Change.model_validate(c.model_dump()) for c in changes]
        key = tuple(sorted(c.model_dump_json(exclude_none=True) for c in changes))
        if key not in memo:
            _check(deadline)
            try:
                memo[key] = _evaluate(req, changes, deadline)
            except ValueError as exc:
                memo[key] = exc
        if isinstance(memo[key], Exception):
            raise memo[key]
        outcome, moved = memo[key]
        delta = outcome.npv_vnd - base.npv_vnd
        return Tested(idea_id=identifier, status="ok" if delta > 0 else "no_gain",
                      outcome=outcome, moved_to=moved, delta_panels=outcome.panel_count-base.panel_count,
                      delta_energy_kwh=outcome.annual_energy_kwh-base.annual_energy_kwh,
                      delta_saving_vnd=outcome.annual_saving_vnd-base.annual_saving_vnd,
                      delta_npv_vnd=delta, net_low_vnd=delta-high, net_high_vnd=delta-low)
    except TimeoutError:
        return Tested(idea_id=identifier, status="not_run", reason="Đã hết thời gian tính thử.")
    except Exception as exc:
        return Tested(idea_id=identifier, status="rejected", reason=f"Không tính được ý này. {exc}")


def run_ideas(
    req: AdvisorRequest,
    ideas: list[Idea],
    *,
    time_budget_s: float = 150,
    around=None,
    on_progress=None,
) -> tuple[Outcome, list[Tested]]:
    wrap = around or nullcontext
    remaining = float(time_budget_s)
    # Count only active compute time inside around(), excluding any time spent waiting for a slot.
    with wrap():
        t0 = monotonic()
        base = best_outcome(req)
        remaining = max(0.0, remaining - (monotonic() - t0))
    memo = {}
    total = len(ideas)
    results: list[Tested] = []
    for idx, idea in enumerate(ideas, 1):
        with wrap():
            t0 = monotonic()
            deadline = t0 + remaining if remaining > 0 else -inf
            res = _test(req, base, idea.id, idea.changes, idea.cost_low_vnd, idea.cost_high_vnd, deadline, memo)
            remaining = max(0.0, remaining - (monotonic() - t0))
        results.append(res)
        if on_progress is not None:
            on_progress(idx, total)
    return base, results


def combine(req: AdvisorRequest, ideas: list[Idea], base: Outcome) -> Tested | None:
    changes = [c for idea in ideas for c in idea.changes]
    if not 1 <= len(ideas) <= MAX_PICKS or len({_key(c) for c in changes}) != len(changes):
        return None
    return _test(req, base, "GOP", changes, sum(i.cost_low_vnd for i in ideas),
                 sum(i.cost_high_vnd for i in ideas), inf, {})
