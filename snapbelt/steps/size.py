"""Steps that change size and shape."""

import math
from dataclasses import replace

import cv2
import numpy as np
from PIL import Image

from ..engine.errors import SnapBeltError
from ..engine.files import MAX_PIXELS
from ..engine.settings import Field
from .base import StepType

ANCHORS = {
    "top-left": (0, 0), "top": (0.5, 0), "top-right": (1, 0),
    "left": (0, 0.5), "centre": (0.5, 0.5), "right": (1, 0.5),
    "bottom-left": (0, 1), "bottom": (0.5, 1), "bottom-right": (1, 1),
}  # fmt: skip
ANCHOR_CHOICES = tuple((key, key.replace("-", " ").capitalize()) for key in ANCHORS)


def with_unit(value):
    """ "50" as "50 px". Units and expressions stay as they are."""
    text = str(value).strip()
    return f"{text} px" if text.replace(".", "", 1).isdigit() else text


def whole_size(width, height):
    """Round a size to whole pixels and refuse one that cannot work."""
    width, height = max(1, round(width)), max(1, round(height))
    if width * height > MAX_PIXELS:
        raise SnapBeltError(f"The result would be {width} x {height} pixels, which is too large.")
    return width, height


class Mover(StepType):
    """A step that moves pixels, so it clears the selection."""

    group, moved = "Size and shape", True


class Resize(Mover):
    kind, label, group = "resize", "Resize", "Size and shape"
    resizes, compare = True, "after"
    fields = (
        Field(
            "mode",
            "Resize by",
            "choice",
            "size",
            (("size", "Width and height"), ("smaller", "Percent smaller"), ("larger", "Percent larger")),
        ),
        Field(
            "smaller",
            "Smaller by %",
            "number",
            50,
            low=1,
            high=99,
            shown_if=("mode", ("smaller",)),
            help="40 makes a photo of 1000 px 600 px wide. The height changes in the same way.",
        ),
        Field(
            "larger",
            "Larger by %",
            "number",
            50,
            low=1,
            high=400,
            shown_if=("mode", ("larger",)),
            help="40 makes a photo of 1000 px 1400 px wide. The height changes in the same way.",
        ),
        Field(
            "width",
            "Width",
            "length",
            "1920 px",
            low=0.01,
            optional=True,
            shown_if=("mode", ("size",)),
            help="Leave empty to follow the height.",
        ),
        Field(
            "height",
            "Height",
            "length",
            "",
            low=0.01,
            optional=True,
            shown_if=("mode", ("size",)),
            help="Leave empty to follow the width.",
        ),
        Field(
            "fit",
            "If both are set",
            "choice",
            "inside",
            (("inside", "Fit inside, keep proportions"), ("stretch", "Stretch to the exact size")),
            shown_if=("mode", ("size",)),
        ),
        Field("enlarge", "Make small images larger", "switch", False, shown_if=("mode", ("size",))),
        Field(
            "method",
            "Method",
            "choice",
            "sharp",
            (("sharp", "Sharp"), ("smooth", "Smooth"), ("fast", "Fast"), ("pixels", "Keep hard pixels")),
        ),
    )
    FILTERS = {
        "sharp": Image.Resampling.LANCZOS,
        "smooth": Image.Resampling.BICUBIC,
        "fast": Image.Resampling.BOX,
        "pixels": Image.Resampling.NEAREST,
    }

    @classmethod
    def problems(cls, settings):
        if settings["mode"] == "size" and settings["width"] in ("", None) and settings["height"] in ("", None):
            return ["Set a width, a height, or both."]
        return []

    @classmethod
    def summary(cls, settings):
        if settings["mode"] != "size":
            return f"{settings[settings['mode']]} % {settings['mode']}"
        sizes = [f"{name} {with_unit(settings[key])}" for key, name in (("width", "Width"), ("height", "Height"))
                 if settings[key] not in ("", None)]  # fmt: skip
        return ", ".join(sizes).replace(", H", ", h")

    @classmethod
    def new_size(cls, image, values):
        if values["mode"] != "size":
            share = values.number(values["mode"]) / 100
            scale = 1 - share if values["mode"] == "smaller" else 1 + share
            return whole_size(image.width * scale, image.height * scale)
        width = values.length("width", image.width, image.dpi) if values.is_set("width") else None
        height = values.length("height", image.height, image.dpi) if values.is_set("height") else None
        across = width / image.width if width else None
        down = height / image.height if height else None
        if across and down and values["fit"] == "inside":
            across = down = min(across, down)
        across, down = across or down, down or across
        if not values["enlarge"]:
            across, down = min(across, 1), min(down, 1)
        return whole_size(image.width * across, image.height * down)

    @classmethod
    def predict(cls, shape, values):
        if shape.width is None:
            return shape
        width, height = cls.new_size(shape, values)
        return replace(shape, width=width, height=height)

    @classmethod
    def apply(cls, picture, values):
        return cls.to_size(picture, cls.new_size(picture, values), values)

    @classmethod
    def to_size(cls, picture, size, values):
        if size == (picture.width, picture.height):
            return picture
        image = Image.fromarray(picture.pixels)
        method = cls.FILTERS[values["method"]]
        if picture.has_alpha and method != Image.Resampling.NEAREST:
            # Weigh colours by how solid they are, or hidden colours bleed into the edges.
            image = image.convert("RGBa").resize(size, method).convert("RGBA")
        else:
            image = image.resize(size, method)
        return picture.with_pixels(np.array(image))


