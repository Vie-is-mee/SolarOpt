"""Offline evaluation. Run from backend with python -m scripts.neu_ma.score --baselines."""
from __future__ import annotations

import argparse
import hashlib
import json
from functools import lru_cache
from itertools import combinations, product
from pathlib import Path
from time import perf_counter

from app.services.advisor.scenarios import ScenarioBook
from app.services.whatif import baselines, engine
from app.services.whatif.models import MAX_PICKS, NEEDS_OBSTACLE, Change, Idea, Outcome, Pick, Tested
from .cases import CASES, Case, Truth

RESULTS = Path(__file__).resolve().parent / "results"
CACHE = RESULTS / "cache"


@lru_cache(maxsize=1)
def _version():
    # Invalidate numerical results when the simulator, schemas or evaluation changes.
    root = Path(engine.__file__).resolve().parents[2]
    digest = hashlib.sha256()
    for path in [Path(__file__), root / "schemas.py", *sorted((root / "services").rglob("*.py"))]:
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def _key(c):
    return ("object", c.obstacle_id) if c.kind in NEEDS_OBSTACLE else ("setting", c.kind)


def _idea(changes):
    return Idea(id="N0", title="Tính gộp", evidence="Kiểm tra số liệu", changes=changes)


class Measurements:
    """Persist raw outcomes. Neither text nor estimates nor truth affect an engine call."""

    def __init__(self, case):
        self.req = case.dossier.request
        key = hashlib.sha256((_version() + self.req.model_dump_json()).encode()).hexdigest()
        self.folder = CACHE / key
        self.base = self._cached("base", Outcome, lambda: engine.best_outcome(self.req))

    def _cached(self, key, model, compute):
        file = self.folder / (key + ".json")
        if file.exists():
            try:
                return model.model_validate_json(file.read_bytes())
            except ValueError:
                pass  # Rebuild an incomplete or incompatible file.
        result = compute()
        if isinstance(result, Outcome) or result.status in ("ok", "no_gain"):
            _save(file, result.model_dump(mode="json"))
        return result

    def measure(self, changes):
        serialized = sorted(c.model_dump_json(exclude_none=True) for c in changes)
        key = hashlib.sha256(json.dumps(serialized).encode()).hexdigest()

        def compute():
            groups = [_idea(changes[i:i+3]) for i in range(0, len(changes), 3)]
            result = engine.combine(self.req, groups, self.base)
            if result is None:
                raise ValueError("Xung đột thay đổi trong phép tính gộp.")
            return result

        return self._cached(key, Tested, compute)

    def test(self, idea):
        result = self.measure(idea.changes)
        return result.model_copy(update=dict(idea_id=idea.id,
            net_low_vnd=result.delta_npv_vnd - idea.cost_high_vnd,
            net_high_vnd=result.delta_npv_vnd - idea.cost_low_vnd))


def _options(req, fact: Truth):
    # Load shift is monotone, pruning quotes specify one physical cut. A budget
    # changes layouts only on crossing the all-in cost of a whole panel count.
    change = fact.change()
    if fact.kind == "lower_obstacle" and fact.min_height_m != fact.max_height_m:
        raise ValueError("Cần chỉ rõ từng cao độ cắt được báo giá để duyệt hết lựa chọn.")
    if fact.kind != "budget":
        return [change]
    book = ScenarioBook(req)
    costs = {fact.max_budget_vnd, fact.min_budget_vnd}
    # Bound by the full rectangle, including areas released by other changes.
    area = req.config.roof_width_m * req.config.roof_height_m
    limit = int(2 * area / (req.panel.width_m * req.panel.height_m)) + 1
    for n in range(1, limit + 1):
        cost = book.investment(n * (req.panel.power_w / 1000))
        if fact.min_budget_vnd <= cost <= fact.max_budget_vnd:
            costs.add(cost)
    return [change.model_copy(update={"budget_vnd": cost}) for cost in sorted(costs)]


