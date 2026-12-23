"""Makes SnapBelt's brand images from the two drawings in assets/icon/.

Reads:  assets/icon/snapbelt.svg, and snapbelt-small.svg for 32 px and below
Writes: assets/icon/snapbelt.png, .ico (Windows) and .icns (macOS)
        snapbelt/ui/app_icon.py, the drawings inside the app
        assets/banner.png, for the top of the README. It uses the app's dark colours
        assets/social-card.png, for GitHub's social preview
        assets/brand.json, the colours and fonts, and assets/brand-board.png, one image of the whole brand
Note:   text is drawn in this computer's fonts, so the images look a little different if made on another system
Run:    uv run python assets/make_assets.py
"""

import io
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRectF
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QFontMetricsF,
    QGuiApplication,
    QImage,
    QPainter,
    QPen,
)
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
ICON = ROOT / "assets" / "icon"
MASTER = (ICON / "snapbelt.svg").read_text(encoding="utf-8")
SMALL = (ICON / "snapbelt-small.svg").read_text(encoding="utf-8")
SMALL_UP_TO = 32
WINDOWS_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
MAC_SIZES = (32, 64, 128, 256, 512, 1024)
NAME = "SnapBelt"
TAGLINE = "One custom workflow, all your images."
SYSTEMS = "Windows · macOS · Linux"
MONO = ("Cascadia Mono", "Consolas", "SF Mono", "Menlo", "DejaVu Sans Mono")
MAC_FILL = 824 / 1024  # macOS icons keep an empty margin round the tile


def draw(size, fill=1.0):
    """The icon as a Pillow image, drawn for this exact size."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(0)
    margin = round(size * (1 - fill) / 2)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    text = SMALL if size <= SMALL_UP_TO else MASTER
    QSvgRenderer(QByteArray(text.encode())).render(
        painter, QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    )
    painter.end()
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return Image.open(io.BytesIO(buffer.data().data())).convert("RGBA")


def make_icon():
    draw(1024).save(ICON / "snapbelt.png", optimize=True)
    windows = [draw(size) for size in WINDOWS_SIZES]
    windows[-1].save(ICON / "snapbelt.ico", sizes=[(s, s) for s in WINDOWS_SIZES], append_images=windows[:-1])
    mac = [draw(size, MAC_FILL) for size in MAC_SIZES]
    mac[-1].save(ICON / "snapbelt.icns", append_images=mac[:-1])
    (ROOT / "snapbelt" / "ui" / "app_icon.py").write_text(
        '"""The app icon. Made by assets/make_assets.py from the drawings in assets/icon/. Do not edit."""\n\n'
        f'SMALL_UP_TO = {SMALL_UP_TO}\n\nMASTER = """{MASTER}"""\n\nSMALL = """{SMALL}"""\n',
        encoding="utf-8",
        newline="\n",
    )


def name_font(size):
    font = QFont()  # the system font, as in the app
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.DemiBold)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 98)
    return font


def mono_font(size):
    font = QFont()
    installed = set(QFontDatabase.families())
    font.setFamilies([family for family in MONO if family in installed] or list(MONO))
    font.setPixelSize(size)
    return font


def make_banner():
    """1280 x 320, saved at twice that size: the icon, with the name and tagline beside it."""
    from snapbelt.ui.theme import DARK  # it needs app_icon.py, which make_icon() writes

    width, height, scale, side, gap = 1280, 320, 2, 176, 44
    image = QImage(width * scale, height * scale, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    painter.scale(scale, scale)
    painter.setPen(QPen(QColor(DARK["line"]), 1))
    painter.setBrush(QColor(DARK["stage"]))
    painter.drawRoundedRect(QRectF(0.5, 0.5, width - 1, height - 1), 24, 24)

    name, tagline = name_font(96), mono_font(24)
    texts = max(QFontMetricsF(name).horizontalAdvance(NAME), QFontMetricsF(tagline).horizontalAdvance(TAGLINE))
    left = (width - side - gap - texts) / 2
    QSvgRenderer(QByteArray(MASTER.encode())).render(painter, QRectF(left, (height - side) / 2, side, side))
    left += side + gap
    tall, between = QFontMetricsF(name).capHeight(), 48  # from the name's baseline to the tagline's
    base = (height - tall - between) / 2 + tall
    painter.setFont(name)
    painter.setPen(QColor(DARK["text"]))
    painter.drawText(QPointF(left - 5, base), NAME)  # the S has empty space on its left
    painter.setFont(tagline)
    painter.setPen(QColor(DARK["text2"]))
    painter.drawText(QPointF(left, base + between), TAGLINE)
    painter.end()
    image.save(str(ROOT / "assets" / "banner.png"))


def make_social_card():
    """1280 x 640, filled to the edges. GitHub may crop the outer 80 px, so everything stays inside that."""
    from snapbelt.ui.theme import DARK

    width, side, top, gap = 1280, 168, 150, 40
    image = QImage(width, 640, QImage.Format.Format_ARGB32)
    image.fill(QColor(DARK["stage"]))
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    name = name_font(112)
    size = QFontMetrics(name)
    left = (width - side - gap - size.horizontalAdvance(NAME)) / 2
    QSvgRenderer(QByteArray(MASTER.encode())).render(painter, QRectF(left, top, side, side))
    painter.setFont(name)
    painter.setPen(QColor(DARK["text"]))
    painter.drawText(QPointF(left + side + gap - 112 * 0.035, top + side / 2 + size.capHeight() / 2), NAME)
    for text, font, tone, base in ((TAGLINE, mono_font(34), "text2", 420), (SYSTEMS, mono_font(24), "muted", 476)):
        painter.setFont(font)
        painter.setPen(QColor(DARK[tone]))
        painter.drawText(QPointF((width - QFontMetrics(font).horizontalAdvance(text)) / 2, base), text)
    painter.end()
    image.save(str(ROOT / "assets" / "social-card.png"))


def make_brand_board():
    from make_brand_board import make_board

    from snapbelt.ui.theme import DARK, LIGHT

    def neutrals(colours, background):
        names = {"bg": background, "surface": "card", "border": "line", "text": "text", "text_secondary": "text2"}
        names |= {"text_muted": "muted", "accent": "accent"}
        return {name: colours[key] for name, key in names.items()}

    brand = {
        "name": NAME,
        "tagline": TAGLINE,
        "subtitle": SYSTEMS,
        "icon": "icon/snapbelt.svg",
        "icon_small": "icon/snapbelt-small.svg",
        "fonts": {"ui": [], "ui_name": "System font", "mono": list(MONO)},
        "accent": LIGHT["accent"],
        "semantic": {f"dark {DARK['accent']}": DARK["accent"], "error": LIGHT["bad"]},
        "themes": {"dark": neutrals(DARK, "stage"), "light": neutrals(LIGHT, "panel")},
    }
    text = json.dumps(brand, indent=2, ensure_ascii=False) + "\n"
    (ROOT / "assets" / "brand.json").write_text(text, encoding="utf-8", newline="\n")
    make_board(brand, ROOT / "assets", ROOT / "assets" / "brand-board.png")


if __name__ == "__main__":
    app = QGuiApplication([])
    make_icon()
    make_banner()
    make_social_card()
    make_brand_board()
    print("Made the icon files, the banner, the social card, brand.json and the brand board")
