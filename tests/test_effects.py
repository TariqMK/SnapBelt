"""Effects, selections, and the steps that put something around, behind or over a photo."""

import cv2
import numpy as np
import pytest
from conftest import chain, picture
from PIL import Image
from test_app import app
from test_everyday import files, noisy, pixels  # noqa: F401
from test_steps import apply

from snapbelt.engine.chain import Chain, Step
from snapbelt.engine.files import find_images
from snapbelt.engine.preview import look
from snapbelt.steps import STEPS
from snapbelt.steps.effects import soften

CASES = [
    ("blur", {"radius": "3 px"}), ("blur", {"radius": "40 px"}), ("blur", {"method": "motion", "long": "12 px"}),
    ("blur", {"method": "median", "radius": "2 px"}), ("sharpen", {}), ("reduce-noise", {}),
    ("reduce-noise", {"method": "best"}), ("mosaic", {"size": "7.5 px"}), ("distort", {}),
    ("distort", {"method": "fisheye"}), ("distort", {"method": "fisheye", "bulge": -100, "x": 0, "size": "30 px"}),
    ("anaglyph", {}), ("anaglyph", {"look": "full"}), ("anaglyph", {"look": "grey"}), ("thicken", {}),
    ("thicken", {"grow": "light", "radius": "0.5 px"}), ("normal-map", {}), ("red-eye", {}),
    ("red-eye", {"where": "all"}), ("scan-clean-up", {}), ("scan-clean-up", {"do": "lines"}),
    ("fill", {}), ("fill", {"with": "linear", "place": "behind"}), ("fill", {"with": "radial", "opacity": 100}),
    ("frame", {}), ("frame", {"style": "line", "line_colour": "#00000080"}), ("frame", {"style": "bevel"}),
    ("frame", {"style": "instant"}), ("frame", {"place": "over", "colour": "#ff000080"}),
    ("round-corners", {}), ("round-corners", {"corners": "top", "fill": "#ffffff", "radius": "50 %"}),
    ("shadow", {}), ("shadow", {"way": "inner"}), ("shadow", {"fill": "#ffffff", "distance": "30 px", "blur": "0"}),
    ("outline", {}), ("outline", {"place": "inside"}), ("outline", {"fill": "#ff0000", "width": "2.5 px"}),
    ("reflection", {}), ("reflection", {"gap": "3 px", "fill": "#000000"}), ("tilt", {}),
    ("tilt", {"turn": -75, "lean": 60, "depth": 100, "fill": "#ffffff"}), ("collage", {}),
    ("collage", {"fill": "transparent", "across": 1}),
]  # fmt: skip


@pytest.mark.parametrize(("kind", "settings"), CASES)
def test_every_step_keeps_its_prediction(files, kind, settings):  # noqa: F811
    for path in files:
        assert apply(path, kind, settings).pixels.dtype == np.uint8


def test_every_new_step_is_tried_above():
    new = [s.kind for s in STEPS.values() if s.group == "Effects" or s.__module__.endswith("surround")]
    assert set(new) - {"background"} <= {kind for kind, _ in CASES}


LOCAL = [k for k, s in STEPS.items() if s.local]
STRONG = {
    "brightness": {"brightness": 40}, "exposure": {"exposure": 2}, "curves": {"curve": [[0, 90], [255, 255]]},
    "temperature": {"warmth": 90}, "hue": {"hue": 120}, "colour-balance": {"red": 90}, "thicken": {"radius": "3 px"},
    "replace-colour": {"tolerance": 60, "old": "#5a6080", "new": "#00ff00"}, "mosaic": {"size": "9 px"},
    "red-eye": {"where": "all", "reach": 100}, "scan-clean-up": {"do": "lines"},
}  # fmt: skip


