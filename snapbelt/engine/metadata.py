"""Photo details (EXIF, IPTC, XMP), edited in place as raw bytes.

EXIF is a small TIFF file. Rewriting it through a library damages accented text and camera maker
notes, so tags are blanked where they are and every other byte stays exactly as the camera wrote it.
"""

import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, replace
from datetime import datetime

from .errors import SnapBeltError

SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
ORIENTATION, EXIF_IFD, GPS_IFD, MAKER_NOTE = 0x0112, 0x8769, 0x8825, 0x927C
CHANGED, TAKEN, DIGITIZED, EXIF_DATE = 306, 36867, 36868, "%Y:%m:%d %H:%M:%S"
HEADER = b"Exif\0\0"
IPTC_PLACE = {26, 27, 90, 92, 95, 100, 101}
XMP_PLACE = {
    "City", "State", "Country", "CountryCode", "Location", "LocationCreated", "LocationShown",
    "Sublocation", "ProvinceState", "CountryName", "WorldRegion",
}  # fmt: skip


class _Exif:
    """Walks and edits the tag lists (IFDs) of an EXIF block."""

    def __init__(self, raw):
        self.start = len(HEADER) if raw.startswith(HEADER) else 0
        self.data = bytearray(raw)
        self.order = {b"II": "<", b"MM": ">"}[bytes(raw[self.start : self.start + 2])]
        self.first  # noqa: B018 - a block without a first list is damaged

    @property
    def first(self):
        return self.read("L", 4)

    def read(self, code, at):
        return struct.unpack_from(self.order + code, self.data, self.start + at)[0]

    def write(self, code, at, value):
        struct.pack_into(self.order + code, self.data, self.start + at, value)

    def blank(self, at, length):
        if at < 8 or self.start + at + length > len(self.data):
            raise ValueError("tag points outside the EXIF block")
        self.data[self.start + at : self.start + at + length] = bytes(length)

    def tags(self, ifd):
        for i in range(self.read("H", ifd)):
            at = ifd + 2 + i * 12
            yield at, self.read("H", at), self.read("H", at + 2), self.read("L", at + 4)

    def find(self, ifd, wanted):
        return next((at for at, tag, _, _ in self.tags(ifd) if tag == wanted), None)

    def blank_value(self, at):
        size = SIZES.get(self.read("H", at + 2), 1) * self.read("L", at + 4)
        if size > 4:
            self.blank(self.read("L", at + 8), size)

    def remove(self, ifd, wanted):
        """Blank a tag's value, then close the gap it leaves in the list."""
        at = self.find(ifd, wanted)
        if at is None:
            return
        self.blank_value(at)
        count = self.read("H", ifd)
        end = ifd + 2 + count * 12 + 4  # the list ends with a 4-byte link to the next one
        rest = self.data[self.start + at + 12 : self.start + end]
        self.data[self.start + at : self.start + end] = rest + bytes(12)
        self.write("H", ifd, count - 1)

    def blank_list(self, ifd):
        for at, _, _, _ in list(self.tags(ifd)):
            self.blank_value(at)
        self.blank(ifd, 2 + self.read("H", ifd) * 12 + 4)

    def remove_thumbnail(self):
        """The small built-in preview would still show the picture as it was before the edits."""
        link = self.first + 2 + self.read("H", self.first) * 12
        ifd = self.read("L", link)
        if ifd:
            offset, length = self.find(ifd, 0x0201), self.find(ifd, 0x0202)
            if offset and length:
                self.blank(self.read("L", offset + 8), self.read("L", length + 8))
            self.blank_list(ifd)
            self.write("L", link, 0)

    def remove_place(self):
        at = self.find(self.first, GPS_IFD)
        if at is not None:
            self.blank_list(self.read("L", at + 8))
            self.remove(self.first, GPS_IFD)
        # Maker notes are private to each camera maker and can hold a position, so they go too.
        at = self.find(self.first, EXIF_IFD)
        if at is not None:
            self.remove(self.read("L", at + 8), MAKER_NOTE)

    def add_end(self, raw):
        """Put bytes at the end and return where they are. Nothing else moves, so maker notes stay valid."""
        if (len(self.data) - self.start) % 2:
            self.data += b"\0"
        self.data += raw
        return len(self.data) - self.start - len(raw)

    def put(self, link, tag, kind, count, value):
        """Add or change a tag. link is the place that holds the address of its list."""
        ifd = self.read("L", link)
        old = self.find(ifd, tag)
        if old is not None:
            self.blank_value(old)
        rows = [(t, bytes(self.data[self.start + at : self.start + at + 12])) for at, t, _, _ in self.tags(ifd)]
        after = self.read("L", ifd + 2 + len(rows) * 12)
        self.blank(ifd, 2 + len(rows) * 12 + 4)
        row = struct.pack(self.order + "HHL", tag, kind, count)
        row += value.ljust(4, b"\0") if len(value) <= 4 else struct.pack(self.order + "L", self.add_end(value))
        rows = sorted([r for r in rows if r[0] != tag] + [(tag, row)])
        new = struct.pack(self.order + "H", len(rows)) + b"".join(r for _, r in rows)
        self.write("L", link, self.add_end(new + struct.pack(self.order + "L", after)))

    def put_text(self, link, tag, text):
        value = text.encode("utf-8") + b"\0"
        self.put(link, tag, 2, len(value), value)

    def details(self):
        """The place that holds the address of the camera's own list. It is made if there is none."""
        if self.find(self.first, EXIF_IFD) is None:
            self.put(4, EXIF_IFD, 4, 1, struct.pack(self.order + "L", self.add_end(bytes(6))))
        return self.find(self.first, EXIF_IFD) + 8

    def text(self, link, tag):
        at = self.find(self.read("L", link), tag)
        if at is None:
            return ""
        size = self.read("L", at + 4)
        place = self.start + (self.read("L", at + 8) if size > 4 else at + 8)
        return bytes(self.data[place : place + size]).split(b"\0")[0].decode("latin-1")

    def set_taken(self, new, shift):
        """All dates move by the same amount. One that is missing gets the new date."""
        details = self.details()
        for link, tag in ((details, TAKEN), (details, DIGITIZED), (4, CHANGED)):
            when = new
            if shift is not None:
                try:
                    when = datetime.strptime(self.text(link, tag).strip(), EXIF_DATE) + shift
                except (ValueError, OverflowError):
                    when = new
            self.put_text(link, tag, when.strftime(EXIF_DATE))
            details = self.details()

    def set_dpi(self, dpi):
        """Only where the block already has a resolution. The file's own header holds it too."""
        for tag in (282, 283):
            at = self.find(self.first, tag)
            if at is not None:
                self.write("L", self.read("L", at + 8), round(dpi * 100))
                self.write("L", self.read("L", at + 8) + 4, 100)
        at = self.find(self.first, 296)
        if at is not None:
            self.write("H", at + 8, 2)

    def set_orientation(self, value):
        at = self.find(self.first, ORIENTATION)
        if at is not None:
            self.write("H", at + 8, value)

    def bytes(self):
        return bytes(self.data)


