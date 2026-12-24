"""The list of steps that opens from Add Step: common steps, categories and a search field."""

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..engine.chain import Step
from ..steps import STEPS
from .theme import colour, draw_icon, step_icon, tone

COMMON = ("resize", "crop", "auto-enhance", "text-watermark", "remove-metadata", "filter", "save")
CATEGORIES = {"Flow": "Filter"}  # a clearer name for a group
HEADINGS = {"many files each": "Several files from each photo", "one for all": "One file from all photos"}
# What each step does, in one line. A test checks that every step has one.
ABOUT = {
    "resize": "Change the size in pixels or percent",
    "crop": "Cut to a size or shape, or add space",
    "auto-crop": "Cut off plain edges",
    "rotate": "Turn by any angle",
    "flip": "Mirror sideways or upside down",
    "straighten": "Level a scan that is not straight",
    "shift": "Move the picture sideways, up or down",
    "set-dpi": "Set the print resolution",
    "brightness": "Make lighter, darker or stronger",
    "exposure": "Correct photos that are too dark or light",
    "curves": "Control light and dark tones exactly",
    "auto-enhance": "Fix contrast and colour for you",
    "white-balance": "Remove a colour cast",
    "temperature": "Make colours warmer or cooler",
    "hue": "Shift colours, or make them stronger",
    "colour-balance": "Add or remove red, green and blue",
    "greyscale": "Turn colour into black and white",
    "sepia": "Give an old, brown look",
    "invert": "Turn colours into their opposites",
    "threshold": "Use only pure black and white",
    "replace-colour": "Swap one colour for another",
    "reduce-colours": "Use only a few colours",
    "gradient-map": "Recolour dark and light tones",
    "channels": "Swap or show red, green and blue",
    "blur": "Soften the picture",
    "sharpen": "Make edges clearer",
    "reduce-noise": "Clean up grain and coloured spots",
    "mosaic": "Hide faces or text behind squares",
    "distort": "Twist, bulge or bend the picture",
    "anaglyph": "Make a 3D look for red and cyan glasses",
    "thicken": "Make lines and dark parts thicker or thinner",
    "normal-map": "Make a surface map for 3D programs",
    "red-eye": "Remove red eyes from a flash",
    "scan-clean-up": "Remove dots and shadows from a scan",
    "text-watermark": "Write your name on the photo",
    "image-watermark": "Put your logo on the photo",
    "background": "Put a picture behind the photo",
    "fill": "Cover with a colour or a blend",
    "frame": "Add a border",
    "round-corners": "Make the corners round",
    "shadow": "Add a shadow behind the photo",
    "outline": "Draw a line around the shape",
    "reflection": "Add a mirror image below",
    "tilt": "Lean the photo back in 3D",
    "collage": "Make it look like loose prints",
    "select-area": "Limit the next steps to one area",
    "select-channel": "Limit the next steps to some colours",
    "select-gradient": "Fade the next steps in or out",
    "change-selection": "Swap, grow or clear the selection",
    "set-metadata": "Add a title, author or copyright",
    "remove-metadata": "Delete location and camera details",
    "shift-date": "Correct the time a photo was taken",
    "file-date": "Set the date of the saved file",
    "filter": "Continue only with some photos",
    "save": "Save as JPEG, PNG and more",
    "save-for-web": "Make small files for websites",
    "save-vector": "Turn a logo into an SVG drawing",
    "copy-original": "Copy the untouched file to a folder",
    "move-original": "Rename the original, or put it elsewhere",
    "delete-original": "Put the original in the Trash or Recycle Bin",
    "split": "Cut each photo into pieces",
    "separate": "Save each object in a scan by itself",
    "make-pdf": "Put all photos in one PDF",
    "make-gif": "Show the photos one after another",
    "contact-sheet": "Show many small photos on one page",
    "panorama": "Join photos taken side by side",
    "join-scans": "Join parts of a large page",
    "csv-report": "List the photos in a spreadsheet file",
}


def category(step):
    name = step.group.partition(":")[0]
    return CATEGORIES.get(name, name)


class StepRow(QAbstractButton):
    """One step: its icon, its name and what it does."""

    def __init__(self, step):
        super().__init__()
        self.kind, self.label, self.about = step.kind, step.label, ABOUT.get(step.kind, "")
        self.sign = step_icon(Step(step.kind))
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{self.label}, {self.about}")

    def sizeHint(self):
        return QSize(280, 46)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inside = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QPen(colour("accent"), 2) if self.hasFocus() else Qt.PenStyle.NoPen)
        painter.setBrush(colour("sel") if self.underMouse() or self.hasFocus() else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(inside, 8, 8)
        draw_icon(painter, self.sign, QRect(10, 14, 18, 18), colour("text2").name())
        wide = self.width() - 40 - 8
        for text, size, name, top in ((self.label, 13, "text", 5), (self.about, 12, "text2", 23)):
            font = QFont(self.font())
            font.setPixelSize(size)
            font.setWeight(QFont.Weight.Medium if size == 13 else QFont.Weight.Normal)
            painter.setFont(font)
            painter.setPen(colour(name))
            shown = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, wide)
            painter.drawText(QRect(40, top, wide, 18), Qt.AlignmentFlag.AlignVCenter, shown)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)


