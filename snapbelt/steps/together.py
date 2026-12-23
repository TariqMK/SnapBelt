"""Steps that make one file from many photos: PDF, GIF, contact sheet, CSV, panorama and joined scans."""

import csv
import io
import math
import uuid
from dataclasses import replace

import cv2
import numpy as np
from PIL import Image, ImageDraw

from ..engine import fonts
from ..engine.errors import MissingValue, SnapBeltError
from ..engine.expressions import Template
from ..engine.files import TYPES, Picture, clean_name, encode
from ..engine.metadata import Metadata
from ..engine.pdf import Pdf
from ..engine.profiles import convert
from ..engine.settings import Field, parse_colour
from ..engine.web import quantize
from .base import StepType
from .output import FULL_EXISTS, LOSSY, name_problems, target_path

PLACE = (
    Field("folder", "Folder", "text", "", help="Empty means the output folder, or a SnapBelt folder by the first photo."),
    Field(
        "name",
        "File name",
        "text",
        "Photos",
        help="Photos that give the same name go into the same file. {folder} makes one file for each folder.",
    ),
)  # fmt: skip


def named(name):
    return (PLACE[0], replace(PLACE[1], default=name))


def pictures(*types, start):
    return (
        Field("type", "File type", "choice", start, tuple((t, TYPES[t].label) for t in types)),
        Field("quality", "Quality", "number", 90, low=1, high=100, shown_if=("type", tuple(LOSSY))),
    )


def flat(picture, colour):
    """The pixels with a colour behind the transparent parts."""
    if not picture.has_alpha:
        return picture.pixels
    image = Image.fromarray(picture.pixels)
    return np.array(Image.alpha_composite(Image.new("RGBA", image.size, (*colour[:3], 255)), image).convert("RGB"))


def packed(pixels, quality=None):
    """Pixels as a JPEG, or as a PNG that is quick to make."""
    out = io.BytesIO()
    options = {"format": "PNG", "compress_level": 1}
    if quality:
        options = {"format": "JPEG", "quality": quality, "subsampling": 0 if quality >= 90 else 2}
    Image.fromarray(np.ascontiguousarray(pixels)).save(out, **options)
    return out.getvalue()


def reduced(pixels, size):
    """Pixels made smaller to fit inside this size. They are never made larger."""
    h, w = pixels.shape[:2]
    scale = min(1, size[0] / w, size[1] / h)
    if scale == 1:
        return pixels
    size = max(1, round(w * scale)), max(1, round(h * scale))
    image = Image.fromarray(pixels)
    if pixels.shape[2] == 4:
        return np.array(image.convert("RGBa").resize(size, Image.Resampling.LANCZOS).convert("RGBA"))
    return np.array(image.resize(size, Image.Resampling.LANCZOS))


class Together(StepType):
    """A step that collects photos.

    part() takes what it needs from one photo. build() makes the finished files from all parts, in list
    order. It gives bytes, or the path of a file in folder, and calls tick() often so Cancel works.
    """

    group, output, collects, compare = "Output: one for all", True, True, "after"

    @classmethod
    def problems(cls, settings):
        return name_problems(settings)

    @classmethod
    def shared_name(cls, values):
        """The folder and name. Photos with the same ones go into the same file."""
        return values.text("folder", clean_name).strip(), clean_name(values.text("name", clean_name))

    @classmethod
    def form(cls, values):
        """The file type, and its ending."""
        return values["type"], TYPES[values["type"]].ending

    @classmethod
    def file_count(cls, photos, values):
        return 1

    @classmethod
    def page(cls, number, values):
        """Which of the files holds this photo."""
        return 0

    @classmethod
    def shared_targets(cls, shared, out):
        first, values = shared.members[0], shared.values
        kind, ending = cls.form(values)
        path = target_path(first, values, ending, out or first.path.parent / "SnapBelt")
        yield path, kind, values["exists"]
        for number in range(2, cls.file_count(len(shared.members), values) + 1):
            yield path.with_name(f"{path.stem}-{number}{ending}"), kind, values["exists"]

    @classmethod
    def part(cls, picture, values):
        """The bytes to keep in a file, or None, and small details to keep in memory."""
        raise NotImplementedError

    @classmethod
    def build(cls, parts, values, folder, tick):
        raise NotImplementedError

    @classmethod
    def together(cls, parts, values, tick=lambda: None):
        """For a step with whole: the finished pixels, for the preview."""
        raise NotImplementedError

    @classmethod
    def drawn_at(cls, values, limit):
        """For a step with whole: the scale of a preview, or None for that of the photos."""
        return


