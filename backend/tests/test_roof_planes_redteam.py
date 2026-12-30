"""Independent regression for exact small height jumps on equal-slope decks."""
import numpy as np
import pytest
from shapely.geometry import box
from shapely.ops import unary_union

from app.services.roof_planes import split_roof


@pytest.mark.parametrize('jump', [.45, .6])
def test_exact_height_jump_over_point_four_is_not_merged(jump):
    outline = box(0, 0, 20, 12)
    x, y = np.meshgrid(np.arange(.25, 20, .5), np.arange(.25, 12, .5))
    points = np.c_[x.ravel(), y.ravel()]
    slopes = np.zeros_like(points)
    heights = np.where(points[:, 0] < 10, 0., jump)
    result = split_roof(outline, points, slopes, height=heights)
    assert len(result) == 2, 'Noise-free distinct roof decks were merged despite a measured height step'
    assert unary_union([face[0] for face in result]).symmetric_difference(outline).area < 1e-6
    assert sorted(face[3] for face in result) == pytest.approx([0., jump])
