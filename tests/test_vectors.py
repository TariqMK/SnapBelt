"""SVG and PDF files as input."""

import gzip

import numpy as np
import pytest
from conftest import chain
from PIL import Image

from snapbelt.engine import vectors
from snapbelt.engine.chain import Chain
from snapbelt.engine.errors import SnapBeltError
from snapbelt.engine.files import find_images, open_picture
from snapbelt.engine.runner import make_plan, run

SVG = '<svg xmlns="http://www.w3.org/2000/svg" {}>{}<rect x="50" width="50" height="50" fill="#c00"/></svg>'


def svg(path, size='viewBox="0 0 100 50"', extra=""):
    path.write_text(SVG.format(size, extra))
    return path


def pdf(path, colours, size=(200, 100), **options):
    pages = [Image.new("RGB", size, c) for c in colours]
    pages[0].save(path, save_all=True, append_images=pages[1:], resolution=72, **options)
    return path


def go(built, paths, tmp_path, data):
    plan = make_plan(built, find_images(paths), tmp_path / "out")
    return plan, run(plan, data)


def test_an_svg_opens_sharp_at_the_chosen_size_with_transparency(tmp_path):
    [source] = find_images([svg(tmp_path / "a.svg")])
    assert (source.shape.width, source.shape.height) == (vectors.SIZE, vectors.SIZE // 2)
    source.vector = 400
    pixels = open_picture(source).pixels
    assert pixels.shape == (200, 400, 4)
    assert tuple(pixels[100, 300]) == (204, 0, 0, 255) and pixels[100, 100, 3] == 0
    assert open_picture(source, 100).pixels.shape == (50, 100, 4)


@pytest.mark.parametrize(
    ("size", "shape"),
    [('width="2in" height="96"', 2), ('width="30mm" viewBox="0 0 10 20"', 0.5), ('width="100%" viewBox="0 0 9 3"', 3),
     ('height="10" viewBox="0,0,40,10"', 4)],
)  # fmt: skip
def test_the_shape_of_an_svg(tmp_path, size, shape):
    width, height = vectors.svg_size(svg(tmp_path / "a.svg", size))
    assert width / height == pytest.approx(shape)


def test_a_packed_svg_opens(tmp_path):
    (tmp_path / "a.svgz").write_bytes(gzip.compress(svg(tmp_path / "a.svg").read_bytes()))
    assert open_picture(find_images([tmp_path / "a.svgz"])[0], 100).pixels.shape == (50, 100, 4)


@pytest.mark.parametrize("nested", [False, True])
def test_an_svg_never_shows_other_files(tmp_path, nested):
    """A drawing from someone else must not be able to pull a private photo into the result."""
    Image.new("RGB", (20, 20), "#0f0").save(tmp_path / "private.png")
    link = f'<image xmlns:x="http://www.w3.org/1999/xlink" x:href="{tmp_path / "private.png"}" width="50" height="50"/>'
    if nested:
        import base64

        inside = f'<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50">{link}</svg>'
        packed = base64.b64encode(inside.encode()).decode()
        link = f'<image href="data:image/svg+xml;base64,{packed}" width="50" height="50"/>'
    [source] = find_images([svg(tmp_path / "a.svg", extra=link)])
    pixels = open_picture(source, 100).pixels
    assert not ((pixels[:, :, 1] > 200) & (pixels[:, :, 0] < 50) & (pixels[:, :, 3] > 0)).any()


@pytest.mark.parametrize("text", ["", "<svg", "<html/>", "\x00\x01"])
def test_a_damaged_svg_is_explained(tmp_path, text):
    (tmp_path / "a.svg").write_text(text)
    with pytest.raises(SnapBeltError, match="SVG"):
        _ = find_images([tmp_path / "a.svg"])[0].shape


def test_each_pdf_page_is_an_image_with_its_own_name(tmp_path, data):
    path = pdf(tmp_path / "report.pdf", ["#c00", "#0c0", "#00c"])
    assert [s.title for s in find_images([path])] == [f"report.pdf, page {n}" for n in (1, 2, 3)]
    built = chain(("save", {"type": "png"}))
    built.vector = 400
    _, report = go(built, [path], tmp_path, data)
    made = sorted(report.created)
    assert [p.name for p in made] == ["report-1.png", "report-2.png", "report-3.png"]
    with Image.open(made[1]) as image:
        assert image.size == (400, 200) and image.getpixel((200, 100))[1] > 190
        assert round(image.info["dpi"][0]) == 144


def test_a_pdf_with_one_page_keeps_its_name(tmp_path, data):
    _, report = go(chain(("save", {"type": "jpeg"})), [pdf(tmp_path / "one.pdf", ["#c00"])], tmp_path, data)
    assert [p.name for p in report.created] == ["one.jpg"]


def test_pages_of_ten_or_more_sort_in_order(tmp_path):
    names = [s.name for s in find_images([pdf(tmp_path / "a.pdf", ["#fff"] * 12, (20, 20))])]
    assert names[0] == "a-01" and names == sorted(names)


def test_a_damaged_pdf_is_explained_and_the_rest_is_saved(tmp_path, data):
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.4 nothing")
    good = svg(tmp_path / "good.svg")
    plan, report = go(chain(("save", {"type": "png"})), [tmp_path / "bad.pdf", good], tmp_path, data)
    assert "damaged" in str(plan.failed or report.failed) and [p.name for p in report.created] == ["good.png"]


def test_same_type_is_refused_in_words(tmp_path):
    plan = make_plan(chain(("save", {"type": "same"})), find_images([svg(tmp_path / "a.svg")]), tmp_path / "out")
    assert "Choose a file type" in str(plan.failed) and not plan.new


@pytest.mark.parametrize("step", [("delete-original", {}), ("move-original", {"name": "b"})])
def test_a_pdf_with_several_pages_is_never_moved_or_deleted(tmp_path, data, step):
    path = pdf(tmp_path / "a.pdf", ["#c00", "#0c0"])
    before = path.read_bytes()
    plan, _ = go(chain(("save", {"type": "png"}), step), [path], tmp_path, data)
    assert "several pages" in str(plan.failed) and path.read_bytes() == before


def test_the_size_is_kept_in_the_chain_file(tmp_path):
    built = chain(("save", {}))
    built.save(tmp_path / "a.snapbelt")
    assert "vector_size" not in (tmp_path / "a.snapbelt").read_text()
    built.vector = 1234
    built.save(tmp_path / "a.snapbelt")
    assert Chain.load(tmp_path / "a.snapbelt") == built
    (tmp_path / "a.snapbelt").write_text('{"snapbelt": 1, "vector_size": 5}')
    with pytest.raises(SnapBeltError):
        Chain.load(tmp_path / "a.snapbelt")


def test_pdf_pages_open_from_many_threads(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    sources = find_images([pdf(tmp_path / "a.pdf", ["#c00", "#0c0", "#00c"] * 6)])
    with ThreadPoolExecutor(8) as pool:
        made = list(pool.map(lambda s: open_picture(s, 100).pixels, sources))
    assert [int(np.argmax(p[25, 50])) for p in made] == [0, 1, 2] * 6
