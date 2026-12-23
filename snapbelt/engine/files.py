"""Finding, opening and encoding image files."""

import io
import math
import os
import re
import stat
import struct
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pillow_heif
from PIL import ExifTags, Image, ImageCms, ImageOps, PngImagePlugin, TiffImagePlugin, UnidentifiedImageError

from . import vectors
from .errors import MissingValue, SnapBeltError, UnknownYet
from .metadata import Metadata, iptc_segment, rebuild_jpeg
from .profiles import to_cmyk
from .stamps import Stamp

pillow_heif.register_heif_opener()
MAX_PIXELS = 500_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

# Description, maker, model, software, date, artist and copyright
TIFF_TEXT_TAGS = (270, 271, 272, 305, 306, 315, 33432)
OUTPUT_FOLDER = "SnapBelt"
SKIP_FOLDERS = {OUTPUT_FOLDER.casefold(), "snapbelt-data"}


@dataclass(frozen=True)
class FileType:
    """A file type SnapBelt can save."""

    label: str
    pillow: str
    ending: str
    alpha: bool = False
    quality: bool = False


TYPES = {
    "jpeg": FileType("JPEG", "JPEG", ".jpg", quality=True),
    "cmyk": FileType("JPEG for print (CMYK)", "JPEG", ".jpg", quality=True),
    "png": FileType("PNG", "PNG", ".png", alpha=True),
    "webp": FileType("WebP", "WEBP", ".webp", alpha=True, quality=True),
    "heic": FileType("HEIC", "HEIF", ".heic", alpha=True, quality=True),
    "avif": FileType("AVIF", "AVIF", ".avif", alpha=True, quality=True),
    "tiff": FileType("TIFF", "TIFF", ".tif", alpha=True),
    "gif": FileType("GIF", "GIF", ".gif", alpha=True),
    "bmp": FileType("BMP", "BMP", ".bmp"),
    "jp2": FileType("JPEG 2000", "JPEG2000", ".jp2", alpha=True, quality=True),
    "tga": FileType("TGA", "TGA", ".tga", alpha=True),
    "pcx": FileType("PCX", "PCX", ".pcx"),
    "ico": FileType("Icon", "ICO", ".ico", alpha=True),
    "pdf": FileType("PDF", "PDF", ".pdf", quality=True),
}
RAW = {".3fr", ".arw", ".bay", ".cr2", ".cr3", ".crw", ".dcr", ".dng", ".erf", ".iiq", ".kdc", ".mef", ".mos", ".mrw", ".nef", ".nrw", ".orf", ".pef", ".raf", ".raw", ".rw2", ".rwl", ".sr2", ".srf", ".srw", ".x3f"}  # fmt: skip
OPENS = RAW | vectors.SVG | vectors.PDF | {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp", ".heic", ".heif", ".hif", ".avif", ".tif", ".tiff", ".gif", ".bmp", ".dib", ".jp2", ".j2k", ".jpc", ".jpx", ".tga", ".pcx", ".ico", ".psd", ".ppm", ".pgm", ".pbm"}  # fmt: skip
PILLOW_TO_TYPE = {t.pillow: key for key, t in TYPES.items() if key not in ("pdf", "cmyk")} | {
    "MPO": "jpeg",
    "DIB": "bmp",
}


@dataclass(frozen=True)
class Shape:
    """The size of an image, without its pixels. Used to predict a run. None means not known yet."""

    width: int | None
    height: int | None
    dpi: float | None
    has_alpha: bool
    changed: dict = field(default_factory=dict)  # details that steps have changed, for {tags} and expressions
    selected: bool = False  # a selection limits the next colour and effect steps


@dataclass(frozen=True)
class Picture:
    """An image in memory. Steps never change one: they return a new one, so branches can share it."""

    pixels: np.ndarray  # height x width x 3 or 4, 8 bits, always the right way up
    dpi: float | None
    profile: bytes | None
    meta: Metadata
    source: "Source"
    pixels_changed: bool = False
    meta_changed: bool = False
    changed: dict = field(default_factory=dict)  # as in Shape
    stamp: Stamp | None = None  # the date and read-only mark for the saved file
    mask: np.ndarray | None = None  # the selection: height x width, from 0 (not selected) to 255. None is no selection

    def __post_init__(self):
        self.pixels.flags.writeable = False
        if self.mask is not None:
            self.mask.flags.writeable = False

    @property
    def width(self):
        return self.pixels.shape[1]

    @property
    def height(self):
        return self.pixels.shape[0]

    @property
    def has_alpha(self):
        return self.pixels.shape[2] == 4

    @property
    def selected(self):
        return self.mask is not None

    def with_pixels(self, pixels):
        return replace(self, pixels=np.ascontiguousarray(pixels), pixels_changed=True)


@dataclass
class Source:
    """One image in the list, and what its file header says about it."""

    path: Path
    index: int = 1
    count: int = 1
    below: Path = Path()  # the subfolder it was found in, under the folder the user added
    page: int = 0  # for a PDF with more than one page: which page, and how many there are
    pages: int = 1
    vector: int = vectors.SIZE  # for SVG and PDF: the longest side in pixels
    _header: dict | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def header(self):
        with self._lock:
            if self._header is None:
                self._header = _read_header(self.path, self.page)
            return self._header

    def again(self, index=None, count=None, read=False):
        """The same image, with a new place in the list. read: forget what the header said."""
        index, count = self.index if index is None else index, self.count if count is None else count
        return replace(self, index=index, count=count, _header=None if read else self._header, _lock=threading.Lock())

    @property
    def title(self):
        """The name to show."""
        return f"{self.path.name}, page {self.page + 1:,}" if self.pages > 1 else self.path.name

    @property
    def name(self):
        """The file name without its ending. Each page of a PDF has its own."""
        return f"{self.path.stem}-{self.page + 1:0{len(str(self.pages))}}" if self.pages > 1 else self.path.stem

    @property
    def shape(self):
        h = self.header
        if h["own"]:
            size = vectors.fit(h["own"], self.vector)
            dpi = round(72 * max(size) / max(h["own"]), 2) if self.path.suffix.lower() in vectors.PDF else None
            return Shape(*size, dpi, h["alpha"])
        return Shape(h["width"], h["height"], h["dpi"], h["alpha"])

    @property
    def is_raw(self):
        return self.path.suffix.lower() in RAW

    def look_up(self, name, shape):
        """The value of a name in an expression, for this image at this point in the chain."""
        if name in ("width", "height", "ratio"):
            if shape.width is None or shape.height is None:
                raise UnknownYet("This depends on the finished image.")
            return {"width": shape.width, "height": shape.height, "ratio": shape.width / shape.height}[name]
        if name == "dpi":
            if not shape.dpi:
                raise MissingValue("The image has no DPI value.")
            return shape.dpi
        if name == "alpha":
            return shape.has_alpha
        if name in ("piece", "row", "column"):
            raise MissingValue(f"Only Split into grid and Separate objects have a {name}.")
        if name in ("name", "ext", "folder", "index", "count"):
            return {
                "name": self.name,
                "ext": self.path.suffix.lower().lstrip("."),
                "folder": self.path.absolute().parent.name,
                "index": self.index,
                "count": self.count,
            }[name]
        if name == "filesize":
            return self.path.stat().st_size
        modified = datetime.fromtimestamp(self.path.stat().st_mtime)
        if name == "modified":
            return modified
        key = "taken" if name == "date" else name.partition(".")[2]
        value = shape.changed.get(key, self.header["exif"].get(key))
        if value is None:
            if name == "date":
                return modified
            raise MissingValue(f'The image has no value for "{name}".')
        return value


# Finding images


def natural_key(path):
    """Sort photo2 before photo10."""
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p.casefold()) for p in re.split(r"(\d+)", str(path)) if p]


