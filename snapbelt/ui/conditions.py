"""The settings of a Filter: a row of lists for each condition, or one typed expression."""

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget

from ..engine.conditions import DETAILS, build, mistake, parse
from .form import Choice
from .theme import icon, tone


def choice(name, items, value, picked):
    """A list. items are (value, words) pairs."""
    box = Choice()
    for key, text in items:
        box.addItem(text, key)
    box.setCurrentIndex(max(0, box.findData(value)))
    box.setAccessibleName(name)
    box.setMinimumContentsLength(4)
    box.setSizeAdjustPolicy(Choice.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.activated.connect(lambda: picked(box.currentData()))
    return box


class Conditions(QWidget):
    """edit is the field for a typed expression, and typed is the widget it is in. Its text is always the condition."""

    changed = Signal(str)

    def __init__(self, edit, typed):
        super().__init__()
        self.main, self.typed = edit, typed
        found = parse(edit.text())
        self.typing = found is None
        self.how, self.rows = found or ("and", [])
        self.join = choice("All or any", (("and", "all are true"), ("or", "any is true")), self.how, self._join)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.place = QVBoxLayout()
        self.place.setSpacing(6)
        column.addLayout(self.place)
        column.addWidget(typed)
        self.add_button = tone(QPushButton("Add Condition"), "quiet", "kind")
        self.add_button.setIcon(icon("plus", "text2"))
        self.add_button.clicked.connect(self._add)
        column.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignLeft)
        foot = QHBoxLayout()
        foot.setSpacing(4)
        self.count = tone(QLabel(), "muted")
        self.switch = tone(QPushButton(), "quiet", "kind")
        self.switch.clicked.connect(self._switch)
        foot.addWidget(self.count, 1)
        foot.addWidget(self.switch)
        column.addLayout(foot)
        edit.textChanged.connect(self._show_switch)
        self.fill()

    def fill(self):
        """Make the rows again."""
        while self.place.count():
            old = self.place.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.values = []
        if not self.typing:
            for number, row in enumerate(self.rows):
                self.place.addWidget(self._row(number, *row))
        self.join.setVisible(not self.typing)
        self.add_button.setVisible(not self.typing)
        self.typed.setVisible(self.typing)
        self._show_switch()

    def _show_switch(self):
        self.switch.setText("Use lists" if self.typing else "Type it instead")
        possible = not self.typing or parse(self.main.text()) is not None
        self.switch.setEnabled(possible)
        self.switch.setToolTip("" if possible else "The lists cannot show this condition")

    def _row(self, number, key, op, value):
        detail = DETAILS[key]
        frame = QFrame(objectName="condition")
        column = QVBoxLayout(frame)
        column.setContentsMargins(8, 8, 8, 8)
        column.setSpacing(6)
        first, second = QHBoxLayout(), QHBoxLayout()
        for line in (first, second):
            line.setSpacing(6)
            column.addLayout(line)
        names = [(d.key, d.label) for d in DETAILS.values()]
        first.addWidget(choice("Detail", names, key, lambda new: self._detail(number, new)), 1)
        if len(self.rows) > 1:
            bin_ = QToolButton()
            bin_.setIcon(icon("close", "text2"))
            bin_.setIconSize(QSize(16, 16))
            bin_.setFixedSize(28, 28)
            bin_.setToolTip("Remove this condition")
            bin_.setAccessibleName(f"Remove the condition for {detail.label}")
            bin_.clicked.connect(lambda: self._remove(number))
            first.addWidget(bin_)
        says = {"number": "is ", "date": "is "}.get(detail.kind, "")
        ops = choice("Comparison", [(o, says + o) for o in detail.ops], op, lambda new: self._change(number, 1, new))
        ops.setMinimumWidth(ops.need())
        second.addWidget(ops)
        if detail.kind == "shape":
            shapes = [(s, s.capitalize()) for s in ("landscape", "portrait", "square")]
            field = choice("Value", shapes, value, lambda new: self._change(number, 2, new))
        else:
            field = QLineEdit(value)
            field.setPlaceholderText(detail.example)
            field.setAccessibleName(f"{detail.label}, value")
            field.setCursorPosition(0)
            field.textEdited.connect(lambda text: self._change(number, 2, text))
            field.setMinimumWidth(40)
        second.addWidget(field, 1)
        self.values.append(field)
        self._show_mistake(number)
        return frame

    def _show_mistake(self, number):
        field = self.values[number]
        if isinstance(field, QLineEdit):
            tone(field, "true" if mistake(build("and", [self.rows[number]])) else "false", "wrong")

    def _tell(self):
        text = build(self.how, self.rows)
        self.main.setText(text)
        self.changed.emit(text)

    def _join(self, how):
        self.how = how
        self._tell()

    def _change(self, number, part, value):
        row = list(self.rows[number])
        row[part] = value
        self.rows[number] = tuple(row)
        self._show_mistake(number)
        self._tell()

    def _detail(self, number, key):
        if key != self.rows[number][0]:
            self.rows[number] = key, DETAILS[key].ops[0], DETAILS[key].start
            self.fill()
            self._tell()

    def _add(self):
        used = {key for key, *_ in self.rows}
        key = next((k for k, d in DETAILS.items() if k not in used and d.start), "width")
        self.rows.append((key, DETAILS[key].ops[0], DETAILS[key].start))
        self.fill()
        self._tell()

    def _remove(self, number):
        del self.rows[number]
        self.fill()
        self._tell()

    def _switch(self):
        self.typing = not self.typing
        if not self.typing:
            self.how, self.rows = parse(self.main.text())
            self.join.setCurrentIndex(self.join.findData(self.how))
        self.fill()
        (self.main if self.typing else self.values[0]).setFocus()
