"""Steps that add something to a picture: Image watermark and Text watermark."""

import math
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw

from ..engine import fonts
from ..engine.errors import SnapBeltError
from ..engine.files import Source, open_picture
from ..engine.profiles import convert, convert_colour
from ..engine.settings import Field
from .base import StepType
from .size import ANCHOR_CHOICES, ANCHORS

# A mark is an RGBA array whose colours are already multiplied by their opacity. That keeps its edges clean.


def place_fields(start, opacity):
    placed = ("position", tuple(ANCHORS))
    return (
        Field("opacity", "Opacity", "number", opacity, low=0, high=100),
        Field("position", "Position", "choice", start, (*ANCHOR_CHOICES, ("repeat", "Repeat over the photo"))),
        Field(
            "margin",
            "Space to the edge",
            "length",
            "3 %",
            low=0,
            shown_if=placed,
            help="A percentage is of the photo's shorter side.",
        ),
        Field(
            "gap",
            "Space between",
            "length",
            "10 %",
            low=0,
            shown_if=("position", ("repeat",)),
            help="A percentage is of the photo's shorter side.",
        ),
        Field("angle", "Angle", "number", 0, low=-180, high=180, help="Degrees clockwise."),
    )


def turn_mark(mark, angle):
    if angle % 360 == 0:
        return mark
    if angle % 90 == 0:
        return np.ascontiguousarray(np.rot90(mark, -round(angle / 90)))
    h, w = mark.shape[:2]
    a = math.radians(angle)
    sin, cos = abs(math.sin(a)), abs(math.cos(a))
    size = math.ceil(w * cos + h * sin) + 2, math.ceil(w * sin + h * cos) + 2
    matrix = cv2.getRotationMatrix2D(((w - 1) / 2, (h - 1) / 2), -angle, 1.0)
    matrix[:, 2] += (size[0] - w) / 2, (size[1] - h) / 2
    return cv2.warpAffine(mark, matrix, size, flags=cv2.INTER_LINEAR)


