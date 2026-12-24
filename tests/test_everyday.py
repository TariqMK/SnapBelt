"""The everyday steps: colour, watermarks, details and file work."""

import io
import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from conftest import IPTC, SECRET, chain, make_exif, make_jpeg, picture
from PIL import ExifTags, Image, ImageCms, ImageDraw
from test_steps import apply

from snapbelt.engine import fonts
from snapbelt.engine.chain import Chain, Step
from snapbelt.engine.curves import curve_table
from snapbelt.engine.errors import SnapBeltError
from snapbelt.engine.files import find_images
from snapbelt.engine.metadata import Metadata
from snapbelt.engine.preview import look
from snapbelt.engine.runner import DELETE, MOVE, make_plan, run
from snapbelt.engine.undo import records, undo_last
from snapbelt.steps import STEPS

P3 = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


@pytest.fixture
def files(photos):
    """A photo with soft tones, once solid and once with a clear corner."""
    y, x = np.mgrid[0:90, 0:140]
    rgb = np.dstack([40 + x, 60 + y, 90 + (x + y) // 3]).astype(np.uint8)
    Image.fromarray(rgb).save(photos / "a.png")
    alpha = np.full((90, 140), 255, np.uint8)
    alpha[:20, :20], alpha[20:30, :20] = 0, 128
    Image.fromarray(np.dstack([rgb, alpha])).save(photos / "b.png")
    logo = np.zeros((20, 40, 4), np.uint8)
    logo[5:15, 5:35] = (255, 0, 0, 255)
    Image.fromarray(logo).save(photos.parent / "logo.png")
    return photos / "a.png", photos / "b.png"


def pixels(path):
    return np.asarray(Image.open(path)).astype(int)


CASES = [
    ("flip", {}), ("flip", {"way": "down"}), ("flip", {"way": "both"}),
    ("shift", {}), ("shift", {"edges": "fill", "across": "-20", "down": "10"}),
    ("shift", {"edges": "fill", "across": "500", "fill": "#ff000000"}), ("set-dpi", {"dpi": 150}),
    ("brightness", {}), ("brightness", {"brightness": 30, "contrast": 40}), ("brightness", {"contrast": 100}),
    ("exposure", {"exposure": 1.5, "midtones": 0.8}), ("hue", {"hue": 90}),
    ("hue", {"saturation": 100, "lightness": -30}), ("hue", {"saturation": -100, "lightness": 30}),
    ("colour-balance", {"red": 60}), ("colour-balance", {"tones": "shadows", "blue": -60, "keep": False}),
    ("temperature", {"warmth": 60, "tint": -20}), ("white-balance", {}), ("white-balance", {"method": "white"}),
    ("white-balance", {"method": "pick", "strength": 50}), ("auto-enhance", {}),
    ("auto-enhance", {"method": "colour"}), ("auto-enhance", {"method": "even", "strength": 40}),
    ("auto-enhance", {"method": "local"}), ("curves", {"curve": [[0, 0], [100, 160], [255, 255]]}),
    ("curves", {"channel": "red", "curve": [[0, 255], [255, 0]]}), ("greyscale", {}),
    ("greyscale", {"mix": "red", "strength": 50}), ("sepia", {}), ("invert", {}), ("threshold", {}),
    ("threshold", {"method": "area"}), ("threshold", {"method": "set", "level": 100}),
    ("replace-colour", {"old": "#5a6080", "tolerance": 20}), ("replace-colour", {"new": "#00ff00", "keep": True}),
    ("reduce-colours", {}), ("reduce-colours", {"colours": 2, "dither": False}), ("gradient-map", {}),
    ("gradient-map", {"three": True, "strength": 60}), ("channels", {}), ("channels", {"do": "shift"}),
    *(("channels", {"do": "extract", "show": s}) for s in ("red", "hue", "brightness", "opacity")),
    ("text-watermark", {}), ("text-watermark", {"position": "repeat", "angle": 30, "opacity": 40, "text": "{name}"}),
    ("text-watermark", {"text": "Two\nlines", "outline": "1 px", "shadow": False, "position": "top-left"}),
    ("straighten", {"grow": False, "fill": "transparent"}),
]  # fmt: skip


@pytest.mark.parametrize(("kind", "settings"), CASES)
def test_every_step_keeps_its_prediction(files, kind, settings):
    solid, clear = (apply(path, kind, settings) for path in files)
    if clear.has_alpha and kind not in ("flip", "shift", "straighten", "text-watermark", "replace-colour"):
        assert np.array_equal(clear.pixels[:, :, 3], pixels(files[1])[:, :, 3])  # opacity is untouched
    assert solid.pixels.dtype == np.uint8


@pytest.mark.parametrize("kind", ["brightness", "exposure", "hue", "colour-balance", "temperature", "curves"])
def test_a_colour_step_that_is_not_set_changes_nothing(files, kind):
    assert not apply(files[0], kind, {}).pixels_changed


def test_colours_go_the_right_way(files):
    old = pixels(files[0])

    def change(kind, **settings):
        return (apply(files[0], kind, settings).pixels.astype(int) - old).mean(axis=(0, 1))

    assert (change("brightness", brightness=20) > 10).all()
    assert (change("exposure", exposure=1) > 10).all() and (change("exposure", exposure=-1) < -10).all()
    warm = change("temperature", warmth=50)
    assert warm[0] > 0 > warm[2]
    assert change("colour-balance", red=50)[0] > 0 > change("colour-balance", red=50)[1]
    assert np.array_equal(apply(files[0], "invert", {}).pixels, 255 - old)
    grey = apply(files[0], "greyscale", {}).pixels
    assert (np.ptp(grey, axis=2) == 0).all()
    assert (np.ptp(apply(files[0], "hue", {"saturation": -100}).pixels.astype(int), axis=2) <= 1).all()
    assert set(np.unique(apply(files[0], "threshold", {}).pixels)) == {0, 255}
    assert len(np.unique(apply(files[0], "reduce-colours", {"colours": 5}).pixels.reshape(-1, 3), axis=0)) <= 5


def test_white_balance_removes_a_cast(photos):
    grey = np.random.default_rng(1).integers(40, 180, (80, 80, 1))
    Image.fromarray((grey * [1.0, 0.85, 0.6]).astype(np.uint8)).save(photos / "cast.png")
    for method in ("average", "white"):
        mean = apply(photos / "cast.png", "white-balance", {"method": method}).pixels.mean(axis=(0, 1))
        assert np.ptp(mean) < 4


def test_curves_pass_through_their_points_and_never_swing_past():
    points = [[0, 10], [60, 60], [70, 200], [255, 210]]
    line = curve_table(points)
    assert [round(line[x]) for x, _ in points] == [y for _, y in points]
    assert (np.diff(line) >= -1e-9).all()
    assert np.allclose(curve_table([[0, 0], [255, 255]]), np.arange(256))
    for bad in ([[0, 0]], [[9, 0], [9, 5]], [[0, 0], [300, 1]], "curve", None):
        with pytest.raises(SnapBeltError):
            curve_table(bad)


def test_replace_colour_makes_a_clear_background(photos):
    Image.fromarray(np.where(np.mgrid[0:40, 0:40][0][..., None] < 20, 255, 30).astype(np.uint8).repeat(3, 2)).save(
        photos / "a.png"
    )
    after = apply(photos / "a.png", "replace-colour", {}).pixels
    assert (after[:20, :, 3] == 0).all() and (after[20:, :, 3] == 255).all() and (after[20:, :, :3] == 30).all()


@pytest.mark.parametrize("border", [(0, 0, 0), (250, 248, 252)])
def test_auto_crop_finds_the_photo(photos, border):
    noise = np.random.default_rng(2)
    page = np.clip(np.array(border) + noise.integers(-4, 5, (200, 300, 3)), 0, 255).astype(np.uint8)
    page[30:150, 50:260] = noise.integers(60, 200, (120, 210, 3))
    Image.fromarray(page).save(photos / "a.png")
    source = find_images([photos])[0]
    made = look(chain(("auto-crop", {})), source, 1000).after["/0"]
    assert (made.shape.width, made.shape.height) == (210, 120) and not made.about
    assert np.array_equal(made.pixels, page[30:150, 50:260])
    kept = look(chain(("auto-crop", {"keep": "10"}), ("resize", {"width": "50 %"})), source, 1000).after["/1"]
    assert (kept.shape.width, kept.shape.height) == (115, 70)
    small = look(chain(("auto-crop", {})), source, 100).after["/0"]
    assert small.about and abs(small.shape.width - 210) <= 6


def test_auto_crop_leaves_a_plain_image(photos):
    Image.new("RGB", (50, 40), "red").save(photos / "a.png")
    assert look(chain(("auto-crop", {})), find_images([photos])[0], 99).after["/0"].pixels.shape == (40, 50, 3)


@pytest.mark.parametrize("tilt", [-6.3, -1, 2.4, 8])
def test_straighten_finds_the_tilt(photos, tilt):
    page = Image.new("L", (900, 1200), 245)
    pen = ImageDraw.Draw(page)
    rng = np.random.default_rng(3)
    for y in range(120, 1080, 34):
        x = 100
        while x < 780:
            wide = int(rng.integers(15, 70))
            pen.rectangle((x, y, x + wide, y + 13), fill=30)
            x += wide + 12
    page.rotate(-tilt, expand=True, fillcolor=245).convert("RGB").save(photos / "a.png")
    source = find_images([photos])[0]
    from snapbelt.engine.files import open_picture

    assert STEPS["straighten"].tilt(open_picture(source), 10) == pytest.approx(tilt, abs=0.15)


def test_straighten_leaves_a_photo_with_no_lines(photos):
    Image.new("RGB", (400, 300), "#336699").save(photos / "a.png")
    assert look(chain(("straighten", {})), find_images([photos])[0], 999).after["/0"].pixels.shape == (300, 400, 3)


# Watermarks


def test_image_watermark_place_size_and_opacity(files, photos):
    logo = str(photos.parent / "logo.png")
    settings = {"file": logo, "width": "40 px", "margin": "0", "opacity": 100, "position": "bottom-right"}
    old, new = pixels(files[0]), apply(files[0], "image-watermark", settings).pixels
    assert (new[75:85, 105:135] == (255, 0, 0)).all()
    assert np.array_equal(new[:70], old[:70]) and np.array_equal(new[70:75], old[70:75])
    half = apply(files[0], "image-watermark", settings | {"opacity": 50}).pixels.astype(int)
    assert np.abs(half[80, 120] - (old[80, 120] + (255, 0, 0)) / 2).max() <= 2
    clear = apply(files[1], "image-watermark", settings | {"position": "top-left"}).pixels
    assert tuple(clear[10, 10]) == (255, 0, 0, 255) and clear[2, 2, 3] == 0
    tiled = apply(files[0], "image-watermark", settings | {"position": "repeat", "gap": "0"}).pixels
    assert (tiled == (255, 0, 0)).all(axis=2).mean() > 0.3


def test_a_missing_or_huge_watermark_is_explained(files, photos):
    assert "Choose a file" in Step("image-watermark").problems()[0]
    assert "not found" in Step("image-watermark", {"file": "/nowhere/x.png"}).problems()[0]
    built = chain(("image-watermark", {"file": str(photos.parent / "logo.png"), "width": "90000 px"}))
    assert "larger than the photo" in look(built, find_images([files[0]])[0], 99).failed[""]


def test_text_watermark_fits_and_stays_clean(files):
    old = pixels(files[0])
    long = {"text": "A very long line that can never fit at this size", "size": "50 %", "shadow": False}
    new = apply(files[0], "text-watermark", long | {"margin": "5 px"}).pixels.astype(int)
    changed = np.argwhere((new != old).any(axis=2))
    assert changed[:, 1].min() >= 4 and changed[:, 1].max() <= 135
    assert (new >= old).all()  # white text never makes a pixel darker: no fringe


def test_text_that_cannot_be_drawn_is_refused(files):
    source = find_images([files[0]])[0]
    for text, part in (("سلام", "Arabic"), ("漢字", "Choose another font")):
        assert part in look(chain(("text-watermark", {"text": text})), source, 99).failed[""]
    assert "no bold" in Step("text-watermark", {"bold": True}).problems()[0]
    assert "not on this computer" in Step("text-watermark", {"font": "No Such Font"}).problems()[0]


def test_fonts_of_this_computer_can_be_used(files):
    family = next((f for f in ("Arial", "Helvetica", "DejaVu Sans") if f in fonts.families()), None)
    if not family:
        pytest.skip("no common font here")
    plain, bold = fonts.find(family), fonts.find(family, bold=True)
    assert plain != bold and "bold" in bold.words
    apply(files[0], "text-watermark", {"font": family, "bold": True})


def test_a_preview_watermark_is_in_the_same_place(photos):
    Image.new("RGB", (2400, 1600), "#808080").save(photos / "a.png")
    source = find_images([photos])[0]
    built = chain(("text-watermark", {"shadow": False}))
    large, small = (look(built, source, n).after["/0"].pixels for n in (2400, 300))

    def box(pixels):
        found = np.argwhere(pixels[:, :, 0] > 140)
        return np.array([*found.min(axis=0), *found.max(axis=0)]) / pixels.shape[0]

    assert np.abs(box(large) - box(small)).max() < 0.012


# Details


def tags(path):
    with Image.open(path) as image:
        exif = image.getexif()
        details = exif.get_ifd(ExifTags.IFD.Exif)
        return {**exif, **details}, image.info


@pytest.mark.parametrize("details", [True, False])
@pytest.mark.parametrize("kind", ["same", "png", "webp", "tiff"])
def test_set_metadata(photos, do, details, kind):
    path = make_jpeg(photos / "a.jpg", details=details)
    texts = {"title": "Café", "description": "Two\nlines", "author": "Zoë {index}", "copyright": "© me",
             "keywords": "one, two"}  # fmt: skip
    report = do(chain(("set-metadata", texts), ("save", {"type": kind, "name": "{exif.artist}"})), photos)
    assert not report.failed and report.created[0].stem == "Zoë 1"
    found, info = tags(report.created[0])
    assert found[270].encode("latin-1").decode() == "Two\nlines"
    assert found[315].encode("latin-1").decode() == "Zoë 1" and found[33432].encode("latin-1").decode() == "© me"
    raw = report.created[0].read_bytes()
    assert "Café".encode() in raw and b"<rdf:li>two</rdf:li>" in raw
    if details:
        assert found[272] == "Model 1" and found[34855] == 400 and b"makernote" in raw
    if kind == "same":
        assert np.array_equal(pixels(path), pixels(report.created[0]))  # no quality is lost
        if details:
            assert info["photoshop"][0x0404].count(b"\x1c\x02\x19") == 2 and b"keepme" not in info["photoshop"][0x0404]


def test_old_latin_details_become_unicode():
    raw = b"\x1c\x02\x5a\x00\x04Caf\xe9" + b"\x1c\x02\x50\x00\x03Old"
    new = Metadata(iptc=raw).with_text({"author": "New"}).iptc
    assert new.startswith(b"\x1c\x01Z\x00\x03\x1b%G") and "Café".encode() in new and b"Old" not in new
    assert Metadata().with_text({"author": "New"}).iptc == b""
    assert SECRET in Metadata(iptc=IPTC).with_text({"author": "x"}).iptc


def test_damaged_details_are_not_thrown_away_unseen():
    with pytest.raises(SnapBeltError, match="damaged"):
        Metadata(exif=make_exif()[:60]).with_text({"author": "x"})


def test_date_taken_moves_and_names_follow(photos, do):
    make_jpeg(photos / "a.jpg")
    make_jpeg(photos / "b.jpg", details=False)
    name = {"name": "{name} {date:yyyy-MM-dd HH-mm}"}
    move = {"days": 1, "hours": -2, "minutes": "index"}
    os.utime(photos / "b.jpg", (1_600_000_000, 1_600_000_000))
    report = do(chain(("shift-date", move), ("save", name)), photos)
    assert (photos / "SnapBelt" / "a 2025-03-05 03-07.jpg") in report.created and not report.failed
    found, _ = tags(photos / "SnapBelt" / "a 2025-03-05 03-07.jpg")
    assert found[36867] == found[36868] == found[306] == "2025:03:05 03:07:07"
    assert (photos / "SnapBelt" / f"b {datetime.fromtimestamp(1_600_000_000):%Y-%m-%d %H-%M}.jpg").exists()
    do(chain(("shift-date", {"mode": "set", "date": "2020-02-03 04:05"}), ("save", {"name": "{name}-set"})), photos)
    assert tags(photos / "SnapBelt" / "b-set.jpg")[0][36867] == "2020:02:03 04:05:00"


def test_dates_in_xmp_and_iptc_follow():
    xmp = (
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        b'<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:CreateDate="2001-01-01T00:00:00"/>'
        b"</rdf:RDF></x:xmpmeta>"
    )
    new = Metadata(xmp=xmp, iptc=b"\x1c\x02\x37\x00\x0820010101").with_taken(datetime(2024, 5, 6, 7, 8, 9))
    assert b"2024-05-06T07:08:09" in new.xmp and b"2001" not in new.xmp + new.iptc and b"20240506" in new.iptc


def test_file_date_and_read_only(photos, do, data):
    path = make_jpeg(photos / "a.jpg")
    report = do(chain(("file-date", {"read_only": True}), ("save", {})), photos)
    made = report.created[0].stat()
    assert datetime.fromtimestamp(made.st_mtime) == datetime(2025, 3, 4, 5, 6, 7) and not made.st_mode & 0o222
    before = path.stat().st_mtime
    # Only the date changes, and Undo brings that back too.
    report = do(chain(("file-date", {}), ("save", {"to": "original"})), photos, allow_changes=True)
    assert report.replaced == [path] and datetime.fromtimestamp(path.stat().st_mtime).year == 2025
    undo_last(data)
    assert path.stat().st_mtime == before
    bad = do(chain(("file-date", {"use": "set", "date": "soon"}), ("save", {})), photos)
    assert "not a date" in bad.failed[0][2]


def test_set_dpi_keeps_the_picture_data(photos, do):
    path = make_jpeg(photos / "a.jpg")
    made = do(chain(("set-dpi", {"dpi": 72}), ("save", {})), photos).created[0]
    with Image.open(made) as image:
        assert image.info["dpi"] == (72, 72)
    assert np.array_equal(pixels(path), pixels(made))


# Files


def noisy(path, size=(400, 300)):
    y, x = np.mgrid[0 : size[1], 0 : size[0]]
    grain = np.random.default_rng(4).integers(0, 40, (size[1], size[0], 3))
    rgb = np.clip(np.dstack([x % 200, y % 200, (x + y) % 200]) + grain, 0, 255).astype(np.uint8)
    Image.fromarray(rgb).save(path, quality=95, exif=make_exif())
    return path


@pytest.mark.parametrize("kind", ["jpeg", "webp", "avif", "png"])
def test_save_for_web(photos, do, kind):
    noisy(photos / "a.jpg")
    full = do(chain(("save-for-web", {"type": kind, "name": "full"})), photos).created[0]
    limit = len(full.read_bytes()) * 0.7 / 1000
    small = do(chain(("save-for-web", {"type": kind, "name": "small", "limit": limit})), photos).created[0]
    assert len(small.read_bytes()) <= limit * 1000
    found, info = tags(full)
    assert SECRET not in full.read_bytes() and 272 not in found and found[33432] == "keepme"
    assert "icc_profile" not in info
    without = do(chain(("save-for-web", {"type": kind, "name": "no", "rights": False})), photos).created[0]
    assert b"keepme" not in without.read_bytes()


def test_save_for_web_explains_an_impossible_size(photos, do):
    noisy(photos / "a.jpg")
    assert "1 KB" in do(chain(("save-for-web", {"limit": 1})), photos).failed[0][2]


def test_cmyk_jpeg(photos, do, tmp_path):
    Image.fromarray(picture()).save(photos / "a.png")
    made = do(chain(("save", {"type": "cmyk", "quality": 100})), photos).created[0]
    with Image.open(made) as image:
        assert image.mode == "CMYK" and made.suffix == ".jpg"
        back = np.asarray(image.convert("RGB")).astype(int)
    assert np.abs(back - picture())[5:35, 5:55].max() < 12
    (tmp_path / "rgb.icc").write_bytes(P3)
    (tmp_path / "bad.icc").write_bytes(b"nothing")
    for name, words in (("rgb.icc", "not a CMYK"), ("bad.icc", "damaged")):
        assert words in Step("save", {"type": "cmyk", "profile": str(tmp_path / name)}).problems()[0]


def test_a_real_print_profile_is_used(photos, do):
    path = "/System/Library/ColorSync/Profiles/Generic CMYK Profile.icc"
    if not os.path.exists(path):
        pytest.skip("only macOS has this profile")
    Image.fromarray(picture()).save(photos / "a.png")
    made = do(chain(("save", {"type": "cmyk", "profile": path})), photos).created[0]
    with Image.open(made) as image:
        assert ImageCms.ImageCmsProfile(io.BytesIO(image.info["icc_profile"])).profile.xcolor_space == "CMYK"


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_copy_original_is_exact(photos, do):
    path = make_jpeg(photos / "a.jpg")
    os.utime(path, (1_600_000_000, 1_600_000_000))
    made = do(chain(("invert", {}), ("copy-original", {}), ("save", {})), photos).created
    copy = photos / "SnapBelt" / "Originals" / "a.jpg"
    assert copy in made and copy.read_bytes() == path.read_bytes() and copy.stat().st_mtime == 1_600_000_000


def test_rename_and_undo(photos, do, data):
    for name in ("a", "b", "c"):
        make_jpeg(photos / f"{name}.jpg", (60 + ord(name), 40))
    before = tree(photos)
    built = chain(("move-original", {"name": "trip-{index:00}"}))
    with pytest.raises(SnapBeltError, match="Confirm"):
        do(built, photos)
    with pytest.raises(SnapBeltError, match="Confirm"):
        do(built, photos, allow_changes={DELETE})
    assert tree(photos) == before
    report = do(built, photos, allow_changes={MOVE})
    assert sorted(tree(photos)) == ["trip-01.jpg", "trip-02.jpg", "trip-03.jpg"] and len(report.moved) == 3
    result = undo_last(data)
    assert tree(photos) == before and len(result.moved) == 3 and not result.left


def test_move_to_a_folder_never_replaces(photos, do, data):
    make_jpeg(photos / "a.jpg")
    (photos / "Done").mkdir()
    (photos / "Done" / "a.jpg").write_text("mine")
    before = tree(photos)
    built = chain(("move-original", {"folder": "Done"}))
    report = do(built, [photos / "a.jpg"], allow_changes=True)
    assert report.moved[0][1].name == "a (2).jpg" and (photos / "Done" / "a.jpg").read_text() == "mine"
    undo_last(data)
    assert tree(photos) == before


def test_only_capital_letters_change(photos, do, data):
    make_jpeg(photos / "IMG.JPG")
    do(chain(("move-original", {"name": "{lower(name)}"})), photos, allow_changes=True)
    assert [p.name for p in photos.iterdir()] == ["img.JPG"]
    undo_last(data)
    assert [p.name for p in photos.iterdir()] == ["IMG.JPG"]


def test_delete_and_undo(photos, do, data, trash):
    path = make_jpeg(photos / "a.jpg")
    before = path.read_bytes()
    built = chain(("filter", {"condition": "width > 100"}), ("save", {}), ("delete-original", {}))
    make_jpeg(photos / "small.jpg", (50, 50))
    report = do(built, photos, allow_changes=True)
    assert report.deleted == [path] and not path.exists() and (photos / "small.jpg").exists()
    assert len(report.created) == 1 and len(list(trash.folder.iterdir())) == 1
    result = undo_last(data)
    assert result.restored == [path] and path.read_bytes() == before


def test_an_original_stays_if_anything_failed(photos, do, monkeypatch):
    path = make_jpeg(photos / "a.jpg")
    built = chain(("delete-original", {}), web=[("save", {"type": "ico"})], ok=[("save", {})])
    built.branches[0].steps.insert(0, Step("resize", {"width": "900", "enlarge": True}))
    report = do(built, photos, allow_changes=True)
    assert len(report.failed) == 1 and path.exists() and not report.deleted and len(report.created) == 1

    def refuse(path):
        raise OSError("no")

    monkeypatch.setattr("snapbelt.engine.undo.send_to_trash", refuse)
    report = do(chain(("save", {}), ("delete-original", {})), photos, allow_changes=True)
    assert "stays where it is" in report.failed[0][2] and path.exists()


def test_a_retry_finishes_the_move(photos, data):
    make_jpeg(photos / "a.jpg")
    (photos / "b.jpg").write_text("damaged")
    built = chain(("invert", {}), ("save", {}), ("move-original", {"folder": "Done"}))
    first = run(make_plan(built, find_images([photos])), data, {MOVE})
    assert len(first.failed) == 1 and len(first.moved) == 1
    make_jpeg(photos / "b.jpg")
    sources = [s for s in find_images([photos]) if s.path.name == "b.jpg"]
    second = run(make_plan(built, sources, only={1: {""}}), data, {MOVE}, join=first.record)
    assert len(second.moved) == 1 and not second.failed and len(records(data)[0].moved) == 2
    undo_last(data)
    assert sorted(p.name for p in photos.glob("*.jpg")) == ["a.jpg", "b.jpg"]


def test_an_original_is_changed_only_once(photos, do):
    path = make_jpeg(photos / "a.jpg")
    built = chain(("move-original", {"name": "x"}), web=[("save", {"to": "original"})])
    report = do(built, photos, allow_changes=True)
    assert "more than once" in report.failed[0][2] and path.exists()


def test_undo_leaves_what_changed_since(photos, do, data):
    make_jpeg(photos / "a.jpg")
    make_jpeg(photos / "b.jpg", (50, 50))
    do(chain(("move-original", {"name": "{name}-new"})), photos, allow_changes=True)
    (photos / "a-new.jpg").write_text("edited")
    (photos / "b.jpg").write_text("another")
    assert len(undo_last(data).left) == 2
    assert (photos / "b.jpg").read_text() == "another" and (photos / "b-new.jpg").exists()


def test_a_move_to_another_disk(photos, do, data, monkeypatch):
    make_jpeg(photos / "a.jpg")
    before = tree(photos)
    real = os.link

    def link(a, b, **more):
        if ".tmp" in str(a) or "undo" in str(b):
            return real(a, b, **more)
        raise OSError(18, "Cross-device link")

    rename = os.rename

    def other_disk(a, b):
        if ".tmp" in str(a):
            return rename(a, b)
        raise OSError(18, "Cross-device link")

    monkeypatch.setattr(os, "link", link)
    monkeypatch.setattr(os, "rename", other_disk)
    do(chain(("move-original", {"folder": "Far"})), photos, allow_changes=True)
    assert tree(photos) == {str(Path("Far", "a.jpg")): before["a.jpg"]}
    undo_last(data)
    assert tree(photos) == before


def test_a_name_from_the_finished_size(photos, do):
    page = np.full((100, 120, 3), 255, np.uint8)
    page[20:80, 20:100] = np.random.default_rng(1).integers(0, 200, (60, 80, 3))
    Image.fromarray(page).save(photos / "a.png")
    built = chain(("auto-crop", {}), ("move-original", {"name": "{width}x{height}"}))
    plan = make_plan(built, find_images([photos]))
    assert len(plan.moves) == 1 and plan.moves[0].path is None
    assert do(built, photos, allow_changes=True).moved[0][1].name == "80x60.png"


def test_a_chain_and_its_logo_can_move_together(tmp_path, files):
    built = chain(("image-watermark", {"file": str(tmp_path / "logo.png")}))
    built.save(tmp_path / "x.snapbelt")
    assert '"file": "logo.png"' in (tmp_path / "x.snapbelt").read_text()
    assert built.steps[0].settings["file"] == str(tmp_path / "logo.png")
    (tmp_path / "new").mkdir()
    for name in ("x.snapbelt", "logo.png"):
        (tmp_path / name).rename(tmp_path / "new" / name)
    assert not Chain.load(tmp_path / "new" / "x.snapbelt").steps[0].problems()