@pytest.mark.parametrize("kind", LOCAL)
def test_a_selection_limits_every_colour_and_effect_step(files, kind):  # noqa: F811
    area = ("select-area", {"width": "50 px", "height": "40 px"})
    for path in files:
        source = find_images([path])[0]
        # A little noise and red, so every effect has something to do.
        old = pixels(path)
        old[:, :, 0] = np.clip(old[:, :, 0] + np.random.default_rng(1).integers(0, 90, old.shape[:2]), 0, 255)
        Image.fromarray(old.astype(np.uint8)).save(path)
        done = look(chain(area, (kind, STRONG.get(kind, {}))), source, 999)
        assert not done.failed
        new = done.after["/1"].pixels.astype(int)
        assert done.after["/1"].shape.has_alpha == (new.shape[2] == 4)
        same = (new[:, :, :3] == old[:, :, :3]).all(axis=2)
        outside = np.ones(same.shape, bool)
        outside[25:65, 45:95] = False
        assert same[outside].all() and not same[~outside].all()
        if old.shape[2] == 4:
            assert np.array_equal(new[:, :, 3][outside], old[:, :, 3][outside])


def mask(path, *steps):
    source = find_images([path])[0]
    done = look(chain(*steps), source, 9999)
    assert not done.failed, done.failed
    return done.after[f"/{len(steps) - 1}"].mask


def test_areas_are_exact(files):  # noqa: F811
    path = files[0]  # 140 x 90
    box = mask(path, ("select-area", {"width": "50 px", "height": "10 px", "position": "top-left", "across": "5 px"}))
    assert (box[:10, 5:55] == 255).all() and box.astype(int).sum() == 255 * 500
    half = mask(path, ("select-area", {"width": "50.5 px", "height": "10 px", "position": "top-left"}))
    assert half[0, 49] == 255 and half[0, 50] == 128 and half[0, 51] == 0
    round_ = mask(path, ("select-area", {"shape": "ellipse", "width": "80 px", "height": "40 px"}))
    assert round_.sum() / 255 == pytest.approx(np.pi * 40 * 20, rel=0.002)
    soft = mask(path, ("select-area", {"feather": "8 px"}))
    assert len(np.unique(soft)) > 20 and soft[45, 70] == 255
    everything = mask(path, ("select-area", {"width": "100 %", "height": "100 %", "feather": "8 px"}))
    assert (everything == 255).all()  # the edge of the photo is not an edge of the selection


def test_selections_can_be_joined(files):  # noqa: F811
    left = ("select-area", {"width": "50 %", "height": "100 %", "position": "left"})
    top = {"width": "100 %", "height": "50 %", "position": "top"}
    share = {}
    for use in ("new", "add", "remove", "overlap"):
        share[use] = mask(files[0], left, ("select-area", top | {"use": use})).mean() / 255
    assert share == pytest.approx({"new": 0.5, "add": 0.75, "remove": 0.25, "overlap": 0.25}, abs=0.001)
    alone = mask(files[0], ("select-area", top | {"use": "remove"}))
    assert (alone[:45] == 0).all() and (alone[45:] == 255).all()


def test_changing_a_selection(files):  # noqa: F811
    area = ("select-area", {"width": "40 px", "height": "30 px"})
    size = {k: (mask(files[0], area, ("change-selection", {"change": k, "by": "5 px"})) > 127).sum()
            for k in ("invert", "grow", "shrink")}  # fmt: skip
    assert size["invert"] == 140 * 90 - 1200 and size["shrink"] == 30 * 20
    assert size["grow"] == pytest.approx(40 * 30 + 2 * 5 * 70 + np.pi * 25, abs=12)
    assert mask(files[0], area, ("change-selection", {"change": "clear"})) is None
    source = find_images([files[0]])[0]
    assert "Nothing is selected" in look(chain(("change-selection", {})), source, 99).failed[""]


