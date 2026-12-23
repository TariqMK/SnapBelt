"""Writes a PDF with one image on each page. It writes page by page, so a long PDF needs little memory."""

import zlib


class Pdf:
    """Use add() for each page, then close()."""

    def __init__(self, file, title=""):
        self.file, self.title = file, title
        self.places, self.pages, self.profiles = {}, [], {}
        self.next = 3  # 1 is the catalogue and 2 the list of pages
        file.write(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")

    def _put(self, body, number=None):
        if number is None:
            number, self.next = self.next, self.next + 1
        self.places[number] = self.file.tell()
        self.file.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
        return number

    def _stream(self, about, data):
        return self._put(b"<< %s /Length %d >>\nstream\n" % (about.encode(), len(data)) + data + b"\nendstream")

    def add(self, jpeg, size, page, box, profile=None, background=None):
        """jpeg: the image. size: its pixels. page: width and height in points. box: left, bottom, width, height."""
        space = "/DeviceRGB"
        if profile:
            if profile not in self.profiles:
                packed = zlib.compress(profile)
                self.profiles[profile] = self._stream("/N 3 /Alternate /DeviceRGB /Filter /FlateDecode", packed)
            space = f"[/ICCBased {self.profiles[profile]} 0 R]"
        image = self._stream(
            f"/Type /XObject /Subtype /Image /Width {size[0]} /Height {size[1]} /ColorSpace {space} "
            "/BitsPerComponent 8 /Filter /DCTDecode",
            jpeg,
        )
        fill = ""
        if background:
            red, green, blue = (c / 255 for c in background[:3])
            fill = f"{red:.4f} {green:.4f} {blue:.4f} rg 0 0 {page[0]:.3f} {page[1]:.3f} re f "
        left, bottom, wide, high = box
        content = self._stream("", f"{fill}q {wide:.3f} 0 0 {high:.3f} {left:.3f} {bottom:.3f} cm /P Do Q".encode())
        body = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page[0]:.3f} {page[1]:.3f}] "
            f"/Resources << /XObject << /P {image} 0 R >> >> /Contents {content} 0 R >>"
        )
        self.pages.append(self._put(body.encode()))

    def close(self):
        title = ("\ufeff" + self.title).encode("utf-16-be").hex()
        about = self._put(f"<< /Title <{title}> /Producer (SnapBelt) >>".encode())
        kids = " ".join(f"{n} 0 R" for n in self.pages)
        self._put(f"<< /Type /Pages /Kids [{kids}] /Count {len(self.pages)} >>".encode(), 2)
        self._put(b"<< /Type /Catalog /Pages 2 0 R /ViewerPreferences << /DisplayDocTitle true >> >>", 1)
        start = self.file.tell()
        lines = [b"xref\n0 %d\n0000000000 65535 f \n" % self.next]
        lines += [b"%010d 00000 n \n" % self.places[n] for n in range(1, self.next)]
        lines.append(b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\n" % (self.next, about))
        self.file.write(b"".join(lines) + b"startxref\n%d\n%%%%EOF\n" % start)
