"""Steps that choose part of the picture. Later colour and effect steps then change only that part."""

import math
from dataclasses import replace

import cv2
import numpy as np

from ..engine.errors import SnapBeltError
from ..engine.settings import Field
from .base import StepType
from .effects import soften
from .size import ANCHOR_CHOICES, ANCHORS, with_unit

USE = Field(
    "use",
    "If something is selected already",
    "choice",
    "new",
    (
        ("new", "Replace that selection"),
        ("add", "Add to it"),
        ("remove", "Take this away from it"),
        ("overlap", "Keep only the overlap"),
    ),
)
FEATHER = Field("feather", "Soft edge", "length", "0 px", low=0, help="A percentage is of the photo's shorter side.")


def feathered(mask, values, picture, key="feather"):
    wide = values.length(key, min(picture.width, picture.height), picture.dpi)
    return soften(mask, wide / 2) if wide > 0 else mask


class Select(StepType):
    """A step that makes a selection. mask() returns it, from 0 to 255."""

    group, selects = "Selection", True
    compare, memory = "after", 25

    @classmethod
    def predict(cls, shape, values):
        return replace(shape, selected=True)

    @classmethod
    def mask(cls, picture, values):
        raise NotImplementedError

    @classmethod
    def apply(cls, picture, values):
        new, old, use = feathered(cls.mask(picture, values), values, picture), picture.mask, values["use"]
        if use == "remove":
            new = 255 - new if old is None else np.minimum(old, 255 - new)
        elif old is not None and use != "new":
            new = np.maximum(old, new) if use == "add" else np.minimum(old, new)
        return replace(picture, mask=new)


class SelectArea(Select):
    kind, label = "select-area", "Select area"
    about = "Later colour and effect steps change only the selected part, until a step moves or resizes the photo."
    fields = (
        Field("shape", "Shape", "choice", "rectangle", (("rectangle", "Rectangle"), ("ellipse", "Ellipse"))),
        Field("width", "Width", "length", "50 %", low=0.01),
        Field("height", "Height", "length", "50 %", low=0.01),
        Field("position", "Position", "choice", "centre", ANCHOR_CHOICES),
        Field("across", "Move right", "length", "0 px", help="A negative value moves it to the left."),
        Field("down", "Move down", "length", "0 px", help="A negative value moves it up."),
        FEATHER,
        USE,
    )

    @classmethod
    def summary(cls, settings):
        size = f"{with_unit(settings['width'])} × {with_unit(settings['height'])}"
        return f"{settings['shape'].capitalize()}, {size}, {settings['position'].replace('-', ' ')}"

    @classmethod
    def mask(cls, picture, values):
        w, h = picture.width, picture.height
        wide, high = values.length("width", w, picture.dpi), values.length("height", h, picture.dpi)
        across, down = ANCHORS[values["position"]]
        left = (w - wide) * across + values.length("across", w, picture.dpi)
        top = (h - high) * down + values.length("down", h, picture.dpi)
        x, y = np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32)
        if values["shape"] == "rectangle":  # how much of each pixel is inside
            cols = np.clip(np.minimum(x + 1, left + wide) - np.maximum(x, left), 0, 1)
            rows = np.clip(np.minimum(y + 1, top + high) - np.maximum(y, top), 0, 1)
            return np.rint(rows[:, None] * cols * 255).astype(np.uint8)
        a, b = wide / 2, high / 2
        u, v = (x + 0.5 - left - a) / a, ((y + 0.5 - top - b) / b)[:, None]
        far = np.sqrt(u * u + v * v)
        steep = np.sqrt((u / a) ** 2 + (v / b) ** 2)  # turns the result into a distance in pixels
        return np.rint(np.clip((1 - far) * far / np.maximum(steep, 1e-9) + 0.5, 0, 1) * 255).astype(np.uint8)


class SelectChannel(Select):
    kind, label = "select-channel", "Select by channel"
    _levels = ("red", "green", "blue", "saturation", "brightness", "opacity")
    fields = (
        Field(
            "channel",
            "Look at",
            "choice",
            "brightness",
            (
                ("brightness", "Brightness"),
                ("hue", "Hue"),
                ("saturation", "Saturation"),
                ("red", "Red"),
                ("green", "Green"),
                ("blue", "Blue"),
                ("opacity", "Opacity"),
            ),
        ),
        Field("low", "From", "number", 60, low=0, high=100, shown_if=("channel", _levels)),
        Field("high", "To", "number", 100, low=0, high=100, shown_if=("channel", _levels)),
        Field(
            "hue",
            "Hue",
            "number",
            210,
            low=0,
            high=360,
            shown_if=("channel", ("hue",)),
            help="0 is red, 60 yellow, 120 green, 180 cyan, 240 blue and 300 magenta.",
        ),
        Field("spread", "Spread", "number", 30, low=0, high=180, shown_if=("channel", ("hue",))),
        Field("soft", "Blend", "number", 10, low=0, high=100, help="How gradually the selection starts and ends."),
        FEATHER,
        USE,
    )

    @classmethod
    def summary(cls, settings):
        name = settings["channel"].capitalize()
        if settings["channel"] == "hue":
            return f"Hue {settings['hue']}°, {settings['spread']}° each way"
        return f"{name} from {settings['low']} to {settings['high']}"

    @classmethod
    def mask(cls, picture, values):
        channel, soft = values["channel"], values.number("soft")
        rgb = np.ascontiguousarray(picture.pixels[:, :, :3])
        grey = None
        if channel == "opacity":
            one = picture.pixels[:, :, 3] if picture.has_alpha else np.full(rgb.shape[:2], 255, np.uint8)
        elif channel in ("red", "green", "blue"):
            one = rgb[:, :, ("red", "green", "blue").index(channel)]
        else:
            hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV_FULL)
            one = hsv[:, :, ("hue", "saturation", "brightness").index(channel)]
            grey = hsv[:, :, 1]
        if channel == "hue":
            away = np.abs((np.arange(256) * 360 / 256 - values.number("hue") + 180) % 360 - 180)
            reach, slope = values.number("spread"), max(soft * 1.8, 1.5)
            chosen = np.clip((reach + slope - away) / slope, 0, 1)
            # Grey has no hue of its own, so it fades out of the selection.
            seen = np.clip((np.arange(256) - 10) / 30, 0, 1)
            return cv2.multiply(cv2.LUT(one, np.rint(chosen * 255).astype(np.uint8)),
                                cv2.LUT(grey, np.rint(seen * 255).astype(np.uint8)), scale=1 / 255)  # fmt: skip
        low, high = values.number("low"), values.number("high")
        if low > high:
            raise SnapBeltError("From must not be higher than To.")
        level, slope = np.arange(256) / 2.55, max(soft, 0.2)
        chosen = np.minimum((level - low + slope) / slope, (high + slope - level) / slope)
        return cv2.LUT(np.ascontiguousarray(one), np.rint(np.clip(chosen, 0, 1) * 255).astype(np.uint8))