def _edit_exif(raw, *actions):
    """Apply the edits. A damaged block is dropped whole: that never leaves private details behind."""
    if not raw:
        return b""
    try:
        exif = _Exif(raw)
        for name, *values in actions:
            getattr(exif, name)(*values)
        return exif.bytes()
    except (KeyError, ValueError, struct.error):
        return b""


def _change_exif(raw, change):
    """Add to a block, or start a new one. A damaged block is refused, so camera details are never lost unseen."""
    try:
        exif = _Exif(raw or HEADER + b"II*\0" + struct.pack("<LHL", 8, 0, 0))
        change(exif)
    except (KeyError, ValueError, struct.error):
        raise SnapBeltError(
            "The details in this photo are damaged. Add a Remove metadata step before this one."
        ) from None
    if len(exif.data) > 65000:
        raise SnapBeltError("The details are too long to fit in a photo.")
    return exif.bytes()


def _iptc_records(raw):
    at, found = 0, []
    while at + 5 <= len(raw) and raw[at] == 0x1C:
        size = struct.unpack_from(">H", raw, at + 3)[0]
        if size & 0x8000:
            return None
        found.append((raw[at + 1], raw[at + 2], raw[at + 5 : at + 5 + size]))
        at += 5 + size
    return found


def _iptc_with(raw, values):
    """Change old-style details, but only in a photo that has them. values: record number -> list of texts."""
    records = _iptc_records(raw)
    if not raw or records is None:
        return b""

    def utf8(value):
        try:
            value.decode("utf-8")
            return value
        except UnicodeDecodeError:
            return value.decode("latin-1").encode("utf-8")

    kept = [(1, 90, b"\x1b%G")]  # says that the text is UTF-8
    for group, number, value in records:
        if group == 2 and number in values or (group, number) == (1, 90):
            continue
        kept.append((group, number, utf8(value) if group == 2 and 5 <= number <= 122 else value))
    kept += [(2, number, text.encode("utf-8")[:32000]) for number, texts in values.items() for text in texts]
    kept.sort(key=lambda r: r[0])
    return b"".join(b"\x1c" + bytes([g, n]) + struct.pack(">H", len(v)) + v for g, n, v in kept)