class Crop(Mover):
    kind, label, group = "crop", "Crop or extend", "Size and shape"
    compare = "frame"
    fields = (
        Field(
            "mode",
            "Crop by",
            "choice",
            "size",
            (("size", "Size"), ("ratio", "Shape, such as 16:9"), ("edges", "Edges")),
        ),
        Field("width", "Width", "length", "100 %", low=0.01, shown_if=("mode", ("size",))),
        Field("height", "Height", "length", "100 %", low=0.01, shown_if=("mode", ("size",))),
        Field("ratio_width", "Shape width", "number", 1, low=0.01, shown_if=("mode", ("ratio",))),
        Field("ratio_height", "Shape height", "number", 1, low=0.01, shown_if=("mode", ("ratio",))),
        Field(
            "ratio_by",
            "Reach the shape by",
            "choice",
            "crop",
            (("crop", "Cutting off the extra"), ("extend", "Adding space")),
            shown_if=("mode", ("ratio",)),
        ),
        Field("anchor", "Keep", "choice", "centre", ANCHOR_CHOICES, shown_if=("mode", ("size", "ratio"))),
        *(
            Field(
                side,
                side.capitalize(),
                "length",
                "0 px",
                shown_if=("mode", ("edges",)),
                help="Cuts this much off. A negative value adds space.",
            )
            for side in ("left", "top", "right", "bottom")
        ),
        Field("fill", "Colour of added space", "colour", "#ffffff"),
    )

    @classmethod
    def summary(cls, settings):
        if settings["mode"] == "edges":
            return "Edges"
        size = f"{settings['ratio_width']}:{settings['ratio_height']}"
        if settings["mode"] == "size":
            size = f"{with_unit(settings['width'])} × {with_unit(settings['height'])}"
        return f"{size}, {settings['anchor'].replace('-', ' ')}"

    @classmethod
    def frame(cls, picture, values):
        w, h = picture.width, picture.height
        left, top, right, bottom = cls.box(picture, values)
        if left < 0 or top < 0 or right > w or bottom > h:
            return None  # space is added, so there is nothing to frame
        return left / w, top / h, right / w, bottom / h

    @classmethod
    def box(cls, image, values):
        """The new edges, as left, top, right, bottom in the old image. They can lie outside it."""
        w, h = image.width, image.height
        if values["mode"] == "edges":
            left, right = (values.length(k, w, image.dpi) for k in ("left", "right"))
            top, bottom = (values.length(k, h, image.dpi) for k in ("top", "bottom"))
            box = round(left), round(top), w - round(right), h - round(bottom)
            if box[2] <= box[0] or box[3] <= box[1]:
                raise SnapBeltError("This would cut off the whole image.")
            whole_size(box[2] - box[0], box[3] - box[1])
            return box
        if values["mode"] == "size":
            size = values.length("width", w, image.dpi), values.length("height", h, image.dpi)
        else:
            ratio = values.number("ratio_width") / values.number("ratio_height")
            wide = w / h > ratio
            keep_height = wide if values["ratio_by"] == "crop" else not wide
            size = (h * ratio, h) if keep_height else (w, w / ratio)
        new_w, new_h = whole_size(*size)
        across, down = ANCHORS[values["anchor"]]
        left, top = math.floor((w - new_w) * across), math.floor((h - new_h) * down)
        return left, top, left + new_w, top + new_h

    @staticmethod
    def adds_clear_space(image, values, box):
        extends = box[0] < 0 or box[1] < 0 or box[2] > image.width or box[3] > image.height
        return extends and values.colour("fill")[3] < 255

    @classmethod
    def predict(cls, shape, values):
        if shape.width is None:
            return shape
        box = cls.box(shape, values)
        alpha = shape.has_alpha or cls.adds_clear_space(shape, values, box)
        return replace(shape, width=box[2] - box[0], height=box[3] - box[1], has_alpha=alpha)

    @classmethod
    def apply(cls, picture, values):
        left, top, right, bottom = box = cls.box(picture, values)
        w, h = picture.width, picture.height
        if box == (0, 0, w, h):
            return picture
        inside = picture.pixels[max(top, 0) : min(bottom, h), max(left, 0) : min(right, w)]
        if left >= 0 and top >= 0 and right <= w and bottom <= h:
            return picture.with_pixels(inside.copy())
        channels = 4 if picture.has_alpha or cls.adds_clear_space(picture, values, box) else 3
        canvas = np.empty((bottom - top, right - left, channels), np.uint8)
        canvas[:] = values.colour("fill")[:channels]
        y, x = max(-top, 0), max(-left, 0)
        area = canvas[y : y + inside.shape[0], x : x + inside.shape[1]]
        if channels == 4:
            area[:, :, 3] = 255
        area[:, :, : inside.shape[2]] = inside
        return picture.with_pixels(canvas)


