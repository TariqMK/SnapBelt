"""Takes the screenshots of SnapBelt for the README, from the real app with made-up photos.

Writes: assets/screenshots/one-photo and all-results, each as -light.png and -dark.png
Run:    uv run python assets/make_screenshots.py

It paints its own sample photos in a temporary folder. It opens no window, sends nothing, and never reads
your photos or settings. It saves only the inside of the window, so the images look the same on every system,
apart from the system's own font.
"""

import os
import subprocess
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "2"

import cv2
import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication

from snapbelt.engine.chain import Branch, Chain, Step
from snapbelt.ui import theme as app_theme
from snapbelt.ui import window as app_window

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "screenshots"
SIZE = 1120, 720
FIRST_VERSION = "1.0.0"  # shown until there is a release tag

# Name: seed, sky from top to horizon, far hills, near hills, sun (x, y, radius, glow), water, height of the hills
PHOTOS = {
    "blue-hour": (73, [(26, 40, 76), (62, 86, 130), (150, 148, 170)], (74, 90, 128), (14, 20, 34), (0.3, 0.5, 0.012, (40, 40, 50)), (22, 38, 72), 0.2),
    "first-frost": (31, [(150, 166, 184), (200, 206, 212), (232, 230, 226)], (172, 182, 192), (74, 88, 98), (0.8, 0.4, 0.02, (40, 36, 30)), (150, 166, 180), 0.2),
    "green-valley": (66, [(110, 152, 190), (184, 206, 214), (236, 234, 214)], (140, 168, 150), (44, 82, 42), (0.6, 0.2, 0, (30, 30, 18)), None, 0.2),
    "heron-lake": (4, [(66, 92, 128), (148, 150, 164), (232, 176, 138)], (126, 122, 142), (28, 38, 48), (0.7, 0.5, 0.022, (120, 70, 26)), (40, 60, 84), 0.2),
    "north-ridge": (11, [(92, 132, 172), (168, 192, 208), (226, 226, 216)], (140, 160, 176), (38, 58, 50), (0.25, 0.2, 0, (40, 34, 20)), None, 0.2),
    "red-canyon": (42, [(74, 120, 168), (146, 176, 196), (236, 206, 176)], (204, 138, 104), (112, 48, 34), (0.15, 0.3, 0, (40, 24, 8)), None, 0.2),
    "salt-flats": (23, [(112, 150, 186), (196, 206, 208), (240, 220, 196)], (186, 164, 146), (150, 112, 84), (0.5, 0.3, 0, (30, 24, 14)), None, 0.08),
}  # fmt: skip
SMALL = "first-frost"  # saved small, so the Filter step stops it


