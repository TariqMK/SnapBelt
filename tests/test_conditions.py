"""Filter conditions as rows and as expressions."""

from datetime import datetime

import pytest
from conftest import chain, make_jpeg

from snapbelt.engine.conditions import DETAILS, build, mistake, parse, why_not, words
from snapbelt.engine.errors import MissingValue
from snapbelt.engine.expressions import Expression
from snapbelt.engine.files import find_images
from snapbelt.engine.runner import make_plan

PHOTO = {
    "width": 1200, "height": 800, "filesize": 3_400_000, "name": "IMG_1", "exif.camera": "Canon R5", "exif.iso": 400,
    "exif.taken": datetime(2025, 3, 1, 12),
}  # fmt: skip


def test_every_row_comes_back_the_same():
    for join in ("and", "or"):
        rows = [(d.key, op, d.start or d.example) for d in DETAILS.values() for op in d.ops]
        rows += [("shape", op, s) for op in ("is", "is not") for s in ("landscape", "portrait", "square")]
        rows += [("name", "contains", 'a "quote", \\ and “”'), ("width", "at least", "oops"), ("taken", "on", "")]
        for row in rows:
            assert parse(build(join, [row])) == ("and", [row])
            assert parse(build(join, [row, rows[0]])) == (join, [row, rows[0]])


@pytest.mark.parametrize(
    "text", ["width * 2 > 5", "width > 1 and (height > 1 or dpi > 1)", "has(exif.iso)", "1 < width < 5", "width >", ""]
)
def test_other_expressions_are_left_alone(text):
    assert parse(text) is None and words(text) == text and mistake(text) == ""


def test_units():
    assert build("and", [("size", "at least", "1.5 MB")]) == "filesize >= 1500000"
    assert build("and", [("size", "at most", "200kb")]) == "filesize <= 200000"
    assert build("and", [("width", "exactly", "2,400")]) == "width == 2400"
    assert "type a number" in mistake(build("and", [("width", "at least", "5 MB")]))
    assert "type a date" in mistake(build("and", [("taken", "after", "2026-02-30")]))
    assert "type some text" in mistake(build("and", [("camera", "contains", " ")]))


@pytest.mark.parametrize(
    ("row", "why"),
    [
        (("width", "at least", "2400 px"), "Width is 1200 px, not at least 2400 px"),
        (("size", "more than", "5 MB"), "File size is 3.4 MB, not more than 5 MB"),
        (("shape", "is", "portrait"), "It is landscape, not portrait"),
        (("shape", "is not", "landscape"), "It is landscape"),
        (("taken", "after", "2026-01-01"), "Date taken is 2025-03-01, not after 2026-01-01"),
        (("camera", "contains", "Nikon"), "Camera “Canon R5” does not contain “Nikon”"),
        (("name", "does not contain", "img"), "File name “IMG_1” contains “img”"),
        (("name", "ends with", "2"), "File name “IMG_1” does not end with “2”"),
    ],
)
def test_a_skipped_photo_gets_a_reason(row, why):
    text = build("and", [("iso", "at least", "100"), row])
    assert not Expression(text).evaluate(PHOTO.get) and why_not(text, PHOTO.get) == why
    assert why_not(build("or", [row, row]), PHOTO.get) == "None of the conditions match"


def test_a_missing_detail_is_named():
    def look_up(name):
        raise MissingValue(name)

    assert why_not("exif.iso > 5", look_up) == "It has no ISO"
    assert why_not(build("and", [("taken", "on", "2026-01-31")]), look_up) == "It has no date taken"


def test_a_plan_counts_the_photos_that_match(photos):
    for number, wide in enumerate((100, 200, 300)):
        make_jpeg(photos / f"{number}.jpg", (wide, 50))
    built = chain(
        ("filter", {"condition": "width > 100"}),
        ("resize", {"width": "50 %"}),
        ("filter", {"condition": "width > 100"}),
        ("save", {}),
    )
    assert make_plan(built, find_images([photos])).filtered == {"/0": [2, 1], "/2": [1, 1]}
