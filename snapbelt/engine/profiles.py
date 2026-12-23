"""Colour profiles: moving colours between them, and to CMYK for print."""

import io
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms

from .errors import SnapBeltError


def _open(profile):
    return ImageCms.ImageCmsProfile(io.BytesIO(profile)) if profile else ImageCms.createProfile("sRGB")


def convert(pixels, have, want):
    """Pixels from one RGB profile to another. None stands for sRGB. Opacity stays as it is."""
    if have == want:
        return pixels
    try:
        image = Image.fromarray(np.ascontiguousarray(pixels[:, :, :3]))
        new = np.asarray(ImageCms.profileToProfile(image, _open(have), _open(want), outputMode="RGB"))
    except (ImageCms.PyCMSError, OSError, ValueError):
        return pixels  # a damaged profile: the colours are used as they are
    return np.dstack([new, pixels[:, :, 3]]) if pixels.shape[2] == 4 else new.copy()


def convert_colour(colour, want):
    """One sRGB colour, as the numbers that look the same in another profile."""
    new = convert(np.array([[colour[:3]]], np.uint8), None, want)[0, 0]
    return (*(int(v) for v in new), *colour[3:])


@lru_cache(8)
def _print_profile(path, stamp):
    try:
        raw = Path(path).read_bytes()
        space = _open(raw).profile.xcolor_space.strip()
    except (OSError, ImageCms.PyCMSError, ValueError):
        raise SnapBeltError(f"{Path(path).name} is not a colour profile, or it is damaged.") from None
    if space != "CMYK":
        raise SnapBeltError(f"{Path(path).name} is not a CMYK profile.")
    return raw


def print_profile(path):
    """Read a print shop's .icc file."""
    path = Path(path)
    try:
        return _print_profile(str(path), path.stat().st_mtime_ns)
    except OSError:
        raise SnapBeltError(f"The file was not found: {path}") from None


def to_cmyk(pixels, have, profile):
    """An image in CMYK. Without a print profile, black ink replaces equal amounts of the other three."""
    if profile:
        try:
            return ImageCms.profileToProfile(
                Image.fromarray(pixels),
                _open(have),
                _open(profile),
                renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
                outputMode="CMYK",
                flags=ImageCms.Flags.BLACKPOINTCOMPENSATION,
            )
        except (ImageCms.PyCMSError, OSError, ValueError) as error:
            raise SnapBeltError(f"The print profile could not be used. ({error})") from None
    pixels = convert(pixels, have, None)
    out = np.empty((*pixels.shape[:2], 4), np.uint8)
    for y in range(0, len(pixels), 256):
        part = pixels[y : y + 256].astype(np.float32)
        light = part.max(axis=2, keepdims=True)
        out[y : y + 256, :, :3] = (light - part) * 255 / np.maximum(light, 1) + 0.5
        out[y : y + 256, :, 3:] = 255 - light
    return Image.fromarray(out, "CMYK")
