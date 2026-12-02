"""T024 upright-normalized geometry. CSS layout and DPR never change saved values."""

import math
from dataclasses import dataclass


def _size(width, height):
    if not all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0
        for v in (width, height)
    ):
        raise ValueError("finite_positive_dimensions_required")


def upright_size(width, height, orientation):
    _size(width, height)
    if isinstance(orientation, bool) or orientation not in range(1, 9):
        raise ValueError("exif_orientation_1_to_8_required")
    return (height, width) if orientation >= 5 else (width, height)


def raw_to_normalized(point, width, height, orientation):
    uw, uh = upright_size(width, height, orientation)
    x, y = point
    if not all(math.isfinite(v) for v in point) or not (0 <= x <= width and 0 <= y <= height):
        raise ValueError("raw_point_outside_image")
    X, Y = {
        1: (x, y),
        2: (width - x, y),
        3: (width - x, height - y),
        4: (x, height - y),
        5: (y, x),
        6: (height - y, x),
        7: (height - y, width - x),
        8: (y, width - x),
    }[orientation]
    return X / uw, Y / uh


def normalized_to_raw(point, width, height, orientation):
    uw, uh = upright_size(width, height, orientation)
    x, y = point
    if not all(math.isfinite(v) for v in point) or not (0 <= x <= 1 and 0 <= y <= 1):
        raise ValueError("normalized_point_outside_image")
    X, Y = x * uw, y * uh
    return {
        1: (X, Y),
        2: (width - X, Y),
        3: (width - X, height - Y),
        4: (X, height - Y),
        5: (Y, X),
        6: (Y, height - X),
        7: (width - Y, height - X),
        8: (width - Y, X),
    }[orientation]


def raw_box_to_normalized(box, width, height, orientation):
    x1, y1, x2, y2 = box
    if x1 >= x2 or y1 >= y2:
        raise ValueError("nondegenerate_raw_box_required")
    points = [
        raw_to_normalized(p, width, height, orientation)
        for p in ((x1, y1), (x2, y1), (x2, y2), (x1, y2))
    ]
    return (
        min(x for x, y in points),
        min(y for x, y in points),
        max(x for x, y in points),
        max(y for x, y in points),
    )


@dataclass(frozen=True)
class Viewport:
    width: float
    height: float
    container_width: float
    container_height: float
    zoom: float = 1
    pan_x: float = 0
    pan_y: float = 0
    dpr: float = 1

    def __post_init__(self):
        _size(self.width, self.height)
        _size(self.container_width, self.container_height)
        _size(self.zoom, self.dpr)
        if not math.isfinite(self.pan_x) or not math.isfinite(self.pan_y):
            raise ValueError("finite_pan_required")

    @property
    def contain(self):
        scale = min(self.container_width / self.width, self.container_height / self.height)
        return (
            scale,
            (self.container_width - scale * self.width) / 2,
            (self.container_height - scale * self.height) / 2,
        )

    def to_css(self, point):
        x, y = point
        if not all(math.isfinite(v) and 0 <= v <= 1 for v in point):
            raise ValueError("normalized_point_outside_image")
        scale, ox, oy = self.contain
        return (
            (ox + scale * x * self.width) * self.zoom + self.pan_x,
            (oy + scale * y * self.height) * self.zoom + self.pan_y,
        )

    def from_css(self, point):
        X, Y = point
        if not all(math.isfinite(v) for v in point):
            raise ValueError("finite_css_point_required")
        scale, ox, oy = self.contain
        x = ((X - self.pan_x) / self.zoom - ox) / (scale * self.width)
        y = ((Y - self.pan_y) / self.zoom - oy) / (scale * self.height)
        # Letterbox or outside-image input produces no annotation.
        return (x, y) if 0 <= x <= 1 and 0 <= y <= 1 else None

    def to_backing(self, point):
        return tuple(v * self.dpr for v in self.to_css(point))
