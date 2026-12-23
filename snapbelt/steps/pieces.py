"""Steps that make other kinds of files from one photo: grid pieces, separate objects and vectors."""

import math
import re

import cv2
import numpy as np
import vtracer
from PIL import Image

from ..engine.errors import SnapBeltError, UnknownYet
from ..engine.files import TYPES, encode, file_type
from ..engine.profiles import convert
from ..engine.settings import Field
from .base import StepType
from .output import BACKGROUND, FOLDER_HELP, FULL_EXISTS, LOSSY, name_problems, output_folder, target_path
from .size import with_unit

MOST_PIECES = 2000


class Pieces(StepType):
    """A step that saves many files from one photo. boxes() returns left, top, right, bottom, row, column."""

    group, output, compare = "Output: many files each", True, "after"
    names = ("piece",)
    files = (
        Field("folder", "Folder", "text", "", help=FOLDER_HELP),
        Field("name", "File name", "text", "{name}-{piece:00}"),
        Field(
            "type",
            "File type",
            "choice",
            "same",
            (("same", "Same as the original"), *((k, t.label) for k, t in TYPES.items() if k != "cmyk")),
        ),
        Field("quality", "Quality", "number", 90, low=1, high=100, shown_if=("type", ("same", *LOSSY))),
        BACKGROUND,
        FULL_EXISTS,
    )

    @classmethod
    def problems(cls, settings):
        return name_problems(settings)

    @classmethod
    def boxes(cls, image, values):
        raise NotImplementedError

    @classmethod
    def found(cls, values, image=None):
        if "boxes" not in values.kept:
            values.kept["boxes"] = cls.boxes(image or values.image, values)
        return values.kept["boxes"]

    @classmethod
    def targets(cls, source, values, out):
        kind, ending = file_type(source, values["type"])
        base = output_folder(source, out)
        return [
            (target_path(source, values.naming(piece=n, row=row, column=column), ending, base), kind, values["exists"])
            for n, (*_, row, column) in enumerate(cls.found(values), 1)
        ]

    @classmethod
    def piece(cls, picture, box, values):
        left, top, right, bottom = box[:4]
        return picture.pixels[top:bottom, left:right].copy()

    @classmethod
    def render(cls, picture, values, kinds):
        quality, colour = round(values.number("quality")), values.colour("background")
        for box, kind in zip(cls.found(values), kinds, strict=True):  # one at a time, to save memory
            piece = picture.with_pixels(cls.piece(picture, box, values))
            yield encode(piece, kind, False, quality, background=colour)

    @classmethod
    def sketch(cls, picture, values):
        """The photo with a line around each piece."""
        words = cls.count_words(values, picture)
        out = picture.pixels.copy()
        solid = 255 if picture.has_alpha else None
        for wide, shade in ((3, 0), (1, 255)):
            for left, top, right, bottom, *_ in cls.found(values, picture):
                corners = (left, top), (max(right - 1, left), max(bottom - 1, top))
                colour = (shade,) * 3 if solid is None else (shade, shade, shade, 255)
                cv2.rectangle(out, *corners, colour, wide)
        return out, words

    @classmethod
    def count_words(cls, values, picture):
        number = len(cls.found(values, picture))
        return f"{number:,} file{'' if number == 1 else 's'}"


class Split(Pieces):
    kind, label = "split", "Split into grid"
    names = ("piece", "row", "column")
    fields = (
        Field("by", "Split by", "choice", "count", (("count", "Number of pieces"), ("size", "Size of a piece"))),
        Field("columns", "Pieces across", "number", 3, low=1, high=100, shown_if=("by", ("count",))),
        Field("rows", "Pieces down", "number", 3, low=1, high=100, shown_if=("by", ("count",))),
        Field("width", "Width", "length", "1080 px", low=0.01, shown_if=("by", ("size",))),
        Field(
            "height",
            "Height",
            "length",
            "1080 px",
            low=0.01,
            shown_if=("by", ("size",)),
            help="The last pieces can be smaller.",
        ),
        *Pieces.files,
    )

    @classmethod
    def summary(cls, settings):
        if settings["by"] == "count":
            return f"{settings['columns']} across, {settings['rows']} down"
        return f"{with_unit(settings['width'])} × {with_unit(settings['height'])} each"

    @classmethod
    def boxes(cls, image, values):
        if image.width is None:
            raise UnknownYet("The number of files depends on the finished image.")
        edges = []
        for count, size, whole in (("columns", "width", image.width), ("rows", "height", image.height)):
            if values["by"] == "count":
                number = round(values.number(count))
                if number > whole:
                    raise SnapBeltError(f"The photo is too small for {number} pieces.")
                edges.append([round(n * whole / number) for n in range(number + 1)])
            else:
                step = values.length(size, whole, image.dpi)
                step = max(1.0, step)  # not rounded, so 50 % gives two pieces and not a third of one pixel
                if whole / step > MOST_PIECES:
                    raise SnapBeltError(f"This would make more than {MOST_PIECES:,} files.")
                marks = [round(m) for m in np.arange(0, whole, step)]
                edges.append([*dict.fromkeys(m for m in marks if m < whole), whole])
        across, down = edges
        if (len(across) - 1) * (len(down) - 1) > MOST_PIECES:
            raise SnapBeltError(f"This would make more than {MOST_PIECES:,} files.")
        return [
            (across[c], down[r], across[c + 1], down[r + 1], r + 1, c + 1)
            for r in range(len(down) - 1)
            for c in range(len(across) - 1)
        ]


