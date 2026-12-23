"""The list of steps that opens from Add Step, with a search field."""

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..steps import STEPS
from .theme import colour, tone


class Picker(QFrame):
    chosen = Signal(str)

    def __init__(self, parent, title):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("picker")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAccessibleName(title)
        box = QVBoxLayout(self)
        box.setContentsMargins(8, 16, 8, 8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setAccessibleName("Search steps")
        self.search.textChanged.connect(self._fill)
        self.search.returnPressed.connect(self._first)
        top = QVBoxLayout()
        top.setContentsMargins(8, 0, 8, 0)
        top.setSpacing(8)
        top.addWidget(tone(QLabel(title), "head"))
        top.addWidget(self.search)
        box.addLayout(top)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        box.addWidget(self.area)
        self._fill("")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(colour("line"))
        painter.setBrush(colour("card"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

    def _fill(self, text):
        words, inside, self.buttons = text.casefold().split(), QWidget(), []
        inside.setObjectName("pickerList")
        grid = QGridLayout(inside)
        grid.setContentsMargins(0, 0, 8, 0)
        grid.setVerticalSpacing(2)
        row, groups = 0, {}
        # Steps with the words in their own name come first, then steps with a setting that matches.
        for step in sorted(STEPS.values(), key=lambda s: not all(w in s.label.casefold() for w in words)):
            about = f"{step.label} {step.group} " + " ".join(f.label for f in step.fields)
            if all(word in about.casefold() for word in words):
                groups.setdefault(step.group, []).append(step)
        for group, steps in groups.items():
            label = tone(QLabel(group), "muted")
            label.setContentsMargins(8, 8, 0, 2)
            grid.addWidget(label, row, 0, 1, 2)
            for number, step in enumerate(steps):
                button = QPushButton(step.label)
                button.clicked.connect(lambda _=False, kind=step.kind: self._choose(kind))
                button.kind = step.kind
                grid.addWidget(button, row + 1 + number // 2, number % 2)
                self.buttons.append(button)
            row += 1 + (len(steps) + 1) // 2
        if not groups:
            none = tone(QLabel(f"No step matches “{text}”"), "text2")
            none.setTextFormat(Qt.TextFormat.PlainText)
            none.setContentsMargins(8, 16, 8, 16)
            grid.addWidget(none, 0, 0, 1, 2)
        grid.setRowStretch(row + 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.area.setWidget(inside)

    def _first(self):
        if self.buttons:
            self._choose(self.buttons[0].kind)

    def _choose(self, kind):
        self.close()
        self.chosen.emit(kind)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.focusNextPrevChild(event.key() == Qt.Key.Key_Down)
        else:
            super().keyPressEvent(event)

    def open_at(self, window, top_left):
        """Open at a point, but inside the window."""
        size = self.area.widget().sizeHint()
        self.resize(480, min(size.height() + 116, 640, window.height() - 24))
        low = window.mapToGlobal(QPoint(0, window.height() - self.height() - 12)).y()
        self.move(top_left.x(), max(window.mapToGlobal(QPoint(0, 0)).y(), min(top_left.y(), low)))
        self.show()
        self.search.setFocus()