class Picker(QFrame):
    chosen = Signal(str)

    def __init__(self, parent, title):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("picker")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAccessibleName(title)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 16, 12, 12)
        box.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText(f"Search {len(STEPS)} steps")
        self.search.setAccessibleName("Search steps")
        self.search.textChanged.connect(self._fill)
        self.search.returnPressed.connect(self._first)
        box.addWidget(tone(QLabel(title), "head"))
        box.addWidget(self.search)
        across = QHBoxLayout()
        across.setSpacing(8)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.categories = {}
        for name in ("Common", *dict.fromkeys(category(s) for s in STEPS.values())):
            button = QPushButton(name, objectName="category")
            button.setCheckable(True)
            button.setFixedWidth(120)
            button.clicked.connect(lambda _=False, name=name: self.show_category(name))
            left.addWidget(button)
            self.categories[name] = button
        left.addStretch()
        across.addLayout(left)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        across.addWidget(self.area, 1)
        box.addLayout(across, 1)
        self.category = "Common"
        self._fill("")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(colour("line"))
        painter.setBrush(colour("card"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

    def show_category(self, name):
        self.category = name
        if self.search.text():
            self.search.clear()  # this fills the list too
        else:
            self._fill("")

    def _found(self, words):
        """The steps to list, as (heading, steps). A search looks in every category."""
        if not words:
            if self.category == "Common":
                return [("", [STEPS[kind] for kind in COMMON])]
            groups = {}
            for step in STEPS.values():
                if category(step) == self.category:
                    groups.setdefault(HEADINGS.get(step.group.partition(": ")[2], ""), []).append(step)
            return list(groups.items())
        found = []
        for step in STEPS.values():
            about = f"{step.label} {step.group} {ABOUT.get(step.kind, '')} " + " ".join(f.label for f in step.fields)
            if all(word in about.casefold() for word in words):
                found.append(step)
        # Steps with the words in their own name come first, then steps with a setting that matches.
        found.sort(key=lambda s: not all(w in s.label.casefold() for w in words))
        return [("", found)] if found else []

    def _fill(self, text):
        words, inside, self.buttons = text.casefold().split(), QWidget(), []
        inside.setObjectName("pickerList")
        column = QVBoxLayout(inside)
        column.setContentsMargins(0, 0, 8, 0)
        column.setSpacing(0)
        found = self._found(words)
        for heading, steps in found:
            if heading:
                label = tone(QLabel(heading), "muted")
                label.setContentsMargins(10, 10, 0, 4)
                column.addWidget(label)
            for step in steps:
                button = StepRow(step)
                button.clicked.connect(lambda _=False, kind=step.kind: self._choose(kind))
                column.addWidget(button)
                self.buttons.append(button)
        if not found:
            none = tone(QLabel(f"No step matches “{text}”"), "text2")
            none.setTextFormat(Qt.TextFormat.PlainText)
            none.setWordWrap(True)
            none.setContentsMargins(10, 12, 8, 12)
            column.addWidget(none)
        column.addStretch()
        self.area.setWidget(inside)
        for name, button in self.categories.items():
            button.setChecked(not words and name == self.category)

    def _first(self):
        if self.buttons:
            self._choose(self.buttons[0].kind)

    def _choose(self, kind):
        self.close()
        self.chosen.emit(kind)

    def keyPressEvent(self, event):
        """The arrow keys go from the search field through the steps, and back."""
        way = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1}.get(event.key())
        if way and self.buttons:
            now = next((n for n, b in enumerate(self.buttons) if b.hasFocus()), -1)
            if now + way < 0:
                self.search.setFocus()
            else:
                button = self.buttons[min(now + way, len(self.buttons) - 1)]
                button.setFocus()
                self.area.ensureWidgetVisible(button)
        else:
            super().keyPressEvent(event)

    def open_at(self, window, top_left):
        """Open at a point, but inside the window."""
        self.resize(500, min(520, window.height() - 24))
        low = window.mapToGlobal(QPoint(0, window.height() - self.height() - 12)).y()
        self.move(top_left.x(), max(window.mapToGlobal(QPoint(0, 0)).y(), min(top_left.y(), low)))
        self.show()
        self.search.setFocus()
