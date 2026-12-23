"""Steps that put something around, behind or over a picture: frames, shadows, corners and fills."""

import hashlib
import math
from dataclasses import replace
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image

from ..engine.errors import SnapBeltError
from ..engine.files import Source, open_picture
from ..engine.profiles import convert, convert_colour
from ..engine.settings import Field, split_length
from .base import StepType
from .effects import MOST, across_short, length, plain_colours, soften, solid_colours
from .size import whole_size, with_unit

# Pictures here are RGBA arrays whose colours are already multiplied by their opacity.

BEHIND = Field("fill", "Colour behind", "colour", "transparent", help="JPEG has no transparency, so it uses white.")


def is_nothing(value):
    """True for a length of zero. An expression can be anything, so it counts as something."""
    try:
        expression, _ = split_length(value)
        return not expression.names and expression.evaluate(lambda name: None, "") == 0
    except SnapBeltError:
        return False


def layer(picture):
    pixels = solid_colours(picture.pixels)
    return pixels if picture.has_alpha else np.dstack([pixels, np.full(pixels.shape[:2], 255, np.uint8)])


def ink(shape, colour):
    """One colour in this shape. shape is from 0 to 255."""
    levels = np.arange(256) * (colour[3] / 255)
    return cv2.LUT(cv2.merge([shape] * 4), np.rint(np.outer(levels, [*(c / 255 for c in colour[:3]), 1]))[None]
                   .astype(np.uint8))  # fmt: skip


