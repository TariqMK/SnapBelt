"""Made-up images and small helpers shared by the tests."""

import io
import os
import struct
import sys

import numpy as np
import pytest
from PIL import ExifTags, Image

from snapbelt.engine.chain import Branch, Chain, Step
from snapbelt.engine.files import find_images
from snapbelt.engine.runner import make_plan, run

if sys.platform == "win32":  # Qt has no fonts there without a display, and then every width is wrong
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts"))

SECRET = b"SECRETPLACE"
XMP = (
    b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    b'<rdf:Description xmlns:exif="http://ns.adobe.com/exif/1.0/" xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/"'
    b' xmlns:dc="http://purl.org/dc/elements/1.1/" exif:GPSLatitude="51,SECRETPLACE" dc:format="keepme">'
    b"<photoshop:City>SECRETPLACE</photoshop:City></rdf:Description></rdf:RDF></x:xmpmeta>"
)


def record(number, text):
    return b"\x1c\x02" + bytes([number]) + struct.pack(">H", len(text)) + text


IPTC = record(90, SECRET) + record(80, b"keepme")


def picture(width=120, height=80, alpha=False):
    """A picture with a different colour in each corner, so turns and flips can be told apart."""
    pixels = np.zeros((height, width, 4 if alpha else 3), np.uint8)
    pixels[: height // 2, : width // 2, 0] = 220
    pixels[: height // 2, width // 2 :, 1] = 220
    pixels[height // 2 :, : width // 2, 2] = 220
    pixels[height // 2 :, width // 2 :, :3] = 220
    if alpha:
        pixels[:, :, 3] = 255
        pixels[:10, :10] = (255, 0, 255, 0)
    return pixels


def make_exif(orientation=1, place=True, artist=True):
    exif = Image.Exif()
    exif[271], exif[272], exif[274] = "TestCam", "Model 1", orientation
    if artist:
        exif[33432] = "keepme"
    details = exif.get_ifd(ExifTags.IFD.Exif)
    details[36867], details[34855] = "2025:03:04 05:06:07", 400
    if place:
        details[37500] = b"makernote " + SECRET
        gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
        gps[1], gps[2], gps[29], gps[27] = "N", (51.0, 30.0, 0.0), "2025:03:04", b"ASCII\0\0\0" + SECRET
    return exif.tobytes()


def make_jpeg(path, size=(120, 80), orientation=1, details=True, **options):
    out = io.BytesIO()
    if details:
        options |= {"exif": make_exif(orientation), "xmp": XMP, "comment": b"comment " + SECRET}
    Image.fromarray(picture(*size)).save(out, "JPEG", quality=95, dpi=(300, 300), **options)
    raw = out.getvalue()
    if details:
        block = b"Photoshop 3.0\x008BIM\x04\x04\0\0" + struct.pack(">L", len(IPTC)) + IPTC + b"\0" * (len(IPTC) % 2)
        raw = raw[:2] + b"\xff\xed" + struct.pack(">H", len(block) + 2) + block + raw[2:]
    path.write_bytes(raw)
    return path


def chain(*steps, **branches):
    """chain(("resize", {...}), web=[...]) makes a chain with a branch called web."""
    built = Chain("Test", [Step(kind, settings) for kind, settings in steps])
    built.branches = [Branch(name, [Step(k, s) for k, s in items]) for name, items in branches.items()]
    return built


@pytest.fixture
def data(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


@pytest.fixture
def photos(tmp_path):
    folder = tmp_path / "photos"
    folder.mkdir()
    return folder


@pytest.fixture
def do(data):
    """Plan and run a chain in one go."""

    def go(chain, inputs, out=None, **options):
        plan = make_plan(chain, find_images(inputs if isinstance(inputs, list) else [inputs], True), out)
        return run(plan, data, **options)

    return go


@pytest.fixture(autouse=True)
def trash(tmp_path, monkeypatch):
    """A pretend Trash, so tests never touch the real one."""
    folder = tmp_path / "trash"
    folder.mkdir()

    def move(path):
        path.rename(folder / f"{len(list(folder.iterdir()))}-{path.name}")

    monkeypatch.setattr("snapbelt.engine.undo.send_to_trash", move)
    move.folder = folder
    return move