PAPER = {"a3": (841.89, 1190.55), "a4": (595.28, 841.89), "a5": (419.53, 595.28),
         "letter": (612, 792), "legal": (612, 1008)}  # fmt: skip


class MakePdf(Together):
    kind, label = "make-pdf", "PDF"
    about = "Puts all photos into one PDF, one on each page."
    _paper = ("page", tuple(PAPER))
    fields = (
        *named("Photos"),
        Field(
            "page",
            "Page",
            "choice",
            "photo",
            (("photo", "As large as the photo"), ("a4", "A4"), ("a3", "A3"), ("a5", "A5"), ("letter", "US Letter"),
             ("legal", "US Legal")),
        ),
        Field(
            "turn",
            "Direction",
            "choice",
            "auto",
            (("auto", "Best for each photo"), ("upright", "Upright"), ("sideways", "Sideways")),
            shown_if=_paper,
        ),
        Field("margin", "Margin", "length", "10 mm", low=0, shown_if=_paper),
        Field("quality", "Quality", "number", 90, low=1, high=100),
        Field("background", "Page colour", "colour", "#ffffff"),
        FULL_EXISTS,
    )  # fmt: skip

    @classmethod
    def summary(cls, settings):
        page = dict(next(f for f in cls.fields if f.key == "page").choices).get(settings["page"], "")
        return f"{settings['name']}.pdf, {page if settings['page'] in PAPER else page.lower()}"

    @classmethod
    def form(cls, values):
        return "pdf", ".pdf"

    @classmethod
    def layout(cls, picture, values):
        """The page, and the photo on it as left, bottom, width, height. All are in points: 72 for each inch."""
        w, h = picture.width, picture.height
        if values["page"] == "photo":
            point = 72 / (picture.dpi or 96) / values.scale
            point *= min(1, 14400 / (max(w, h) * point))  # the largest page a PDF can have
            page = max(w * point, 3), max(h * point, 3)
            return page, (0, 0, *page)
        page = PAPER[values["page"]]
        if values["turn"] == "sideways" or values["turn"] == "auto" and w > h:
            page = page[::-1]
        margin = values.length("margin", min(page), 72) / values.scale  # a page has a real size, also in a preview
        room = page[0] - 2 * margin, page[1] - 2 * margin
        if min(room) < 9:
            raise SnapBeltError("Margin: There is no room left for the photo.")
        fit = min(room[0] / w, room[1] / h)
        wide, high = w * fit, h * fit
        return page, ((page[0] - wide) / 2, (page[1] - high) / 2, wide, high)

    @classmethod
    def part(cls, picture, values):
        page, box = cls.layout(picture, values)
        jpeg = packed(flat(picture, values.colour("background")), round(values.number("quality")))
        return jpeg, ((picture.width, picture.height), page, box, picture.profile)

    @classmethod
    def build(cls, parts, values, folder, tick):
        path = folder / uuid.uuid4().hex
        try:
            with open(path, "wb") as file:
                pdf = Pdf(file, cls.shared_name(values)[1])
                for part in parts:
                    tick()
                    size, page, box, profile = part.info
                    pdf.add(part.read(), size, page, box, profile, parse_colour(values["background"]))
                pdf.close()
            yield path
        finally:
            path.unlink(missing_ok=True)

    @classmethod
    def sketch(cls, picture, values):
        page, (left, bottom, wide, high) = cls.layout(picture, values)
        inches = " × ".join(f"{side / 72:.1f}" for side in page)
        if values["page"] == "photo":
            return picture.pixels, f"a page of {inches} inches"
        scale = max(picture.width, picture.height) / max(page)
        size = max(1, round(page[0] * scale)), max(1, round(page[1] * scale))
        colour = values.colour("background")
        out = np.empty((size[1], size[0], 3), np.uint8)
        out[:] = colour[:3]
        photo = reduced(flat(picture, colour), (max(1, wide * scale), max(1, high * scale)))
        x, y = round(left * scale), round((page[1] - bottom - high) * scale)
        area = out[y : y + photo.shape[0], x : x + photo.shape[1]]
        area[:] = photo[: area.shape[0], : area.shape[1]]
        return out, f"a page of {inches} inches"