def lay_over(area, mark):
    """Blend a mark into part of the picture, which is changed."""
    for y in range(0, len(area), 256):
        under, over = area[y : y + 256], mark[y : y + 256].astype(np.uint32)
        see = 255 - over[:, :, 3:]
        if area.shape[2] == 3:
            under[:] = np.minimum(over[:, :, :3] + (under * see + 127) // 255, 255)
            continue
        solid = under[:, :, 3:].astype(np.uint32) * see  # 255 times too large, for exact sums
        alpha = over[:, :, 3:] * 255 + solid
        mixed = (over[:, :, :3] * 65025 + under[:, :, :3] * solid) // np.maximum(alpha, 1)
        colour = np.where(alpha > 0, mixed, under[:, :, :3])
        under[:, :, :3] = np.minimum(colour, 255)
        under[:, :, 3:] = (alpha + 127) // 255


def put_mark(picture, mark, values):
    mark = turn_mark(mark, values.number("angle"))
    opacity = values.number("opacity")
    if opacity < 100:
        mark = cv2.convertScaleAbs(mark, alpha=opacity / 100)
    pixels = picture.pixels.copy()
    (h, w), (high, wide) = pixels.shape[:2], mark.shape[:2]
    short = min(w, h)
    if values["position"] == "repeat":
        gap = round(values.length("gap", short, picture.dpi))
        cell = np.zeros((high + gap, wide + gap, 4), np.uint8)
        cell[:high, :wide] = mark
        row = np.tile(cell, (1, w // cell.shape[1] + 2, 1))
        for number, y in enumerate(range(0, h, cell.shape[0])):
            start = cell.shape[1] // 2 if number % 2 else 0  # every other row is shifted, like bricks
            area = pixels[y : y + cell.shape[0]]
            lay_over(area, row[: len(area), start : start + w])
        return picture.with_pixels(pixels)
    margin = values.length("margin", short, picture.dpi)
    across, down = ANCHORS[values["position"]]
    x = round(margin + (w - wide - 2 * margin) * across)
    y = round(margin + (h - high - 2 * margin) * down)
    left, top, right, bottom = max(x, 0), max(y, 0), min(x + wide, w), min(y + high, h)
    if left < right and top < bottom:
        lay_over(pixels[top:bottom, left:right], mark[top - y : bottom - y, left - x : right - x])
    return picture.with_pixels(pixels)


@lru_cache(4)
def _logo(path, changed, size):
    logo = open_picture(Source(path))
    image = Image.fromarray(logo.pixels).convert("RGBA")
    return image, logo.profile


class ImageMark(StepType):
    kind, label, group = "image-watermark", "Image watermark", "Decorate"
    fields = (
        Field("file", "Image", "file", "", files="images", help="A PNG with a transparent background works best."),
        Field("width", "Width", "length", "20 %", low=0.01, help="A percentage is of the photo's width."),
        *place_fields("bottom-right", 80),
    )

    @classmethod
    def summary(cls, settings):
        file = str(settings["file"]).replace("\\", "/").rpartition("/")[2]
        return f"{file}, {settings['position'].replace('-', ' ')}" if file else "Choose an image"

    @classmethod
    def apply(cls, picture, values):
        path = values.path("file")
        try:
            stat = path.stat()
            image, profile = _logo(path, stat.st_mtime_ns, stat.st_size)
        except (OSError, SnapBeltError) as error:
            raise SnapBeltError(f"Image: {getattr(error, 'strerror', None) or error}") from None
        wide = max(1, round(values.length("width", picture.width, picture.dpi)))
        size = wide, max(1, round(image.height * wide / image.width))
        if size[0] > 4 * picture.width or size[1] > 8 * picture.height:
            raise SnapBeltError("Width: The watermark would be much larger than the photo.")
        small = image.convert("RGBa").resize(size, Image.Resampling.LANCZOS).convert("RGBA")
        pixels = convert(np.array(small), profile, picture.profile)
        return put_mark(picture, np.array(Image.fromarray(pixels).convert("RGBa")), values)


class TextMark(StepType):
    kind, label, group = "text-watermark", "Text watermark", "Decorate"
    more = ("bold", "italic", "outline", "outline_colour", "shadow", "margin", "gap", "angle")
    fields = (
        Field("text", "Text", "lines", "© {date:yyyy}"),
        Field("font", "Font", "font", "", help="The built-in font looks the same on every computer."),
        Field("bold", "Bold", "switch", False),
        Field("italic", "Italic", "switch", False),
        Field(
            "size",
            "Size",
            "length",
            "5 %",
            low=0.01,
            help="A percentage is of the photo's shorter side. Text that is too wide is made smaller to fit.",
        ),
        Field("colour", "Colour", "colour", "#ffffff"),
        Field("outline", "Outline", "length", "0 px", low=0),
        Field("outline_colour", "Outline colour", "colour", "#000000"),
        Field("shadow", "Shadow", "switch", True, help="Keeps the text readable on light and dark photos."),
        *place_fields("bottom-right", 100),
    )

    @classmethod
    def summary(cls, settings):
        text = " ".join(str(settings["text"]).split())
        return text if len(text) <= 40 else text[:39] + "…"

    @classmethod
    def problems(cls, settings):
        if not settings["text"].strip():
            return ["Text: This field is empty."]
        try:
            fonts.find(settings["font"], settings["bold"], settings["italic"])
        except SnapBeltError as error:
            return [f"Font: {error}"]
        return []

    @classmethod
    def draw(cls, text, face, size, outline, inks, shadow, align):
        """The text as a mark. inks: the text and outline colours."""
        font, pen = fonts.load(face, size), ImageDraw.Draw(Image.new("L", (1, 1)))
        options = {"font": font, "align": align, "spacing": size * 0.25}
        edge = outline
        left, top, right, bottom = pen.multiline_textbbox((0, 0), text, stroke_width=edge, **options)
        room = math.ceil(size * 0.25) if shadow else 1
        box = math.ceil(right - left) + 2 * room, math.ceil(bottom - top) + 2 * room
        if box[0] * box[1] > 200_000_000:
            raise SnapBeltError("Size: The text is too large.")

        def mask(stroke):
            image = Image.new("L", box)
            ImageDraw.Draw(image).multiline_text(
                (room - left, room - top), text, fill=255, stroke_width=stroke, **options
            )
            return np.array(image)

        def layer(shape, colour):
            solid = shape.astype(np.float32) * (colour[3] / 255)
            return np.dstack([solid * (c / 255) for c in colour[:3]] + [solid])

        body = mask(0)
        around = mask(edge) if edge else body
        mark = np.zeros((*body.shape, 4), np.float32)
        layers = [(body, inks[0])]
        if edge:
            layers.insert(0, (around, inks[1]))
        if shadow:
            away = size * 0.04
            dark = cv2.warpAffine(around, np.array([[1.0, 0, away], [0, 1.0, away]]), box)
            layers.insert(0, (cv2.GaussianBlur(dark, (0, 0), max(size * 0.05, 0.3)), (0, 0, 0, 170)))
        for shape, colour in layers:
            new = layer(shape, colour)
            mark = new + mark * (1 - new[:, :, 3:] / 255)
        return np.clip(mark + 0.5, 0, 255).astype(np.uint8)

    @classmethod
    def apply(cls, picture, values):
        text = values.text("text").strip()
        if not text:
            return picture
        face = fonts.find(values["font"], values["bold"], values["italic"])
        fonts.check_text(face, text)
        short = min(picture.width, picture.height)
        size = values.length("size", short, picture.dpi)
        outline = values.length("outline", short, picture.dpi)
        margin = 0 if values["position"] == "repeat" else values.length("margin", short, picture.dpi)
        font = fonts.load(face, size)
        options = {"font": font, "spacing": size * 0.25, "stroke_width": outline}
        box = ImageDraw.Draw(Image.new("L", (1, 1))).multiline_textbbox((0, 0), text, **options)
        # Text that would run off the photo is made smaller.
        room = max(picture.width - 2 * margin, 1), max(picture.height - 2 * margin, 1)
        a = math.radians(values.number("angle"))
        wide, high = box[2] - box[0], box[3] - box[1]
        turned = (
            wide * abs(math.cos(a)) + high * abs(math.sin(a)),
            wide * abs(math.sin(a)) + high * abs(math.cos(a)),
        )
        fit = min(1, *(r / max(t, 1) for r, t in zip(room, turned, strict=True)))
        inks = [convert_colour(values.colour(k), picture.profile) for k in ("colour", "outline_colour")]
        across = ANCHORS.get(values["position"], (0.5, 0))[0]
        align = "left" if across == 0 else "right" if across == 1 else "center"
        mark = cls.draw(text, face, size * fit, outline * fit, inks, values["shadow"], align)
        return put_mark(picture, mark, values)
