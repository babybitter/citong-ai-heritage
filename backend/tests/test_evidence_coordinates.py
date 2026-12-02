"""Expected positions from T024, not screenshots or a second renderer."""

import math

import pytest

from citong.modules.evidence.coordinates import (
    Viewport,
    normalized_to_raw,
    raw_box_to_normalized,
    raw_to_normalized,
)


@pytest.mark.parametrize(
    "orientation,corners",
    [
        (1, [(0, 0), (1, 0), (1, 1), (0, 1)]),
        (2, [(1, 0), (0, 0), (0, 1), (1, 1)]),
        (3, [(1, 1), (0, 1), (0, 0), (1, 0)]),
        (4, [(0, 1), (1, 1), (1, 0), (0, 0)]),
        (5, [(0, 0), (0, 1), (1, 1), (1, 0)]),
        (6, [(1, 0), (1, 1), (0, 1), (0, 0)]),
        (7, [(1, 1), (1, 0), (0, 0), (0, 1)]),
        (8, [(0, 1), (0, 0), (1, 0), (1, 1)]),
    ],
)
def test_all_exif_non_square_corners_and_inverse(orientation, corners):
    raw = [(0, 0), (400, 0), (400, 300), (0, 300)]
    assert [raw_to_normalized(p, 400, 300, orientation) for p in raw] == corners
    for source, target in zip(raw, corners, strict=True):
        assert normalized_to_raw(target, 400, 300, orientation) == source
    point = (97, 211)
    assert normalized_to_raw(
        raw_to_normalized(point, 400, 300, orientation), 400, 300, orientation
    ) == pytest.approx(point)


@pytest.mark.parametrize("dpr", [1, 2])
def test_t024_exact_letterbox_rect_zoom_pan_and_dpr(dpr):
    view = Viewport(1448, 1086, 900, 600, dpr=dpr)
    assert view.to_css((0.25, 0.25)) == pytest.approx((250, 150))
    assert view.to_css((0.75, 0.75)) == pytest.approx((650, 450))
    assert view.to_backing((0.25, 0.25)) == pytest.approx((250 * dpr, 150 * dpr))
    assert view.from_css((49, 300)) is None
    assert view.from_css((851, 300)) is None
    assert view.from_css((50, 0)) == pytest.approx((0, 0))
    transformed = Viewport(1448, 1086, 900, 600, zoom=1.7, pan_x=-33, pan_y=24, dpr=dpr)
    assert transformed.from_css(transformed.to_css((0.25, 0.75))) == pytest.approx((0.25, 0.75))


def test_vertical_image_top_bottom_letterbox_and_resize():
    portrait = Viewport(300, 400, 600, 900)
    assert portrait.to_css((0, 0)) == (0, 50)
    assert portrait.from_css((200, 49)) is None
    assert portrait.from_css((200, 851)) is None
    geometry = (0.12, 0.87)
    assert Viewport(1448, 1086, 800, 600).from_css(
        Viewport(1448, 1086, 800, 600).to_css(geometry)
    ) == pytest.approx(geometry)
    assert Viewport(1448, 1086, 900, 600).from_css(
        Viewport(1448, 1086, 900, 600).to_css(geometry)
    ) == pytest.approx(geometry)


@pytest.mark.parametrize(
    "action",
    [
        lambda: Viewport(0, 1, 100, 100),
        lambda: Viewport(1, 1, 100, 100, dpr=0),
        lambda: Viewport(1, 1, 100, 100, zoom=math.nan),
        lambda: raw_to_normalized((0, 0), 400, 300, 9),
        lambda: raw_to_normalized((401, 0), 400, 300, 1),
        lambda: normalized_to_raw((math.nan, 0), 400, 300, 1),
        lambda: normalized_to_raw((0, 1.1), 400, 300, 1),
    ],
)
def test_invalid_coordinate_inputs_fail(action):
    with pytest.raises(ValueError):
        action()


@pytest.mark.parametrize(
    "orientation,expected",
    [(6, (0.5, 0.1, 0.8, 0.5)), (8, (0.2, 0.5, 0.5, 0.9)), (2, (0.5, 0.2, 0.9, 0.5))],
)
def test_raw_box_uses_all_corners_before_upright_normalization(orientation, expected):
    assert raw_box_to_normalized((40, 60, 200, 150), 400, 300, orientation) == pytest.approx(
        expected
    )
