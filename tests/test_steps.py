"""The steps: the right pixels, and a prediction that always matches the result."""

import numpy as np
import pytest
from conftest import chain, make_jpeg, picture
from PIL import Image

from snapbelt.engine.chain import Step
from snapbelt.engine.files import find_images, open_picture
from snapbelt.engine.runner import _values


def apply(path, kind, settings):
    """Run one step, and check that its prediction was right."""
    source = find_images([path])[0]
    step, before = Step(kind, settings), open_picture(source)
    assert not step.problems()
    original = before.pixels.copy()
    predicted = step.type.expect(source.shape, _values(step, source, source.shape, "/0", ""))
    after = step.type.do(before, _values(step, source, before, "/0", ""))
    assert (predicted.width, predicted.height, predicted.has_alpha) == (after.width, after.height, after.has_alpha)
    assert np.array_equal(before.pixels, original)
    return after


@pytest.fixture
def png(photos):
    Image.fromarray(picture()).save(photos / "a.png", dpi=(254, 254))
    return photos / "a.png"


@pytest.fixture
def clear_png(photos):
    Image.fromarray(picture(alpha=True)).save(photos / "clear.png")
    return photos / "clear.png"


@pytest.mark.parametrize(
    ("settings", "size"),
    [
        ({"width": "60 px"}, (60, 40)),
        ({"width": "", "height": "20"}, (30, 20)),
        ({"width": "50 %"}, (60, 40)),
        ({"width": "1 cm", "enlarge": True}, (100, 67)),
        ({"width": "60", "height": "60"}, (60, 40)),
        ({"width": "60", "height": "60", "fit": "stretch"}, (60, 60)),
        ({"width": "500"}, (120, 80)),
        ({"width": "240", "enlarge": True}, (240, 160)),
        ({"width": "width / 3"}, (40, 27)),
        ({"width": "1"}, (1, 1)),
        ({"mode": "smaller", "smaller": 40}, (72, 48)),
        ({"mode": "smaller", "smaller": "12.5"}, (105, 70)),
        ({"mode": "smaller", "smaller": 99}, (1, 1)),
        ({"mode": "larger", "larger": 40}, (168, 112)),
        ({"mode": "larger", "larger": 100, "width": ""}, (240, 160)),
    ],
)
def test_resize(png, settings, size):
    after = apply(png, "resize", settings)
    assert (after.width, after.height) == size


def test_resize_by_percent_is_said_and_checked():
    assert Step("resize", {"width": "60"}).full_settings()["mode"] == "size"  # chains made before this choice
    step = Step("resize", {"mode": "smaller", "smaller": 40, "width": ""})
    assert not step.problems() and step.type.summary(step.full_settings()) == "40 % smaller"
    for wrong in (0, 100, "lots"):
        assert Step("resize", {"mode": "smaller", "smaller": wrong}).problems()


@pytest.mark.parametrize("method", ["sharp", "smooth", "fast", "pixels"])
def test_resize_keeps_hidden_colour_out_of_the_edges(clear_png, method):
    after = apply(clear_png, "resize", {"width": "37 px", "method": method})
    corner = after.pixels[:8, :8]  # around the clear magenta square, inside the red quarter
    solid = corner[corner[:, :, 3] > 40]
    assert len(solid)
    assert not (solid[:, 2] > 20).any()  # no magenta fringe


@pytest.mark.parametrize(
    ("settings", "size"),
    [
        ({"width": "50 px", "height": "30 px"}, (50, 30)),
        ({"width": "200 px", "height": "30 px"}, (200, 30)),
        ({"mode": "ratio"}, (80, 80)),
        ({"mode": "ratio", "ratio_by": "extend"}, (120, 120)),
        (
            {"mode": "ratio", "ratio_width": 16, "ratio_height": 9, "fill": "transparent", "ratio_by": "extend"},
            (142, 80),
        ),
        ({"mode": "ratio", "ratio_width": 9, "ratio_height": 16}, (45, 80)),
        ({"mode": "edges", "left": "10", "top": "25 %"}, (110, 60)),
        ({"mode": "edges", "left": "-10", "right": "-10", "fill": "#ff000080"}, (140, 80)),
        ({}, (120, 80)),
    ],
)
def test_crop(png, clear_png, settings, size):
    for path in (png, clear_png):
        after = apply(path, "crop", settings)
        assert (after.width, after.height) == size


def test_crop_keeps_the_chosen_corner_and_fills_with_colour(png):
    corner = apply(png, "crop", {"width": "10", "height": "10", "anchor": "bottom-right"})
    assert (corner.pixels == 220).all()
    wide = apply(png, "crop", {"mode": "edges", "left": "-5", "fill": "#0102ff"})
    assert tuple(wide.pixels[40, 0]) == (1, 2, 255)
    assert np.array_equal(wide.pixels[:, 5:], picture())


def test_quarter_turns_are_exact(png):
    assert np.array_equal(apply(png, "rotate", {"angle": 90}).pixels, np.rot90(picture(), -1))
    assert np.array_equal(apply(png, "rotate", {"angle": -90}).pixels, np.rot90(picture(), 1))
    assert np.array_equal(apply(png, "rotate", {"angle": 540}).pixels, np.rot90(picture(), 2))
    assert np.array_equal(apply(png, "rotate", {"angle": 360}).pixels, picture())


@pytest.mark.parametrize("angle", [1, 30, 45, 90, 180, 200, -10.5])
@pytest.mark.parametrize("grow", [True, False])
@pytest.mark.parametrize("fill", ["#ffffff", "transparent"])
def test_rotate_prediction(png, clear_png, angle, grow, fill):
    for path in (png, clear_png):
        apply(path, "rotate", {"angle": angle, "grow": grow, "fill": fill})


def test_rotate_turns_clockwise_and_keeps_the_middle(png):
    after = apply(png, "rotate", {"angle": 20})
    h, w = after.pixels.shape[:2]
    # The top-left (red) part moves up and right as the image turns clockwise.
    assert after.pixels[h // 2 - 15, w // 2 - 15].argmax() == 0
    assert tuple(after.pixels[0, 0]) == (255, 255, 255)


@pytest.mark.parametrize("turn", range(1, 9))
def test_photos_open_the_right_way_up(photos, turn):
    path = make_jpeg(photos / "p.jpg", orientation=turn)
    source = find_images([path])[0]
    opened = open_picture(source)
    assert (source.shape.width, source.shape.height) == (opened.width, opened.height)
    assert (opened.width > opened.height) == (turn < 5)


def test_problems_are_found_before_a_run():
    bad = chain(("resize", {"width": "", "height": ""}), ("crop", {"mode": "circle"}), ("rotate", {"angle": "abc"}))
    bad.steps += [Step("future-step"), Step("resize", {"speed": 1}), Step("filter", {"condition": "width >"})]
    text = "\n".join(bad.problems())
    for part in ("Set a width", "circle", "Angle: Type a number", "future-step", "speed", "width >"):
        assert part in text