def put(canvas, top, x=0, y=0):
    """Lay one picture over another, which is changed. The parts that do not fit are left out."""
    left, first = max(x, 0), max(y, 0)
    right, last = min(x + top.shape[1], canvas.shape[1]), min(y + top.shape[0], canvas.shape[0])
    for row in range(first, last, 256):
        end = min(row + 256, last)
        under = canvas[row:end, left:right]
        over = top[row - y : end - y, left - x : right - x]
        see = 255 - over[:, :, 3:].astype(np.uint16)
        under[:] = over + ((under * see + 127) // 255).astype(np.uint8)
    return canvas


def finish(picture, canvas, alpha):
    if alpha:
        return picture.with_pixels(plain_colours(canvas))
    return picture.with_pixels(canvas[:, :, :3].copy())


def behind(picture, canvas, values):
    """The finished picture with the chosen colour behind it."""
    fill = convert_colour(values.colour("fill"), picture.profile)
    if fill[3]:
        whole = np.empty_like(canvas)
        whole[:] = ink(np.full((1, 1), 255, np.uint8), fill)[0, 0]
        canvas = put(whole, canvas)
    return finish(picture, canvas, fill[3] < 255)


class Surround(StepType):
    """A step that can add room on each side. room() returns left, top, right and bottom, in pixels."""

    group, compare, memory = "Decorate", "after", 40

    @classmethod
    def moves(cls, settings):
        return True

    @classmethod
    def room(cls, image, values):
        return 0, 0, 0, 0

    @classmethod
    def alpha(cls, image, values):
        return values.colour("fill")[3] < 255

    @classmethod
    def predict(cls, shape, values):
        new = replace(shape, has_alpha=cls.alpha(shape, values))
        if shape.width is None:
            return new
        left, top, right, bottom = cls.room(shape, values)
        width, height = whole_size(shape.width + left + right, shape.height + top + bottom)
        return replace(new, width=width, height=height)

    @classmethod
    def canvas(cls, picture, values):
        left, top, right, bottom = room = cls.room(picture, values)
        width, height = whole_size(picture.width + left + right, picture.height + top + bottom)
        return np.zeros((height, width, 4), np.uint8), room


@lru_cache(2)
def _back(path, changed, size):
    return open_picture(Source(path))


class Background(Surround):
    kind, label = "background", "Background image"
    about = "Shows behind the transparent parts of the photo, and in any space you add around it."
    fields = (
        Field("file", "Image", "file", "", files="images"),
        Field(
            "fit",
            "Fit",
            "choice",
            "cover",
            (("cover", "Fill, and cut off the extra"), ("stretch", "Stretch"), ("tile", "Repeat")),
        ),
        length("space", "Space around the photo", "0 px"),
    )

    @classmethod
    def summary(cls, settings):
        return str(settings["file"]).replace("\\", "/").rpartition("/")[2] or "Choose an image"

    @classmethod
    def moves(cls, settings):
        return not is_nothing(settings["space"])

    @classmethod
    def alpha(cls, image, values):
        return False

    @classmethod
    def room(cls, image, values):
        return (round(across_short("space", image, values)),) * 4

    @classmethod
    def apply(cls, picture, values):
        path = values.path("file")
        try:
            stat = path.stat()
            back = _back(path, stat.st_mtime_ns, stat.st_size)
        except (OSError, SnapBeltError) as error:
            raise SnapBeltError(f"Image: {getattr(error, 'strerror', None) or error}") from None
        canvas, room = cls.canvas(picture, values)
        high, wide = canvas.shape[:2]
        image = Image.fromarray(back.pixels)
        smooth = Image.Resampling.LANCZOS
        if values["fit"] == "tile":
            size = [max(1, round(side * values.scale)) for side in image.size]
            tile = np.array(image.resize(size, smooth).convert("RGBA"))
            whole = np.tile(tile, (high // size[1] + 1, wide // size[0] + 1, 1))[:high, :wide]
        else:
            box = None
            if values["fit"] == "cover":
                part = min(image.width / wide, image.height / high)
                w, h = wide * part, high * part
                left, top = (image.width - w) / 2, (image.height - h) / 2
                box = left, top, min(left + w, image.width), min(top + h, image.height)
            whole = np.array(image.resize((wide, high), smooth, box=box).convert("RGBA"))
        canvas[:] = 255  # a transparent background image becomes white there
        put(canvas, solid_colours(convert(np.ascontiguousarray(whole), back.profile, picture.profile)))
        return finish(picture, put(canvas, layer(picture), *room[:2]), False)


class Frame(Surround):
    kind, label = "frame", "Frame"
    _placed = ("style", ("plain", "line", "bevel"))
    fields = (
        Field(
            "style",
            "Style",
            "choice",
            "plain",
            (("plain", "Plain"), ("line", "With a thin line"), ("bevel", "Raised"), ("instant", "Instant photo")),
        ),
        length("width", "Width", "4 %"),
        Field("colour", "Colour", "colour", "#ffffff"),
        length("line", "Line width", "0.4 %", shown_if=("style", ("line",))),
        Field("line_colour", "Line colour", "colour", "#1b1b1b", shown_if=("style", ("line",))),
        Field(
            "place",
            "Where",
            "choice",
            "around",
            (("around", "Around the photo"), ("over", "Over the edge of the photo")),
            shown_if=_placed,
        ),
    )

    @classmethod
    def summary(cls, settings):
        style = dict(cls.fields[0].choices).get(settings["style"], "")
        return f"{style}, {with_unit(settings['width'])}"

    @classmethod
    def around(cls, settings):
        return settings["style"] == "instant" or settings["place"] == "around"

    @classmethod
    def moves(cls, settings):
        return cls.around(settings)

    @classmethod
    def alpha(cls, image, values):
        used = ("colour", "line_colour") if values["style"] == "line" else ("colour",)
        return image.has_alpha or (cls.around(values.settings) and any(values.colour(k)[3] < 255 for k in used))

    @classmethod
    def sides(cls, image, values):
        wide = round(across_short("width", image, values))
        return wide, wide, wide, round(wide * 3.5) if values["style"] == "instant" else wide

    @classmethod
    def room(cls, image, values):
        return cls.sides(image, values) if cls.around(values.settings) else (0, 0, 0, 0)

    @classmethod
    def apply(cls, picture, values):
        canvas, room = cls.canvas(picture, values)
        high, wide = canvas.shape[:2]
        left, top, right, bottom = cls.sides(picture, values)
        if left + right >= wide or top + bottom >= high:
            raise SnapBeltError("Width: The frame would cover the whole photo.")
        put(canvas, layer(picture), *room[:2])
        colour = convert_colour(values.colour("colour"), picture.profile)

        def ring(inset, thick, colour):
            """A border this far from the outside, with its own thickness on each side."""
            shape = np.zeros((high, wide), np.uint8)
            shape[inset[1] : high - inset[3], inset[0] : wide - inset[2]] = 255
            i = [a + b for a, b in zip(inset, thick, strict=True)]
            shape[i[1] : high - i[3], i[0] : wide - i[2]] = 0
            put(canvas, ink(shape, colour))

        sides = left, top, right, bottom
        if values["style"] == "line":
            line = min(round(across_short("line", picture, values)), left)
            ring((0, 0, 0, 0), [s - line for s in sides], colour)
            ring([s - line for s in sides], (line,) * 4, convert_colour(values.colour("line_colour"), picture.profile))
        elif values["style"] == "bevel":
            corners = [(0, 0), (wide, 0), (wide, high), (0, high)]
            inner = [(left, top), (wide - right, top), (wide - right, high - bottom), (left, high - bottom)]
            for number, light in enumerate((0.35, -0.12, -0.35, 0.15)):  # the light comes from the top left
                target = 255 if light > 0 else 0
                shade = [round(c + (target - c) * abs(light)) for c in colour[:3]]
                after = (number + 1) % 4
                points = np.array([corners[number], corners[after], inner[after], inner[number]], np.int32)
                shape = cv2.fillConvexPoly(np.zeros((high, wide), np.uint8), points, 255)
                shape[top : high - bottom, left : wide - right] = 0
                canvas[shape > 0] = put(canvas[shape > 0][None], ink(shape[shape > 0][None], (*shade, colour[3])))[0]
        else:
            ring((0, 0, 0, 0), sides, colour)
        return finish(picture, canvas, cls.alpha(picture, values))


class RoundCorners(Surround):
    kind, label = "round-corners", "Round corners"
    fields = (
        length("radius", "Size", "8 %", help="A percentage is of the photo's shorter side. 50 % makes a square round."),
        Field(
            "corners",
            "Corners",
            "choice",
            "all",
            (("all", "All"), ("top", "Top"), ("bottom", "Bottom"), ("left", "Left"), ("right", "Right")),
        ),
        BEHIND,
    )

    @classmethod
    def summary(cls, settings):
        return f"{with_unit(settings['radius'])}, {settings['corners']} corners"

    @classmethod
    def moves(cls, settings):
        return False

    @classmethod
    def apply(cls, picture, values):
        h, w = picture.height, picture.width
        radius = min(across_short("radius", picture, values), min(w, h) / 2)
        canvas, size = layer(picture).copy(), math.ceil(radius)
        if size:
            away = radius - np.arange(size) - 0.5
            inside = np.clip(radius - np.hypot(away, away[:, None]) + 0.5, 0, 1)
            inside[(away <= 0)[:, None] | (away <= 0)] = 1
            for down in (0, 1):
                for across in (0, 1):
                    if values["corners"] in ("all", ("top", "bottom")[down], ("left", "right")[across]):
                        part = canvas[slice(h - size, h) if down else slice(size)]
                        part = part[:, slice(w - size, w) if across else slice(size)]
                        share = inside[:: -1 if down else 1, :: -1 if across else 1]
                        part[:] = np.rint(part * share[:, :, None])
        return behind(picture, canvas, values)


class Shadow(Surround):
    kind, label = "shadow", "Shadow"
    fields = (
        Field(
            "way", "Shadow", "choice", "outer", (("outer", "Behind the photo"), ("inner", "Inside the edge"))
        ),
        length("blur", "Softness", "3 %"),
        length("distance", "Distance", "1.5 %"),
        Field("angle", "Direction", "number", 45, low=-360, high=360, help="0 is right, 90 is down, in degrees."),
        Field("colour", "Colour", "colour", "#000000"),
        Field("opacity", "Opacity", "number", 50, low=0, high=100),
        replace(BEHIND, shown_if=("way", ("outer",))),
    )  # fmt: skip

    @classmethod
    def summary(cls, settings):
        way = "Inside the edge" if settings["way"] == "inner" else "Behind the photo"
        return f"{way}, {settings['opacity']} %"

    @classmethod
    def moves(cls, settings):
        return settings["way"] == "outer"

    @classmethod
    def alpha(cls, image, values):
        return image.has_alpha if values["way"] == "inner" else super().alpha(image, values)

    @classmethod
    def offset(cls, image, values):
        far, angle = across_short("distance", image, values), math.radians(values.number("angle"))
        return round(far * math.cos(angle)), round(far * math.sin(angle))

    @classmethod
    def room(cls, image, values):
        if values["way"] == "inner":
            return 0, 0, 0, 0
        (x, y), wide = cls.offset(image, values), math.ceil(across_short("blur", image, values) * 1.25)
        return max(wide - x, 0), max(wide - y, 0), max(wide + x, 0), max(wide + y, 0)

    @classmethod
    def apply(cls, picture, values):
        (x, y), blur = cls.offset(picture, values), across_short("blur", picture, values)
        colour = convert_colour(values.colour("colour"), picture.profile)
        colour = *colour[:3], colour[3] * values.number("opacity") / 100
        photo = layer(picture)
        shape = photo[:, :, 3]
        canvas, room = cls.canvas(picture, values)
        if values["way"] == "outer":
            dark = np.zeros(canvas.shape[:2], np.uint8)
            left, top = room[0] + x, room[1] + y
            dark[top : top + picture.height, left : left + picture.width] = shape
            put(canvas, ink(soften(dark, blur / 2), colour))
            return behind(picture, put(canvas, photo, *room[:2]), values)
        # Everything outside the photo throws a shadow onto it.
        edge = math.ceil(blur * 1.5) + max(abs(x), abs(y)) + 1
        open_part = cv2.copyMakeBorder(255 - shape, edge, edge, edge, edge, cv2.BORDER_CONSTANT, value=255)
        dark = soften(open_part, blur / 2)[edge - y :, edge - x :][: picture.height, : picture.width]
        dark = cv2.multiply(np.ascontiguousarray(dark), np.ascontiguousarray(shape), scale=1 / 255)
        return finish(picture, put(photo.copy(), ink(dark, colour)), picture.has_alpha)


class Outline(Surround):
    kind, label = "outline", "Outline"
    about = "Follows the shape of a photo with transparent parts."
    fields = (
        length("width", "Width", "1 %"),
        Field("colour", "Colour", "colour", "#ffffff"),
        Field("place", "Where", "choice", "outside", (("outside", "Outside the shape"), ("inside", "Inside it"))),
        replace(BEHIND, shown_if=("place", ("outside",))),
    )

    @classmethod
    def summary(cls, settings):
        return f"{with_unit(settings['width'])}, {settings['place']}"

    @classmethod
    def moves(cls, settings):
        return settings["place"] == "outside"

    @classmethod
    def alpha(cls, image, values):
        return image.has_alpha if values["place"] == "inside" else super().alpha(image, values)

    @classmethod
    def room(cls, image, values):
        return (math.ceil(across_short("width", image, values)) if values["place"] == "outside" else 0,) * 4

    @classmethod
    def apply(cls, picture, values):
        wide = across_short("width", picture, values)
        colour = convert_colour(values.colour("colour"), picture.profile)
        photo = layer(picture)
        canvas, room = cls.canvas(picture, values)
        outside, edge = values["place"] == "outside", room[0] or 1
        solid = cv2.copyMakeBorder((photo[:, :, 3] > 127).astype(np.uint8), edge, edge, edge, edge, cv2.BORDER_CONSTANT)
        if not solid.any() or not wide:
            return behind(picture, put(canvas, photo, *room[:2]), values) if outside else picture
        far = cv2.distanceTransform(1 - solid if outside else solid, cv2.DIST_L2, 5)
        shape = np.rint(np.clip(wide + 1 - far, 0, 1) * 255).astype(np.uint8)
        if outside:
            # Under the soft edge of the shape too, but not under see-through parts further in.
            shape[(solid > 0) & (cv2.erode(solid, np.ones((5, 5), np.uint8), borderValue=0) > 0)] = 0
            if not room[0]:
                shape = shape[1:-1, 1:-1]
            put(canvas, ink(np.ascontiguousarray(shape), colour))
            return behind(picture, put(canvas, photo, *room[:2]), values)
        shape = np.minimum(shape[1:-1, 1:-1], photo[:, :, 3])
        return finish(picture, put(photo.copy(), ink(shape, colour)), picture.has_alpha)


class Reflection(Surround):
    kind, label = "reflection", "Reflection"
    fields = (
        Field("height", "Height", "length", "30 %", low=0.01, help="A percentage is of the photo's height."),
        length("gap", "Gap", "0 px"),
        Field("opacity", "Opacity", "number", 40, low=0, high=100, help="At the top. It fades to nothing."),
        BEHIND,
    )

    @classmethod
    def summary(cls, settings):
        return f"{with_unit(settings['height'])} high, {settings['opacity']} %"

    @classmethod
    def sizes(cls, image, values):
        high = max(1, round(values.length("height", image.height, image.dpi)))
        return round(across_short("gap", image, values)), min(high, image.height)

    @classmethod
    def room(cls, image, values):
        return 0, 0, 0, sum(cls.sizes(image, values))

    @classmethod
    def apply(cls, picture, values):
        canvas, _ = cls.canvas(picture, values)
        gap, high = cls.sizes(picture, values)
        photo = layer(picture)
        fade = values.number("opacity") / 100 * (1 - (np.arange(high, dtype=np.float32) + 0.5) / high)
        canvas[: picture.height] = photo
        mirror = photo[picture.height - high :][::-1]
        canvas[picture.height + gap :] = np.rint(mirror * fade[:, None, None])
        return behind(picture, canvas, values)


class Tilt(Surround):
    kind, label = "tilt", "3D tilt"
    fields = (
        Field("turn", "Turn", "number", 25, low=-75, high=75, help="Degrees. A negative value turns the other way."),
        Field("lean", "Lean back", "number", 0, low=-75, high=75, help="Degrees. A negative value leans forward."),
        Field("depth", "Perspective", "number", 50, low=0, high=100, help="How much smaller the far side looks."),
        BEHIND,
    )

    @classmethod
    def summary(cls, settings):
        return f"Turn {settings['turn']}°, lean {settings['lean']}°"

    @classmethod
    def corners(cls, image, values):
        """Where the four corners go, and the size of the result."""
        turn, lean = (math.radians(values.number(k)) for k in ("turn", "lean"))
        w, h = image.width, image.height
        x, y = np.array([-w, w, w, -w]) / 2, np.array([-h, -h, h, h]) / 2
        x, z = x * math.cos(turn), x * math.sin(turn)
        y, z = y * math.cos(lean) - z * math.sin(lean), y * math.sin(lean) + z * math.cos(lean)
        eye = math.hypot(w, h) * (0.8 + 8 * (1 - values.number("depth") / 100) ** 2)
        size = (eye + z.min()) / (eye + z)  # the nearest corner keeps its size, so nothing is enlarged
        x, y = x * size, y * size
        points = np.stack([x - x.min(), y - y.min()], axis=1)
        width, height = whole_size(*(math.ceil(side - 1e-6) for side in points.max(axis=0)))
        if max(w, h, width, height) > MOST:
            raise SnapBeltError(f"This works only up to {MOST:,} pixels on each side.")
        return points, width, height

    @classmethod
    def predict(cls, shape, values):
        new = replace(shape, has_alpha=cls.alpha(shape, values))
        if shape.width is None:
            return new
        _, width, height = cls.corners(shape, values)
        return replace(new, width=width, height=height)

    @classmethod
    def apply(cls, picture, values):
        points, width, height = cls.corners(picture, values)
        w, h = picture.width, picture.height
        # A clear edge of one pixel gives smooth sides.
        photo = cv2.copyMakeBorder(layer(picture), 1, 1, 1, 1, cv2.BORDER_CONSTANT)
        old = np.array([[0.5, 0.5], [w + 0.5, 0.5], [w + 0.5, h + 0.5], [0.5, h + 0.5]], np.float32)
        matrix = cv2.getPerspectiveTransform(old, (points - 0.5).astype(np.float32))
        canvas = cv2.warpPerspective(photo, matrix, (width, height), flags=cv2.INTER_LINEAR)
        return behind(picture, canvas, values)


class Collage(Surround):
    kind, label = "collage", "Photo collage"
    about = "Cuts the photo into loose prints that together show the whole picture."
    fields = (
        Field("across", "Prints across", "number", 5, low=1, high=20),
        length("border", "Border", "1 %"),
        Field("border_colour", "Border colour", "colour", "#ffffff"),
        Field("turn", "Most turn", "number", 10, low=0, high=45, help="Degrees. Each print turns by its own amount."),
        Field("fill", "Colour behind", "colour", "#e8e4dc"),
    )

    @classmethod
    def summary(cls, settings):
        return f"{settings['across']} across, up to {settings['turn']}°"

    @classmethod
    def moves(cls, settings):
        return False

    @classmethod
    def apply(cls, picture, values):
        w, h = picture.width, picture.height
        cols = round(values.number("across"))
        rows = max(1, round(cols * h / w))
        most, border = values.number("turn"), across_short("border", picture, values)
        colour = convert_colour(values.colour("border_colour"), picture.profile)
        # The same photo at the same place in the list always gets the same prints.
        chance = np.random.default_rng(int(hashlib.sha256(values.seed.encode()).hexdigest()[:16], 16))
        turns = np.radians(chance.uniform(-most, most, rows * cols))
        moves = chance.uniform(-0.12, 0.12, (rows * cols, 2))
        photo, canvas = layer(picture), np.zeros((h, w, 4), np.uint8)
        cell = np.array([w / cols, h / rows])
        half, soft = cell * 0.62, max(cell.min() * 0.04, 0.3)
        for number in chance.permutation(rows * cols):
            row, col = divmod(int(number), cols)
            middle = (np.array([col, row]) + 0.5 + moves[number]) * cell
            sin, cos = math.sin(turns[number]), math.cos(turns[number])
            reach = math.ceil(np.hypot(*(half + border))) + math.ceil(4 * soft)
            left, top = (math.floor(v) - reach for v in middle)
            box = slice(max(top, 0), min(top + 2 * reach, h)), slice(max(left, 0), min(left + 2 * reach, w))
            if box[0].start >= box[0].stop or box[1].start >= box[1].stop:
                continue
            x = np.arange(box[1].start, box[1].stop, dtype=np.float32) + 0.5 - middle[0]
            y = (np.arange(box[0].start, box[0].stop, dtype=np.float32) + 0.5 - middle[1])[:, None]
            across, down = np.abs(x * cos + y * sin), np.abs(y * cos - x * sin)

            def shape(size, across=across, down=down):
                share = np.clip(size[0] - across + 0.5, 0, 1) * np.clip(size[1] - down + 0.5, 0, 1)
                return np.rint(share * 255).astype(np.uint8)

            paper, inside, part = shape(half + border), shape(half), canvas[box]
            put(part, ink(soften(paper, soft), (0, 0, 0, 110)))
            put(part, ink(paper, colour))
            put(part, cv2.multiply(photo[box], cv2.merge([inside] * 4), scale=1 / 255))
        return behind(picture, canvas, values)


class Fill(StepType):
    kind, label, group = "fill", "Fill", "Decorate"
    local, memory = True, 40
    fields = (
        Field(
            "with",
            "Fill with",
            "choice",
            "colour",
            (("colour", "One colour"), ("linear", "Gradient, straight"), ("radial", "Gradient, round")),
        ),
        Field("colour", "Colour", "colour", "#1b2a49"),
        Field("second", "Second colour", "colour", "#c8553d", shown_if=("with", ("linear", "radial"))),
        Field(
            "angle",
            "Direction",
            "number",
            90,
            low=-360,
            high=360,
            shown_if=("with", ("linear",)),
            help="0 is to the right, 90 is down, in degrees.",
        ),
        Field(
            "place",
            "Where",
            "choice",
            "over",
            (("over", "Over the photo"), ("behind", "Behind the transparent parts")),
        ),
        Field("opacity", "Opacity", "number", 50, low=0, high=100, shown_if=("place", ("over",))),
    )

    @classmethod
    def summary(cls, settings):
        colours = settings["colour"] + (f" to {settings['second']}" if settings["with"] != "colour" else "")
        return f"{colours}, {settings['opacity']} %" if settings["place"] == "over" else f"{colours}, behind"

    @classmethod
    def apply(cls, picture, values):
        h, w, over = picture.height, picture.width, values["place"] == "over"
        if not over and not picture.has_alpha:
            return picture
        strength = values.number("opacity") / 100 if over else 1
        first, second = (
            np.array(convert_colour(values.colour(k), picture.profile), np.float32) for k in ("colour", "second")
        )
        for colour in (first, second):
            colour[3] *= strength
            colour[:3] *= colour[3] / 255
        if values["with"] == "colour":
            paint = np.empty((h, w, 4), np.uint8)
            paint[:] = np.rint(first)
        else:
            x = np.arange(w, dtype=np.float32) + 0.5 - w / 2
            y = (np.arange(h, dtype=np.float32) + 0.5 - h / 2)[:, None]
            if values["with"] == "radial":
                at = np.sqrt(x * x + y * y) / (math.hypot(w, h) / 2)
            else:
                a = math.radians(values.number("angle"))
                long = abs(w * math.cos(a)) + abs(h * math.sin(a))
                at = (x * math.cos(a) + y * math.sin(a)) / long + 0.5
            paint = np.empty((h, w, 4), np.uint8)
            for top in range(0, h, 256):
                share = np.clip(at[top : top + 256], 0, 1)[:, :, None]
                paint[top : top + 256] = np.rint(first * (1 - share) + second * share)
        photo = layer(picture)
        done = put(photo.copy(), paint) if over else put(paint, photo)
        return finish(picture, done, picture.has_alpha)


SURROUND_STEPS = (Background, Fill, Frame, RoundCorners, Shadow, Outline, Reflection, Tilt, Collage)
