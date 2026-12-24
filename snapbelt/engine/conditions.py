"""A Filter condition as rows, such as "Width is at least 2400 px", and back.

The chain file always has the expression, so chains work the same however they were made.
"""

import ast
import json
import re
from dataclasses import dataclass
from datetime import datetime

from .errors import MissingValue, SnapBeltError
from .expressions import Expression

DATE = "year(exif.taken) * 10000 + month(exif.taken) * 100 + day(exif.taken)"  # 2026-01-31 as 20260131
COMPARES = {
    "at least": ">=", "at most": "<=", "more than": ">", "less than": "<", "exactly": "==",
}  # fmt: skip
AFTER = {"after": ">", "before": "<", "on": "=="}
CONTAINS = {"contains": "contains", "does not contain": "contains"}
SHAPES = {
    ("is", "landscape"): "width > height",
    ("is", "portrait"): "height > width",
    ("is", "square"): "width == height",
    ("is not", "landscape"): "width <= height",
    ("is not", "portrait"): "height <= width",
    ("is not", "square"): "width != height",
}


@dataclass(frozen=True)
class Detail:
    """Something that a row can compare."""

    key: str
    label: str
    kind: str  # number, date, text or shape
    name: str  # in the expression
    ops: tuple
    example: str
    start: str = ""  # the value in a new row
    units: tuple = ()  # (unit, how many of the expression's units it is). The first one is shown


DETAILS = {
    d.key: d
    for d in (
        Detail("width", "Width", "number", "width", tuple(COMPARES), "2400 px", "1920 px", (("px", 1),)),
        Detail("height", "Height", "number", "height", tuple(COMPARES), "1600 px", "1080 px", (("px", 1),)),
        Detail("size", "File size", "number", "filesize", tuple(COMPARES), "5 MB", "5 MB",
               (("mb", 1_000_000), ("kb", 1000), ("gb", 1_000_000_000))),
        Detail("shape", "Shape", "shape", "", ("is", "is not"), "landscape", "landscape"),
        Detail("taken", "Date taken", "date", DATE, tuple(AFTER), "2026-01-31", f"{datetime.now():%Y}-01-01"),
        Detail("camera", "Camera", "text", "exif.camera", tuple(CONTAINS), "Canon"),
        Detail("iso", "ISO", "number", "exif.iso", tuple(COMPARES), "1600", "1600"),
        Detail("name", "File name", "text", "name", (*CONTAINS, "starts with", "ends with"), "IMG"),
    )
}  # fmt: skip
OPPOSITE = {
    "contains": "does not contain", "does not contain": "contains", "starts with": "does not start with",
    "ends with": "does not end with",
}  # fmt: skip
CALLS = {"starts with": "startswith", "ends with": "endswith", "contains": "contains", "does not contain": "contains"}


def _plain(number):
    return str(int(number)) if float(number).is_integer() else repr(round(number, 6))


def _number(detail, value):
    """The number that was typed, in the expression's units, or None."""
    found = re.fullmatch(r"\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*([a-z]*)\s*", value, re.IGNORECASE)
    units = dict(detail.units)
    if not found or (found[2] and found[2].lower() not in units):
        return None
    factor = units[found[2].lower()] if found[2] else detail.units[0][1] if detail.units else 1
    number = float(found[1].replace(",", "")) * factor
    return int(number) if number.is_integer() else number


def _day(value):
    try:
        return int(f"{datetime.strptime(value.strip(), '%Y-%m-%d'):%Y%m%d}")
    except ValueError:
        return None


def build(join, rows):
    """The expression for rows of (key, op, value). A value that cannot be used stays in it as text."""
    parts = []
    for key, op, value in rows:
        detail = DETAILS[key]
        if detail.kind == "shape":
            parts.append(SHAPES[op, value])
        elif detail.kind == "text":
            words = f"{CALLS[op]}({detail.name}, {json.dumps(value, ensure_ascii=False)})"
            parts.append(f"not {words}" if op == "does not contain" else words)
        else:
            number = _day(value) if detail.kind == "date" else _number(detail, value)
            right = json.dumps(value, ensure_ascii=False) if number is None else str(number)
            parts.append(f"{detail.name} {(AFTER if detail.kind == 'date' else COMPARES)[op]} {right}")
    return f" {join} ".join(parts)


def _same(node):
    return ast.dump(node)


_LEFT = {_same(Expression(d.name).tree): d for d in DETAILS.values() if d.name}
_SHAPES = {_same(Expression(text).tree): row for row, text in SHAPES.items()}


