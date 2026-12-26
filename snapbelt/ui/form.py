"""The settings of one step. Every control is made from the step's own list of fields."""

import math
import threading
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..engine import fonts
from ..engine.errors import SnapBeltError
from ..engine.expressions import NAMES
from ..engine.files import OPENS
from ..engine.settings import parse_colour
from .curve import CurveEditor
from .theme import colour, draw_icon, icon, tone

CONDITIONS = (
    ("Landscape", "width > height"),
    ("Portrait", "height > width"),
    ("Square", "width == height"),
    ("Wider than 1920 px", "width > 1920"),
    ("Larger than 5 MB", "filesize > 5000000"),
    ("ISO 1600 or higher", "exif.iso >= 1600"),
)
BESIDE = 132  # the room next to a label in the narrowest chain. A longer list goes under its label
TAGS = ("name", "index", "count", "folder", "date", "width", "height", "exif.camera")


class Wheel:
    """Scrolling the chain must not change a setting that happens to be under the pointer."""

    def wheelEvent(self, event):
        event.ignore()


class FileEdit(QLineEdit):
    """The path of a file. A click asks for the file while there is no path, and edits the path after that."""

    wanted = Signal()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        inside = self.rect().contains(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and inside and not self.text():
            self.wanted.emit()


class Choice(Wheel, QComboBox):
    def need(self):
        """The width that shows the longest choice in full."""
        self.ensurePolished()
        return (
            max((self.fontMetrics().horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0) + 40
        )

    def showPopup(self):
        self.view().setMinimumWidth(self.need())
        super().showPopup()

    def paintEvent(self, event):
        painter = QStylePainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        whole, room = option.currentText, self.width() - 36
        option.currentText = self.fontMetrics().elidedText(whole, Qt.TextElideMode.ElideRight, room)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
        painter.end()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_icon(painter, "down", self.rect().adjusted(self.width() - 22, 6, -6, -6), colour("text2").name())


class FontChoice(Choice):
    """The fonts on this computer. The list is filled when it is first opened."""

    BUILT_IN = "Built-in font"

    def __init__(self, value):
        super().__init__()
        self.filled = False
        self.addItem(value or self.BUILT_IN, value)
        # Finding the fonts can take a moment, so it starts before the list is opened.
        threading.Thread(target=fonts.families, daemon=True).start()

    def fill(self):
        if self.filled:
            return
        self.filled, now = True, self.currentData()
        self.clear()
        self.addItem(self.BUILT_IN, "")
        for family in fonts.families():
            self.addItem(family, family)
        if self.findData(now) < 0:
            self.addItem(now, now)
        self.setCurrentIndex(self.findData(now))

    def showPopup(self):
        self.fill()
        super().showPopup()

    def keyPressEvent(self, event):
        self.fill()
        super().keyPressEvent(event)


class Lines(QPlainTextEdit):
    """A small field for more than one line of text."""

    def __init__(self, text):
        super().__init__(text)
        self.setFixedHeight(58)
        self.setTabChangesFocus(True)

    def text(self):
        return self.toPlainText()

    def insert(self, text):
        self.insertPlainText(text)


class Tick(QCheckBox):
    """A tick box whose outline can be seen on light and dark."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRect(1, (self.height() - 16) // 2, 16, 16)
        on = self.isChecked()
        painter.setPen(colour("accent" if on or self.hasFocus() else "muted"))
        painter.setBrush(colour("accent" if on else "card"))
        painter.drawRoundedRect(box, 4, 4)
        if on:
            draw_icon(painter, "ok", box, colour("on").name())
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(colour("accent"), 1.5))
            painter.drawRoundedRect(box.adjusted(-1, -1, 1, 1), 5, 5)
        painter.setPen(colour("text"))
        painter.drawText(self.rect().adjusted(26, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.text())


class Slider(Wheel, QSlider):
    pass


class Swatch(QPushButton):
    """Shows a colour and opens the system's colour picker."""

    picked = Signal(str)

    def __init__(self, value):
        super().__init__()
        self.value = value
        self.clicked.connect(self._choose)

    def _choose(self):
        try:
            now = QColor(*parse_colour(self.value))
        except SnapBeltError:
            now = QColor("white")
        new = QColorDialog.getColor(now, self, "Choose a Colour", QColorDialog.ColorDialogOption.ShowAlphaChannel)
        if new.isValid():
            self.picked.emit(new.name() if new.alpha() == 255 else f"{new.name()}{new.alpha():02x}")

    def paintEvent(self, event):
        super().paintEvent(event)
        try:
            shade = QColor(*parse_colour(self.value))
        except SnapBeltError:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = self.rect().adjusted(8, 7, -8, -7)
        painter.setPen(colour("edge"))
        painter.setBrush(shade)
        painter.drawRoundedRect(box, 4, 4)
        if shade.alpha() == 0:
            painter.setPen(colour("text2"))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "Transparent")


def to_value(text):
    """What was typed, as a number where it is one."""
    try:
        number = float(text)
    except ValueError:
        return text.strip()
    if not math.isfinite(number):
        return text.strip()
    return int(number) if number == int(number) and "." not in text else number


def marked(step):
    """Whether the form shows a mistake beside one of this step's settings."""
    settings = step.full_settings() if step.type else {}
    for field in step.type.fields if step.type else ():
        try:
            if field.used(settings):
                field.check(settings[field.key])
        except SnapBeltError:
            return True
    return False


class Form(QWidget):
    changed = Signal(str, object)

    def __init__(self, step, opened=None):
        """opened has the kinds of step whose lesser settings show. The form changes it."""
        super().__init__()
        self.opened = set() if opened is None else opened
        self.step, self.rows, self.place, self.conditions = step, {}, None, None
        grid = QGridLayout(self)
        grid.setContentsMargins(12, 4, 12, 12)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        grid.setColumnMinimumWidth(0, 92)
        grid.setColumnStretch(1, 1)
        if step.type.about:
            about = tone(QLabel(step.type.about), "muted")
            about.setWordWrap(True)
            grid.addWidget(about, 0, 0, 1, 2)
        more = step.type.more
        fields = sorted(step.type.fields, key=lambda f: f.key in more)  # the lesser settings are last
        self.more_button = None
        settings = step.full_settings()
        if any(f.key in more and settings[f.key] != f.default for f in fields):
            self.opened.add(step.kind)  # so a setting that does something can be seen
        for row, field in enumerate(fields, 1):
            if field.key in more and not self.more_button:
                self.more_button = tone(QPushButton(), "quiet", "kind")
                self.more_button.clicked.connect(self._flip_more)
                grid.addWidget(self.more_button, row * 4 - 1, 0, 1, 2, Qt.AlignmentFlag.AlignLeft)
            label = tone(QLabel(field.label), "text2")
            label.setWordWrap(True)
            label.setFixedWidth(92)
            control = self._control(field)
            name = self.control(control)
            name.setAccessibleName(field.label)
            label.setBuddy(name)
            problem = tone(QLabel(), "bad")
            problem.setWordWrap(True)
            for widget in (label, control):
                widget.setToolTip(field.help)
            if isinstance(control, Choice) and field.kind == "choice" and control.need() > BESIDE:
                label.setMinimumWidth(0)
                label.setMaximumWidth(16777215)
                grid.addWidget(label, row * 4, 0, 1, 2)
                grid.addWidget(control, row * 4 + 1, 0, 1, 2)
            elif field.kind == "condition":
                self.conditions = control
                grid.addWidget(label, row * 4, 0)
                grid.addWidget(control.join, row * 4, 1)
                grid.addWidget(control, row * 4 + 1, 0, 1, 2)
            else:
                grid.addWidget(label, row * 4, 0)
                grid.addWidget(control, row * 4, 1)
            grid.addWidget(problem, row * 4 + 2, 0, 1, 2)
            if field.key == "folder":
                self.place = self._place(field, name)
                grid.addWidget(self.place, row * 4 + 3, 0, 1, 2)
            self.rows[field.key] = field, label, control, problem
        self.refresh()

    @staticmethod
    def control(widget):
        """The part of a control that takes the keyboard."""
        return getattr(widget, "main", widget)

    def _flip_more(self):
        self.opened ^= {self.step.kind}
        self.refresh()

    def refresh(self):
        """Show the fields that count now, and what is wrong with them."""
        settings, kind = self.step.full_settings(), self.step.kind
        if self.more_button:
            for key in self.step.type.more:
                try:
                    self.rows[key][0].check(settings[key])
                except SnapBeltError:
                    if self.rows[key][0].used(settings):
                        self.opened.add(kind)  # a mistake is never hidden
            is_open = kind in self.opened
            self.more_button.setText("Fewer Settings" if is_open else "More Settings")
            self.more_button.setIcon(icon("up" if is_open else "down", "text2"))
        for field, label, control, problem in self.rows.values():
            used, wrong = field.used(settings), ""
            if used:
                try:
                    field.check(settings[field.key])
                except SnapBeltError as error:
                    wrong = str(error)
            used = used and (field.key not in self.step.type.more or kind in self.opened)
            label.setVisible(used)
            control.setVisible(used)
            problem.setText(wrong)
            problem.setVisible(bool(wrong))
            tone(self.control(control), "true" if wrong else "false", "wrong")
            if field.key == "folder":
                self.place.setVisible(used)

    def _place(self, field, edit):
        """Under the Folder field: a button that opens the system's folder dialog, and where the files go."""
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 4)
        column.setSpacing(6)
        row = QHBoxLayout()
        row.setContentsMargins(100, 0, 0, 0)  # below the field
        self.folder_button = QPushButton("Choose Folder…")

        def choose():
            now = Path(edit.text()).expanduser()
            start = str(now) if now.is_absolute() else ""
            path = QFileDialog.getExistingDirectory(self, "Choose Folder", start)
            if path:
                path = str(Path(path)).replace("{", "{{").replace("}", "}}")  # not a {tag}
                edit.setText(path)
                self._set(field, path)

        self.folder_button.clicked.connect(choose)
        row.addWidget(self.folder_button)
        row.addStretch()
        column.addLayout(row)
        self.place_words = tone(QLabel(), "muted")
        self.place_words.setTextFormat(Qt.TextFormat.PlainText)
        self.place_words.setWordWrap(True)
        column.addWidget(self.place_words)
        return box

    def show_matches(self, words):
        """Say how many photos a Filter keeps. With None the words stay, because they are being counted."""
        if self.conditions and words is not None:
            self.conditions.count.setText(words)

    def show_where(self, words):
        """Say where the files go. With None the words stay, because the new place is still being worked out."""
        if self.place and words is not None:
            # An invisible space after each separator lets a long path go on to the next line.
            self.place_words.setText(words.replace("\\", "\\\u200b").replace("/", "/\u200b"))
            self.place_words.setAccessibleName(words)
            self.place_words.setToolTip(words)

    def _set(self, field, value):
        self.changed.emit(field.key, value)
        self.refresh()

    def _control(self, field):
        value = self.step.full_settings()[field.key]
        if field.kind == "choice":
            box = Choice()
            for key, text in field.choices:
                box.addItem(text, key)
            box.setCurrentIndex(box.findData(value))
            box.setMinimumContentsLength(4)
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.activated.connect(lambda: self._set(field, box.currentData()))
            return box
        if field.kind == "font":
            box = FontChoice(value)
            box.setMinimumContentsLength(4)
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.activated.connect(lambda: self._set(field, box.currentData()))
            return box
        if field.kind == "curve":
            editor = CurveEditor(value)
            editor.changed.connect(lambda new: self._set(field, new))
            return editor
        if field.kind == "lines":
            edit = Lines(str(value))
            edit.textChanged.connect(lambda: self._set(field, edit.text()))
            return self._with_menu(field, edit)
        if field.kind == "switch":
            box = Tick("On" if value else "Off")
            box.setChecked(value is True)

            def flip(on):
                box.setText("On" if on else "Off")
                self._set(field, on)

            box.toggled.connect(flip)
            return box
        if field.kind == "colour":
            swatch = Swatch(value)

            def pick(new):
                swatch.value = new
                swatch.update()
                self._set(field, new)

            swatch.picked.connect(pick)
            return swatch
        edit = (FileEdit if field.kind == "file" else QLineEdit)("" if value is None else str(value))
        edit.setPlaceholderText(self._hint(field))
        read = to_value if field.kind == "number" else lambda text: text if field.kind == "text" else text.strip()
        edit.textEdited.connect(lambda text: self._set(field, read(text)))
        edit.textChanged.connect(lambda: None if edit.hasFocus() else edit.setCursorPosition(0))
        edit.setCursorPosition(0)
        if field.kind == "number" and None not in (field.low, field.high) and field.high - field.low <= 1000:
            return self._with_slider(field, edit)
        if field.kind == "file":
            return self._with_button(field, edit)
        if field.kind == "condition":
            from .conditions import Conditions  # it uses this module too

            rows = Conditions(edit, self._with_menu(field, edit))
            rows.changed.connect(lambda text: self._set(field, text))
            return rows
        if field.kind == "text":
            return self._with_menu(field, edit)
        return edit

    def _hint(self, field):
        if field.kind == "length" and field.optional:
            return "Automatic"
        if field.kind == "number" and field.optional:
            return "All" if field.key == "rows" else "No limit"
        if field.kind == "file":
            return "None" if field.optional else "Choose a file"
        if field.key == "folder":
            return "The same folder" if self.step.kind == "move-original" else "SnapBelt"
        return ""

    def _with_button(self, field, edit):
        """A button that opens the system's file dialog. A click in the empty field opens it too."""
        box, row = self._row()
        button = QToolButton()
        button.setIcon(icon("dots", "text2"))
        button.setFixedSize(28, 28)
        button.setToolTip("Choose a file")
        button.setAccessibleName(f"Choose a file for {field.label}")

        def choose():
            endings = " ".join(f"*{e}" for e in sorted(OPENS))
            kinds = "Colour profiles (*.icc *.icm)" if field.files == "profiles" else f"Images ({endings})"
            start = str(Path(edit.text()).parent) if edit.text() else ""
            path, _ = QFileDialog.getOpenFileName(self, f"Choose {field.label}", start, kinds)
            if path:
                edit.setText(path)
                self._set(field, path)

        button.clicked.connect(choose)
        edit.wanted.connect(choose)
        row.addWidget(edit, 1)
        row.addWidget(button)
        box.main = edit
        return box

    def _with_slider(self, field, edit):
        box, row = self._row()
        slider = Slider(Qt.Orientation.Horizontal)
        fine = 20 if field.high - field.low <= 12 else 1  # small ranges move in steps of 0.05
        slider.setRange(round(field.low * fine), round(field.high * fine))
        slider.setAccessibleName(field.label)

        def follow():
            try:
                number = float(edit.text())
            except ValueError:
                return
            slider.blockSignals(True)
            slider.setValue(round(max(field.low, min(field.high, number)) * fine))
            slider.blockSignals(False)

        def slide(number):
            if fine > 1:
                number = to_value(f"{number / fine:g}")
            edit.setText(str(number))
            self._set(field, number)

        follow()
        slider.valueChanged.connect(slide)
        edit.textEdited.connect(follow)
        edit.setFixedWidth(52)
        edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        row.addWidget(slider, 1)
        row.addWidget(edit)
        box.main = edit
        return box

    def _with_menu(self, field, edit):
        """A button that fills in name tags or ready-made conditions."""
        box, row = self._row()
        button = QToolButton()
        tags = field.kind != "condition"
        button.setIcon(icon("tag" if tags else "down", "text2"))
        button.setIconSize(QSize(16, 16))
        button.setFixedSize(28, 28)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        words = "Insert a detail of the photo" if tags else "Ready-made conditions"
        button.setToolTip(words)
        button.setAccessibleName(words)
        menu = QMenu(button)

        def put(text):
            if tags:
                edit.insert(text)
            else:
                edit.setText(text)
            self._set(field, edit.text())

        extra = self.step.type.names if field.key == "name" else ()
        items = (
            CONDITIONS if field.kind == "condition" else [(NAMES[t].split(",")[0], f"{{{t}}}") for t in (*TAGS, *extra)]
        )
        for label, text in items:
            menu.addAction(label, lambda text=text: put(text))
        button.setMenu(menu)
        row.addWidget(edit, 1)
        row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
        box.main = edit
        return box

    @staticmethod
    def _row():
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        return box, row
