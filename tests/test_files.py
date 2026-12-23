"""Opening and saving: every type, colour modes, photo details and names."""

import io

import numpy as np
import pytest
from conftest import IPTC, SECRET, XMP, chain, make_exif, make_jpeg, picture
from PIL import ExifTags, Image, ImageCms

from snapbelt.engine.files import TYPES, clean_name, find_images, natural_key, open_picture


@pytest.mark.parametrize("kind", TYPES)
@pytest.mark.parametrize("alpha", [False, True])
def test_every_type_saves_and_opens(photos, tmp_path, do, kind, alpha):
    Image.fromarray(picture(alpha=alpha)).save(photos / "a.png")
    report = do(chain(("save", {"type": kind, "background": "#00ff00"})), photos, tmp_path / "out")
    assert not report.failed
    path = report.created[0]
    assert path.suffix == TYPES[kind].ending
    if kind == "pdf":
        assert path.read_bytes().startswith(b"%PDF")
        return
    with Image.open(path) as image:
        assert image.size == (120, 80)
        shown = np.array(image.convert("RGBA")).astype(int)
    assert abs(shown[70, 110, :3] - 220).max() < 12
    if alpha:
        corner = shown[2, 2]
        assert corner[3] < 10 if TYPES[kind].alpha else abs(corner[:3] - (0, 255, 0)).max() < 30


@pytest.mark.parametrize("kind", ["jpeg", "png", "webp", "tiff", "heic", "avif"])
def test_details_travel_with_an_edited_photo(photos, tmp_path, do, kind):
    make_jpeg(photos / "a.jpg", orientation=6)
    report = do(chain(("resize", {"width": "50 %"}), ("save", {"type": kind})), photos, tmp_path / "out")
    assert not report.failed
    saved = open_picture(find_images(report.created)[0])
    assert (saved.width, saved.height) == (40, 60)  # upright, and not turned twice
    with Image.open(report.created[0]) as image:
        exif = image.getexif()
        assert exif[271] == "TestCam"
        assert exif.get(274, 1) == 1
        assert exif.get_ifd(ExifTags.IFD.Exif)[34855] == 400
        assert float(exif.get_ifd(ExifTags.IFD.GPSInfo)[2][0]) == 51.0
    assert b"keepme" in saved.meta.xmp
    if kind in ("jpeg", "tiff"):
        assert saved.meta.iptc == IPTC


@pytest.mark.parametrize("first", ["jpeg", "tiff"])
@pytest.mark.parametrize("kind", ["jpeg", "png", "webp", "tiff", "heic", "avif"])
@pytest.mark.parametrize("place", [False, True])
def test_accented_text_survives(photos, tmp_path, do, first, kind, place):
    """Two saves in a row, so that reading is tested for TIFF as well as JPEG."""
    name = "Zoë Åström 山田"
    exif = Image.Exif()
    exif[315] = name.encode()
    exif.get_ifd(ExifTags.IFD.GPSInfo)[1] = "N"
    Image.fromarray(picture()).save(photos / "a.jpg", exif=exif)
    one = do(chain(("resize", {"width": "90"}), ("save", {"type": first})), photos, tmp_path / "one")
    steps = [("remove-metadata", {"what": "place"})] * place + [("resize", {"width": "50"}), ("save", {"type": kind})]
    two = do(chain(*steps), one.created, tmp_path / "two")
    assert find_images(two.created)[0].header["exif"]["artist"] == name


@pytest.mark.parametrize("kind", ["same", "jpeg", "png", "webp", "tiff", "heic", "avif"])
@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("what", ["all", "place"])
def test_private_details_are_really_gone(photos, tmp_path, do, kind, edited, what):
    """Search the bytes of the finished file, not only its tags."""
    path = make_jpeg(photos / "a.jpg", orientation=6)
    path.write_bytes(path.read_bytes() + b"trailing " + SECRET)
    assert path.read_bytes().count(SECRET) >= 6
    steps = [("resize", {"width": "50 %"})] * edited + [("remove-metadata", {"what": what}), ("save", {"type": kind})]
    report = do(chain(*steps), photos, tmp_path / "out")
    assert not report.failed
    raw = report.created[0].read_bytes()
    assert SECRET not in raw
    with Image.open(report.created[0]) as image:
        image.load()
        assert not image.getexif().get_ifd(ExifTags.IFD.GPSInfo)
        assert (271 in image.getexif()) == (what == "place")
    opened = open_picture(find_images(report.created)[0])
    assert opened.height > opened.width  # still the right way up
    if what == "place":
        assert b"keepme" in raw or kind == "tiff"


def test_removing_details_from_a_jpeg_does_not_touch_the_picture(photos, tmp_path, do):
    path = make_jpeg(photos / "a.jpg", orientation=6)
    report = do(chain(("remove-metadata", {}), ("save", {})), photos, tmp_path / "out")
    with Image.open(path) as before, Image.open(report.created[0]) as after:
        assert np.array_equal(np.array(before), np.array(after))
        assert after.info["dpi"] == (300, 300)