def find_images(inputs, subfolders=False, on_found=None):
    """Turn files and folders into a list of sources. Files that are not images are left out."""
    found, seen = [], set()

    def add(path, below=Path()):
        key = os.path.normcase(path.resolve())
        if key not in seen:
            seen.add(key)
            pages = vectors.pdf_pages(path) if path.suffix.lower() in vectors.PDF else 1
            found.extend(Source(path, below=below, page=page, pages=pages) for page in range(pages))
            if on_found:
                on_found(len(found))

    def is_hidden(entry):
        if entry.name.startswith("."):
            return True
        if os.name == "nt":
            return bool(entry.stat().st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)
        return False

    def scan(folder, below):
        try:
            entries = sorted(folder.iterdir(), key=lambda p: natural_key(p.name))
        except OSError as error:
            raise SnapBeltError(f"The folder could not be read: {folder} ({error.strerror})") from None
        folders = []
        for entry in entries:
            if is_hidden(entry):
                continue
            if entry.is_dir():
                # Leave out our own results, so a second run does not process them again.
                if subfolders and not entry.is_symlink() and entry.name.casefold() not in SKIP_FOLDERS:
                    folders.append(entry)
            elif entry.suffix.lower() in OPENS:
                add(entry, below)
        for entry in folders:
            scan(entry, below / entry.name)

    for item in inputs:
        item = Path(item)
        if item.is_dir():
            scan(item, Path())
        elif item.exists():
            add(item)
        else:
            raise SnapBeltError(f"This was not found: {item}")
    for index, source in enumerate(found, 1):
        source.index, source.count = index, len(found)
    return found


