"""The --self-test check of a finished build. It goes nowhere near the user's files or the internet."""

import os
import sys
import tempfile
from pathlib import Path

from ._version import __version__


def self_test():
    """Load everything that could be missing from a build. Returns the exit code."""
    problems = []

    def check(name, work):
        try:
            work()
        except Exception as error:
            problems.append(f"{name}: {type(error).__name__}: {error}")

    with tempfile.TemporaryDirectory() as folder:
        check("Images", lambda: _images(Path(folder)))
        check("PDF and SVG", lambda: _vectors(Path(folder)))
    check("RAW", lambda: __import__("rawpy").libraw_version)
    check("Trash", lambda: __import__("send2trash").send2trash)
    check("Certificates", lambda: __import__("snapbelt.update_check").update_check.ssl_context())
    if getattr(sys, "frozen", False):
        check("Licences", _licences)
    check("Window", _window)
    for problem in problems:
        print(problem)
    print(f"SnapBelt v{__version__}", flush=True)
    return 1 if problems else 0


def _images(folder):
    """Run a real chain that saves every file type, then open each result."""
    import numpy as np
    from PIL import Image

    from .engine.chain import Branch, Chain, Step
    from .engine.files import TYPES, find_images
    from .engine.runner import make_plan, run
    from .steps.effects import RedEye

    pixels = np.zeros((60, 80, 3), np.uint8)
    pixels[:, :, 0] = np.arange(80)
    Image.fromarray(pixels).save(folder / "test.png")
    chain = Chain(
        "Self-test",
        [
            Step("rotate", {"angle": 10}),
            Step("resize", {"width": "40 px"}),
            Step("text-watermark"),
            Step("select-area"),
            Step("scan-clean-up"),
            Step("reduce-noise"),
            Step("shadow"),
        ],
    )
    chain.branches = [Branch(key, [Step("save", {"type": key, "name": key})]) for key in TYPES]
    web = ("jpeg", "png")  # these need libraries of their own
    chain.branches += [Branch(f"web {k}", [Step("save-for-web", {"type": k, "name": f"web-{k}"})]) for k in web]
    one = ("make-pdf", "make-gif", "contact-sheet", "csv-report", "save-vector")
    chain.branches += [Branch(k, [Step(k, {"name": k})]) for k in one]
    # Eyes are found with data files that come with OpenCV. A build can lose those.
    RedEye.find_eyes(np.zeros((60, 80, 3), np.uint8))
    data = folder / "data"
    data.mkdir()
    report = run(make_plan(chain, find_images([folder]), folder / "out"), data)
    if report.failed or len(report.created) != len(chain.branches):
        raise RuntimeError("; ".join(f"{place}: {why}" for _, place, why in report.failed) or "files are missing")
    _join(folder / "parts")


def _vectors(folder):
    """Open a drawing with text, and the PDF that SnapBelt just made."""
    from .engine.files import find_images, open_picture

    text = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20"><text y="16" font-size="18">SB</text></svg>'
    (folder / "drawing.svg").write_text(text)
    [drawing] = find_images([folder / "drawing.svg"])
    if not open_picture(drawing, 200).pixels[:, :, 3].any():
        raise RuntimeError("the text in an SVG was not drawn")
    pages = find_images((folder / "out").glob("*.pdf"))
    if not pages or open_picture(pages[0], 200).pixels.min() == 255:
        raise RuntimeError("a PDF was not drawn")


def _licences():
    from .support import licences

    if "PySide6" not in licences():
        raise RuntimeError("the licence notices are missing")


def _join(folder):
    """Join two overlapping parts of one picture. This needs its own part of OpenCV."""
    import numpy as np
    from PIL import Image

    from .engine.chain import Chain, Step
    from .engine.files import find_images
    from .engine.preview import look_together

    folder.mkdir()
    blocks = np.random.default_rng(1).integers(1, 255, (30, 50, 3), np.uint8)
    pixels = np.asarray(Image.fromarray(blocks).resize((1000, 600), Image.Resampling.BICUBIC))
    for name, left in (("a", 0), ("b", 300)):
        Image.fromarray(pixels[:, left : left + 700]).save(folder / f"{name}.png")
    chain = Chain("Self-test", [Step("join-scans")])
    made, _ = look_together(chain, "/0", find_images([folder]), 1000)
    if abs(made.shape[1] - 1000) > 10:
        raise RuntimeError("two overlapping parts were not joined correctly")


def _window():
    if sys.platform.startswith("linux"):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from .ui.window import check_window
    from .ui.work import draw_svg

    raw = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"><path fill="#f00" d="M0 0h4v4H0z"/></svg>'
    if draw_svg(raw, 4, 4).pixelColor(2, 2).name() != "#ff0000":
        raise RuntimeError("vector previews do not work")
    check_window()
