"""Colours, icons and the style sheet. The brand images use these colours: run assets/make_assets.py after a change."""

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

from . import app_icon

# line is for lines between parts. edge is for the outline of a control: 3:1 or more against what is around it.
LIGHT = {
    "bg": "#f4f4f5", "panel": "#fafafa", "card": "#ffffff", "raise": "#ececee", "line": "#dededf", "edge": "#7e7e83", "text": "#171717",
    "text2": "#525252", "muted": "#686868", "accent": "#1f5fbf", "press": "#184c99", "on": "#ffffff", "sel": "#e3ecf9",
    "stage": "#e4e4e6", "bad": "#b91c1c", "picked": "#ffffff", "grip": "#b4b4b9",
}  # fmt: skip
DARK = {
    "bg": "#19191b", "panel": "#141415", "card": "#232325", "raise": "#2d2d30", "line": "#343437", "edge": "#7b7b81", "text": "#ededed",
    "text2": "#b0b0b5", "muted": "#a0a0a6", "accent": "#86b4f7", "press": "#a3c6fa", "on": "#10131a", "sel": "#263247",
    "stage": "#0f0f10", "bad": "#ff8f8f", "picked": "#48484d", "grip": "#5a5a60",
}  # fmt: skip

ICONS = {
    "ok": "M4 8.5l2.8 2.8L12 5.5",
    "plus": "M8 3v10M3 8h10",
    "dots": "M3.5 8h.01M8 8h.01M12.5 8h.01",
    "bin": "M3 4.5h10M6.5 4.5v-2h3v2M4.5 4.5l.5 9h6l.5-9M7 7v4M9 7v4",
    "warn": "M8 2.5L14.5 13.5h-13zM8 6.5v3.5M8 11.8h.01",
    "close": "M4 4l8 8M12 4l-8 8",
    "up": "M5 9.5L8 6.5l3 3",
    "down": "M5 6.5L8 9.5l3-3",
    "right": "M6.5 5L9.5 8l-3 3",
    # For steps, while there is no photo to show
    "size": "M2.5 2.5h11v11h-11zM5.5 10.5l5-5M7.5 5.5h3v3",
    "resize": "M2.5 6V2.5H6M2.5 2.5l4 4M13.5 10v3.5H10M13.5 13.5l-4-4",
    "crop": "M4.5 1.5v10h10M1.5 4.5h10v10",
    "rotate": "M13 8a5 5 0 1 1-1.5-3.5M13 2v3h-3",
    "flip": "M8 2v12M6 4.5l-4 7h4zM10 4.5l4 7h-4z",
    "colour": "M8 2.5a5.5 5.5 0 1 0 0 11a5.5 5.5 0 1 0 0-11zM8 2.5v11M8 5h4.5M8 8h5.5M8 11h4.5",
    "sun": "M8 5.5a2.5 2.5 0 1 0 0 5a2.5 2.5 0 1 0 0-5zM8 1.5V3M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1"
    "M3.4 12.6l1-1M11.6 4.4l1-1",
    "curve": "M2.5 2.5v11h11M3 13c5 0 5-9 10-9.5",
    "heat": "M6.5 9V3.5a1.5 1.5 0 0 1 3 0V9a3 3 0 1 1-3 0z",
    "wand": "M2.5 13.5l7-7M11 2.5V5M9.75 3.75h2.5M13.5 7.5v2M12.5 8.5h2",
    "drop": "M8 2C6 5 3.5 7.5 3.5 10a4.5 4.5 0 0 0 9 0C12.5 7.5 10 5 8 2z",
    "sharp": "M8 2.5l6 11H2z",
    "grid": "M2.5 2.5h11v11h-11zM2.5 6.2h11M2.5 9.8h11M6.2 2.5v11M9.8 2.5v11",
    "frame": "M2 2.5h12v11H2zM4.5 5h7v6h-7z",
    "letter": "M3.5 5V3h9v2M8 3v10M6 13h4",
    "picture": "M2 3h12v10H2zM2 11l3.5-3.5 3 3 2-2L14 12M10.5 5.8h.01",
    "select": "M2.5 5V2.5H5M11 2.5h2.5V5M13.5 11v2.5H11M5 13.5H2.5V11M7 2.5h2M7 13.5h2M2.5 7v2M13.5 7v2",
    "page": "M3 2.5h6.5L13 6v7.5H3zM5.5 8h5M5.5 10.5h5",
    "shield": "M8 2l5 2v4c0 3-2 5-5 6-3-1-5-3-5-6V4z",
    "funnel": "M2.5 3h11l-4 5v5l-3-1.5V8z",
    "save": "M8 2.5V10M5 7l3 3 3-3M2.5 11v2.5h11V11",
    "copy": "M5.5 5.5h8v8h-8zM10.5 5.5v-3h-8v8h3",
    "move": "M2.5 8h11M9.5 4l4 4-4 4",
    "pieces": "M2.5 2.5H7V7H2.5zM9 2.5h4.5V7H9zM2.5 9H7v4.5H2.5zM9 9h4.5v4.5H9z",
    "pages": "M5 5h8.5v8.5H5zM3 11V2.5h8.5",
    "tag": "M6 3C4 3 5 7.5 3 8c2 .5 1 5 3 5M10 3c2 0 1 4.5 3 5-2 .5-1 5-3 5",
}


