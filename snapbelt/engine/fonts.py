"""The fonts on this computer, and drawing with them."""

import os
import sys
import threading
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from .errors import SnapBeltError

LOCK = threading.Lock()
SLANTED = {"italic", "oblique", "inclined", "slanted"}
PLAIN = ({"regular"}, {"book"}, {"roman"}, {"normal"}, {"plain"}, set(), {"medium"}, {"w3"}, {"w4"}, {"light"})
HEAVY = ({"bold"}, {"heavy"}, {"semibold"}, {"demibold"}, {"demi"}, {"w6"}, {"w7"}, {"black"}, {"extrabold"})
# Writing where letters join, stack or run right to left. Drawing these letter by letter would be wrong.
JOINED = ((0x0590, 0x08FF), (0x0900, 0x109F), (0x1780, 0x17FF), (0xFB1D, 0xFDFF), (0xFE70, 0xFEFC))


@dataclass(frozen=True)
class Face:
    path: str
    index: int
    style: str
    variation: bytes | None = None  # the named style to pick inside a variable font

    @property
    def words(self):
        text = self.style.casefold().replace("semi bold", "semibold").replace("extra bold", "extrabold")
        return set(text.replace("-", " ").split())


def _folders():
    home = Path.home()
    if sys.platform == "darwin":
        return [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library/Fonts"]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        return [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"] + (
            [Path(local) / "Microsoft/Windows/Fonts"] if local else []
        )
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), home / ".fonts", home / ".local/share/fonts"]


@lru_cache(1)
def _scan():
    found = {}
    for folder in _folders():
        for path in sorted(folder.rglob("*")) if folder.is_dir() else ():
            ending = path.suffix.lower()
            if ending not in (".ttf", ".otf", ".ttc", ".otc"):
                continue
            for index in range(64 if ending in (".ttc", ".otc") else 1):
                try:
                    font = ImageFont.truetype(str(path), 12, index=index)
                    family, style = font.getname()
                except (OSError, ValueError):
                    break
                if not family or family.startswith("."):  # the system's private fonts
                    continue
                faces = found.setdefault(family, [])
                faces.append(Face(str(path), index, style or ""))
                try:
                    names = font.get_variation_names()
                except (OSError, NotImplementedError):
                    continue
                faces += [Face(str(path), index, n.decode("utf-8", "replace"), n) for n in names]
    return found


def _all():
    with LOCK:
        return _scan()


def families():
    return sorted(_all(), key=str.casefold)


def find(family, bold=False, italic=False):
    """The face that fits best. An empty family is the font built into SnapBelt."""
    if not family:
        if bold or italic:
            raise SnapBeltError("The built-in font has no bold or italic style. Choose another font.")
        return None
    faces = _all().get(family)
    if not faces:
        raise SnapBeltError(f'The font "{family}" is not on this computer.')
    fits = [f for f in faces if bool(f.words & SLANTED) == italic]
    for words in HEAVY if bold else PLAIN:
        for face in fits:
            if face.words - SLANTED == words:
                return face
    if fits and not bold:
        return fits[0]
    style = " ".join(w for w, on in (("bold", bold), ("italic", italic)) if on)
    raise SnapBeltError(f'The font "{family}" has no {style} style on this computer.')


def load(face, size):
    size = max(1.0, size)
    if face is None:
        return ImageFont.load_default(size)
    try:
        font = ImageFont.truetype(face.path, size, index=face.index, layout_engine=ImageFont.Layout.BASIC)
        if face.variation:
            font.set_variation_by_name(face.variation)
        return font
    except (OSError, ValueError) as error:
        raise SnapBeltError(f"The font could not be opened. ({error})") from None


@lru_cache(4096)
def _has(face, char):
    font = load(face, 32)
    mask, blank = font.getmask(char), font.getmask("\U0010fffe")
    return bool(mask.getbbox()) and (mask.size != blank.size or bytes(mask) != bytes(blank))


def check_text(face, text):
    """Refuse text that would come out as boxes, or with its letters in the wrong form."""
    for char in dict.fromkeys(text):
        if any(low <= ord(char) <= high for low, high in JOINED):
            raise SnapBeltError(
                f"SnapBelt cannot write {unicodedata.name(char, 'this character').split()[0].capitalize()} text yet. "
                "Use an image watermark for it."
            )
        if not char.isspace() and unicodedata.category(char)[0] != "C" and not _has(face, char):
            raise SnapBeltError(f'This font has no "{char}". Choose another font.')