class Rotate(Mover):
    kind, label, group = "rotate", "Rotate", "Size and shape"
    memory = 40
    fields = (
        Field("angle", "Angle", "number", 90, low=-3600, high=3600, help="Degrees clockwise."),
        Field("grow", "Grow to fit the whole image", "switch", True),
        Field("fill", "Colour of empty corners", "colour", "#ffffff"),
    )

    @classmethod
    def summary(cls, settings):
        angle = settings["angle"]
        return f"{angle}° clockwise" if isinstance(angle, (int, float)) else str(angle)

    @staticmethod
    def quarter_turns(angle):
        """How many quarter turns this is, or None. Quarter turns move pixels without blurring them."""
        return round(angle / 90) % 4 if angle % 90 == 0 else None

    @classmethod
    def new_size(cls, image, angle, grow):
        if not grow:
            return image.width, image.height
        turns = cls.quarter_turns(angle)
        if turns is not None:
            return (image.height, image.width) if turns % 2 else (image.width, image.height)
        a = math.radians(angle)
        sin, cos = abs(math.sin(a)), abs(math.cos(a))
        return whole_size(
            math.ceil(image.width * cos + image.height * sin - 1e-6),
            math.ceil(image.width * sin + image.height * cos - 1e-6),
        )

    @classmethod
    def predict(cls, shape, values):
        if shape.width is None:
            return shape
        angle = values.number("angle")
        width, height = cls.new_size(shape, angle, values["grow"])
        moves = angle % 360 != 0 and (cls.quarter_turns(angle) is None or not values["grow"])
        alpha = shape.has_alpha or (moves and values.colour("fill")[3] < 255)
        return replace(shape, width=width, height=height, has_alpha=alpha)

    @classmethod
    def apply(cls, picture, values):
        angle = values.number("angle")
        if angle % 360 == 0:
            return picture
        turns = cls.quarter_turns(angle)
        if turns is not None and (values["grow"] or turns == 2):
            pixels = np.rot90(picture.pixels, -turns)
            if values.colour("fill")[3] < 255 and not values["grow"] and not picture.has_alpha:
                pixels = np.dstack([pixels, np.full(pixels.shape[:2], 255, np.uint8)])
            return picture.with_pixels(pixels)
        return cls.turn(picture, angle, values["grow"], values.colour("fill"))

    @classmethod
    def turn(cls, picture, angle, grow, fill):
        width, height = cls.new_size(picture, angle, grow)
        # Turn colour and opacity together, so edges blend cleanly into any corner colour.
        image = Image.fromarray(picture.pixels).convert("RGBA").convert("RGBa")
        centre = (picture.width - 1) / 2, (picture.height - 1) / 2
        matrix = cv2.getRotationMatrix2D(centre, -angle, 1.0)
        matrix[:, 2] += (width - 1) / 2 - centre[0], (height - 1) / 2 - centre[1]
        turned = cv2.warpAffine(np.array(image), matrix, (width, height), flags=cv2.INTER_LINEAR)
        turned = Image.frombuffer("RGBa", (width, height), turned.tobytes(), "raw", "RGBa", 0, 1).convert("RGBA")
        keep_alpha = picture.has_alpha or fill[3] < 255
        turned = Image.alpha_composite(Image.new("RGBA", turned.size, fill), turned)
        return picture.with_pixels(np.array(turned if keep_alpha else turned.convert("RGB")))