class MakeGif(Together):
    kind, label = "make-gif", "Animated GIF"
    about = "Shows the photos one after the other. The first photo sets the size and shape."
    fields = (
        *named("Animation"),
        Field("size", "Longest side", "number", 800, low=16, high=4000, help="In pixels."),
        Field("seconds", "Seconds for each photo", "number", 0.5, low=0.02, high=60),
        Field("order", "Order", "choice", "once", (("once", "Forwards"), ("back", "Forwards, then backwards"))),
        Field("repeat", "Repeat", "switch", True),
        Field("dither", "Blend with dots", "switch", True, help="Smoother colours, but a larger file."),
        Field("background", "Colour of empty space", "colour", "#ffffff"),
        FULL_EXISTS,
    )

    @classmethod
    def summary(cls, settings):
        return f"{settings['name']}.gif, {settings['seconds']} s each"

    @classmethod
    def form(cls, values):
        return "gif", ".gif"

    @classmethod
    def frame(cls, picture, values):
        side = max(1, values.number("size") * values.scale)
        pixels = reduced(flat(picture, values.colour("background")), (side, side))
        return convert(pixels, picture.profile, None)  # a GIF has no colour profile

    @classmethod
    def part(cls, picture, values):
        return packed(cls.frame(picture, values)), None

    @classmethod
    def build(cls, parts, values, folder, tick):
        with Image.open(io.BytesIO(parts[0].read())) as first:
            size = first.size
        order = list(range(len(parts)))
        if values["order"] == "back":
            order += order[-2:0:-1]

        def frame(number):
            tick()
            with Image.open(io.BytesIO(parts[number].read())) as image:
                image = image.convert("RGB")
            if image.size != size:
                small = Image.fromarray(reduced(np.array(image), size))
                image = Image.new("RGB", size, parse_colour(values["background"])[:3])
                image.paste(small, ((size[0] - small.width) // 2, (size[1] - small.height) // 2))
            made = quantize(np.array(image), 256, dither=values["dither"])
            made.putpalette(made.getpalette("RGB"))  # a GIF has no half transparent colours
            return made

        path = folder / uuid.uuid4().hex
        options = {"loop": 0} if values["repeat"] else {}
        time = max(20, round(values.number("seconds") * 100) * 10)  # a GIF counts in hundredths of a second
        try:
            more = (frame(n) for n in order[1:])
            frame(0).save(path, "GIF", save_all=True, append_images=more, duration=time, disposal=1, **options)
            yield path
        finally:
            path.unlink(missing_ok=True)

    @classmethod
    def sketch(cls, picture, values):
        return cls.frame(replace(picture, profile=None), values), "one picture of the animation"


class ContactSheet(Together):
    kind, label = "contact-sheet", "Contact sheet"
    whole = True
    fields = (
        *named("Contact sheet"),
        Field("width", "Width of the sheet", "number", 2400, low=100, high=20000, help="In pixels."),
        Field("columns", "Photos across", "number", 5, low=1, high=50),
        Field(
            "rows",
            "Photos down",
            "number",
            "",
            low=1,
            high=200,
            optional=True,
            help="Empty puts all photos on one sheet. With a number, more photos make more sheets.",
        ),
        Field(
            "shape",
            "Shape of each place",
            "choice",
            "square",
            (("square", "Square"), ("wide", "Wide, 3:2"), ("tall", "Tall, 2:3")),
        ),
        Field("fill", "Fill each place", "switch", False, help="Cuts off the edges of photos with another shape."),
        Field("space", "Space between", "number", 1.5, low=0, high=20, help="A percentage of the sheet's width."),
        Field("caption", "Caption", "text", "{name}", optional=True, help="Empty means no caption."),
        Field("text_size", "Caption size", "number", 1.2, low=0.2, high=10, help="A percentage of the sheet's width."),
        Field("background", "Colour", "colour", "#ffffff"),
        Field("text", "Caption colour", "colour", "#303030"),
        *pictures("jpeg", "png", "tiff", "pdf", start="jpeg"),
        FULL_EXISTS,
    )

    @classmethod
    def summary(cls, settings):
        rows = f", {settings['rows']} down" if settings["rows"] not in ("", None) else ""
        return f"{settings['columns']} across{rows}"

    @classmethod
    def drawn_at(cls, values, limit):
        return min(1.0, limit / values.number("width"))

    @classmethod
    def places(cls, values):
        """How many photos fit on one sheet, or None for all."""
        if not values.is_set("rows"):
            return None
        return round(values.number("columns")) * round(values.number("rows"))

    @classmethod
    def file_count(cls, photos, values):
        each = cls.places(values)
        return math.ceil(photos / each) if each else 1

    @classmethod
    def page(cls, number, values):
        each = cls.places(values)
        return number // each if each else 0

    @classmethod
    def grid(cls, values):
        """The space, and the width and height of each place, in pixels."""
        width, columns = values.number("width") * values.scale, round(values.number("columns"))
        space = width * values.number("space") / 100
        wide = (width - space * (columns + 1)) / columns
        if wide < 4:
            raise SnapBeltError("There is no room for the photos. Use fewer across, or less space between.")
        return space, wide, wide * {"square": 1, "wide": 2 / 3, "tall": 1.5}[values["shape"]]

    @classmethod
    def part(cls, picture, values):
        _, wide, high = cls.grid(values)
        size = max(1, round(wide)), max(1, round(high))
        pixels = picture.pixels
        if values["fill"]:
            h, w = pixels.shape[:2]
            keep = min(w / size[0], h / size[1])
            cw, ch = max(1, round(size[0] * keep)), max(1, round(size[1] * keep))
            x, y = (w - cw) // 2, (h - ch) // 2
            pixels = pixels[y : y + ch, x : x + cw]
        # A photo smaller than its place keeps its size, also when a preview has another copy of it.
        grow = values.scale / values.photo_scale
        size = min(size[0], max(1, round(pixels.shape[1] * grow))), min(size[1], max(1, round(pixels.shape[0] * grow)))
        if grow > 1 and pixels.shape[1] < size[0] and pixels.shape[0] < size[1]:
            fit = min(size[0] / pixels.shape[1], size[1] / pixels.shape[0])
            pixels = cv2.resize(pixels, None, fx=fit, fy=fit, interpolation=cv2.INTER_LINEAR)
        small = convert(reduced(np.ascontiguousarray(pixels), size), picture.profile, None)
        text = values.text("caption").strip() if values.is_set("caption") else ""
        return packed(small), text

    @staticmethod
    def readable(text):
        """The caption with ? for each letter that the built-in font cannot write."""
        out = ""
        for char in " ".join(text.split()):
            try:
                fonts.check_text(None, char)
                out += char
            except SnapBeltError:
                out += "?"
        return out

    @classmethod
    def sheet(cls, parts, values, tick):
        space, wide, high = cls.grid(values)
        columns, width = round(values.number("columns")), max(1, round(values.number("width") * values.scale))
        size = max(1, width * values.number("text_size") / 100)
        line = size * 1.7 if values.is_set("caption") else 0
        rows = math.ceil(len(parts) / columns)
        height = max(1, round(space + rows * (high + line + space)))
        if values["type"] == "jpeg" and height > 65000 or width * height > 400_000_000:
            raise SnapBeltError("The sheet would be too large. Set Photos down, so it uses more sheets.")
        sheet = Image.new("RGB", (width, height), parse_colour(values["background"])[:3])
        pen, font = ImageDraw.Draw(sheet), fonts.load(None, size)
        for number, part in enumerate(parts):
            tick()
            row, column = divmod(number, columns)
            left, top = space + column * (wide + space), space + row * (high + line + space)
            with Image.open(io.BytesIO(part.read())) as image:
                spot = round(left + (wide - image.width) / 2), round(top + (high - image.height) / 2)
                sheet.paste(image, spot, image if image.mode == "RGBA" else None)
            text = cls.readable(part.info)
            if text and pen.textlength(text, font=font) > wide:  # keep the start and the end of a long name
                low, most = 0, len(text)
                while low < most:
                    middle = (low + most + 1) // 2
                    short = text[: (middle + 1) // 2] + "…" + text[len(text) - middle // 2 :]
                    low, most = (middle, most) if pen.textlength(short, font=font) <= wide else (low, middle - 1)
                text = text[: (low + 1) // 2] + "…" + text[len(text) - low // 2 :]
            if text:
                colour = parse_colour(values["text"])[:3]
                pen.text((left + wide / 2, top + high + line * 0.52), text, colour, font=font, anchor="mm")
        return np.array(sheet)

    @classmethod
    def build(cls, parts, values, folder, tick):
        each = cls.places(values) or len(parts)
        for start in range(0, len(parts), each):
            pixels = cls.sheet(parts[start : start + each], values, tick)
            yield encode(made(pixels, parts[0].source), values["type"], False, round(values.number("quality")))

    @classmethod
    def together(cls, parts, values, tick=lambda: None):
        return cls.sheet(parts, values, tick)


def made(pixels, source, dpi=None, profile=None):
    """A new picture, with no details from any photo."""
    return Picture(np.ascontiguousarray(pixels), dpi, profile, Metadata(), source, pixels_changed=True)


class CsvReport(Together):
    kind, label = "csv-report", "CSV report"
    pixels = False
    about = "Makes a table with one row for each photo, for a spreadsheet."
    fields = (
        *named("Photos"),
        Field(
            "columns",
            "Columns",
            "lines",
            "File: {name}.{ext}\nFolder: {folder}\nWidth: {width}\nHeight: {height}\nBytes: {filesize}\n"
            "Date: {date:yyyy-MM-dd HH:mm}\nCamera: {exif.camera}",
            help="One on each line, as a title, a colon and tags.",
        ),
        Field(
            "separator",
            "Between columns",
            "choice",
            "comma",
            (("comma", "Comma"), ("semicolon", "Semicolon"), ("tab", "Tab")),
            help="Try Semicolon if your spreadsheet shows everything in one column.",
        ),
        FULL_EXISTS,
    )

    @classmethod
    def summary(cls, settings):
        titles = [title for title, _ in cls.table(settings["columns"])]
        return f"{settings['name']}.csv, {len(titles)} column{'' if len(titles) == 1 else 's'}"

    @classmethod
    def problems(cls, settings):
        if not cls.table(settings["columns"]):
            return ["Columns: This field is empty."]
        return name_problems(settings)

    @staticmethod
    def table(text):
        """Each column as (title, text with tags)."""
        found = []
        for line in filter(str.strip, str(text).splitlines()):
            title, colon, rest = line.partition(":")
            found.append((title.strip(), rest.strip()) if colon and "{" not in title else (line.strip(" {}"), line))
        return found

    @classmethod
    def form(cls, values):
        return "csv", ".csv"

    @classmethod
    def part(cls, picture, values):
        cells = []
        for _, text in cls.table(values["columns"]):
            try:
                cell = Template(text).render(values.look_up, values.seed)
            except MissingValue:
                cell = ""  # not every photo has a camera
            # A spreadsheet would run text that starts like a formula, and photo details can come from anyone.
            if cell[:1] in ("=", "+", "-", "@", "\t", "\r") and not cell[1:].replace(".", "", 1).isdigit():
                cell = "'" + cell
            cells.append(cell)
        return None, cells

    @classmethod
    def sketch(cls, picture, values):
        row = " | ".join(cls.part(picture, values)[1])
        return picture.pixels, row if len(row) <= 80 else row[:79] + "…"

    @classmethod
    def build(cls, parts, values, folder, tick):
        out = io.StringIO(newline="")
        writer = csv.writer(out, delimiter={"comma": ",", "semicolon": ";", "tab": "\t"}[values["separator"]])
        writer.writerow([title for title, _ in cls.table(values["columns"])])
        writer.writerows(part.info for part in parts)
        yield out.getvalue().encode("utf-8-sig")  # the mark tells Excel that accents are Unicode


def covered(pixels):
    """255 where a photo is, 0 in the empty black space around them. Black inside a photo stays."""
    black = (pixels.max(axis=2) == 0).astype(np.uint8)
    count, areas = cv2.connectedComponents(black, connectivity=4)
    outside = np.zeros(count, bool)
    outside[np.unique(np.concatenate([areas[0], areas[-1], areas[:, 0], areas[:, -1]]))] = True
    outside[0] = False  # area 0 is everything that is not black
    return np.where(outside[areas], 0, 255).astype(np.uint8)


def inner_box(mask):
    """A large box with no empty pixel in it, as left, top, right, bottom."""
    scale = min(1, 500 / max(mask.shape))
    size = max(1, round(mask.shape[1] * scale)), max(1, round(mask.shape[0] * scale))
    small = cv2.erode((cv2.resize(mask, size, interpolation=cv2.INTER_AREA) >= 254).astype(np.uint8),
                      np.ones((3, 3), np.uint8), borderValue=1)  # fmt: skip
    best, box, heights = 0, None, np.zeros(size[0] + 1, int)
    for row in range(size[1]):
        heights[:-1] = np.where(small[row], heights[:-1] + 1, 0)
        stack = []
        for column, high in enumerate(heights):
            start = column
            while stack and stack[-1][1] >= high:
                start, tall = stack.pop()
                if tall * (column - start) > best:
                    best, box = tall * (column - start), (start, row + 1 - tall, column, row + 1)
            stack.append((start, high))
    if not box:
        return 0, 0, mask.shape[1], mask.shape[0]
    x, y = mask.shape[1] / size[0], mask.shape[0] / size[1]
    left, top, right, bottom = box
    return math.ceil(left * x), math.ceil(top * y), math.floor(right * x), math.floor(bottom * y)


class Join(Together):
    """Photos that overlap, made into one."""

    whole, least, mode = True, 2, cv2.Stitcher_PANORAMA

    @classmethod
    def summary(cls, settings):
        return f"{settings['name']}{TYPES[settings['type']].ending}" if settings["type"] in TYPES else ""

    @classmethod
    def part(cls, picture, values):
        largest = values.number("largest") * values.scale if values.is_set("largest") else math.inf
        pixels = reduced(flat(picture, (255, 255, 255)), (largest, largest))
        dpi = picture.dpi and picture.dpi * max(pixels.shape[:2]) / max(picture.width, picture.height)
        return packed(pixels), (pixels.shape[:2], picture.profile, dpi)

    @classmethod
    def together(cls, parts, values, tick=lambda: None):
        from ..engine.runner import total_memory

        size = sum(h * w for (h, w), *_ in (p.info for p in parts))
        if size * 45 > total_memory() * 0.6:
            raise SnapBeltError("These photos need too much memory together. Lower Largest side of each photo.")
        images, profile = [], parts[0].info[1]
        for part in parts:
            tick()
            with Image.open(io.BytesIO(part.read())) as image:
                images.append(convert(np.array(image), part.info[1], profile))
        cv2.setRNGSeed(1)  # the same photos always give the same result
        joiner = cv2.Stitcher.create(cls.mode)
        joiner.setRegistrationResol(1.2)  # finds small overlaps that the usual 0.6 megapixels misses
        try:
            state, pixels = joiner.stitch(images)
        except cv2.error:
            state, pixels = -1, None
        if state != cv2.Stitcher_OK or pixels is None:
            raise SnapBeltError("The photos do not overlap enough. About a third of each photo should be in the next.")
        used = set(np.asarray(joiner.component()).reshape(-1).tolist())
        lost = [p.source.title for n, p in enumerate(parts) if n not in used]
        if lost:
            more = f" and {len(lost) - 1} more" if len(lost) > 1 else ""
            raise SnapBeltError(f"{lost[0]}{more} could not be joined to the others.")
        mask = covered(pixels)
        if values["trim"]:
            left, top, right, bottom = inner_box(mask)
            return pixels[top:bottom, left:right]
        colour = np.array(parse_colour(values["background"])[:3], np.uint8)
        return np.where(mask[:, :, None] > 127, pixels, colour)

    @classmethod
    def build(cls, parts, values, folder, tick):
        pixels = cls.together(parts, values, tick)
        picture = made(pixels, parts[0].source, parts[0].info[2], parts[0].info[1])
        yield encode(picture, values["type"], False, round(values.number("quality")))


def joining(name, largest, trim, start):
    return (
        *named(name),
        Field(
            "largest",
            "Largest side of each photo",
            "number",
            largest,
            low=200,
            high=20000,
            optional=True,
            help="In pixels. Lower is faster and needs less memory. Empty keeps the full size.",
        ),
        Field("trim", "Cut off uneven edges", "switch", trim),
        Field("background", "Colour of empty space", "colour", "#ffffff", shown_if=("trim", (False,))),
        *pictures("jpeg", "png", "tiff", "webp", start=start),
        FULL_EXISTS,
    )


class Panorama(Join):
    kind, label = "panorama", "Panorama"
    about = "Joins photos that were taken from one spot while turning. About a third of each must be in the next."
    fields = joining("Panorama", 3000, True, "jpeg")


class JoinScans(Join):
    kind, label = "join-scans", "Join scans"
    about = "Joins the parts of a page or poster that was too large to scan at once. The parts must overlap."
    mode = cv2.Stitcher_SCANS
    fields = joining("Joined scan", 5000, False, "png")


TOGETHER_STEPS = (MakePdf, MakeGif, ContactSheet, Panorama, JoinScans, CsvReport)
