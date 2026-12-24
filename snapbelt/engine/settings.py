"""How a step describes its settings, and how those settings become values for one image."""

import math
import re
from dataclasses import dataclass
from pathlib import Path

from .conditions import mistake
from .curves import parse_curve
from .errors import SnapBeltError
from .expressions import FUNCTIONS, NAMES, Expression, Template

UNITS = {"px": None, "%": None, "mm": 1 / 25.4, "cm": 1 / 2.54, "in": 1.0}
DEFAULT_DPI = 96


@dataclass(frozen=True)
class Field:
    """One setting. The settings panel, the checks and the chain file all come from this."""

    key: str
    label: str
    kind: str  # number, length, choice, switch, text, lines, colour, condition, file, font or curve
    default: object
    choices: tuple = ()  # (value, label) pairs, for a choice
    low: float | None = None
    high: float | None = None
    optional: bool = False
    shown_if: tuple = ()  # (key, values): only used while that setting has one of those values
    help: str = ""
    files: str = ""  # for a file: images or profiles

    def used(self, settings):
        return not self.shown_if or settings[self.shown_if[0]] in self.shown_if[1]

    def check(self, value):
        """Raise SnapBeltError if the value cannot be used."""
        try:
            self._check(value)
        except SnapBeltError as error:
            if self.kind in ("length", "number") and not self._is_number(value) and not is_formula(value):
                raise SnapBeltError(self._example()) from error
            raise

    @staticmethod
    def _is_number(value):
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError):
            return False

    def _example(self):
        """What to type, for a mistake that is not in a formula."""
        if self.kind == "length":
            return "Type a size, such as 800 px or 50 %."
        if None not in (self.low, self.high):
            return f"Type a number from {self.low:g} to {self.high:g}."
        return "Type a number."

    def _check(self, value):
        if self.optional and value in ("", None):
            return
        if self.kind == "choice":
            if value not in [c[0] for c in self.choices]:
                raise SnapBeltError(f'"{value}" is not one of the choices.')
        elif self.kind == "switch":
            if not isinstance(value, bool):
                raise SnapBeltError("This must be on or off.")
        elif self.kind == "colour":
            parse_colour(value)
        elif self.kind == "curve":
            parse_curve(value)
        elif self.kind == "font":
            if value:
                from .fonts import find

                find(value)
        elif self.kind == "file":
            if not isinstance(value, str) or not value:
                raise SnapBeltError("Choose a file.")
            if not Path(value).expanduser().is_file():
                raise SnapBeltError(f"The file was not found: {value}")
        elif self.kind in ("text", "lines"):
            if not isinstance(value, str):
                raise SnapBeltError("This must be text.")
            Template(value)
        elif self.kind == "length":
            split_length(value)
        elif isinstance(value, bool) or not isinstance(value, (int, float, str)):
            raise SnapBeltError("This must be a number or an expression.")
        else:
            expression = Expression(value)
            if self.kind == "condition" and mistake(value):
                raise SnapBeltError(mistake(value))
            if not expression.names and "random" not in expression.text and self.kind == "number":
                self.limit(expression.evaluate(lambda name: None))

    def limit(self, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise SnapBeltError(f'"{value}" is not a number.')
        if self.low is not None and value < self.low:
            raise SnapBeltError(f"{value:g} is too low. The lowest value is {self.low:g}.")
        if self.high is not None and value > self.high:
            raise SnapBeltError(f"{value:g} is too high. The highest value is {self.high:g}.")
        return value


def is_formula(value):
    """Whether someone meant this as a formula, so that the exact mistake helps more than an example."""
    text = str(value).strip().lstrip("-")
    words = re.findall(r"[a-z.]+", text)
    return bool(re.search(r"[-+*/()<>=]", text)) or any(word in NAMES or word in FUNCTIONS for word in words)


def split_length(value):
    """Split "50 %" into its expression and unit. A length with no unit is in pixels."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise SnapBeltError("This must be a size, for example 1920 px or 50 %.")
    found = re.fullmatch(r"(.*?)\s*(px|%|mm|cm|in)?", str(value).strip(), re.DOTALL)
    return Expression(found[1]), found[2] or "px"


def parse_colour(value):
    """Turn #rrggbb, #rrggbbaa or transparent into (red, green, blue, alpha)."""
    if value == "transparent":
        return (0, 0, 0, 0)
    if isinstance(value, str) and re.fullmatch(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{8})", value):
        numbers = [int(value[i : i + 2], 16) for i in range(1, len(value), 2)]
        return tuple(numbers + [255] * (4 - len(numbers)))
    raise SnapBeltError(f'"{value}" is not a colour. Use a form such as #ffffff, or transparent.')


class Values:
    """A step's settings, worked out for one image."""

    def __init__(self, fields, settings, look_up, seed, scale=1, image=None):
        self.fields = {f.key: f for f in fields}
        self.settings = settings
        self.look_up = look_up
        self.seed = seed
        self.scale = scale  # below 1 for a reduced preview copy
        self.photo_scale = scale  # of the photo, where a preview draws the file at another scale
        self.image = image  # the Shape or Picture that these values are for
        self.kept = {}  # work that one part of a step can leave for the next

    def naming(self, **names):
        """The same values, with more names, such as piece."""
        return Values(
            self.fields.values(),
            self.settings,
            lambda name: names[name] if name in names else self.look_up(name),
            self.seed,
            self.scale,
            self.image,
        )

    def __getitem__(self, key):
        return self.settings[key]

    def _named(self, key, work):
        try:
            return work()
        except SnapBeltError as error:
            raise type(error)(f"{self.fields[key].label}: {error}") from None

    def is_set(self, key):
        return self.settings[key] not in ("", None)

    def number(self, key):
        def work():
            value = Expression(self.settings[key]).evaluate(self.look_up, f"{self.seed}|{key}")
            return self.fields[key].limit(value)

        return self._named(key, work)

    def length(self, key, whole, dpi):
        """A length in pixels. whole is the size that 100 % stands for."""

        def work():
            expression, unit = split_length(self.settings[key])
            value = self.fields[key].limit(expression.evaluate(self.look_up, f"{self.seed}|{key}"))
            if unit == "%":
                return value * whole / 100
            return self.scale * (value if unit == "px" else value * UNITS[unit] * (dpi or DEFAULT_DPI))

        return self._named(key, work)

    def condition(self, key):
        def work():
            return bool(Expression(self.settings[key]).evaluate(self.look_up, f"{self.seed}|{key}"))

        return self._named(key, work)

    def text(self, key, clean=str):
        def work():
            return Template(self.settings[key]).render(self.look_up, f"{self.seed}|{key}", clean)

        return self._named(key, work)

    def path(self, key):
        return Path(self.settings[key]).expanduser()

    def colour(self, key):
        return self._named(key, lambda: parse_colour(self.settings[key]))
