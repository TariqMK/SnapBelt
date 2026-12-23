"""Steps that make many files from one photo, and one file from many photos."""

import csv
import io
import threading
from xml.etree import ElementTree

import cv2
import numpy as np
import pypdfium2
import pytest
from conftest import chain, make_jpeg, picture
from PIL import Image, ImageCms, ImageDraw

from snapbelt.engine import runner
from snapbelt.engine.chain import Step
from snapbelt.engine.files import find_images
from snapbelt.engine.preview import look, look_together
from snapbelt.engine.runner import make_plan, retry_of, run
from snapbelt.engine.undo import undo_last
from snapbelt.steps.together import TOGETHER_STEPS

COLOURS = [(200, 30, 30), (30, 170, 40), (40, 60, 210), (220, 200, 40), (120, 40, 160), (20, 20, 20), (240, 120, 20)]


def plain(folder, count=3, size=(120, 80)):
    """Photos of one colour each, so their order in a file can be seen."""
    folder.mkdir(exist_ok=True)
    for number in range(count):
        Image.new("RGB", size, COLOURS[number]).save(folder / f"{number}.png")
    return folder


def close(pixel, colour, reach=12):
    return all(abs(int(a) - b) <= reach for a, b in zip(pixel[:3], colour, strict=True))


def scene(width=1600, height=900):
    """A detailed made-up view that can be cut into overlapping parts."""
    rng = np.random.default_rng(5)
    image = Image.new("RGB", (width, height), "#8090a0")
    pen = ImageDraw.Draw(image)
    for _ in range(1400):
        x, y, r = rng.integers(0, width), rng.integers(0, height), rng.integers(5, 45)
        pen.rectangle((x, y, x + r, y + r * 0.7), fill=tuple(int(c) for c in rng.integers(1, 255, 3)))
    return np.array(image)


# Many files from one photo


@pytest.mark.parametrize(
    ("settings", "sizes"),
    [
        ({"columns": 3, "rows": 2}, 6),
        ({"columns": 7, "rows": 1}, 7),
        ({"by": "size", "width": "50 px", "height": "30 px"}, 9),
        ({"by": "size", "width": "50 %", "height": "100 %"}, 2),
    ],
)
def test_grid_pieces_make_the_whole_photo_again(photos, do, settings, sizes):
    Image.fromarray(picture(121, 83)).save(photos / "a.png")
    plan = make_plan(chain(("split", settings)), find_images([photos]))
    assert len(plan.new) == sizes and not plan.more()
    report = do(chain(("split", {**settings, "name": "{row}-{column}"})), photos)
    assert not report.failed and len(report.created) == sizes
    rows = {}
    for path in report.created:
        row, column = map(int, path.stem.split("-"))
        rows.setdefault(row, {})[column] = np.array(Image.open(path))
    whole = np.vstack([np.hstack([row[c] for c in sorted(row)]) for _, row in sorted(rows.items())])
    assert np.array_equal(whole, picture(121, 83))


def test_grid_names_and_limits(photos, do):
    make_jpeg(photos / "a.jpg")
    assert sorted(p.name for p in do(chain(("split", {})), photos).created)[::8] == ["a-01.jpg", "a-09.jpg"]
    # Without {piece} the names are the same, so each file gets a number and none is lost.
    assert len({*do(chain(("split", {"name": "same"})), photos).created}) == 9
    too_many = do(chain(("split", {"by": "size", "width": "1 px", "height": "1 px"})), photos)
    assert "more than 2,000" in too_many.failed[0][2] and not too_many.created
    assert "too small" in do(chain(("split", {"columns": 100, "rows": 90})), photos).failed[0][2]
    assert "Only Split" in do(chain(("save", {"name": "{piece}"})), photos).failed[0][2]


def scan(path, turn=0):
    page = Image.new("RGB", (900, 700), "#f3f3f1")
    for number, (x, y) in enumerate(((520, 60), (60, 90), (300, 400))):
        photo = Image.new("RGBA", (300, 200), COLOURS[number]).rotate(turn, expand=True, resample=Image.BICUBIC)
        page.paste(photo, (x, y), photo)
    page.save(path)