class Separate(Pieces):
    kind, label = "separate", "Separate objects"
    about = "Finds objects on a plain background, such as several photos in one scan, and saves each one."
    fields = (
        Field(
            "tolerance",
            "Tolerance",
            "number",
            10,
            low=0,
            high=100,
            help="How different the background can be. Raise it if dust or shadows are found.",
        ),
        Field("least", "Smallest object", "length", "5 %", low=0, help="A percentage is of the photo's shorter side."),
        Field("join", "Join parts closer than", "length", "1 %", low=0),
        Field("margin", "Space around each", "length", "0 px", low=0),
        Field(
            "straighten", "Straighten each one", "switch", False, help="For photos that were not straight on a scan."
        ),
        *Pieces.files,
    )

    @classmethod
    def summary(cls, settings):
        return "Straight pieces" if settings["straighten"] else f"Larger than {with_unit(settings['least'])}"

    @classmethod
    def boxes(cls, image, values):
        if not hasattr(image, "pixels"):
            raise UnknownYet("The number of files depends on what is in the photo.")
        short, reach = min(image.width, image.height), values.number("tolerance") * 2.55
        scale = min(1, 1400 / max(image.width, image.height))
        size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
        pixels = np.array(Image.fromarray(image.pixels).convert("RGBa")) if image.has_alpha else image.pixels
        small = cv2.resize(pixels, size, interpolation=cv2.INTER_AREA).astype(np.int16)
        edge = np.concatenate([small[0], small[-1], small[:, 0], small[:, -1]])
        differs = (np.abs(small - np.median(edge, axis=0)).max(axis=2) > reach).astype(np.uint8)
        gap = round(values.length("join", short, image.dpi) * scale)
        if gap > 0:
            room = cv2.copyMakeBorder(differs, gap, gap, gap, gap, cv2.BORDER_CONSTANT)
            closed = cv2.morphologyEx(room, cv2.MORPH_CLOSE, np.ones((gap + 1, gap + 1), np.uint8))
            differs = np.ascontiguousarray(closed[gap:-gap, gap:-gap])
        least, margin = (values.length(k, short, image.dpi) for k in ("least", "margin"))
        found = []
        shapes, _ = cv2.findContours(differs, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for shape in shapes:
            x, y, w, h = cv2.boundingRect(shape)
            if max(w, h) < max(least * scale, 2) or min(w, h) < 2:
                continue
            sx, sy = image.width / size[0], image.height / size[1]
            box = (
                max(0, round(x * sx - margin)),
                max(0, round(y * sy - margin)),
                min(image.width, round((x + w) * sx + margin)),
                min(image.height, round((y + h) * sy + margin)),
            )
            tilted = cv2.minAreaRect(((shape.reshape(-1, 2) + 0.5) * (sx, sy)).astype(np.float32))
            found.append((box, tilted))
        if not found:
            raise SnapBeltError("No objects were found. Try a different tolerance or a smaller size.")
        if len(found) > MOST_PIECES:
            raise SnapBeltError(f"This would make more than {MOST_PIECES:,} files. Raise the smallest size.")
        # Reading order: a row is every object whose middle is beside the first one.
        found.sort(key=lambda f: f[0][1])
        rows = []
        for item in found:
            middle = (item[0][1] + item[0][3]) / 2
            if rows and middle < rows[-1][0][0][3]:
                rows[-1].append(item)
            else:
                rows.append([item])
        order = [
            (item, r, c)
            for r, row in enumerate(rows, 1)
            for c, item in enumerate(sorted(row, key=lambda f: f[0][0]), 1)
        ]
        values.kept["tilted"] = {box: tilted for (box, tilted), _, _ in order}
        return [(*box, r, c) for (box, _), r, c in order]

    @classmethod
    def piece(cls, picture, box, values):
        tilted = values.kept["tilted"].get(tuple(box[:4]))
        if not values["straighten"] or not tilted:
            return super().piece(picture, box, values)
        middle, (wide, high), angle = tilted
        if angle > 45:  # the smallest turn, so nothing ends up on its side
            wide, high, angle = high, wide, angle - 90
        elif angle < -45:
            wide, high, angle = high, wide, angle + 90
        if abs(angle) < 0.15:
            return super().piece(picture, box, values)
        margin = values.length("margin", min(picture.width, picture.height), picture.dpi)
        line = 2 * math.ceil(max(1, max(picture.width, picture.height) / 1400))  # the edge was found this exactly
        size = max(1, round(wide + 2 * margin) - line), max(1, round(high + 2 * margin) - line)
        matrix = cv2.getRotationMatrix2D((middle[0] - 0.5, middle[1] - 0.5), angle, 1)
        matrix[:, 2] += (size[0] - 1) / 2 - middle[0] + 0.5, (size[1] - 1) / 2 - middle[1] + 0.5
        return cv2.warpAffine(picture.pixels, matrix, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    @classmethod
    def sketch(cls, picture, values):
        if not values["straighten"]:
            return super().sketch(picture, values)
        words = cls.count_words(values, picture)
        out = picture.pixels.copy()
        for wide, shade in ((3, 0), (1, 255)):
            for tilted in values.kept["tilted"].values():
                points = np.rint(cv2.boxPoints(tilted)).astype(np.int32)
                colour = (shade, shade, shade, 255)[: out.shape[2]]
                cv2.polylines(out, [points], True, colour, wide, cv2.LINE_AA)
        return out, words


class SaveVector(StepType):
    kind, label, group = "save-vector", "Save as vector", "Output"
    output, compare, memory = True, "after", 25
    about = "Draws the picture as shapes in an SVG file, which stays sharp at any size. It suits logos and drawings."
    fields = (
        Field("folder", "Folder", "text", "", help=FOLDER_HELP),
        Field("name", "File name", "text", "{name}"),
        Field("colours", "Colours", "choice", "colour", (("colour", "Colour"), ("black", "Black and white"))),
        Field("detail", "Detail", "number", 50, low=0, high=100, help="More detail makes a larger file."),
        Field(
            "lines",
            "Edges",
            "choice",
            "spline",
            (("spline", "Smooth"), ("polygon", "Straight lines"), ("pixel", "Pixels")),
        ),
        Field(
            "largest",
            "Draw from",
            "number",
            1500,
            low=16,
            high=6000,
            help="The photo is reduced to this many pixels first. The SVG keeps the photo's size.",
        ),
        FULL_EXISTS,
    )

    @classmethod
    def summary(cls, settings):
        colours = "Black and white" if settings["colours"] == "black" else "Colour"
        return f"SVG, {colours.lower()}, detail {settings['detail']}"

    @classmethod
    def problems(cls, settings):
        return name_problems(settings)

    @classmethod
    def targets(cls, source, values, out):
        return [(target_path(source, values, ".svg", output_folder(source, out)), "svg", values["exists"])]

    @classmethod
    def draw(cls, picture, values):
        """The SVG, as bytes."""
        detail = values.number("detail")
        pixels = convert(picture.pixels, picture.profile, None)  # an SVG has no colour profile
        side = max(picture.width, picture.height)
        scale = min(1, values.number("largest") / side)
        # A preview has a smaller copy, so its specks are smaller too.
        smaller = min(1, side * scale / min(values.number("largest"), side / values.scale))
        size = max(1, round(picture.width * scale)), max(1, round(picture.height * scale))
        image = Image.fromarray(np.ascontiguousarray(pixels)).convert("RGBA")
        if scale < 1:
            image = image.convert("RGBa").resize(size, Image.Resampling.LANCZOS).convert("RGBA")
        options = {"mode": values["lines"], "filter_speckle": max(1, round((9 - detail * 0.08) * smaller))}
        if values["colours"] == "black":
            flat = Image.alpha_composite(Image.new("RGBA", size, "white"), image)
            level, _ = cv2.threshold(np.array(flat.convert("L")), 0, 255, cv2.THRESH_OTSU)
            options |= {"clustering": "bw", "binary_threshold": int(min(level + 1, 255))}
            image = flat
        else:
            options |= {"color_precision": 4 + round(detail / 25), "layer_difference": round(44 - detail * 0.4)}
        text = vtracer.convert_pixels(image.tobytes(), *size, vtracer.Config(**options))
        real = [max(1, round(side / values.scale)) for side in (picture.width, picture.height)]
        head = f'<svg version="1.1" xmlns="http://www.w3.org/2000/svg" width="{real[0]}" height="{real[1]}" '
        head += f'viewBox="0 0 {size[0]} {size[1]}" preserveAspectRatio="none">'
        text, changed = re.subn(r"<svg\b[^>]*>", head, text, count=1)
        if not changed:
            raise SnapBeltError("The picture could not be drawn as shapes.")
        return text.encode()

    @classmethod
    def render(cls, picture, values, kinds):
        return [cls.draw(picture, values)]

    @classmethod
    def sketch(cls, picture, values):
        svg = cls.draw(picture, values)
        return svg, "drawn as shapes"


PIECE_STEPS = (Split, Separate)