def _row(node):
    """One part of an expression as (key, op, value), or None."""
    shape = _SHAPES.get(_same(node))
    if shape:
        return "shape", *shape
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.comparators[0], ast.Constant):
        detail, value = _LEFT.get(_same(node.left)), node.comparators[0].value
        if not detail or detail.kind not in ("number", "date") or isinstance(value, bool):
            return None
        signs = AFTER if detail.kind == "date" else COMPARES
        sign = {ast.GtE: ">=", ast.LtE: "<=", ast.Gt: ">", ast.Lt: "<", ast.Eq: "=="}.get(type(node.ops[0]))
        op = next((op for op, s in signs.items() if s == sign), None)
        if not op:
            return None
        if isinstance(value, str):
            return detail.key, op, value
        if detail.kind == "date":
            text = str(value)
            day = f"{text[:4]}-{text[4:6]}-{text[6:]}"
            return (detail.key, op, day) if _day(day) == value else None
        unit, factor = detail.units[0] if detail.units else ("", 1)
        unit = unit.upper() if detail.key == "size" else unit
        return detail.key, op, f"{_plain(value / factor)} {unit}".strip()
    no = isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)
    call = node.operand if no else node
    if isinstance(call, ast.Call) and len(call.args) == 2 and isinstance(call.args[1], ast.Constant):
        detail, value = _LEFT.get(_same(call.args[0])), call.args[1].value
        if detail and detail.kind == "text" and isinstance(value, str):
            for op in detail.ops:
                if CALLS[op] == call.func.id and no == (op == "does not contain"):
                    return detail.key, op, value
    return None


def parse(text):
    """An expression as ("and" or "or", rows), or None if rows cannot say the same."""
    try:
        tree = Expression(text).tree
    except SnapBeltError:
        return None
    join, parts = "and", [tree]
    if isinstance(tree, ast.BoolOp):
        join, parts = "or" if isinstance(tree.op, ast.Or) else "and", tree.values
    rows = [_row(part) for part in parts]
    return None if None in rows else (join, rows)


def mistake(text):
    """What is wrong with the first row that cannot be used, or ""."""
    for key, _, value in (parse(text) or ("", ()))[1]:
        detail = DETAILS[key]
        if detail.kind == "number" and _number(detail, value) is None:
            return f"{detail.label}: type a number, such as {detail.example}."
        if detail.kind == "date" and _day(value) is None:
            return f"{detail.label}: type a date, such as {detail.example}."
        if detail.kind == "text" and not value.strip():
            return f"{detail.label}: type some text, such as {detail.example}."
    return ""


def _say(key, op, value):
    detail = DETAILS[key]
    if detail.kind == "text":
        return f"{op} “{value}”"
    return f"{op} {value}" if detail.kind == "shape" else f"is {op} {value}"


def words(text):
    """The condition in words, or as it is if rows cannot say the same."""
    found = parse(text)
    if not found:
        return str(text)
    return f" {found[0]} ".join(f"{DETAILS[key].label} {_say(key, op, value)}" for key, op, value in found[1])


def why_not(text, look_up):
    """Why an image does not match, in words. look_up gives the image's values."""
    join, rows = parse(text) or ("", ())
    for key, op, value in rows if join == "and" or len(rows) == 1 else ():
        detail = DETAILS[key]
        try:
            if Expression(build("and", [(key, op, value)])).evaluate(look_up):
                continue
            if detail.kind == "shape":
                wide, high = look_up("width"), look_up("height")
                now = "landscape" if wide > high else "portrait" if high > wide else "square"
                return f"It is {now}" + (f", not {value}" if op == "is" else "")
            now = look_up("exif.taken" if detail.kind == "date" else detail.name)
        except MissingValue:
            return f"It has no {detail.label if detail.key == 'iso' else detail.label.lower()}"
        if detail.kind == "text":
            return f"{detail.label} “{now}” {OPPOSITE[op]} “{value}”"
        if detail.kind == "date":
            now = f"{now:%Y-%m-%d}"
        else:
            unit, factor = detail.units[0] if detail.units else ("", 1)
            now = f"{round(now / factor, 2 if factor > 1 else 0):g}" if factor > 1 else _plain(now)
            now = f"{now} {unit.upper() if detail.key == 'size' else unit}".strip()
        return f"{detail.label} is {now}, not {op} {value}"
    return "None of the conditions match" if rows else ""