def test_objects_are_found_in_reading_order(photos, do):
    scan(photos / "a.png")
    plan = make_plan(chain(("separate", {})), find_images([photos]))
    assert plan.more() and len(plan.new) == 1
    report = do(chain(("separate", {"name": "{piece}"})), photos)
    made = [Image.open(p) for p in sorted(report.created)]
    assert [close(m.getpixel((150, 100)), COLOURS[n]) for m, n in zip(made, (1, 0, 2), strict=True)] == [True] * 3
    assert all(abs(m.width - 300) <= 3 and abs(m.height - 200) <= 3 for m in made)


@pytest.mark.parametrize("turn", [-8, 5, 20])
def test_objects_can_be_made_straight(photos, do, turn):
    scan(photos / "a.png", turn)
    report = do(chain(("separate", {"straighten": True, "name": "{piece}"})), photos)
    assert len(report.created) == 3
    for path in report.created:
        made = np.array(Image.open(path)).astype(int)
        assert abs(made.shape[1] - 300) <= 6 and abs(made.shape[0] - 200) <= 6
        assert np.abs(made - made[made.shape[0] // 2, made.shape[1] // 2]).max(axis=2).mean() < 3  # no background left


def test_no_objects_is_explained(photos, do):
    Image.new("RGB", (200, 200), "white").save(photos / "a.png")
    assert "No objects were found" in do(chain(("separate", {})), photos).failed[0][2]


@pytest.mark.parametrize("colours", ["colour", "black"])
def test_a_vector_keeps_the_real_size(photos, do, colours):
    Image.fromarray(picture(400, 260, alpha=True)).save(photos / "a.png")
    report = do(chain(("save-vector", {"largest": 200, "colours": colours})), photos)
    root = ElementTree.parse(report.created[0]).getroot()
    assert (root.get("width"), root.get("height"), root.get("viewBox")) == ("400", "260", "0 0 200 130")
    assert root.findall("{http://www.w3.org/2000/svg}path") and report.created[0].suffix == ".svg"


# One file from many photos


def test_a_pdf_has_a_page_for_each_photo_in_list_order(tmp_path, photos, do):
    plain(photos, 7)
    report = do(chain(("make-pdf", {"name": "Größe", "page": "a4", "margin": "20 mm"})), photos, workers=6)
    assert [p.name for p in report.created] == ["Größe.pdf"]
    pdf = pypdfium2.PdfDocument(report.created[0])
    assert len(pdf) == 7 and pdf.get_metadata_dict()["Title"] == "Größe"
    for number, page in enumerate(pdf):
        assert [round(s) for s in page.get_size()] == [842, 595]  # sideways, as the photos are
        shown = page.render(scale=0.5).to_pil().convert("RGB")
        assert close(shown.getpixel((shown.width // 2, shown.height // 2)), COLOURS[number])
        assert close(shown.getpixel((10, 10)), (255, 255, 255))


def test_a_pdf_page_can_be_as_large_as_the_photo(photos, do):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.fromarray(picture(600, 300, alpha=True)).save(photos / "a.png", dpi=(300, 300), icc_profile=profile)
    pdf = pypdfium2.PdfDocument(do(chain(("make-pdf", {"background": "#00ff00"})), photos).created[0])
    assert [round(s) for s in pdf[0].get_size()] == [144, 72]
    shown = pdf[0].render(scale=4).to_pil().convert("RGB")
    assert close(shown.getpixel((3, 3)), (0, 255, 0), 40) and close(shown.getpixel((100, 100)), (220, 0, 0), 25)


def test_a_gif_shows_every_photo(photos, do):
    plain(photos, 3)
    Image.new("RGB", (50, 200), COLOURS[3]).save(photos / "3.png")
    report = do(chain(("make-gif", {"size": 60, "seconds": 0.25, "order": "back"})), photos)
    with Image.open(report.created[0]) as gif:
        assert (gif.size, gif.n_frames, gif.info["loop"]) == ((60, 40), 6, 0)
        for frame, number in enumerate((0, 1, 2, 3, 2, 1)):
            gif.seek(frame)
            assert gif.info["duration"] == 250 and close(gif.convert("RGB").getpixel((30, 20)), COLOURS[number])
    once = do(chain(("make-gif", {"repeat": False, "name": "once"})), photos)
    assert "loop" not in Image.open(once.created[0]).info


def test_contact_sheets(photos, do):
    plain(photos, 7)
    settings = {"width": 600, "columns": 2, "rows": 2, "type": "png", "name": "Sheet"}
    plan = make_plan(chain(("contact-sheet", settings)), find_images([photos]))
    assert [t.path.name for t in plan.new] == ["Sheet.png", "Sheet-2.png"]
    assert plan.targets[5, "/0"][0].path.name == "Sheet-2.png"  # the fifth photo is on the second sheet
    report = do(chain(("contact-sheet", settings)), photos)
    first, second = (Image.open(p) for p in report.created)
    assert first.size == (600, second.height) and close(second.getpixel((150, 150)), COLOURS[4])
    assert [close(first.getpixel(p), COLOURS[n]) for n, p in enumerate(((150, 150), (450, 150)))] == [True, True]
    one = do(chain(("contact-sheet", {**settings, "rows": "", "caption": "", "name": "All"})), photos)
    assert len(one.created) == 1


def test_a_csv_report(tmp_path, photos, do):
    make_jpeg(photos / "a, b.jpg")
    make_jpeg(photos / "é.jpg", details=False)
    columns = "File: {name}\nWidth: {width}\nCamera: {exif.camera}\n{height}\nSum: =1+{index}\nLess: -{index}"
    report = do(chain(("resize", {"width": "60"}), ("csv-report", {"columns": columns})), photos)
    raw = report.created[0].read_bytes()
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert raw.startswith(b"\xef\xbb\xbf") and rows[0] == ["File", "Width", "Camera", "height", "Sum", "Less"]
    assert rows[1:] == [["a, b", "60", "Model 1", "40", "'=1+1", "-1"], ["é", "60", "", "40", "'=1+2", "-2"]]


def test_scans_are_joined_exactly(photos, do):
    whole = scene()
    for number, x in enumerate((0, 450, 900)):
        Image.fromarray(whole[:, x : x + 700]).save(photos / f"{number}.png", dpi=(300, 300))
    report = do(chain(("join-scans", {})), photos)
    assert not report.failed
    with Image.open(report.created[0]) as made:
        assert abs(made.width - 1600) <= 3 and abs(made.height - 900) <= 3 and round(made.info["dpi"][0]) == 300
        again = np.array(made.convert("RGB").resize((1600, 900))).astype(int)
    assert np.abs(again - whole).mean() < 20


def test_a_panorama(photos, do):
    whole, lens = scene(2000, 1000), np.array([[1300, 0, 1000], [0, 1300, 500], [0, 0, 1.0]])
    for number, degrees in enumerate((-15, 0, 15)):  # a camera that turns
        turn, seen = cv2.Rodrigues(np.array([0, np.radians(degrees), 0]))[0], lens.copy()
        seen[0, 2], seen[1, 2] = 400, 350
        view = cv2.warpPerspective(whole, seen @ turn.T @ np.linalg.inv(lens), (800, 700), flags=cv2.INTER_AREA)
        Image.fromarray(view).save(photos / f"{number}.png")
    made = {}
    for trim in (True, False):
        report = do(chain(("panorama", {"trim": trim, "type": "png", "background": "#ff00ff"})), photos)
        made[trim] = np.array(Image.open(report.created[0]))
        assert not report.failed and made[trim].shape[1] > 1200
    empty = (made[True] == (255, 0, 255)).all(axis=2).mean(), (made[False] == (255, 0, 255)).all(axis=2).mean()
    assert empty[0] == 0 < empty[1] and (made[True].max(axis=2) == 0).sum() == 0


def test_photos_that_do_not_overlap_are_explained(photos, do):
    plain(photos, 2)
    assert "do not overlap" in do(chain(("panorama", {})), photos).failed[0][2]
    (photos / "1.png").unlink()
    plan = make_plan(chain(("panorama", {})), find_images([photos]))
    assert "at least 2 photos" in plan.failed[0][2] and not plan.new


# What goes together, and what happens when something goes wrong


def test_one_file_for_each_folder(tmp_path, photos, do):
    plain(photos / "one", 2), plain(photos / "two", 3)
    out = tmp_path / "out"
    report = do(chain(("make-pdf", {"name": "{folder}"})), photos, out)
    assert {p.name: len(pypdfium2.PdfDocument(p)) for p in report.created} == {"one.pdf": 2, "two.pdf": 3}


def test_every_place_in_a_chain_makes_its_own_file(photos, do):
    plain(photos, 2)
    built = chain(("make-pdf", {}), small=[("resize", {"width": "10"}), ("make-pdf", {}), ("save", {})])
    report = do(built, photos)
    assert sorted(p.name for p in report.created) == ["0.png", "1.png", "Photos (2).pdf", "Photos.pdf"]


def test_a_filter_leaves_photos_out(photos, do):
    plain(photos, 3)
    report = do(chain(("filter", {"condition": "index != 2"}), ("make-pdf", {})), photos)
    assert len(pypdfium2.PdfDocument(report.created[0])) == 2 and len(report.skipped) == 1


def test_a_damaged_photo_is_left_out_and_a_retry_makes_the_whole_file(photos, data):
    plain(photos, 3)
    good = (photos / "1.png").read_bytes()
    (photos / "1.png").write_bytes(good[:60])  # it opens, but the picture is cut off
    built = chain(("make-pdf", {}), ("save", {"name": "{name}-s"}))
    plan = make_plan(built, find_images([photos]))
    report = run(plan, data)
    names = sorted(p.name for p in report.created)
    assert names == ["0-s.png", "2-s.png", "Photos.pdf"] and len(report.failed) == 1
    (photos / "1.png").write_bytes(good)
    only = retry_of(plan, report)
    again = run(make_plan(built, find_images([photos]), only=only), data, join=report.record)
    assert sorted(p.name for p in again.created) == ["1-s.png", "Photos (2).pdf"] and not again.failed
    assert len(pypdfium2.PdfDocument(photos / "SnapBelt" / "Photos (2).pdf")) == 3
    undo_last(data)
    assert not (photos / "SnapBelt").exists()


def test_an_original_goes_only_after_the_shared_file_is_safe(photos, data, trash):
    plain(photos, 2)
    before = [p.read_bytes() for p in sorted(photos.iterdir())]
    built = chain(("panorama", {}), ("delete-original", {}))
    report = run(make_plan(built, find_images([photos])), data, {"delete"})
    assert "do not overlap" in report.failed[0][2] and not report.deleted
    assert [p.read_bytes() for p in sorted(photos.glob("*.png"))] == before
    alone = make_plan(chain(("panorama", {}), ("delete-original", {})), find_images([photos / "0.png"]))
    assert not run(alone, data, {"delete"}).deleted  # the panorama was refused, so the photo stays
    built = chain(("make-pdf", {}), ("delete-original", {}))
    report = run(make_plan(built, find_images([photos])), data, {"delete"})
    assert len(report.deleted) == 2 and report.created[0].exists() and not list(photos.glob("*.png"))
    undo_last(data)
    assert [p.read_bytes() for p in sorted(photos.glob("*.png"))] == before


def test_a_cancelled_run_makes_no_shared_file(photos, data, trash):
    plain(photos, 5)
    cancel = threading.Event()
    built = chain(("save", {}), ("make-pdf", {}), ("delete-original", {}))
    seen = []

    def progress(done, total, item):
        seen.append(item.path.name)
        if item.path.name == "Photos.pdf":
            cancel.set()

    report = run(make_plan(built, find_images([photos])), data, {"delete"}, cancel=cancel, on_progress=progress)
    assert report.cancelled and [p.name for p in report.unmade] == ["Photos.pdf"] and "Photos.pdf" in seen
    assert not report.deleted and len(list(photos.glob("*.png"))) == 5 and len(report.created) == 5
    assert not (photos / "SnapBelt" / "Photos.pdf").exists() and not (data / "parts").exists()
    assert not list(photos.rglob("*.tmp"))


def test_a_full_disk_while_building_is_explained(photos, data, monkeypatch):
    plain(photos, 2)

    def full(*_):
        raise OSError(28, "No space left on device")

    plan = make_plan(chain(("make-pdf", {})), find_images([photos]))
    monkeypatch.setattr("snapbelt.steps.together.Pdf", full)
    report = run(plan, data)
    assert report.stopped == "The disk is full." and "disk is full" in report.failed[0][2] and not report.created


@pytest.mark.parametrize("kind", [k.kind for k in TOGETHER_STEPS if k.least == 1])
def test_a_shared_file_that_exists(photos, data, kind):
    plain(photos, 2)
    out = photos / "out"
    built = lambda exists: chain((kind, {"exists": exists}))
    go = lambda exists: make_plan(built(exists), find_images([photos]), out)
    first = run(go("number"), data).created[0]
    before = first.read_bytes()
    assert [t.action for t in go("number").new] == [runner.CREATE] and go("number").new[0].path != first
    assert run(go("skip"), data).left == [first] and first.read_bytes() == before
    plain(photos, 3)
    plan = go("replace")
    assert [t.path for t in plan.changes] == [first]
    report = run(plan, data, {"replace"})
    assert report.replaced == [first] and first.read_bytes() != before
    undo_last(data)
    assert first.read_bytes() == before


def test_a_name_that_depends_on_the_finished_photo_is_refused(photos, do):
    make_jpeg(photos / "a.jpg")
    report = do(chain(("auto-crop", {}), ("make-pdf", {"name": "{width}"})), photos)
    assert "cannot be named after a finished size" in report.failed[0][2]


# Previews


@pytest.mark.parametrize(
    ("kind", "settings", "words"),
    [
        ("split", {}, "9 files"),
        ("save-vector", {}, "drawn as shapes"),
        ("make-pdf", {"page": "a4"}, "a page of 11.7 × 8.3 inches"),
        ("make-gif", {}, "one picture of the animation"),
    ],
)
def test_outputs_show_what_they_make(photos, kind, settings, words):
    make_jpeg(photos / "a.jpg", (600, 400))
    looks = look(chain((kind, settings), ("save", {})), find_images([photos])[0], 300)
    drawn, said = looks.after["/0"].sketch
    assert said == words and len(drawn)
    assert looks.after["/1"].sketch is None and np.array_equal(looks.after["/1"].pixels, looks.first.pixels)


def test_a_sheet_preview_looks_like_the_sheet(photos, do):
    plain(photos, 5)
    Image.new("RGB", (900, 1400), COLOURS[5]).save(photos / "5.png")
    settings = {"width": 1200, "columns": 3, "type": "png"}
    built = chain(("contact-sheet", settings))
    drawn, words = look_together(built, "/0", find_images([photos]), 600)
    with Image.open(do(built, photos).created[0]) as made:
        full = np.array(made.convert("RGB").resize((drawn.shape[1], drawn.shape[0]))).astype(int)
    assert words == "6 photos" and drawn.shape[1] == 600 and np.abs(full - drawn).mean() < 2.5


def test_every_new_step_has_a_summary():
    for kind in ("split", "separate", "save-vector", *(k.kind for k in TOGETHER_STEPS)):
        step = Step(kind)
        assert step.type.summary(step.full_settings()) and not step.problems()