class Flip(Mover):
    kind, label, group = "flip", "Flip", "Size and shape"
    fields = (
        Field(
            "way",
            "Flip",
            "choice",
            "across",
            (("across", "Left to right"), ("down", "Top to bottom"), ("both", "Both")),
        ),
    )

    @classmethod
    def summary(cls, settings):
        return dict(cls.fields[0].choices).get(settings["way"], "")

    @classmethod
    def apply(cls, picture, values):
        across, down = (-1 if values["way"] in (way, "both") else 1 for way in ("across", "down"))
        return picture.with_pixels(picture.pixels[::down, ::across])


class AutoCrop(Mover):
    kind, label, group = "auto-crop", "Auto crop", "Size and shape"
    compare = "frame"
    fields = (
        Field(
            "tolerance",
            "Tolerance",
            "number",
            8,
            low=0,
            high=100,
            help="How different the colours in a border can be. Raise it if part of a border is left.",
        ),
        Field("keep", "Border to keep", "length", "0 px", low=0),
    )

    @classmethod
    def summary(cls, settings):
        return f"Plain borders, tolerance {settings['tolerance']}"

    @staticmethod
    def border(lines, reach):
        """How many lines at the start look like the first one."""
        first = np.median(lines[0], axis=0)
        for start in range(0, len(lines), 64):
            part = lines[start : start + 64].astype(np.int16)
            plain = (np.abs(part - first.astype(np.int16)).max(axis=2) <= reach).mean(axis=1) >= 0.995
            if not plain.all():
                return start + int(plain.argmin())
        return len(lines)

    @classmethod
    def box(cls, picture, values):
        pixels, reach = picture.pixels, values.number("tolerance") * 2.55
        if picture.has_alpha:  # hidden colours in clear areas must not count
            pixels = np.array(Image.fromarray(pixels).convert("RGBa"))
        left, top, right, bottom = 0, 0, picture.width, picture.height
        for _ in range(4):  # cutting one side can make the next one plain
            before = left, top, right, bottom
            top += cls.border(pixels[top:bottom, left:right], reach)
            if top >= bottom:
                return 0, 0, picture.width, picture.height  # one plain colour: there is nothing to find
            bottom -= cls.border(pixels[top:bottom, left:right][::-1], reach)
            left += cls.border(pixels[top:bottom, left:right].swapaxes(0, 1), reach)
            if left >= right:
                return 0, 0, picture.width, picture.height
            right -= cls.border(pixels[top:bottom, left:right].swapaxes(0, 1)[::-1], reach)
            if before == (left, top, right, bottom):
                break
        keep = round(values.length("keep", min(picture.width, picture.height), picture.dpi))
        return (
            max(left - keep, 0),
            max(top - keep, 0),
            min(right + keep, picture.width),
            min(bottom + keep, picture.height),
        )

    @classmethod
    def frame(cls, picture, values):
        left, top, right, bottom = cls.box(picture, values)
        return left / picture.width, top / picture.height, right / picture.width, bottom / picture.height

    @classmethod
    def predict(cls, shape, values):
        return replace(shape, width=None, height=None)

    @classmethod
    def apply(cls, picture, values):
        left, top, right, bottom = cls.box(picture, values)
        if (right - left, bottom - top) == (picture.width, picture.height):
            return picture
        return picture.with_pixels(picture.pixels[top:bottom, left:right].copy())