def paint(seed, sky, far, near, sun, water, height, width=1500, tall=1125, layers=5):
    """A landscape: sky, sun, clouds, five rows of hills and sometimes a lake."""
    rng = np.random.default_rng(seed)
    sky, far, near = (np.array(c, float) for c in (sky, far, near))
    down, across = np.linspace(0, 1, tall), np.arange(width) / width
    yy, xx = np.mgrid[:tall, :width]

    def noise(rows, columns):
        return cv2.resize(rng.random((rows, columns)).astype(np.float32), (width, tall), interpolation=cv2.INTER_CUBIC)

    def ridge():
        line = np.zeros(width)
        for octave in range(7):
            points = 2**octave * 3 + 1
            line += np.interp(across, np.linspace(0, 1, points), rng.uniform(-1, 1, points)) * 0.52**octave
        return line / np.abs(line).max()

    stops = np.linspace(0, 0.62, len(sky))
    image = np.stack([np.interp(down, stops, sky[:, c]) for c in range(3)], 1)[:, None].repeat(width, 1)
    x, y, radius, glow = sun
    distance = np.hypot(xx - x * width, yy - y * tall) / width
    image += np.array(glow) * np.exp(-((distance / 0.22) ** 1.3))[..., None]
    clouds = noise(14, 6) * 0.6 + noise(60, 14) * 0.4
    image += (np.clip(clouds - 0.52, 0, 1) * 95 * (1 - down[:, None]))[..., None] * np.array([1, 0.93, 0.88])
    image = np.where((distance < radius)[..., None], np.array([255, 246, 224]), image)
    for layer in range(layers):
        k = layer / (layers - 1)
        base = (0.62 if water else 0.55) - height * (1 - k) * 0.9 + (0 if water else k * 0.33)
        line = (base + ridge() * (0.1 - 0.03 * k)) * tall
        mask = np.clip((yy - line) / 1.6, 0, 1)[..., None]
        shade = 1 + (noise(tall // 6 + 1, width // 6 + 1) - 0.5) * 0.16 * (0.3 + k)
        haze = 1 + np.clip((yy - line) / (tall * 0.2), 0, 1) * 0.28 * (1 - k)
        image = image * (1 - mask) + mask * (far * (1 - k) + near * k) * (haze * shade)[..., None]
    if water:
        top = int(tall * 0.66)
        rows = np.arange(tall - top)
        ripple = (np.sin(rows**1.25 * 0.11) * (2 + rows / 22)).astype(int)
        above = np.clip(top - (rows * 1.25).astype(int), 0, tall - 1)
        mirrored = np.stack([np.roll(image[r], by, 0) for r, by in zip(above, ripple, strict=True)])
        image[top:] = cv2.GaussianBlur(mirrored, (0, 0), 2.2) * 0.74 + np.array(water) * 0.24
    return Image.fromarray(np.clip(image, 0, 255).astype(np.uint8))


def make_photos(folder):
    folder.mkdir(parents=True)
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = "2026:06:14 18:20:00"  # date taken
    for name, how in PHOTOS.items():
        size = (1200, 900) if name == SMALL else (4032, 3024)
        paint(*how).resize(size, Image.Resampling.BICUBIC).save(folder / f"{name}.jpg", quality=88, exif=exif)


def sample_chain():
    return Chain(
        "Holiday photos",
        [Step("auto-enhance", {"strength": 60}), Step("temperature", {"warmth": 35})],
        [
            Branch("Web", [Step("resize", {"width": "1600 px"}), Step("save-for-web")]),
            Branch(
                "Prints",
                [
                    Step("filter", {"condition": "width >= 2400"}),
                    Step("text-watermark", {"text": "© Alex Morgan {date:yyyy}", "size": "4 %"}),
                    Step("frame", {"width": "3 %"}),
                    Step("save", {"name": "{name}-print"}),
                ],
            ),
        ],
    )


def wait(window):
    """Until the plan and every picture is ready."""
    calm, end = 0, time.monotonic() + 90
    while calm < 20:
        if time.monotonic() > end:
            raise SystemExit("The app took too long to draw its pictures. No screenshot was saved.")
        QApplication.processEvents()
        busy = window.mode != app_window.IDLE or window.planner or window.plan_timer.isActive()
        calm = 0 if busy or window.previews.waiting or window.redraw_timer.isActive() else calm + 1
        time.sleep(0.01)


def newest_version():
    """The newest release tag. A development version would make the images look like a test build."""
    found = subprocess.run(
        ["git", "tag", "--list", "v*", "--sort=-v:refname"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    finished = [tag for tag in found.stdout.split() if "-" not in tag]
    return finished[0].removeprefix("v") if finished else FIRST_VERSION


def main():
    app_window.__version__ = newest_version()
    app = QApplication([])
    app.setStyle("Fusion")
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        photos, data = Path(temporary) / "Holiday 2026", Path(temporary) / "data"
        make_photos(photos)
        data.mkdir()
        for theme in ("light", "dark"):
            app_theme.is_dark = lambda theme=theme: theme == "dark"  # instead of the system's setting
            app_window.dress(app)
            window = app_window.Window(data)
            window.menuBar().hide()
            window.setFixedSize(*SIZE)
            window.show()
            window.document.open(sample_chain())
            window.add_paths([photos])
            wait(window)
            window.step_photo(3)
            window.document.select((None, 1))  # a short step, so the rest of the chain can be seen
            for view, name in (("photo", "one-photo"), ("results", "all-results")):
                window.show_view(view)
                wait(window)
                window.centralWidget().grab().save(str(OUT / f"{name}-{theme}.png"))
            window.close()
            window.deleteLater()
            app.processEvents()
    print(f"Saved 4 screenshots in {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
