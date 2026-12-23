"""Opens SVG and PDF files. They have no size in pixels, so the chain says how large the picture must be."""

import gzip
import io
import re
import threading
from xml.etree import ElementTree

import numpy as np
from PIL import Image

from .errors import SnapBeltError

SVG, PDF = {".svg", ".svgz"}, {".pdf"}
SIZE, SMALLEST, LARGEST = 3000, 16, 16000  # the longest side in pixels: normal, and the limits
LARGEST_FILE = 100_000_000
UNITS = {"": 1, "px": 1, "pt": 4 / 3, "pc": 16, "in": 96, "cm": 96 / 2.54, "mm": 96 / 25.4}
ElementTree.register_namespace("", "http://www.w3.org/2000/svg")
_pdf_lock = threading.RLock()  # PDFium can only do one thing at a time


def fit(own, longest):
    """The size in pixels of a picture whose longest side is this long."""
    scale = longest / max(own)
    return max(1, round(own[0] * scale)), max(1, round(own[1] * scale))


# SVG


def _svg(path):
    """The drawing, without links to other files. A drawing from someone else must not pull in the user's files."""
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        with gzip.open(io.BytesIO(raw)) as file:
            raw = file.read(LARGEST_FILE + 1)
    if len(raw) > LARGEST_FILE:
        raise SnapBeltError("This SVG is too large to open.")
    try:
        root = ElementTree.fromstring(raw)
    except (ElementTree.ParseError, ValueError, LookupError):
        raise SnapBeltError("This SVG is damaged.") from None
    if root.tag.rpartition("}")[2] != "svg":
        raise SnapBeltError("This file is not an SVG drawing.")
    for item in root.iter():
        for key in [k for k in item.attrib if k.rpartition("}")[2] == "href"]:
            if not item.attrib[key].strip().startswith(("#", "data:")):
                del item.attrib[key]
    return root


def _draw_svg(root, size=None):
    import resvg_py

    text = ElementTree.tostring(root, encoding="unicode")
    try:
        raw = resvg_py.svg_to_bytes(svg_string=text, **({"width": size[0], "height": size[1]} if size else {}))
    except ValueError:
        raise SnapBeltError("This SVG could not be drawn. It may be damaged.") from None
    return Image.open(io.BytesIO(bytes(raw))).convert("RGBA")


def _length(text):
    """A length in pixels, or None if it is missing or depends on the page around it."""
    found = re.fullmatch(r"\s*\+?(\d*\.?\d+(?:[eE][-+]?\d+)?)\s*([a-z]*)\s*", text or "")
    size = float(found[1]) * UNITS[found[2]] if found and found[2] in UNITS else 0
    return size if 0 < size < 1e7 else None


def svg_size(path):
    """The width and height that the drawing gives itself."""
    root = _svg(path)
    width, height = _length(root.get("width")), _length(root.get("height"))
    box = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", root.get("viewBox") or "")
    if len(box) == 4 and float(box[2]) > 0 and float(box[3]) > 0:
        shape = float(box[2]) / float(box[3])
        if width and not height:
            height = width / shape
        elif height and not width:
            width = height * shape
        elif not width:
            width, height = float(box[2]), float(box[3])
    if not (width and height):
        width, height = _draw_svg(root).size
    if max(width, height) / min(width, height) > 1000:
        raise SnapBeltError("This SVG has an unusual shape that SnapBelt cannot open.")
    return width, height


def draw_svg(path, size):
    image = _draw_svg(_svg(path), size)
    return np.array(image if image.size == size else image.resize(size, Image.Resampling.LANCZOS))


# PDF


class _Pdf:
    """An open PDF. Only one at a time."""

    def __init__(self, path):
        self.path = path

    def __enter__(self):
        import pypdfium2

        _pdf_lock.acquire()
        try:
            self.path.stat()  # a clear error if it is gone
            self.file = pypdfium2.PdfDocument(self.path)
            return self.file
        except pypdfium2.PdfiumError as error:
            _pdf_lock.release()
            if "password" in str(error).lower():
                raise SnapBeltError("This PDF needs a password, so SnapBelt cannot open it.") from None
            raise SnapBeltError("This PDF is damaged, or it is not a PDF.") from None
        except BaseException:
            _pdf_lock.release()
            raise

    def __exit__(self, *_):
        self.file.close()
        _pdf_lock.release()


def pdf_pages(path):
    """The number of pages, or 1 if the file cannot be opened. Opening it later says why."""
    try:
        with _Pdf(path) as file:
            return max(1, len(file))
    except (SnapBeltError, OSError):
        return 1


def pdf_size(path, page):
    """The width and height of a page, in points."""
    with _Pdf(path) as file:
        if page >= len(file):
            raise SnapBeltError("This page is no longer in the PDF.")
        width, height = file[page].get_size()
    if min(width, height) <= 0 or max(width, height) / min(width, height) > 1000:
        raise SnapBeltError("This page has an unusual shape that SnapBelt cannot open.")
    return width, height


def draw_pdf(path, page, size):
    with _Pdf(path) as file:
        file.init_forms()  # so that filled-in fields show
        sheet = file[page]
        scale = max(size[0] / sheet.get_width(), size[1] / sheet.get_height())
        drawn = sheet.render(scale=scale, rev_byteorder=True, prefer_bgrx=False)
        image = drawn.to_pil().convert("RGB")
    return np.array(image if image.size == size else image.resize(size, Image.Resampling.LANCZOS))
