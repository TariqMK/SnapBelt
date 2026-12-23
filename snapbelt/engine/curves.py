"""A tone curve: a few points, and the smooth line through them."""

from itertools import pairwise

import numpy as np

from .errors import SnapBeltError

STRAIGHT = ((0, 0), (255, 255))


def parse_curve(value):
    """Check the points and return them as a list of (from, to), left to right."""
    try:
        points = [(float(x), float(y)) for x, y in value]
    except (TypeError, ValueError):
        raise SnapBeltError("This is not a curve.") from None
    if not 2 <= len(points) <= 16:
        raise SnapBeltError("A curve needs 2 to 16 points.")
    if any(not 0 <= v <= 255 for point in points for v in point):
        raise SnapBeltError("The points of a curve must be from 0 to 255.")
    if any(b[0] <= a[0] for a, b in pairwise(points)):
        raise SnapBeltError("The points of a curve must go from left to right.")
    return points


def curve_table(value):
    """The curve's result for each level from 0 to 255. It never swings past its own points."""
    x, y = np.array(parse_curve(value)).T
    slope = np.diff(y) / np.diff(x)
    tilt = np.concatenate([slope[:1], (slope[:-1] + slope[1:]) / 2, slope[-1:]])
    tilt[1:-1][slope[:-1] * slope[1:] <= 0] = 0
    limit = 3 * np.minimum(np.append(np.abs(slope), np.inf), np.append(np.inf, np.abs(slope)))
    tilt = np.clip(tilt, -limit, limit)
    at = np.arange(256.0)
    i = np.clip(np.searchsorted(x, at, "right") - 1, 0, len(slope) - 1)
    width = np.diff(x)[i]
    t = np.clip((at - x[i]) / width, 0, 1)
    return (
        y[i] * (1 + 2 * t) * (1 - t) ** 2
        + y[i + 1] * t * t * (3 - 2 * t)
        + width * (tilt[i] * t * (1 - t) ** 2 - tilt[i + 1] * t * t * (1 - t))
    )