# The icon of a step: its own, or the one for its group.
STEP_ICONS = {
    "resize": "resize", "crop": "crop", "auto-crop": "crop", "rotate": "rotate", "straighten": "rotate", "flip": "flip",
    "brightness": "sun", "exposure": "sun", "curves": "curve", "auto-enhance": "wand", "temperature": "heat",
    "sharpen": "sharp", "mosaic": "grid", "text-watermark": "letter", "image-watermark": "picture",
    "remove-metadata": "shield", "copy-original": "copy", "move-original": "move", "delete-original": "bin",
}  # fmt: skip
GROUP_ICONS = {
    "Size and shape": "size", "Colour": "colour", "Effects": "drop", "Decorate": "frame", "Selection": "select",
    "Details": "page", "Flow": "funnel", "Output": "save", "Output: many files each": "pieces",
    "Output: one for all": "pages",
}  # fmt: skip


def step_icon(step):
    """The name of the icon for a step. A step from a newer version gets a warning sign."""
    return STEP_ICONS.get(step.kind) or GROUP_ICONS.get(step.type.group, "size") if step.type else "warn"


def is_dark():
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def colours():
    return DARK if is_dark() else LIGHT


def colour(name):
    return QColor(colours()[name])


def draw_icon(painter, name, rect, tone):
    width = 2.6 if name == "dots" else 1.5
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="{ICONS[name]}" fill="none" '
        f'stroke="{tone}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(rect))


def icon(name, tone="text"):
    picture = QPixmap(64, 64)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    draw_icon(painter, name, picture.rect(), colours()[tone])
    painter.end()
    return QIcon(picture)


def window_icon():
    """The app's own icon, drawn sharp for each size."""
    result = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        picture = QPixmap(size, size)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        text = app_icon.SMALL if size <= app_icon.SMALL_UP_TO else app_icon.MASTER
        QSvgRenderer(QByteArray(text.encode())).render(painter, QRectF(picture.rect()))
        painter.end()
        result.addPixmap(picture)
    return result


def palette():
    c, p = colours(), QPalette()
    roles = QPalette.ColorRole
    for role, name in {
        roles.Window: "panel", roles.Base: "card", roles.AlternateBase: "raise", roles.Button: "card",
        roles.WindowText: "text", roles.Text: "text", roles.ButtonText: "text", roles.PlaceholderText: "muted",
        roles.Highlight: "accent", roles.HighlightedText: "on", roles.ToolTipBase: "card", roles.ToolTipText: "text",
        roles.Accent: "accent", roles.Mid: "line", roles.Link: "accent",
    }.items():  # fmt: skip
        p.setColor(role, QColor(c[name]))
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["muted"]))
    return p


