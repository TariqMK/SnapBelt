"""Expressions and {tags}: right answers, clear errors and no way to run code."""

from datetime import datetime

import pytest

from snapbelt.engine.errors import MissingValue, SnapBeltError
from snapbelt.engine.expressions import Expression, Template
from snapbelt.engine.settings import split_length

VALUES = {
    "width": 1000,
    "height": 500,
    "name": "IMG_7",
    "index": 7,
    "date": datetime(2025, 3, 4, 5, 6, 7),
    "ext": "jpg",
}


def look_up(name):
    if name not in VALUES:
        raise MissingValue(name)
    return VALUES[name]


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("width >= 800 and height >= 600", False),
        ("width >= 800 or height >= 600", True),
        ("not (ext == 'png')", True),
        ("width / 2 + 10 * 3", 530),
        ("width // 300 + width % 300", 103),
        ("-width", -1000),
        ("100 < height < 600", True),
        ("contains(name, 'img')", True),
        ("year(date) == 2025 and month(date) == 3", True),
        ("min(width, height, 20)", 20),
        ("has(exif.iso)", False),
        ("has(name)", True),
    ],
)
def test_answers(text, answer):
    assert Expression(text).evaluate(look_up) == answer


@pytest.mark.parametrize(
    "text",
    [
        "__import__('os').system('x')", "open('x')", "().__class__", "name.upper()", "[1, 2]", "lambda: 1", "2 ** 99999",
        "width if 1 else 2", "f'{width}'", "None", "width = 5", "", "1 +", "nothing", "random(1)", "x" * 2000, "(" * 900,
        "exif.nothing", "name[0]", "(a := 1)", "b'x'", "1j",
    ],
)  # fmt: skip
def test_refused(text):
    with pytest.raises(SnapBeltError):
        Expression(text)


@pytest.mark.parametrize(
    "text", ["width / 0", "name * 999999999", "name + 1", "name < 5", "lower(width)", "1e308 * 10 % 0"]
)
def test_errors_are_in_words(text):
    with pytest.raises(SnapBeltError):
        Expression(text).evaluate(look_up)


def test_single_equals_gets_a_hint():
    with pytest.raises(SnapBeltError, match="Use == to compare"):
        Expression("ext = 'jpg'")


def test_random_is_fixed_by_its_seed():
    e = Expression("random(1, 1000000)")
    assert e.evaluate(look_up, "a") == e.evaluate(look_up, "a") != e.evaluate(look_up, "b")
    assert all(1 <= Expression("random(1, 3)").evaluate(look_up, str(i)) <= 3 for i in range(50))


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("{name}-{index:000}", "IMG_7-007"),
        ("{date:yyyy-MM-dd HH.mm}", "2025-03-04 05.06"),
        ("{date}", "2025-03-04"),
        ("{date:MMMM}", "March"),
        ("{{x}} {width/3}", "{x} 333.3"),
        ("{index + 100}", "107"),
        ("plain", "plain"),
    ],
)
def test_names(text, answer):
    assert Template(text).render(look_up) == answer


@pytest.mark.parametrize("text", ["{name", "name}", "{}", "{nope}"])
def test_bad_names(text):
    with pytest.raises(SnapBeltError):
        Template(text)


def test_cleaning_only_touches_filled_in_values():
    assert Template("a/{name}").render(lambda n: "x/../y", clean=lambda t: t.replace("/", "_")) == "a/x_.._y"


@pytest.mark.parametrize(
    ("text", "unit"), [("5", "px"), ("50 %", "%"), ("10cm", "cm"), ("random(1,5)%", "%"), (8, "px")]
)
def test_units(text, unit):
    assert split_length(text)[1] == unit