class Straighten(Mover):
    kind, label, group = "straighten", "Straighten scan", "Size and shape"
    memory = 40
    fields = (
        Field(
            "limit", "Largest turn", "number", 10, low=1, high=20, help="In degrees. A larger tilt is not corrected."
        ),
        Field("grow", "Grow to fit the whole image", "switch", True),
        Field("fill", "Colour of empty corners", "colour", "#ffffff"),
    )

    @classmethod
    def summary(cls, settings):
        return f"Up to {settings['limit']}°"

    @staticmethod
    def tilt(picture, limit):
        """How far lines of text or straight edges lean, in degrees clockwise. 0 if that is not clear."""
        size = 1000 / max(picture.width, picture.height)
        grey = cv2.cvtColor(np.ascontiguousarray(picture.pixels[:, :, :3]), cv2.COLOR_RGB2GRAY)
        if size < 1:
            grey = cv2.resize(grey, None, fx=size, fy=size, interpolation=cv2.INTER_AREA)
        # Dark marks on their surroundings: writing, lines and edges, but not large dark areas.
        marks = cv2.morphologyEx(grey, cv2.MORPH_BLACKHAT, np.ones((15, 15), np.uint8))
        level = max(20, cv2.threshold(marks, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[0])
        y, x = np.nonzero(marks > level)
        if len(x) < 200:
            return 0.0
        gap = len(x) // 60_000 + 1
        x, y = x[::gap] - grey.shape[1] / 2, y[::gap] - grey.shape[0] / 2

        def score(angle):
            """High when the marks fall into sharp rows."""
            a = math.radians(angle)
            rows = np.bincount((y * math.cos(a) - x * math.sin(a) + 2000).astype(int))
            return float((np.diff(rows.astype(float)) ** 2).sum())

        coarse = np.arange(-limit, limit + 0.01, 0.5)
        scores = np.array([score(a) for a in coarse])
        best = coarse[scores.argmax()]
        if scores.max() < 1.5 * np.median(scores):
            return 0.0
        for step in (0.1, 0.02):
            near = best + np.arange(-5, 6) * step
            best = near[np.argmax([score(a) for a in near])]
        return float(best) if 0.04 < abs(best) <= limit else 0.0

    @classmethod
    def predict(cls, shape, values):
        alpha = shape.has_alpha or values.colour("fill")[3] < 255
        if values["grow"]:
            return replace(shape, width=None, height=None, has_alpha=alpha)
        return replace(shape, has_alpha=alpha)

    @classmethod
    def apply(cls, picture, values):
        tilt, fill = cls.tilt(picture, values.number("limit")), values.colour("fill")
        if tilt:
            return Rotate.turn(picture, -tilt, values["grow"], fill)
        if fill[3] < 255 and not picture.has_alpha:
            return picture.with_pixels(np.dstack([picture.pixels, np.full(picture.pixels.shape[:2], 255, np.uint8)]))
        return picture


class Shift(Mover):
    kind, label, group = "shift", "Shift", "Size and shape"
    fields = (
        Field("across", "To the right", "length", "50 %", help="A negative value moves it to the left."),
        Field("down", "Down", "length", "50 %", help="A negative value moves it up."),
        Field(
            "edges",
            "Empty space",
            "choice",
            "wrap",
            (("wrap", "Shows the part that moved out"), ("fill", "Gets a colour")),
        ),
        Field("fill", "Colour", "colour", "#ffffff", shown_if=("edges", ("fill",))),
    )

    @classmethod
    def summary(cls, settings):
        return f"Right {with_unit(settings['across'])}, down {with_unit(settings['down'])}"

    @classmethod
    def predict(cls, shape, values):
        clear = values["edges"] == "fill" and values.colour("fill")[3] < 255
        return replace(shape, has_alpha=shape.has_alpha or clear)

    @classmethod
    def apply(cls, picture, values):
        w, h = picture.width, picture.height
        across, down = (round(values.length(k, size, picture.dpi)) for k, size in (("across", w), ("down", h)))
        if values["edges"] == "wrap":
            return picture.with_pixels(np.roll(picture.pixels, (down, across), axis=(0, 1)))
        fill = values.colour("fill")
        channels = 4 if picture.has_alpha or fill[3] < 255 else 3
        out = np.empty((h, w, channels), np.uint8)
        out[:] = fill[:channels]
        if abs(across) < w and abs(down) < h:
            part = picture.pixels[max(-down, 0) : h - max(down, 0), max(-across, 0) : w - max(across, 0)]
            area = out[max(down, 0) : h - max(-down, 0), max(across, 0) : w - max(-across, 0)]
            if channels == 4:
                area[:, :, 3] = 255
            area[:, :, : part.shape[2]] = part
        return picture.with_pixels(out)


class SetDpi(StepType):
    kind, label, group = "set-dpi", "Set DPI", "Size and shape"
    compare = "after"
    fields = (
        Field(
            "dpi",
            "DPI",
            "number",
            300,
            low=2,
            high=30000,
            help="Only changes how large the image prints. The pixels stay the same.",
        ),
    )

    @classmethod
    def summary(cls, settings):
        return f"{settings['dpi']} dots per inch"

    @classmethod
    def predict(cls, shape, values):
        return replace(shape, dpi=float(round(values.number("dpi"))))

    @classmethod
    def apply(cls, picture, values):
        dpi = float(round(values.number("dpi")))
        return replace(picture, dpi=dpi, meta=picture.meta.with_dpi(dpi), meta_changed=True)
