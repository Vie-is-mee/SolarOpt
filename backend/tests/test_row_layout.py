"""Rows: straight, complete, within the energy allowance, and never outside the positions already checked."""
from types import SimpleNamespace

import numpy as np
import pytest

from app.services.row_layout import MAX_LOSS, arrange_rows, corners


def grid(rows, cols, energy=lambda r, c: 700., missing=(), face='A'):
    return [SimpleNamespace(id=f'{face}-r{r}c{c}', face_id=face, annual_energy_kwh=energy(r, c))
            for r in range(rows) for c in range(cols) if (r, c) not in missing]


def request(**k):
    return SimpleNamespace(previous_panels=k.pop('previous', []), objective=k.pop('objective', 'max_energy'),
                           config=SimpleNamespace(target_energy_kwh_year=k.pop('target', None)))


def shape(panels):
    at = [tuple(int(x) for x in p.id.split('-r')[1].split('c')) for p in panels]
    m = np.zeros((max(r for r, _ in at) + 1, max(c for _, c in at) + 1), bool)
    for a in at:
        m[a] = True
    return m


def best(candidates, n):
    return sorted(candidates, key=lambda p: -p.annual_energy_kwh)[:n]


def test_scattered_choice_becomes_full_rows():
    noise = np.random.default_rng(1).uniform(0, 1.5, (8, 6))
    c = grid(8, 6, lambda r, k: 700 + noise[r, k])
    chosen = best(c, 24)
    panels, loss = arrange_rows(request(), c, chosen)
    assert len(panels) == len({p.id for p in panels}) == 24
    assert corners(shape(panels)) == 4 < corners(shape(chosen))
    assert 0 <= loss <= MAX_LOSS


def test_only_checked_positions_are_used():
    c = grid(8, 6, missing={(2, 2), (2, 3), (3, 2), (3, 3)})
    panels, _ = arrange_rows(request(), c, best(c, 25))
    assert len(panels) == 25 and {p.id for p in panels} <= {p.id for p in c}


def test_a_shaded_side_keeps_the_sunny_choice():
    c = grid(6, 6, lambda r, k: 700. if (r + k) % 2 else 500.)
    chosen = best(c, 18)
    panels, loss = arrange_rows(request(), c, chosen)
    assert panels is chosen and loss == 0


@pytest.mark.parametrize('n', [3, 48])
def test_few_panels_or_a_full_roof_stay_as_they_are(n):
    c = grid(8, 6)
    chosen = best(c, n)
    assert arrange_rows(request(), c, chosen)[0] is chosen


def test_a_repaired_layout_is_not_reshuffled():
    c = grid(8, 6)
    chosen = best(c, 20)
    assert arrange_rows(request(previous=[object()]), c, chosen)[0] is chosen


def test_min_cost_still_reaches_the_energy_target():
    noise = np.random.default_rng(2).uniform(0, 5, (8, 6))
    c = grid(8, 6, lambda r, k: 700 + noise[r, k])
    chosen = best(c, 20)
    target = sum(p.annual_energy_kwh for p in chosen) - .01
    panels, _ = arrange_rows(request(objective='min_cost', target=target), c, chosen)
    assert sum(p.annual_energy_kwh for p in panels) >= target


def test_the_sunnier_face_is_filled_first():
    c = grid(3, 6, lambda r, k: 720., face='S') + grid(3, 6, lambda r, k: 715., face='N')
    panels, _ = arrange_rows(request(), c, best(c, 24))
    assert sum(p.face_id == 'S' for p in panels) == 18


def test_a_single_short_row_sits_in_the_middle():
    c = grid(1, 11)
    for p in c:
        p.placement = 1 - abs(int(p.id.split('c')[1]) - 5) / 5
    panels, _ = arrange_rows(request(), c, best(c, 7))
    assert sorted(int(p.id.split('c')[1]) for p in panels) == [2, 3, 4, 5, 6, 7, 8]


def test_a_grid_without_a_lone_panel_wins_when_it_holds_as_many():
    from app.schemas import DesignRequest, PanelSpec, ProjectConfig, RectObstacle
    from app.services.layout_search import _loose
    from app.services.optimizer import generate_design
    # The sample roof: a stair house near one end used to leave a single panel behind it.
    cfg = ProjectConfig(roof_width_m=10.2, roof_height_m=15.4, budget_vnd=120_000_000)
    stair = RectObstacle(id='s', kind='stair', x=1, y=8.6, width_m=2.5, depth_m=2, height_m=2.7)
    tank = RectObstacle(id='t', kind='tank', x=8.4, y=8.2, width_m=1.6, depth_m=1.4, height_m=1.2)
    panels = generate_design(DesignRequest(config=cfg, panel=PanelSpec(), obstacles=[stair, tank], objective='max_energy')).panels
    assert len(panels) >= 30 and not _loose(panels)
