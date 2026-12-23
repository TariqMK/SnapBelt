"""Previews must show what a run saves, and a retry must join the run it finishes."""

import numpy as np
import pytest
from conftest import chain, make_jpeg, picture
from PIL import Image

from snapbelt.engine.files import find_images
from snapbelt.engine.preview import Opened, look, up_to
from snapbelt.engine.runner import make_plan, run
from snapbelt.engine.undo import records, undo_last

STEPS = [
    ("crop", {"mode": "ratio", "ratio_width": 3, "ratio_height": 2}),
    ("rotate", {"angle": 12}),
    ("resize", {"width": "900 px"}),
    ("crop", {"mode": "edges", "left": "60 px", "top": "-30 px"}),
]


def result(photos, tmp_path, data, built):
    run(make_plan(built, find_images([photos]), tmp_path / "out"), data)
    return np.asarray(Image.open(tmp_path / "out" / "a.png"))


def test_a_full_size_preview_is_exactly_what_gets_saved(photos, tmp_path, data):
    Image.fromarray(picture(300, 200)).save(photos / "a.png")
    built = chain(*STEPS, ("save", {}))
    made = look(built, find_images([photos])[0], 5000)
    assert np.array_equal(made.after["/4"].pixels, result(photos, tmp_path, data, built))


def test_a_reduced_preview_looks_like_the_saved_file(photos, tmp_path, data):
    Image.fromarray(picture(2400, 1600)).save(photos / "a.png")
    built = chain(*STEPS, ("save", {}))
    made = look(built, find_images([photos])[0], 400).after["/4"]
    saved = result(photos, tmp_path, data, built)
    assert (made.shape.width, made.shape.height) == (saved.shape[1], saved.shape[0])
    assert 380 <= max(made.pixels.shape) <= 420
    small = np.asarray(Image.fromarray(saved).resize(made.pixels.shape[1::-1], Image.Resampling.BOX), float)
    assert np.abs(small - made.pixels).mean() < 3


def test_names_and_filters_see_the_real_size(photos):
    Image.fromarray(picture(2400, 1600)).save(photos / "a.png")
    source = find_images([photos])[0]
    made = look(chain(("filter", {"condition": "width == 2400"}), ("resize", {"width": "width / 2"})), source, 100)
    assert made.after["/1"].shape.width == 1200 and not made.skipped
    assert "" in look(chain(("filter", {"condition": "width < 2400"})), source, 100).skipped


def test_a_small_crop_is_not_blurred(photos):
    Image.fromarray(picture(2400, 1600)).save(photos / "a.png")
    source = find_images([photos])[0]
    made = look(chain(("crop", {"width": "200 px", "height": "100 px"})), source, 200)
    assert made.after["/0"].pixels.shape[:2] == (100, 200)
    assert made.after["/0"].frame == pytest.approx((11 / 24, 15 / 32, 13 / 24, 17 / 32))


def test_branches_problems_and_one_step(photos):
    Image.fromarray(picture(200, 100)).save(photos / "a.png")
    source = find_images([photos])[0]
    built = chain(("rotate", {}), web=[("resize", {"width": "50"}), ("save", {})], bad=[("resize", {"width": "x y"})])
    made = look(built, source, 100)
    assert made.after["web/1"].shape.width == 50 and "bad" in made.failed
    built.branches[0].from_original = True
    assert look(built, source, 100).after["web/0"].shape.height == 25
    assert list(look(up_to(built, 0, 0), source, 100).after) == ["/0", "web/0"]


@pytest.mark.parametrize("orientation", [1, 6])
def test_reduced_photos_are_upright(photos, orientation):
    source = find_images([make_jpeg(photos / "a.jpg", (1200, 800), orientation)])[0]
    opened = Opened()
    pixels = opened(source, 120).pixels
    assert pixels.shape[:2] == ((80, 120) if orientation == 1 else (120, 80))
    assert opened(source, 120).pixels is pixels


def test_a_retry_saves_only_what_failed_and_undo_covers_both(photos, data, trash):
    good, bad = make_jpeg(photos / "a.jpg"), photos / "b.jpg"
    before = good.read_bytes()
    bad.write_text("damaged")
    built = chain(
        web=[("resize", {"width": "30"}), ("save", {"to": "original"})], new=[("save", {"name": "{name}-new"})]
    )
    first = run(make_plan(built, find_images([photos])), data, allow_changes=True)
    assert [f[1] for f in first.failed] == [""] and len(first.replaced) == len(first.created) == 1
    make_jpeg(bad)
    fixed = bad.read_bytes()
    sources = [s for s in find_images([photos]) if s.path == bad]
    plan = make_plan(built, sources, only={2: {""}})
    second = run(plan, data, allow_changes=True, join=first.record)
    assert not second.failed and second.replaced == [bad] and second.record == first.record
    assert len(records(data)) == 1
    result = undo_last(data)
    assert len(list(trash.folder.iterdir())) == 2
    assert len(result.restored) == len(result.removed) == 2 and not result.left
    assert good.read_bytes() == before and bad.read_bytes() == fixed


def test_a_retry_of_one_branch_leaves_the_others(photos, data):
    make_jpeg(photos / "a.jpg")
    built = chain(web=[("save", {"name": "w"})], other=[("save", {"name": "o"})])
    plan = make_plan(built, find_images([photos]), only={1: {"other"}})
    assert [p.name for p in run(plan, data).created] == ["o.jpg"]


def test_a_retry_that_saves_nothing_keeps_the_first_record(photos, data):
    make_jpeg(photos / "a.jpg")
    built = chain(("save", {}))
    first = run(make_plan(built, find_images([photos])), data)
    (photos / "a.jpg").write_text("damaged")
    again = run(make_plan(built, find_images([photos]), only={1: {""}}), data, join=first.record)
    assert again.failed and len(records(data)[0].created) == 1