RDF, DC = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}", "{http://purl.org/dc/elements/1.1/}"
XMP_DATES = {"DateTimeOriginal", "DateTimeDigitized", "CreateDate", "DateCreated"}
for short, name in {
    "x": "adobe:ns:meta/", "rdf": RDF[1:-1], "dc": DC[1:-1], "xmp": "http://ns.adobe.com/xap/1.0/",
    "exif": "http://ns.adobe.com/exif/1.0/", "tiff": "http://ns.adobe.com/tiff/1.0/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/", "xmpMM": "http://ns.adobe.com/xap/1.0/mm/",
    "xmpRights": "http://ns.adobe.com/xap/1.0/rights/", "aux": "http://ns.adobe.com/exif/1.0/aux/",
    "crs": "http://ns.adobe.com/camera-raw-settings/1.0/", "lr": "http://ns.adobe.com/lightroom/1.0/",
}.items():  # fmt: skip
    ET.register_namespace(short, name)


def _xmp_root(raw):
    try:
        root = ET.fromstring(raw.strip(b"\0 \r\n\t"))
        if root.find(f".//{RDF}Description") is not None:
            return root
    except (ET.ParseError, ValueError, LookupError):
        pass
    root = ET.Element("{adobe:ns:meta/}xmpmeta")
    ET.SubElement(ET.SubElement(root, f"{RDF}RDF"), f"{RDF}Description", {f"{RDF}about": ""})
    return root


def _xmp_with(raw, values):
    """values: name in Dublin Core -> (kind of list, texts)."""
    root = _xmp_root(raw)
    for name, (kind, texts) in values.items():
        for part in root.iter(f"{RDF}Description"):
            part.attrib.pop(DC + name, None)
            for old in part.findall(DC + name):
                part.remove(old)
        items = ET.SubElement(ET.SubElement(root.find(f".//{RDF}Description"), DC + name), RDF + kind)
        for text in texts:
            item = ET.SubElement(items, f"{RDF}li")
            item.text = text
            if kind == "Alt":
                item.set("{http://www.w3.org/XML/1998/namespace}lang", "x-default")
    return ET.tostring(root, encoding="utf-8")


def _xmp_with_date(raw, new):
    """Correct the dates that are there, so other apps do not show the old one."""
    if not raw:
        return raw
    root, text = _xmp_root(raw), new.strftime("%Y-%m-%dT%H:%M:%S")
    for part in root.iter():
        for name in part.attrib:
            if name.rpartition("}")[2] in XMP_DATES:
                part.attrib[name] = text
        if isinstance(part.tag, str) and part.tag.rpartition("}")[2] in XMP_DATES:
            part.text = text
    return ET.tostring(root, encoding="utf-8")


def _iptc_without_place(raw):
    """Copy the IPTC records, leaving out the ones that name a place."""
    kept, at = b"", 0
    while at + 5 <= len(raw) and raw[at] == 0x1C:
        size = struct.unpack_from(">H", raw, at + 3)[0]
        if size & 0x8000:
            return b""  # an extended record: far too large for real text, so drop the block
        end = at + 5 + size
        if not (raw[at + 1] == 2 and raw[at + 2] in IPTC_PLACE):
            kept += raw[at:end]
        at = end
    return kept


def _xmp_without_place(raw):
    try:
        root = ET.fromstring(raw.strip(b"\0 \r\n\t"))
    except (ET.ParseError, ValueError, LookupError):
        return b""

    def is_place(name):
        short = name.rpartition("}")[2]
        return short in XMP_PLACE or short.startswith("GPS")

    for parent in root.iter():
        for name in [n for n in parent.attrib if is_place(n)]:
            del parent.attrib[name]
        for child in [c for c in parent if isinstance(c.tag, str) and is_place(c.tag)]:
            parent.remove(child)
    return ET.tostring(root, encoding="utf-8")


@dataclass(frozen=True)
class Metadata:
    """The raw blocks that travel with an image."""

    exif: bytes = b""
    iptc: bytes = b""
    xmp: bytes = b""

    def without_thumbnail(self):
        return replace(self, exif=_edit_exif(self.exif, ("remove_thumbnail",)))

    def with_orientation(self, value):
        return replace(self, exif=_edit_exif(self.exif, ("set_orientation", value)))

    def without_place(self):
        return Metadata(
            _edit_exif(self.exif, ("remove_thumbnail",), ("remove_place",)),
            _iptc_without_place(self.iptc),
            _xmp_without_place(self.xmp) if self.xmp else b"",
        )

    def with_text(self, texts):
        """texts: title, description, author, copyright or keywords (a list) -> the new value."""

        def change(exif):
            for name, tag in (("description", 270), ("author", 315), ("copyright", 33432)):
                if name in texts:
                    exif.put_text(4, tag, texts[name])

        old = {"title": 5, "author": 80, "copyright": 116, "description": 120, "keywords": 25}
        new = {"title": ("title", "Alt"), "description": ("description", "Alt"), "author": ("creator", "Seq"),
               "copyright": ("rights", "Alt"), "keywords": ("subject", "Bag")}  # fmt: skip
        lists = {name: value if isinstance(value, list) else [value] for name, value in texts.items()}
        return Metadata(
            _change_exif(self.exif, change),
            _iptc_with(self.iptc, {old[name]: value for name, value in lists.items()}),
            _xmp_with(self.xmp, {new[name][0]: (new[name][1], value) for name, value in lists.items()}),
        )

    def with_taken(self, new, shift=None):
        """Set the date taken. With shift, other dates move by the same amount."""
        iptc = self.iptc
        if any((g, n) == (2, 55) for g, n, _ in _iptc_records(iptc) or ()):
            iptc = _iptc_with(iptc, {55: [new.strftime("%Y%m%d")], 60: [new.strftime("%H%M%S")]})
        return Metadata(
            _change_exif(self.exif, lambda exif: exif.set_taken(new, shift)), iptc, _xmp_with_date(self.xmp, new)
        )

    def with_dpi(self, dpi):
        return replace(self, exif=_edit_exif(self.exif, ("set_dpi", dpi)))

    def only_rights(self):
        """Just the author and the copyright line."""
        found = {}
        try:
            exif = _Exif(self.exif)
            for name, tag in (("author", 315), ("copyright", 33432)):
                text = exif.text(4, tag).strip()
                if text:
                    found[name] = text
        except (KeyError, ValueError, struct.error):
            pass
        if not found:
            return Metadata()

        def change(exif):
            for name, tag in (("author", 315), ("copyright", 33432)):
                if name in found:
                    value = found[name].encode("latin-1") + b"\0"  # the bytes as they were
                    exif.put(4, tag, 2, len(value), value)

        return Metadata(_change_exif(b"", change))


def orientation_only(value):
    """The smallest EXIF block that still tells viewers which way up a photo goes."""
    return HEADER + b"II*\0" + struct.pack("<LHHHLHHL", 8, 1, ORIENTATION, 3, 1, value, 0, 0)


def iptc_segment(iptc):
    """Wrap IPTC records the way a JPEG file stores them."""
    block = b"Photoshop 3.0\0" + b"8BIM\x04\x04\0\0" + struct.pack(">L", len(iptc)) + iptc
    return block + b"\0" * (len(iptc) % 2)


def rebuild_jpeg(raw, meta, dpi=None):
    """Swap a JPEG's details without touching its picture data, so no quality is lost.

    Only the parts needed to show the picture are copied. Anything else, such as comments, hidden
    second pictures and data after the end, is left out.
    """
    if raw[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG")
    head, body, at = b"", b"", 2
    while True:
        while raw[at] == 0xFF and raw[at + 1] == 0xFF:
            at += 1  # padding
        if raw[at] != 0xFF:
            raise ValueError("damaged JPEG")
        marker = raw[at + 1]
        if marker == 0xD9:
            break
        end = at + 2 + struct.unpack_from(">H", raw, at + 2)[0]
        segment, content = raw[at:end], raw[at + 4 : end]
        if marker == 0xDA:  # picture data runs until the next real marker
            while True:
                end = raw.index(b"\xff", end)
                if raw[end + 1] != 0 and not 0xD0 <= raw[end + 1] <= 0xD7 and raw[end + 1] != 0xFF:
                    break
                end += 1 if raw[end + 1] == 0xFF else 2
            body += raw[at:end]
        elif marker == 0xE0 and content.startswith(b"JFIF\0"):
            # Keep version, units and density. Drop the thumbnail that may follow.
            head = b"\xff\xe0\0\x10" + content[:12] + b"\0\0" + head
        elif (marker == 0xE2 and content.startswith(b"ICC_PROFILE\0")) or marker == 0xEE:
            head += segment
        elif not 0xE0 <= marker <= 0xEF and marker != 0xFE:
            body += segment
        at = end

    def wrap(marker, content):
        if not content or len(content) > 65533:
            return b""
        return bytes([0xFF, marker]) + struct.pack(">H", len(content) + 2) + content

    jfif, rest = (head[:18], head[18:]) if head.startswith(b"\xff\xe0") else (b"", head)
    if dpi:
        jfif = b"\xff\xe0\0\x10JFIF\0\1\1\1" + struct.pack(">HH", round(dpi), round(dpi)) + b"\0\0"
    details = wrap(0xE1, with_header(meta.exif))
    details += wrap(0xE1, meta.xmp and b"http://ns.adobe.com/xap/1.0/\0" + meta.xmp)
    details += wrap(0xED, meta.iptc and iptc_segment(meta.iptc))
    return b"\xff\xd8" + jfif + details + rest + body + b"\xff\xd9"


def with_header(exif):
    return exif if not exif or exif.startswith(HEADER) else HEADER + exif