def _best(case, measurements):
    options = [(f, _options(measurements.req, f)) for f in case.truth if f.feasible]
    best = 0.
    for size in range(1, MAX_PICKS + 1):
        for group in combinations(options, size):
            cost = sum(f.cost_vnd for f, _ in group)
            for changes in product(*(values for _, values in group)):
                if len({_key(c) for c in changes}) != size:
                    continue
                result = measurements.measure(list(changes))
                if result.status not in ("ok", "no_gain"):
                    raise RuntimeError(f"{case.name} / {changes} / {result.reason}")
                best = max(best, result.delta_npv_vnd - cost)
    return best


def score(case: Case, ideas: list[Idea], picks: list[Pick]) -> dict:
    measurements = Measurements(case)
    truth = {(f.kind, f.obstacle_id): f for f in case.truth}
    by_id = {i.id: i for i in ideas}
    selected = picks[:MAX_PICKS]
    valid, cost, accepted, used = 0, 0, [], set()
    for pick in selected:
        idea = by_id.get(pick.idea_id)
        if not idea:
            continue
        keys = {_key(c) for c in idea.changes}
        if used & keys or len(keys) != len(idea.changes):
            continue
        facts = [truth.get((c.kind, c.obstacle_id)) for c in idea.changes]
        if not all(f and f.accepts(c) for f, c in zip(facts, idea.changes)):
            continue
        valid += 1
        used.update(keys)
        accepted.extend(idea.changes)
        cost += sum(f.cost_vnd for f in facts)
    value = 0.
    if accepted:
        combined = measurements.measure(accepted)
        if combined.status not in ("ok", "no_gain"):
            raise RuntimeError(f"{case.name} / {combined.reason}")
        value = combined.delta_npv_vnd - cost
    best = _best(case, measurements)
    return dict(picks=len(selected), valid=valid, invalid=len(selected)-valid,
                value_vnd=round(value), best_possible_vnd=round(best),
                share_of_best=value / best if best else None)


def verify(case: Case):
    """Fail loudly on an infeasible quote, a non-paying intervention or a malformed survey."""
    d = case.dossier
    if not 150 <= len(d.field_notes.split()) <= 400 or not 3 <= len(d.request.obstacles) <= 9:
        raise ValueError(case.name)
    if len({(f.kind, f.obstacle_id) for f in case.truth}) != len(case.truth):
        raise ValueError(f"{case.name} có sự thật trùng khóa.")
    possible = [f for f in case.truth if f.feasible]
    if not 2 <= len(possible) <= 4 or len(case.truth) - len(possible) < 2:
        raise ValueError(case.name)
    measures = Measurements(case)
    for fact in possible:
        change = fact.change()
        result = measures.measure([change])
        if not fact.accepts(change) or result.status != "ok" or result.delta_npv_vnd <= fact.cost_vnd:
            raise ValueError(f"{case.name} / {change} / {result.delta_npv_vnd} / {result.reason}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baselines", action="store_true")
    args = parser.parse_args()
    if not args.baselines:
        parser.error("Chọn --baselines")
    start = perf_counter()
    rows = []
    print("Công trình                    Bộ chọn    Chọn Đúng Sai   Giá trị (đ)   Tốt nhất (đ)   Tỷ lệ")
    for case in CASES[1:]:
        verify(case)
        measurements = Measurements(case)
        for propose in (baselines.ablation, baselines.rules):
            ideas = propose(case.dossier)
            tested = [measurements.test(i) for i in ideas]
            for t in tested:
                if t.status in ("rejected", "not_run"):
                    print(case.name, t.idea_id, t.reason, flush=True)
            picks = baselines.pick(ideas, tested)
            r = score(case, ideas, picks)
            rows.append(dict(case=case.name, baseline=propose.__name__,
                             picked_ids=[p.idea_id for p in picks], **r))
            share = f"{r['share_of_best']:.1%}" if r["share_of_best"] is not None else "—"
            print(f"{case.name:29} {propose.__name__:10} {r['picks']:3} {r['valid']:4} {r['invalid']:3} "
                  f"{r['value_vnd']:14,} {r['best_possible_vnd']:14,} {share:>8}", flush=True)
    _save(RESULTS / "baselines.json", rows)
    print(f"{len(rows)} kết quả trong {perf_counter()-start:.1f} giây.")


if __name__ == "__main__":
    main()
