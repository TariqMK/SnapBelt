"""The app icon: the window has it, and every copy comes from the same drawings."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication

from snapbelt.ui import app_icon
from snapbelt.ui.theme import window_icon

ICON = Path(__file__).parent.parent / "assets" / "icon"


def test_the_app_has_the_same_drawings_as_the_masters():
    assert (ICON / "snapbelt.svg").read_text(encoding="utf-8") == app_icon.MASTER
    assert (ICON / "snapbelt-small.svg").read_text(encoding="utf-8") == app_icon.SMALL


def test_the_window_icon_is_drawn_at_every_size():
    app = QApplication.instance() or QApplication([])
    icon = window_icon()
    for size in (16, 32, 48, 256):
        picture = icon.pixmap(size, size).toImage()
        middle_left = picture.pixelColor(size // 16, size // 2)
        assert middle_left.name() == "#1f5fbf"
        assert picture.pixelColor(0, 0).alpha() < 128
    assert app


def test_the_windows_file_has_every_size():
    with Image.open(ICON / "snapbelt.ico") as image:
        assert {size for size, _ in image.info["sizes"]} == {16, 20, 24, 32, 40, 48, 64, 128, 256}