# Opening


def _explain(path, error):
    if isinstance(error, SnapBeltError):
        return error
    if isinstance(error, UnidentifiedImageError):
        return SnapBeltError("SnapBelt cannot open this file. It is damaged, or it is not an image.")
    if isinstance(error, Image.DecompressionBombError):
        return SnapBeltError(f"This image is larger than {MAX_PIXELS // 1_000_000} megapixels.")
    if isinstance(error, FileNotFoundError):
        return SnapBeltError("The file is no longer there.")
    if isinstance(error, PermissionError):
        return SnapBeltError("You do not have permission to open this file.")
    if isinstance(error, MemoryError):
        return SnapBeltError("There was not enough memory for this image.")
    return SnapBeltError(f"The image could not be read. It may be damaged. ({error})")


def _dpi(image):
    try:
        value = float(image.info["dpi"][0])
    except (KeyError, TypeError, ValueError, IndexError, ZeroDivisionError):
        return None
    return round(value, 2) if 1 < value < 100_000 else None


def _has_alpha(image):
    return image.mode in ("RGBA", "LA", "PA", "La", "RGBa") or "transparency" in image.info


def _exif_values(image):
    """The EXIF values that expressions can use."""
    try:
        exif = image.getexif()
        details = exif.get_ifd(ExifTags.IFD.Exif)
    except Exception:  # a damaged EXIF block must not stop the image from opening
        return {}

    def text(value):
        if not isinstance(value, str):
            return None
        try:  # cameras write UTF-8, but Pillow reads each byte as one character
            value = value.encode("latin-1").decode("utf-8")
        except UnicodeError:
            pass
        return value.strip("\0 ") or None

    def number(value):
        try:
            value = float(value[0] if isinstance(value, tuple) else value)
        except (TypeError, ValueError, ZeroDivisionError, IndexError):
            return None
        return value if math.isfinite(value) else None

    def date(value):
        try:
            return datetime.strptime(str(value).strip("\0 "), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            return None

    return {
        "make": text(exif.get(271)),
        "camera": text(exif.get(272)),
        "lens": text(details.get(42036)),
        "iso": number(details.get(34855)),
        "aperture": number(details.get(33437)),
        "exposure": number(details.get(33434)),
        "focal": number(details.get(37386)),
        "taken": date(details.get(36867)),
        "artist": text(exif.get(315)),
        "copyright": text(exif.get(33432)),
        "title": text(exif.get(270)),
    }


def _orientation(image):
    try:
        value = image.getexif().get(ExifTags.Base.Orientation, 1)
    except Exception:
        return 1
    return value if value in range(1, 9) else 1


def _read_header(path, page=0):
    try:
        exif = {}
        if path.suffix.lower() in vectors.SVG | vectors.PDF:
            drawing = path.suffix.lower() in vectors.SVG
            own = vectors.svg_size(path) if drawing else vectors.pdf_size(path, page)
            return {"own": own, "dpi": None, "alpha": drawing, "type": None, "frames": 1, "exif": {}, "turn": 1}
        if path.suffix.lower() in RAW:
            import rawpy

            with rawpy.imread(str(path)) as raw:
                sizes = raw.sizes
                width, height = sizes.iwidth, sizes.iheight
                if sizes.flip in (5, 6):
                    width, height = height, width
            try:
                with Image.open(path) as image:
                    exif = _exif_values(image)
            except (OSError, ValueError, SyntaxError):
                pass  # not every RAW type has a header Pillow knows
            return {
                "own": None,
                "width": width,
                "height": height,
                "dpi": None,
                "alpha": False,
                "type": None,
                "frames": 1,
                "exif": exif,
                "turn": 1,
            }
        with Image.open(path) as image:
            width, height = image.size
            turn = _orientation(image)
            if turn >= 5:
                width, height = height, width
            return {
                "own": None,
                "width": width,
                "height": height,
                "dpi": _dpi(image),
                "alpha": _has_alpha(image),
                "type": PILLOW_TO_TYPE.get(image.format),
                "frames": 1 if image.format in ("MPO", "PSD") else getattr(image, "n_frames", 1),
                "exif": _exif_values(image),
                "turn": turn,
            }
    except Exception as error:
        raise _explain(path, error) from error


def _raw_blocks(image):
    """The untouched EXIF, IPTC and XMP bytes of an opened file."""
    exif = image.info.get("exif", b"")
    xmp = image.info.get("xmp", b"") or image.info.get("XML:com.adobe.xmp", b"")
    iptc = b""
    if image.format == "TIFF":
        tags = image.tag_v2
        xmp, iptc = tags.get(700, b""), tags.get(33723, b"")
        picked = Image.Exif()
        for tag in TIFF_TEXT_TAGS:
            if isinstance(tags.get(tag), str):
                picked[tag] = tags[tag].encode("latin-1", "replace")  # the bytes as they are in the file
        for ifd in (ExifTags.IFD.Exif, ExifTags.IFD.GPSInfo):
            values = image.getexif().get_ifd(ifd)
            if values:
                picked.get_ifd(ifd).update(values)
        exif = picked.tobytes() if len(picked) or picked._ifds else b""
    elif isinstance(image.info.get("photoshop"), dict):
        iptc = image.info["photoshop"].get(0x0404, b"")
    if isinstance(xmp, str):
        xmp = xmp.encode("utf-8")
    return Metadata(*(b if isinstance(b, bytes) else b"" for b in (exif, iptc, xmp)))


def _to_rgb(image):
    """Convert any kind of image to 8-bit RGB or RGBA. Returns it with its colour profile."""
    profile = image.info.get("icc_profile") or None
    alpha = _has_alpha(image)
    if image.mode in ("I;16", "I;16L", "I;16B", "I;16N", "I", "F"):
        values = np.asarray(image, dtype=np.float32)
        # 16-bit files use the whole 0 to 65535 range. Only shrink values that need it.
        scale = 257 if image.mode.startswith("I;16") or values.max(initial=0) > 255 else 1
        image = Image.fromarray(np.clip(values / scale + 0.5, 0, 255).astype(np.uint8))
    if profile:
        try:
            space = ImageCms.ImageCmsProfile(io.BytesIO(profile)).profile.xcolor_space.strip()
            if space != "RGB":
                # A CMYK or grey profile would give wrong colours on an RGB image.
                if space == image.mode or (space == "GRAY" and image.mode == "L"):
                    image = ImageCms.profileToProfile(
                        image, io.BytesIO(profile), ImageCms.createProfile("sRGB"), outputMode="RGB"
                    )
                profile = None
        except (ImageCms.PyCMSError, OSError, ValueError):
            profile = None
    return image.convert("RGBA" if alpha else "RGB"), profile


def open_picture(source, long_edge=None):
    """Read an image's pixels and details, turned the right way up.

    With long_edge, the copy is reduced to that size. Previews use this.
    """
    header, shape = source.header, source.shape
    whole = max(shape.width, shape.height)
    reduce = long_edge is not None and long_edge < whole

    def fit(image):
        size = (max(1, round(side * long_edge / whole)) for side in (shape.width, shape.height))
        return image.resize(tuple(size), Image.Resampling.LANCZOS, reducing_gap=3) if reduce else image

    try:
        if header["own"]:
            size = vectors.fit(header["own"], long_edge if reduce else source.vector)
            if source.path.suffix.lower() in vectors.SVG:
                pixels = vectors.draw_svg(source.path, size)
            else:
                pixels = vectors.draw_pdf(source.path, source.page, size)
            return Picture(pixels, shape.dpi, None, Metadata(), source, pixels_changed=True)
        if source.is_raw:
            import rawpy

            with rawpy.imread(str(source.path)) as raw:
                pixels = raw.postprocess(use_camera_wb=True, output_bps=8, half_size=reduce and long_edge * 2 <= whole)
            try:
                with Image.open(source.path) as image:
                    meta = _raw_blocks(image).with_orientation(1)
            except (OSError, ValueError, SyntaxError, AttributeError):
                meta = Metadata()
            return Picture(np.array(fit(Image.fromarray(pixels))), None, None, meta, source, pixels_changed=True)
        with Image.open(source.path) as image:
            if reduce:
                image.draft(None, (long_edge, long_edge))  # a JPEG can be read faster at a smaller size
            image.load()
            meta = _raw_blocks(image)
            upright = ImageOps.exif_transpose(image)
            upright.info.setdefault("icc_profile", image.info.get("icc_profile"))
            if "transparency" in image.info:
                upright.info.setdefault("transparency", image.info["transparency"])
            rgb, profile = _to_rgb(upright)
            return Picture(np.array(fit(rgb)), header["dpi"], profile, meta, source)
    except Exception as error:
        raise _explain(source.path, error) from error


# Saving


def file_type(source, wanted):
    """The type to save as, and the ending to use. "same" keeps the original's own ending."""
    if wanted != "same":
        return wanted, TYPES[wanted].ending
    kept = source.header["type"]
    if source.header["own"]:
        raise SnapBeltError("A PDF or SVG opens as a picture and cannot be saved back. Choose a file type.")
    if kept is None:
        raise SnapBeltError(f"SnapBelt cannot save {source.path.suffix or 'this type of'} files. Choose a file type.")
    return kept, source.path.suffix or TYPES[kept].ending


def _flatten(pixels, colour):
    alpha = pixels[:, :, 3:].astype(np.uint16)
    back = np.array(colour[:3], np.uint16)
    return ((pixels[:, :, :3] * alpha + back * (255 - alpha) + 127) // 255).astype(np.uint8)


def encode(picture, kind, same, quality=90, lossless=False, background=(255, 255, 255, 255), ink=None):
    """Turn a picture into the bytes of a file.

    same means the user asked to keep the file type. Then an image that was not changed is copied
    exactly, and a JPEG with only its details changed keeps its picture data, with no quality lost.
    ink is a print profile, for CMYK.
    """
    source = picture.source
    if same and not picture.pixels_changed:
        if not picture.meta_changed:
            return source.path.read_bytes()
        if kind == "jpeg":
            try:
                dpi = picture.dpi if picture.dpi != source.header["dpi"] else None
                return rebuild_jpeg(source.path.read_bytes(), picture.meta, dpi)
            except (ValueError, IndexError, KeyError):
                pass  # an unusual JPEG: save it again below instead
    file = TYPES[kind]
    pixels = picture.pixels
    if picture.has_alpha and not file.alpha:
        pixels = _flatten(pixels, background)
    if file.pillow == "JPEG" and max(pixels.shape[:2]) > 65535 or kind == "webp" and max(pixels.shape[:2]) > 16383:
        raise SnapBeltError(f"This image is too large for {file.label}. Add a Resize step, or choose another type.")
    if kind == "ico" and max(pixels.shape[:2]) > 256:
        raise SnapBeltError("An icon can be at most 256 x 256 pixels. Add a Resize step before this one.")

    image, profile = Image.fromarray(pixels), picture.profile
    if kind == "cmyk":
        image, profile, kind = to_cmyk(pixels, profile, ink), ink, "jpeg"
    # The picture is already the right way up, so viewers must not turn it again.
    meta = picture.meta.without_thumbnail().with_orientation(1)
    options = {}
    if picture.dpi:
        options["dpi"] = (picture.dpi, picture.dpi)
    if profile and kind in ("jpeg", "png", "webp", "heic", "avif", "tiff"):
        options["icc_profile"] = profile
    if meta.exif and kind in ("jpeg", "png", "webp", "heic", "avif"):
        options["exif"] = meta.exif
    if meta.xmp and kind in ("jpeg", "webp", "heic", "avif") and len(meta.xmp) < 65000:
        options["xmp"] = meta.xmp
    if kind == "jpeg":
        options |= {"quality": quality, "subsampling": 0 if quality >= 90 else 2, "optimize": True}
    elif kind == "webp":
        options |= {"quality": quality, "lossless": lossless, "method": 4, "exact": lossless}
    elif kind in ("heic", "avif"):
        options |= {"quality": quality}
    elif kind == "png":
        options["pnginfo"] = info = PngImagePlugin.PngInfo()
        if meta.xmp:
            info.add_itxt("XML:com.adobe.xmp", meta.xmp.decode("utf-8", "replace"))
    elif kind == "tiff":
        options["compression"] = "tiff_lzw"
    elif kind == "jp2":
        options |= {"irreversible": quality < 100, "quality_mode": "dB", "quality_layers": [25 + quality * 0.25]}
        if quality == 100:
            options = {"irreversible": False}
    elif kind == "tga":
        options["compression"] = "tga_rle"
    elif kind == "ico":
        options = {"sizes": [image.size]}
    elif kind == "pdf":
        options = {"resolution": picture.dpi or 96, "quality": quality}

    out = io.BytesIO()
    try:
        image.save(out, file.pillow, **options)
    except (OSError, ValueError, TypeError, RuntimeError) as error:
        raise SnapBeltError(f"The image could not be saved as {file.label}. ({error})") from error
    raw = out.getvalue()
    if kind == "tiff":
        raw = _add_tiff_details(raw, meta)
    if kind == "jpeg" and meta.iptc:
        block = iptc_segment(meta.iptc)
        if len(block) <= 65533:
            raw = raw[:2] + b"\xff\xed" + (len(block) + 2).to_bytes(2, "big") + block + raw[2:]
    return raw


def _add_tiff_details(raw, meta):
    """Add photo details to a finished TIFF. The compressing TIFF writer cannot store camera details.

    The new data goes after the picture, with a new tag list that points to it and to the old values.
    """
    if raw[:4] != b"II*\0" or not (meta.exif or meta.xmp or meta.iptc):
        return raw
    start = struct.unpack_from("<L", raw, 4)[0]
    count = struct.unpack_from("<H", raw, start)[0]
    entries = {}
    for at in range(start + 2, start + 2 + count * 12, 12):
        entries[struct.unpack_from("<H", raw, at)[0]] = raw[at : at + 12]
    data = bytearray(raw)

    def add(tag, kind, value, length):
        if len(value) > 4:
            data.extend(b"\0" * (len(data) % 2))
            place = struct.pack("<L", len(data))
            data.extend(value)
        else:
            place = value.ljust(4, b"\0")
        entries[tag] = struct.pack("<HHL", tag, kind, length) + place

    if meta.exif:
        exif = Image.Exif()
        exif.load(meta.exif)
        for tag in TIFF_TEXT_TAGS:
            if isinstance(exif.get(tag), str):
                value = exif[tag].encode("latin-1", "replace") + b"\0"
                add(tag, 2, value, len(value))
        for ifd in (ExifTags.IFD.Exif, ExifTags.IFD.GPSInfo):
            values = exif.get_ifd(ifd)
            if values:
                block = TiffImagePlugin.ImageFileDirectory_v2(prefix=b"II")
                for tag, value in values.items():
                    if not isinstance(value, dict):
                        block[tag] = value.encode("latin-1", "replace") if isinstance(value, str) else value
                data.extend(b"\0" * (len(data) % 2))
                place = len(data)
                data.extend(block.tobytes(place))
                entries[ifd] = struct.pack("<HHLL", ifd, 4, 1, place)
    if meta.xmp:
        add(700, 1, meta.xmp, len(meta.xmp))
    if meta.iptc:
        add(33723, 7, meta.iptc, len(meta.iptc))
    data.extend(b"\0" * (len(data) % 2))
    struct.pack_into("<L", data, 4, len(data))
    data.extend(struct.pack("<H", len(entries)) + b"".join(entries[tag] for tag in sorted(entries)) + bytes(4))
    return bytes(data)


def check_encoded(raw, kind):
    """Open the finished bytes again, so a bad file never takes the place of a good one."""
    marks = {"pdf": (b"%PDF-", b"%%EOF"), "svg": (b"<?xml", b"</svg>")}
    if kind in marks:
        if isinstance(raw, Path):
            with open(raw, "rb") as file:
                start = file.read(16)
                file.seek(max(0, raw.stat().st_size - 1024))
                end = file.read()
        else:
            start, end = raw[:16], raw[-1024:]
        if not start.startswith(marks[kind][0]) or marks[kind][1] not in end:
            raise SnapBeltError(f"The finished {kind.upper()} is damaged, so it was not saved.")
        return
    if kind == "csv":
        return
    try:
        with Image.open(raw if isinstance(raw, Path) else io.BytesIO(raw)) as image:
            image.load()
    except Exception as error:
        raise SnapBeltError(f"The finished file could not be opened again, so it was not saved. ({error})") from error


# Names


def clean_name(text):
    """Remove characters that Windows, macOS or Linux do not allow in a file name."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", text).strip().rstrip(". ")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", text):
        text = "_" + text
    while len(text.encode("utf-8")) > 200:
        text = text[:-1]
    return text
