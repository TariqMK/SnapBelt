"""Small, safe expressions for number fields and filters, and {tags} for names.

An expression is parsed by Python's own parser, then only the listed operations are walked.
Nothing is ever passed to eval, so a chain file cannot run code.
"""

import ast
import math
import operator
import random
import re
from datetime import datetime

from .errors import MissingValue, SnapBeltError, UnknownYet

MAX_LENGTH = 1000

NAMES = {
    "name": "File name without its ending",
    "ext": "File ending in lower case, for example jpg",
    "folder": "Name of the folder the image is in",
    "index": "Position in the list, starting at 1",
    "count": "Number of images in the run",
    "filesize": "File size in bytes",
    "width": "Current width in pixels",
    "height": "Current height in pixels",
    "piece": "Number of the piece, for steps that make many files",
    "row": "Row of the piece, for Split into grid",
    "column": "Column of the piece, for Split into grid",
    "ratio": "Width divided by height",
    "dpi": "Resolution in dots per inch",
    "alpha": "True if the image can be transparent",
    "date": "Date taken, or the file's modified date if there is none",
    "modified": "The file's modified date",
    "exif.make": "Camera maker",
    "exif.camera": "Camera model",
    "exif.lens": "Lens model",
    "exif.iso": "ISO speed",
    "exif.aperture": "Aperture, for example 2.8",
    "exif.exposure": "Exposure time in seconds",
    "exif.focal": "Focal length in millimetres",
    "exif.taken": "Date taken",
    "exif.artist": "Artist",
    "exif.copyright": "Copyright",
    "exif.title": "Image description",
}


def _text(value):
    if not isinstance(value, str):
        raise SnapBeltError("This function needs text.")
    return value


def _date(value):
    if not isinstance(value, datetime):
        raise SnapBeltError("This function needs a date.")
    return value


FUNCTIONS = {
    "min": (min, 2, 9),
    "max": (max, 2, 9),
    "abs": (abs, 1, 1),
    "round": (round, 1, 2),
    "floor": (math.floor, 1, 1),
    "ceil": (math.ceil, 1, 1),
    "contains": (lambda a, b: _text(b).casefold() in _text(a).casefold(), 2, 2),
    "startswith": (lambda a, b: _text(a).casefold().startswith(_text(b).casefold()), 2, 2),
    "endswith": (lambda a, b: _text(a).casefold().endswith(_text(b).casefold()), 2, 2),
    "lower": (lambda a: _text(a).lower(), 1, 1),
    "upper": (lambda a: _text(a).upper(), 1, 1),
    "length": (lambda a: len(_text(a)), 1, 1),
    "year": (lambda d: _date(d).year, 1, 1),
    "month": (lambda d: _date(d).month, 1, 1),
    "day": (lambda d: _date(d).day, 1, 1),
    "weekday": (lambda d: _date(d).isoweekday(), 1, 1),
    "hour": (lambda d: _date(d).hour, 1, 1),
}
# random(a, b) and has(x) need more than their values, so Expression handles them itself.
SPECIAL = {"random": 2, "has": 1}

BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
COMPARE = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class Expression:
    """One checked expression. Raises SnapBeltError straight away if it is not valid."""

    def __init__(self, text):
        self.text = str(text).strip()
        if not self.text:
            raise SnapBeltError("This field is empty.")
        if len(self.text) > MAX_LENGTH:
            raise SnapBeltError(f"This is longer than {MAX_LENGTH} characters.")
        try:
            self.tree = ast.parse(self.text, mode="eval").body
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            hint = " Use == to compare." if re.search(r"(?<![<>=!])=(?!=)", self.text) else ""
            raise SnapBeltError(f'"{self.text}" is not a valid expression.{hint}') from None
        self.names = set()
        self._check(self.tree)

    def _check(self, node):
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (int, float, str, bool)):
                raise SnapBeltError(f'"{self.text}" contains a value that is not allowed.')
        elif isinstance(node, (ast.Name, ast.Attribute)):
            name = self._name(node)
            if name not in NAMES:
                raise SnapBeltError(f'"{name}" is not a known name.')
            self.names.add(name)
        elif isinstance(node, ast.BinOp) and type(node.op) in BINARY:
            self._check(node.left)
            self._check(node.right)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Not)):
            self._check(node.operand)
        elif isinstance(node, ast.BoolOp):
            for value in node.values:
                self._check(value)
        elif isinstance(node, ast.Compare) and all(type(op) in COMPARE for op in node.ops):
            for value in [node.left, *node.comparators]:
                self._check(value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            name, given = node.func.id, len(node.args)
            if name in SPECIAL:
                low = high = SPECIAL[name]
            elif name in FUNCTIONS:
                _, low, high = FUNCTIONS[name]
            else:
                raise SnapBeltError(f'"{name}" is not a known function.')
            if not low <= given <= high:
                need = str(low) if low == high else f"{low} to {high}"
                raise SnapBeltError(f"{name}() needs {need} values, not {given}.")
            for value in node.args:
                self._check(value)
        else:
            raise SnapBeltError(f'"{self.text}" uses something SnapBelt does not support.')

    @staticmethod
    def _name(node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node.value, ast.Name):
            return f"{node.value.id}.{node.attr}"
        return node.attr

    def evaluate(self, look_up, seed=""):
        """Work out the value. look_up(name) gives each name's value for this image.

        The same seed always gives the same random values, so a preview matches the run.
        """
        try:
            return self._value(self.tree, look_up, random.Random(seed))
        except ZeroDivisionError:
            raise SnapBeltError(f'"{self.text}" divides by zero for this image.') from None
        except (TypeError, OverflowError, ValueError):
            raise SnapBeltError(f'"{self.text}" mixes values that do not go together.') from None

    def _value(self, node, look_up, rng):
        def value(child):
            return self._value(child, look_up, rng)

        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.Name, ast.Attribute)):
            return look_up(self._name(node))
        if isinstance(node, ast.BinOp):
            left, right = value(node.left), value(node.right)
            # Text times a huge number would fill the memory, so only text + text is allowed.
            joins = isinstance(node.op, ast.Add) and isinstance(left, str) and isinstance(right, str)
            if not joins and not (_is_number(left) and _is_number(right)):
                raise TypeError
            return BINARY[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp):
            inner = value(node.operand)
            if isinstance(node.op, ast.Not):
                return not inner
            return -inner if isinstance(node.op, ast.USub) else +inner
        if isinstance(node, ast.BoolOp):
            wanted = isinstance(node.op, ast.Or)
            return next((wanted for child in node.values if bool(value(child)) is wanted), not wanted)
        if isinstance(node, ast.Compare):
            left = value(node.left)
            for op, child in zip(node.ops, node.comparators, strict=True):
                right = value(child)
                if not COMPARE[type(op)](left, right):
                    return False
                left = right
            return True
        name = node.func.id
        if name == "has":
            try:
                return value(node.args[0]) not in (None, "")
            except MissingValue:
                return False
        if name == "random":
            low, high = value(node.args[0]), value(node.args[1])
            if isinstance(low, int) and isinstance(high, int):
                return rng.randint(min(low, high), max(low, high))
            return rng.uniform(low, high)
        return FUNCTIONS[name][0](*[value(child) for child in node.args])


DATE_PARTS = {
    "yyyy": "%Y", "yy": "%y", "MMMM": "%B", "MMM": "%b", "MM": "%m", "dddd": "%A", "ddd": "%a",
    "dd": "%d", "HH": "%H", "mm": "%M", "ss": "%S",
}  # fmt: skip


def format_value(value, style=""):
    """Turn a value into text for a name, using a style such as 000 or yyyy-MM-dd."""
    if isinstance(value, datetime):
        parts = "|".join(DATE_PARTS)
        return re.sub(parts, lambda m: value.strftime(DATE_PARTS[m[0]]), style or "yyyy-MM-dd")
    if isinstance(value, bool):
        return "yes" if value else "no"
    if _is_number(value):
        if style and set(style) == {"0"}:
            return f"{round(value):0{len(style)}d}"
        if style:
            raise SnapBeltError(f'"{style}" is not a number style. Use zeros, for example 000.')
        return str(int(value)) if float(value).is_integer() else f"{value:.4g}"
    return str(value)


class Template:
    """Text with {tags}, for example {name}-{index:000}. Use {{ and }} for real braces."""

    def __init__(self, text):
        self.text = str(text)
        self.parts = []
        literal, i = "", 0
        while i < len(self.text):
            char = self.text[i]
            if char in "{}" and self.text[i : i + 2] == char * 2:
                literal, i = literal + char, i + 2
            elif char == "{":
                end = self.text.find("}", i)
                if end < 0:
                    raise SnapBeltError(f'"{self.text}" has a {{ with no }} after it.')
                inside, _, style = self.text[i + 1 : end].partition(":")
                self.parts += [literal, (Expression(inside), style)]
                literal, i = "", end + 1
            elif char == "}":
                raise SnapBeltError(f'"{self.text}" has a }} with no {{ before it.')
            else:
                literal, i = literal + char, i + 1
        self.parts.append(literal)
        self.names = {n for p in self.parts if isinstance(p, tuple) for n in p[0].names}

    def render(self, look_up, seed="", clean=str):
        """Fill in the tags. clean() tidies each filled-in value, but not the text around it."""
        text = ""
        for part in self.parts:
            if isinstance(part, tuple):
                text += clean(format_value(part[0].evaluate(look_up, seed), part[1]))
            else:
                text += part
        return text


__all__ = ["FUNCTIONS", "NAMES", "Expression", "MissingValue", "Template", "UnknownYet"]