def test_select_by_channel_and_gradient(photos):
    Image.fromarray(picture()).save(photos / "a.png")  # red, green, blue and light grey corners
    red = mask(photos / "a.png", ("select-channel", {"channel": "hue", "hue": 355}))
    assert red[10, 10] == 255 and red[10, 100] == red[70, 10] == red[70, 100] == 0
    light = mask(photos / "a.png", ("select-channel", {"channel": "saturation", "low": 0, "high": 20}))
    assert light[70, 100] == 255 and light[10, 10] == 0
    rise = mask(photos / "a.png", ("select-gradient", {"towards": "right", "start": 25, "end": 75}))
    assert (rise[:, :30] == 0).all() and (rise[:, 90:] == 255).all() and (np.diff(rise[0].astype(int)) >= 0).all()
    top, middle = (mask(photos / "a.png", ("select-gradient", {"towards": t})) for t in ("top-left", "centre"))
    assert top[0, 0] > 250 and top[-1, -1] < 5 and middle[40, 60] > 245 and middle[0, 0] < 5
    bad = chain(("select-channel", {"low": 80, "high": 20}))
    assert "higher" in look(bad, find_images([photos])[0], 99).failed[""]


def test_moving_pixels_ends_a_selection(files):  # noqa: F811
    area, invert = ("select-area", {}), ("invert", {})
    source, old = find_images([files[0]])[0], pixels(files[0])
    for step in (("flip", {}), ("resize", {"width": "140 px", "height": "90 px"}), ("rotate", {"angle": 180})):
        built = chain(area, step, invert)
        assert built.selections() == {(None, 1): "clears"}
    for step in (("set-dpi", {}), ("text-watermark", {}), ("round-corners", {}), ("frame", {"place": "over"})):
        assert chain(area, step, invert).selections() == {(None, 2): "limits"}
        assert not look(chain(area, step), source, 999).failed
    flipped = look(chain(area, ("flip", {}), invert), source, 999).after["/2"].pixels
    assert np.array_equal(flipped, 255 - old[:, ::-1])
    small = look(chain(area, ("resize", {"width": "50 %"}), invert), source, 999).after
    assert np.array_equal(small["/2"].pixels, 255 - small["/1"].pixels)
    built = chain(area, web=[invert], new=[invert])
    built.branches[1].from_original = True
    assert built.selections() == {(0, 0): "limits"}
    built.steps[0].on = False
    assert built.selections() == {}


def test_a_preview_shows_the_saved_result(photos, do):
    noisy(photos / "a.jpg")
    steps = [("select-area", {"shape": "ellipse", "feather": "5 %"}), ("blur", {"radius": "3 %"}), ("sepia", {}),
             ("change-selection", {}), ("mosaic", {"size": "11.3 px"}), ("collage", {}), ("shadow", {})]  # fmt: skip
    shown = look(chain(*steps), find_images([photos])[0], 9999)
    made = do(chain(*steps, ("save", {"type": "png"})), photos).created[0]
    assert np.array_equal(shown.after["/6"].pixels, pixels(made))


