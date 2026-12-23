"""The curve editor: drag a point, click to add one, drag it away or press Delete to remove it."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..engine.curves import STRAIGHT, curve_table, parse_curve
from ..engine.errors import SnapBeltError
from .theme import colour

EDGE = 8


class CurveEditor(QWidget):
    changed = Signal(object)

    def __init__(self, value):
        super().__init__()
        try:
            self.points = parse_curve(value)
        except SnapBeltError:
            self.points = list(STRAIGHT)
        self.at, self.held = 0, False
        self.setFixedHeight(176)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip(
            "Click to add a point and drag it. Drag it off the square, or press Delete, to remove it. "
            "With the keyboard, Page Up and Page Down choose a point, the arrow keys move it, and Insert adds one."
        )
        self._tell()

    def _tell(self):
        x, y = self.points[self.at]
        self.setAccessibleDescription(f"Point {self.at + 1} of {len(self.points)}: from {x:.0f} to {y:.0f}")

    def _box(self):
        return QRectF(self.rect()).adjusted(EDGE, EDGE, -EDGE, -EDGE)

    def _place(self, point):
        box = self._box()
        return QPointF(box.left() + point[0] / 255 * box.width(), box.bottom() - point[1] / 255 * box.height())

    def _value(self, place):
        box = self._box()
        return (place.x() - box.left()) / box.width() * 255, (box.bottom() - place.y()) / box.height() * 255

    def _change(self):
        self._tell()
        self.update()
        self.changed.emit([[round(x), round(y)] for x, y in self.points])

    def _put(self, x, y):
        """Move the chosen point, but not past the ones beside it."""
        low = self.points[self.at - 1][0] + 1 if self.at else 0
        high = self.points[self.at + 1][0] - 1 if self.at + 1 < len(self.points) else 255
        self.points[self.at] = max(low, min(high, round(x))), max(0, min(255, round(y)))
        self._change()

    def _add(self, x, y):
        x = round(x)
        if len(self.points) < 16 and 0 <= x <= 255 and all(x != round(p[0]) for p in self.points):
            self.points = sorted([*self.points, (x, max(0, min(255, round(y))))])
            self.at = next(i for i, p in enumerate(self.points) if p[0] == x)
            self._change()
            return True
        return False

    def _remove(self):
        if len(self.points) > 2:
            del self.points[self.at]
            self.at = min(self.at, len(self.points) - 1)
            self._change()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = self._box()
        painter.setPen(QPen(colour("accent" if self.hasFocus() else "line"), 1.5 if self.hasFocus() else 1))
        painter.setBrush(colour("card"))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QPen(colour("line"), 1))
        for part in (0.25, 0.5, 0.75):
            painter.drawLine(
                QPointF(box.left() + box.width() * part, box.top()),
                QPointF(box.left() + box.width() * part, box.bottom()),
            )
            painter.drawLine(
                QPointF(box.left(), box.top() + box.height() * part),
                QPointF(box.right(), box.top() + box.height() * part),
            )
        painter.setPen(QPen(colour("grip"), 1, Qt.PenStyle.DashLine))
        painter.drawLine(box.bottomLeft(), box.topRight())
        line = QPainterPath()
        for x, y in enumerate(curve_table(self.points)):
            place = self._place((x, max(0, min(255, y))))
            line.lineTo(place) if x else line.moveTo(place)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(colour("text"), 1.5))
        painter.drawPath(line)
        painter.setPen(QPen(colour("accent"), 2))
        for number, point in enumerate(self.points):
            painter.setBrush(colour("accent" if number == self.at else "card"))
            painter.drawEllipse(self._place(point), 4.5, 4.5)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        near = [(self._place(p) - event.position()).manhattanLength() for p in self.points]
        if min(near) <= 14:
            self.at = near.index(min(near))
            self._tell()
            self.update()
            self.held = True
        else:
            self.held = self._add(*self._value(event.position()))

    def mouseMoveEvent(self, event):
        if not self.held:
            return
        inside = QRectF(self.rect()).adjusted(-24, -24, 24, 24).contains(event.position())
        if not inside and 0 < self.at < len(self.points) - 1:
            self.held = False
            self._remove()
        else:
            self._put(*self._value(event.position()))

    def mouseReleaseEvent(self, event):
        self.held = False

    def keyPressEvent(self, event):
        key, by = event.key(), 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
        x, y = self.points[self.at]
        moves = {
            Qt.Key.Key_Left: (-by, 0), Qt.Key.Key_Right: (by, 0), Qt.Key.Key_Up: (0, by), Qt.Key.Key_Down: (0, -by),
        }  # fmt: skip
        if key in moves:
            self._put(x + moves[key][0], y + moves[key][1])
        elif key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self.at = (self.at + (1 if key == Qt.Key.Key_PageDown else -1)) % len(self.points)
            self._tell()
            self.update()
        elif key == Qt.Key.Key_Insert:
            after = min(self.at, len(self.points) - 2)
            middle = (self.points[after][0] + self.points[after + 1][0]) / 2
            self._add(middle, curve_table(self.points)[round(middle)])
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._remove()
        else:
            super().keyPressEvent(event)