class SelectGradient(Select):
    kind, label = "select-gradient", "Select by gradient"
    fields = (
        Field(
            "towards",
            "Strongest at",
            "choice",
            "top",
            (
                *((k, name) for k, name in ANCHOR_CHOICES if k != "centre"),
                ("centre", "Centre"),
                ("edges", "Edges, all round"),
            ),
        ),
        Field("start", "Starts at", "number", 0, low=0, high=100, help="Nothing is selected before this point."),
        Field("end", "Full from", "number", 100, low=0, high=100, help="Everything is selected after this point."),
        FEATHER,
        USE,
    )

    @classmethod
    def summary(cls, settings):
        return f"{settings['towards'].replace('-', ' ').capitalize()}, {settings['start']} to {settings['end']} %"

    @classmethod
    def mask(cls, picture, values):
        start, end = values.number("start") / 100, values.number("end") / 100
        if start > end:
            raise SnapBeltError("Starts at must not be higher than Full from.")
        w, h, towards = picture.width, picture.height, values["towards"]
        x = (np.arange(w, dtype=np.float32) + 0.5) / w
        y = ((np.arange(h, dtype=np.float32) + 0.5) / h)[:, None]
        if towards in ("centre", "edges"):
            far = np.sqrt((2 * x - 1) ** 2 + (2 * y - 1) ** 2) / math.sqrt(2)
            along = far if towards == "edges" else 1 - far
        else:
            a, b = (2 * side - 1 for side in ANCHORS[towards])
            along = ((x if a >= 0 else 1 - x) * abs(a) + (y if b >= 0 else 1 - y) * abs(b)) / (abs(a) + abs(b))
        along = np.broadcast_to(along, (h, w))
        return np.rint(np.clip((along - start) / max(end - start, 1e-6), 0, 1) * 255).astype(np.uint8)


class ChangeSelection(StepType):
    kind, label, group = "change-selection", "Change selection", "Selection"
    selects, compare = True, "after"
    fields = (
        Field(
            "change",
            "What to do",
            "choice",
            "invert",
            (
                ("invert", "Swap selected and not selected"),
                ("feather", "Soften the edge"),
                ("grow", "Make it larger"),
                ("shrink", "Make it smaller"),
                ("clear", "Clear it, so steps change the whole photo"),
            ),
        ),
        Field(
            "by",
            "By",
            "length",
            "2 %",
            low=0,
            shown_if=("change", ("feather", "grow", "shrink")),
            help="A percentage is of the photo's shorter side.",
        ),
    )

    @classmethod
    def summary(cls, settings):
        by = with_unit(settings["by"])
        words = {"invert": "Swap", "feather": f"Soften by {by}", "grow": f"Larger by {by}", "clear": "Clear"}
        return words.get(settings["change"], f"Smaller by {by}")

    @classmethod
    def predict(cls, shape, values):
        if values["change"] == "clear":
            return replace(shape, selected=False)
        if not shape.selected:
            raise SnapBeltError("Nothing is selected here. Add a Select step before this one.")
        return shape

    @classmethod
    def apply(cls, picture, values):
        change, mask = values["change"], picture.mask
        if change == "clear":
            return replace(picture, mask=None)
        if mask is None:
            raise SnapBeltError("Nothing is selected here. Add a Select step before this one.")
        if change == "invert":
            return replace(picture, mask=255 - mask)
        if change == "feather":
            return replace(picture, mask=feathered(mask, values, picture, "by"))
        by = values.length("by", min(picture.width, picture.height), picture.dpi)
        grow = change == "grow"
        # The distance to the edge gives the same result for any size, at the same speed.
        outside = (mask <= 127 if grow else mask > 127).astype(np.uint8)
        if by <= 0 or outside.all() or not outside.any():
            return picture
        near = np.rint(np.clip(by + 1 - cv2.distanceTransform(outside, cv2.DIST_L2, 5), 0, 1) * 255).astype(np.uint8)
        return replace(picture, mask=np.maximum(mask, near) if grow else np.minimum(mask, 255 - near))


SELECTION_STEPS = (SelectArea, SelectChannel, SelectGradient, ChangeSelection)
