"""Small files for web pages: standard colours, no private details, and only as much quality as needed."""

import io
from dataclasses import replace

import _cffi_backend  # noqa: F401 - imagequant needs it, and this makes PyInstaller include it
import imagequant
import mozjpeg_lossless_optimization
from mozjpeg_lossless_optimization import COPY_MARKERS
from PIL import Image

from .errors import SnapBeltError
from .files import encode
from .metadata import Metadata
from .profiles import convert

LOWEST = 10
WEB_TYPES = ("jpeg", "webp", "avif", "png")


def quantize(pixels, colours, quality=100, dither=True):
    """Reduce an image to a few colours. Returns it as a palette image."""
    height, width = pixels.shape[:2]
    raw = Image.fromarray(pixels).convert("RGBA").tobytes()
    index, palette = imagequant.quantize_raw_rgba_bytes(
        raw, width, height, dithering_level=1.0 if dither else 0.0, max_colors=colours, max_quality=quality
    )
    image = Image.frombytes("P", (width, height), bytes(index))
    image.putpalette(bytes(palette), "RGBA")
    return image


def encode_web(picture, kind, quality, background, limit=None, copyright=True):
    """The bytes of a small file. limit is the largest size in bytes: quality goes down until it fits."""
    meta = picture.meta.only_rights() if copyright else Metadata()
    small = replace(picture, pixels=convert(picture.pixels, picture.profile, None), profile=None, dpi=None, meta=meta)

    def make(quality):
        if kind == "png" and quality < 100:
            out = io.BytesIO()
            image = quantize(small.pixels, 256, quality)
            image.save(out, "PNG", optimize=True, **({"exif": meta.exif} if meta.exif else {}))
            return out.getvalue()
        raw = encode(small, kind, False, quality, background=background)
        return mozjpeg_lossless_optimization.optimize(raw, copy=COPY_MARKERS.ALL) if kind == "jpeg" else raw

    best = make(quality)
    if limit is None or len(best) <= limit:
        return best
    best, low, high = None, LOWEST, quality - 1
    while low <= high:
        middle = (low + high) // 2
        raw = make(middle)
        if len(raw) <= limit:
            best, low = raw, middle + 1
        else:
            high = middle - 1
    if best is None:
        raise SnapBeltError(
            f"It cannot be made as small as {limit / 1000:g} KB. Add a Resize step before this one, or allow more."
        )
    return best