@pytest.mark.parametrize(
    ("kind", "settings"),
    [("blur", {"radius": "2 %"}), ("blur", {"method": "motion"}), ("mosaic", {"size": "9 %"}), ("distort", {}),
     ("distort", {"method": "fisheye"}), ("collage", {}), ("frame", {"style": "bevel"}), ("shadow", {}), ("tilt", {}),
     ("reflection", {}), ("fill", {"with": "radial"})],
)  # fmt: skip
def test_a_small_preview_looks_like_the_full_result(photos, kind, settings):
    y, x = np.mgrid[0:1200, 0:1600]
    rgb = np.dstack([x * 255 // 1600, y * 255 // 1200, 128 + 100 * np.sin(x / 90) * np.cos(y / 70)]).astype(np.uint8)
    Image.fromarray(rgb).save(photos / "a.png")
    source, built = find_images([photos])[0], chain((kind, settings))
    large, small = (look(built, source, n).after["/0"].pixels for n in (9999, 400))
    size = small.shape[1], small.shape[0]
    large = cv2.resize(large, size, interpolation=cv2.INTER_AREA)
    assert np.abs(large.astype(int) - small).mean() < 3


def test_a_selection_is_visible_in_the_preview(files):  # noqa: F811
    done = look(chain(("select-area", {}), ("invert", {})), find_images([files[1]])[0], 999)
    seen = done.after["/0"].shown
    assert seen.shape == done.first.pixels.shape and np.array_equal(done.after["/0"].pixels, done.first.pixels)
    assert (seen[80, 10, :3] < done.first.pixels[80, 10, :3]).all()
    assert np.array_equal(seen[45, 70], done.first.pixels[45, 70])
    assert done.after["/1"].shown is done.after["/1"].pixels


def test_a_selection_alone_keeps_a_jpeg_exact(photos, do):
    path = noisy(photos / "a.jpg")
    made = do(chain(("select-area", {}), ("save", {})), photos).created[0]
    assert np.array_equal(pixels(path), pixels(made))


# Effects


@pytest.mark.parametrize("sigma", [1, 5, 17, 40])
def test_a_blur_spreads_evenly_and_stays_in_place(sigma):
    dot = np.zeros((401, 501), np.float32)
    dot[190:211, 240:261] = 200
    new = soften(dot, sigma)
    y, x = np.mgrid[0:401, 0:501]
    total = new.sum()
    assert total == pytest.approx(dot.sum(), rel=0.01)
    assert (new * x).sum() / total == pytest.approx(250, abs=max(0.1, sigma / 100))
    assert (new * y).sum() / total == pytest.approx(200, abs=max(0.1, sigma / 100))
    wide = np.sqrt((new * (x - 250) ** 2).sum() / total)
    assert wide == pytest.approx(np.sqrt(sigma**2 + 36.7), rel=0.04)


def test_hidden_colours_do_not_leak(photos):
    rgba = np.zeros((60, 60, 4), np.uint8)
    rgba[:, :, 1] = 255  # clear green
    rgba[20:40, 20:40] = (255, 0, 0, 255)
    Image.fromarray(rgba).save(photos / "a.png")
    for kind, settings in (("blur", {"radius": "3 px"}), ("distort", {}), ("mosaic", {"size": "7 px"}),
                           ("tilt", {}), ("shadow", {}), ("reflection", {})):  # fmt: skip
        new = apply(photos / "a.png", kind, settings).pixels
        assert (new[:, :, 1][new[:, :, 3] > 8] < 24).all()


def test_effects_do_what_they_say(photos, files):  # noqa: F811
    old = pixels(files[0])
    dots = old.copy()
    dots[::9, ::11] = 255
    Image.fromarray(dots.astype(np.uint8)).save(photos / "dots.png")
    clean = apply(photos / "dots.png", "blur", {"method": "median", "radius": "1 px"}).pixels.astype(int)
    assert np.abs(clean - old)[2:-2, 2:-2].max() <= 4
    squares = apply(files[0], "mosaic", {"size": "10 px"}).pixels
    assert (squares[20:30, 30:40] == squares[20, 30]).all()
    assert np.abs(squares[20, 30] - old[20:30, 30:40].mean(axis=(0, 1))).max() <= 0.5
    turned = apply(files[0], "distort", {"turn": 360}).pixels
    assert np.array_equal(turned[:, 120:], old[:, 120:]) and not np.array_equal(turned, old)
    motion = apply(photos / "dots.png", "blur", {"method": "motion", "long": "11 px"}).pixels.astype(int)
    assert motion[45, 44:88].std() < dots[45, 44:88].std() / 3 and motion[45, 60].mean() > motion[43, 60].mean() + 5


def test_noise_goes_and_edges_stay(photos):
    clean = np.full((160, 200, 3), 90, np.uint8)
    clean[:, 100:] = 170
    noise = np.random.default_rng(5).normal(0, 9, clean.shape)
    Image.fromarray(np.clip(clean + noise, 0, 255).astype(np.uint8)).save(photos / "a.png")
    for method in ("fast", "best"):
        new = apply(photos / "a.png", "reduce-noise", {"method": method, "grain": 60}).pixels.astype(int)
        assert (new - clean)[:, 10:90].std() < 4.5
        assert new[:, 103:106].mean() - new[:, 94:97].mean() > 70
    edge = apply(photos / "a.png", "sharpen", {"radius": "3 px", "amount": 200, "smooth": 25}).pixels.astype(int)
    assert edge[:, 100:102].mean() > 180


def test_thicken_and_normal_map(photos):
    page = np.full((60, 60, 3), 255, np.uint8)
    page[20:40, 30:32] = 0
    Image.fromarray(page).save(photos / "a.png")
    dark = apply(photos / "a.png", "thicken", {"radius": "2 px"}).pixels
    assert (dark[30, :, 0] == 0).sum() == 6
    assert (apply(photos / "a.png", "thicken", {"grow": "light", "radius": "1 px"}).pixels == 255).all()
    y = np.mgrid[0:60, 0:60][0]
    Image.fromarray((200 - y * 3).astype(np.uint8)).convert("RGB").save(photos / "b.png")  # lighter means higher
    up, down = (apply(photos / "b.png", "normal-map", {"up": u}).pixels[30, 30].astype(int) for u in ("up", "down"))
    assert up[0] == 128 and up[1] < 126 and up[1] + down[1] in (255, 256) and up[2] > 250


def test_red_eyes_turn_dark_and_the_rest_stays(photos):
    face = np.full((200, 300, 3), (225, 180, 155), np.uint8)
    cv2.circle(face, (150, 100), 14, (210, 40, 45), -1, cv2.LINE_AA)
    cv2.circle(face, (145, 95), 3, (255, 250, 250), -1)
    Image.fromarray(face).save(photos / "a.png")
    area = ("select-area", {"width": "60 px", "height": "60 px"})
    new = look(chain(area, ("red-eye", {"where": "all"})), find_images([photos])[0], 999).after["/1"].pixels.astype(int)
    assert np.ptp(new[105, 155]) <= 2 and new[105, 155].max() < 45
    assert new[95, 145].min() > 200  # the bright spot
    away = np.hypot(*(np.mgrid[0:200, 0:300] - np.array([100, 150])[:, None, None])) > 24
    assert np.array_equal(new[away], face[away])
    assert np.array_equal(apply(photos / "a.png", "red-eye", {}).pixels, face)  # no face, so nothing changes


def test_scan_clean_up(photos):
    y, x = np.mgrid[0:300, 0:400]
    clean = 128 + 70 * np.sin(x / 40) * np.cos(y / 50)
    printed = clean + 45 * (np.cos((x + y) * 2 * np.pi / 6) + np.cos((x - y) * 2 * np.pi / 6)) / 2
    for name, page in (("clean", clean), ("a", printed)):
        Image.fromarray(np.clip(page, 0, 255).astype(np.uint8)).convert("RGB").save(photos / f"{name}.png")
    new = apply(photos / "a.png", "scan-clean-up", {}).pixels[20:-20, 20:-20, 0].astype(int)
    assert np.abs(new - clean[20:-20, 20:-20]).mean() < 4
    assert np.abs(printed - clean).mean() > 15
    assert np.abs(apply(photos / "clean.png", "scan-clean-up", {}).pixels - pixels(photos / "clean.png")).max() <= 2
    torn = pixels(photos / "clean.png")
    torn[1::2] = np.roll(torn[1::2], 20, axis=1)
    Image.fromarray(torn.astype(np.uint8)).save(photos / "b.png")
    fixed = apply(photos / "b.png", "scan-clean-up", {"do": "lines"}).pixels.astype(int)
    assert np.abs(fixed - pixels(photos / "clean.png")).max() <= 2


# Around the photo


def test_frames_and_corners(files):  # noqa: F811
    old = pixels(files[0])
    framed = apply(files[0], "frame", {"width": "10 px", "colour": "#ff0000"}).pixels
    assert framed.shape == (110, 160, 3) and np.array_equal(framed[10:-10, 10:-10], old)
    assert (framed[:10] == (255, 0, 0)).all() and (framed[:, -10:] == (255, 0, 0)).all()
    line = apply(files[0], "frame", {"width": "10 px", "style": "line", "line": "2 px"}).pixels
    assert line[50, 7, 0] == 255 and line[50, 8, 0] == line[50, 9, 0] == 27
    assert apply(files[0], "frame", {"width": "10 px", "style": "instant"}).pixels.shape == (135, 160, 3)
    bevel = apply(files[0], "frame", {"width": "10 px", "style": "bevel", "colour": "#808080"}).pixels
    assert bevel[3, 80, 0] > bevel[60, 3, 0] > 128 > bevel[60, -3, 0] > bevel[-3, 80, 0]
    failed = look(chain(("frame", {"width": "50 px", "place": "over"})), find_images([files[0]])[0], 999).failed
    assert "cover the whole photo" in failed[""]
    cut = apply(files[0], "round-corners", {"radius": "20 px", "corners": "top"}).pixels
    assert cut[0, 0, 3] == cut[0, -1, 3] == 0 and cut[-1, 0, 3] == 255 and (cut[20:, :, 3] == 255).all()
    assert (cut[:, :, 3] < 128).sum() == pytest.approx(2 * 400 * (1 - np.pi / 4), abs=6)
    assert np.array_equal(cut[30:, :, :3], old[30:])


def test_shadow_outline_and_reflection(files):  # noqa: F811
    old = pixels(files[0])
    dark = apply(files[0], "shadow", {"blur": "0 px", "distance": "10 px", "angle": 0, "opacity": 100}).pixels
    assert dark.shape == (90, 150, 4) and np.array_equal(dark[:, :140, :3], old)
    assert (dark[:, 140:] == (0, 0, 0, 255)).all()
    inner = apply(files[0], "shadow", {"way": "inner", "blur": "10 px", "distance": "0 px"}).pixels
    assert inner[45, 0].mean() < old[45, 0].mean() * 0.8 and np.array_equal(inner[45, 70], old[45, 70])
    around = apply(files[0], "outline", {"width": "4 px", "colour": "#00ff00"}).pixels
    assert around.shape == (98, 148, 4) and tuple(around[50, 0]) == tuple(around[50, 3]) == (0, 255, 0, 255)
    assert np.array_equal(around[4:-4, 4:-4, :3], old) and around[0, 0, 3] == 0  # the outline has round corners
    inside = apply(files[0], "outline", {"width": "4 px", "place": "inside", "colour": "#00ff00"}).pixels
    assert (inside[:4] == (0, 255, 0)).all() and np.array_equal(inside[4:-4, 4:-4], old[4:-4, 4:-4])
    mirror = apply(files[0], "reflection", {"height": "20 px", "gap": "5 px", "opacity": 100}).pixels
    assert mirror.shape == (115, 140, 4) and (mirror[90:95, :, 3] == 0).all()
    assert np.abs(mirror[95, :, :3].astype(int) - old[89]).max() <= 3 and mirror[95, 0, 3] > mirror[110, 0, 3] > 0


def test_tilt_collage_and_fill(files):  # noqa: F811
    old = pixels(files[0])
    flat = apply(files[0], "tilt", {"turn": 0}).pixels
    assert flat.shape == (90, 140, 4) and np.abs(flat[1:-1, 1:-1, :3].astype(int) - old[1:-1, 1:-1]).max() <= 1
    turned = apply(files[0], "tilt", {"turn": 60, "depth": 0}).pixels
    assert 60 <= turned.shape[1] <= 78 and turned.shape[0] <= 90
    one = apply(files[0], "collage", {"across": 1, "turn": 0, "border": "0 px"}).pixels
    assert np.array_equal(one[30:60, 50:90], old[30:60, 50:90])
    assert np.array_equal(apply(files[0], "collage", {}).pixels, apply(files[0], "collage", {}).pixels)
    half = apply(files[0], "fill", {"colour": "#000000"}).pixels
    assert np.abs(half - old / 2).max() <= 1
    fade = apply(files[0], "fill", {"with": "linear", "colour": "#000000", "second": "#ffffff", "opacity": 100}).pixels
    assert fade[0, 5].max() <= 2 and fade[-1, 5].min() >= 253 and (np.ptp(fade, axis=1) == 0).all()
    under = apply(files[1], "fill", {"place": "behind", "colour": "#ff0000"}).pixels
    assert tuple(under[5, 5]) == (255, 0, 0, 255) and np.array_equal(under[40:], pixels(files[1])[40:])


def test_background_image(files, photos):  # noqa: F811
    back = np.zeros((20, 40, 3), np.uint8)
    back[:, 20:] = 255
    path = photos.parent / "back.png"
    Image.fromarray(back).save(path)
    cover, stretch, tile = (
        apply(files[1], "background", {"file": str(path), "fit": f}).pixels for f in ("cover", "stretch", "tile")
    )
    for new in (cover, stretch, tile):
        assert new.shape == (90, 140, 3) and np.array_equal(new[40:], pixels(files[1])[40:, :, :3])
    assert (cover[:18, :18] < 5).all() and (tile[2:18, 2:18] == 0).all()
    wide = apply(files[0], "background", {"file": str(path), "space": "10 px"}).pixels
    assert wide.shape == (110, 160, 3) and wide[50, -3, 0] > 250 and wide[50, 2, 0] < 5
    assert not STEPS["background"].moves({"space": "0 px"}) and STEPS["background"].moves({"space": "width / 9 px"})
    assert "Choose a file" in Step("background").problems()[0]


def test_the_command_line_says_when_a_selection_ends(files, tmp_path):  # noqa: F811
    built = chain(("select-area", {}), web=[("resize", {}), ("save", {})])
    built.save(tmp_path / "x.snapbelt")
    assert Chain.load(tmp_path / "x.snapbelt").selections() == {(0, 0): "clears"}
    text = app("run", tmp_path / "x.snapbelt", files[0], "--check")[1]
    assert 'Branch "web", step 1 (Resize) ends the selection.' in text


def drawn_face():
    """A drawn face with two red eyes. It is good enough for the eye finder."""
    face = np.full((600, 600, 3), (120, 130, 140), np.uint8)

    def spot(centre, size, colour, angle=0):
        cv2.ellipse(face, centre, size, angle, 0, 360, colour, -1, cv2.LINE_AA)

    spot((300, 290), (175, 220), (60, 40, 30))
    spot((300, 320), (145, 190), (225, 185, 160))
    for x in (240, 360):
        spot((x, 290), (42, 26), (170, 125, 105))
        spot((x, 292), (32, 15), (245, 240, 238))
        spot((x, 292), (14, 14), (120, 60, 50))
        spot((x, 292), (10, 10), (215, 35, 40))
        spot((x, 258), (40, 7), (70, 45, 35), -6 if x < 300 else 6)
    spot((300, 350), (13, 38), (205, 160, 138))
    spot((300, 430), (48, 12), (200, 40, 50))
    return cv2.GaussianBlur(face, (0, 0), 2)


def test_red_eyes_are_found_and_lips_stay_red(photos):
    face = drawn_face()
    Image.fromarray(face).save(photos / "a.png")
    new = apply(photos / "a.png", "red-eye", {}).pixels.astype(int)
    for x in (240, 360):
        assert face[292, x, 0] > 180 and np.ptp(new[292, x]) <= 3 and new[292, x].max() < 60
    assert np.array_equal(new[400:], face[400:])


def test_a_heavy_step_runs_on_fewer_photos_at_once(photos, do, monkeypatch):
    from snapbelt.engine import runner

    Image.fromarray(picture()).save(photos / "a.png")
    asked = []
    enter = runner.MemoryGate.enter
    monkeypatch.setattr(runner.MemoryGate, "enter", lambda g, size, c: (asked.append(size), enter(g, size, c))[1])
    do(chain(("invert", {}), ("save", {})), photos)
    do(chain(("scan-clean-up", {}), ("save", {})), photos)
    assert asked == [120 * 80 * 20, 120 * 80 * 60]