def style_sheet():
    text = """
* { font-size: 13px; }
QMainWindow, #bar, #chain, #chainInside, #strip, QDialog { background: @panel; }
#bar { border-bottom: 1px solid @line; }
#chain { border: 0; }
#strip { border: 0; border-top: 1px solid @line; }
QLabel { background: transparent; }
QLabel[tone="text2"] { color: @text2; }
QLabel[tone="muted"] { color: @muted; font-size: 12px; }
QLabel[tone="bad"] { color: @bad; }
QLabel[tone="head"] { font-size: 15px; font-weight: 600; }
QLabel[tone="big"] { font-size: 20px; font-weight: 500; }
QLabel[tone="ask"] { font-size: 17px; font-weight: 600; }
QPushButton { background: @card; border: 1px solid @edge; border-radius: 8px; padding: 0 12px; height: 30px; }
QPushButton:hover, QPushButton:pressed { background: @raise; }
QPushButton:focus { border: 2px solid @accent; padding: 0 11px; height: 28px; }
QPushButton:disabled { color: @muted; border-color: @line; }
QPushButton[kind="main"] { background: @accent; color: @on; border: 1px solid @accent; font-weight: 500; }
QPushButton[kind="main"]:hover, QPushButton[kind="main"]:pressed { background: @press; }
QPushButton[kind="main"]:focus { border: 2px solid @text; }
QPushButton[kind="main"]:disabled { background: @raise; color: @muted; border-color: @line; }
QPushButton[kind="quiet"] { background: transparent; border: 1px solid transparent; color: @text2; }
QPushButton[kind="quiet"]:hover { background: @raise; }
QPushButton[kind="quiet"]:disabled { border-color: transparent; }
QPushButton[kind="quiet"]:focus { border: 2px solid @accent; }
QPushButton[kind="name"] { font-size: 15px; font-weight: 600; }
QPushButton[arrow="true"] { padding: 0 32px 0 12px; }
QPushButton[arrow="true"]:focus { padding: 0 31px 0 11px; }
QPushButton::menu-indicator { image: none; width: 0; }
QToolButton { background: transparent; border: 1px solid transparent; border-radius: 6px; }
QToolButton:hover, QToolButton:pressed { background: @raise; }
QToolButton:focus { border: 2px solid @accent; }
QToolButton::menu-indicator { image: none; width: 0; }
QInputDialog QPushButton:default { background: @accent; color: @on; border-color: @accent; font-weight: 500; }
#views { background: @raise; border-radius: 8px; }
#views QPushButton { background: transparent; border: 1px solid transparent; border-radius: 6px; color: @text2; height: 26px; }
#views QPushButton:checked { background: @picked; color: @text; }
#views QPushButton:focus { border: 2px solid @accent; padding: 0 11px; height: 24px; }
#open { background: @card; border: 1px solid @edge; border-radius: 10px; }
#needSave { background: @sel; border: 1px solid @accent; border-radius: 10px; }
#foot { background: @panel; border-top: 1px solid @line; }
#version { background: transparent; border: 1px solid transparent; border-radius: 6px; color: @muted; font-size: 12px;
    padding: 0 6px; height: 20px; }
#version:hover { background: @raise; }
#version:focus { border: 2px solid @accent; padding: 0 5px; height: 18px; }
#version[newer="true"] { color: @accent; font-weight: 500; }
#condition { background: @raise; border: 0; border-radius: 8px; }
#lane { border: 0; border-left: 2px solid @line; }
#views QPushButton { padding: 0 10px; }
#dropLine { background: @accent; border-radius: 1px; }
QPlainTextEdit { background: @card; border: 1px solid @edge; border-radius: 6px; padding: 2px 4px;
    selection-background-color: @accent; selection-color: @on; }
QPlainTextEdit:focus { border: 2px solid @accent; padding: 1px 3px; }
QPlainTextEdit[wrong="true"] { border-color: @bad; }
QLineEdit, QComboBox { background: @card; border: 1px solid @edge; border-radius: 6px; padding: 0 8px; height: 26px;
    selection-background-color: @accent; selection-color: @on; }
QLineEdit:focus, QComboBox:focus { border: 2px solid @accent; padding: 0 7px; height: 24px; }
QLineEdit[wrong="true"] { border-color: @bad; }
QComboBox::drop-down { border: 0; width: 24px; }
QComboBox::down-arrow { image: none; }
QComboBox QAbstractItemView { background: @card; border: 1px solid @line; selection-background-color: @sel;
    selection-color: @text; outline: 0; }
QMenu { background: @card; border: 1px solid @line; padding: 4px; }
QMenu::item { padding: 5px 24px 5px 12px; border-radius: 6px; }
QMenu::item:selected { background: @sel; color: @text; }
QMenu::item:disabled { color: @muted; }
QMenu::separator { height: 1px; background: @line; margin: 4px 8px; }
QScrollArea { border: 0; background: transparent; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
QScrollBar::handle { background: @grip; border-radius: 4px; min-height: 32px; min-width: 32px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSlider { height: 22px; }
QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: @grip; }
QSlider::sub-page:horizontal { height: 4px; border-radius: 2px; background: @accent; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: @accent; }
QSlider::handle:horizontal:focus { background: @text; }
QProgressBar { background: @raise; border: 0; border-radius: 2px; max-height: 4px; min-height: 4px; }
QProgressBar::chunk { background: @accent; border-radius: 2px; }
#drop { background: @stage; }
#dropBox { border: 1px dashed @muted; border-radius: 12px; }
#results { background: @bg; border: 0; gridline-color: @line; }
#results QHeaderView { background: @bg; }
#results QHeaderView::section { background: @bg; border: 0; border-bottom: 1px solid @line; padding: 10px 8px;
    font-weight: 500; text-align: left; }
#picker QScrollArea, #pickerList { background: @card; border: 0; }
#category { text-align: left; background: transparent; border: 1px solid transparent; border-radius: 6px;
    padding: 0 8px; height: 28px; color: @text2; }
#category:hover { background: @raise; }
#category:checked { background: @sel; color: @text; font-weight: 500; }
#category:focus { border: 2px solid @accent; padding: 0 7px; height: 26px; }
QToolTip { background: @card; color: @text; border: 1px solid @line; padding: 4px; }
"""
    for name, value in sorted(colours().items(), key=lambda item: -len(item[0])):
        text = text.replace("@" + name, value)
    return text


def dress(app):
    """Give the app its look, for the system's light or dark setting."""
    app.setPalette(palette())
    app.setStyleSheet(style_sheet())


def tone(widget, name, kind="tone"):
    """Change a widget's style, and return it."""
    if widget.property(kind) != name:
        widget.setProperty(kind, name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
    return widget