@pytest.mark.parametrize("options", [{"progressive": True}, {"subsampling": 0}, {"restart_marker_blocks": 2}])
def test_unusual_jpegs_keep_their_picture(photos, tmp_path, do, options):
    path = make_jpeg(photos / "a.jpg", **options)
    report = do(chain(("remove-metadata", {}), ("save", {})), photos, tmp_path / "out")
    with Image.open(path) as before, Image.open(report.created[0]) as after:
        assert np.array_equal(np.array(before), np.array(after))


def test_an_unedited_image_is_copied_exactly(photos, tmp_path, do):
    path = make_jpeg(photos / "a.jpg", orientation=3)
    report = do(chain(("save", {})), photos, tmp_path / "out")
    assert report.created[0].read_bytes() == path.read_bytes()


def test_damaged_exif_never_stops_or_leaks(photos, tmp_path, do):
    for number, cut in enumerate((12, 30, 60, 100, 150)):
        out = io.BytesIO()
        Image.fromarray(picture()).save(out, "JPEG", exif=make_exif()[:cut] + b"\xff" * 20 + SECRET)
        (photos / f"{number}.jpg").write_bytes(out.getvalue())
    report = do(chain(("remove-metadata", {"what": "place"}), ("save", {})), photos, tmp_path / "out")
    assert not report.failed and len(report.created) == 5
    for path in report.created:
        with Image.open(path) as image:
            assert not image.getexif().get_ifd(ExifTags.IFD.GPSInfo)


def test_colour_modes_open_with_the_right_colours(photos):
    red = Image.new("RGB", (20, 10), (200, 30, 30))
    red.convert("P", palette=Image.Palette.ADAPTIVE).save(photos / "palette.png")
    red.convert("CMYK").save(photos / "cmyk.jpg", quality=100)
    Image.fromarray(np.full((10, 20), 40000, np.uint16)).save(photos / "deep.png")
    Image.new("L", (20, 10), 90).save(photos / "grey.png")
    Image.new("1", (20, 10), 1).save(photos / "mono.png")
    got = {s.path.stem: open_picture(s).pixels[5, 5].astype(int) for s in find_images([photos])}
    assert abs(got["palette"] - (200, 30, 30)).max() < 4
    assert abs(got["cmyk"] - (200, 30, 30)).max() < 6
    assert abs(got["deep"] - 156).max() < 2
    assert tuple(got["grey"]) == (90, 90, 90)
    assert tuple(got["mono"]) == (255, 255, 255)


def test_colour_profile_is_kept(photos, tmp_path, do):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.fromarray(picture()).save(photos / "a.jpg", icc_profile=profile)
    steps = ("remove-metadata", {}), ("resize", {"width": "50 %"}), ("save", {"type": "png"})
    report = do(chain(*steps), photos, tmp_path / "out")
    with Image.open(report.created[0]) as image:
        assert image.info["icc_profile"] == profile


def test_bad_files_are_explained_and_do_not_stop_the_rest(photos, tmp_path, do):
    make_jpeg(photos / "good.jpg")
    (photos / "text.jpg").write_text("not an image")
    (photos / "cut.jpg").write_bytes((photos / "good.jpg").read_bytes()[:-900])
    (photos / "empty.png").write_bytes(b"")
    report = do(chain(("resize", {"width": "50"}), ("save", {})), photos, tmp_path / "out")
    assert [p.name for p in report.created] == ["good.jpg"]
    assert {s.path.name for s, _, _ in report.failed} == {"text.jpg", "cut.jpg", "empty.png"}


def test_finding_images(tmp_path):
    for name in ["photo10.jpg", "photo2.jpg", ".hidden.jpg", "notes.txt", "sub/x.png", "SnapBelt/old.jpg"]:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")
    if hasattr(__import__("ctypes"), "windll"):
        __import__("ctypes").windll.kernel32.SetFileAttributesW(str(tmp_path / ".hidden.jpg"), 2)
    assert [s.path.name for s in find_images([tmp_path])] == ["photo2.jpg", "photo10.jpg"]
    assert [s.path.name for s in find_images([tmp_path], True)] == ["photo2.jpg", "photo10.jpg", "x.png"]
    assert len(find_images([tmp_path, tmp_path / "photo2.jpg"])) == 2
    assert sorted(["b", "a10", "a9"], key=natural_key) == ["a9", "a10", "b"]


@pytest.mark.parametrize(
    ("name", "clean"),
    [("a/b:c", "a_b_c"), ("..", ""), ("con", "_con"), ("NUL.txt", "_NUL.txt"), ("ok. ", "ok"), ("é" * 300, "é" * 100)],
)
def test_clean_names(name, clean):
    assert clean_name(name) == clean


def test_xmp_sample_is_valid():
    assert SECRET in XMP
