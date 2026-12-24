"""The photo views: one large photo with before and after, the strip below it, and all results."""

from dataclasses import dataclass

from PySide6.QtCore import QAbstractTableModel, QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QListView,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QTableView,
    QWidget,
)

from .chain_panel import draw_image, draw_problem, draw_thumb
from .theme import colour, draw_icon

SOURCE, CELL = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1


@dataclass
class Cell:
    """One place in the table of results."""

    title: str = ""
    detail: str = ""
    problem: str = ""  # it cannot be done
    stopped: str = ""  # a Filter stopped it
    image: object = None
    at: tuple = (None, None)  # the step to show when it is selected


class Photos(QAbstractTableModel):
    """The photos, and one column for each file the chain saves from them."""

    def __init__(self, parent, cell):
        super().__init__(parent)
        self.sources, self.columns, self.order, self.cell = [], ["Photo"], [], cell

    def show(self, sources, columns, first=()):
        """first: indexes to list at the top, for photos that failed. Returns True if the rows changed."""
        columns, order = ["Photo", *columns], sorted(range(len(sources)), key=lambda i: i not in first)
        if sources is self.sources and order == self.order and len(columns) == len(self.columns):
            # Only words or pictures changed, so the lists keep their place.
            self.columns = columns
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(columns) - 1)
            self.redraw()
            return False
        self.beginResetModel()
        self.sources, self.columns, self.order = sources, columns, order
        self.endResetModel()
        return True

    def rowCount(self, parent=None):
        return 0 if parent and parent.isValid() else len(self.sources)

    def columnCount(self, parent=None):
        return 0 if parent and parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.columns[section]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        number = self.order[index.row()]
        if role == SOURCE:
            return number
        if role == CELL:
            return self.cell(number, index.column())
        if role in (Qt.ItemDataRole.AccessibleTextRole, Qt.ItemDataRole.ToolTipRole):
            if index.column() == 0 and role == Qt.ItemDataRole.ToolTipRole:
                return str(self.sources[number].path)
            cell = self.cell(number, index.column(), draw=False)
            return ", ".join(t for t in (cell.title, cell.problem or cell.stopped or cell.detail) if t)
        return None

    def redraw(self):
        if self.sources:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.sources) - 1, len(self.columns) - 1))


class StripPainter(QStyledItemDelegate):
    def paint(self, painter, option, index):
        cell = index.data(CELL)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = option.rect.adjusted(6, 6, -6, -6)
        if cell.image and not cell.problem:
            box = draw_thumb(painter, cell.image, box)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour("raise"))
            painter.drawRoundedRect(box, 4, 4)
            if cell.problem:
                sign = QRect(0, 0, 16, 16)
                sign.moveCenter(box.center())
                draw_icon(painter, "warn", sign, colour("bad").name())
        if option.state & QStyle.StateFlag.State_Selected:
            painter.setPen(QPen(colour("accent"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(-4, -4, 4, 4), 6, 6)

    def sizeHint(self, option, index):
        return QSize(112, 84) if self.parent().height() > 90 else QSize(84, 66)


class Strip(QListView):
    def __init__(self, model):
        super().__init__()
        self.setObjectName("strip")
        self.setAccessibleName("Photos")
        self.setModel(model)
        self.setItemDelegate(StripPainter(self))
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(False)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setMouseTracking(True)
        self.setViewportMargins(10, 0, 10, 0)  # so the outline of the first photo is clear of the edge

    def wheelEvent(self, event):
        """A normal mouse wheel moves the strip sideways."""
        turn = event.angleDelta()
        if abs(turn.y()) > abs(turn.x()):
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - turn.y())
            event.accept()
        else:
            super().wheelEvent(event)


class ResultPainter(QStyledItemDelegate):
    def paint(self, painter, option, index):
        cell = index.data(CELL)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(colour("line"))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        box = option.rect.adjusted(4, 4, -4, -5)
        selected = option.state & QStyle.StateFlag.State_Selected
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour("sel" if selected else "raise"))
            painter.drawRoundedRect(box, 8, 8)
        inside = box.adjusted(8, 8, -8, -4)
        photo = QRect(inside.x(), inside.y(), inside.width(), inside.height() - 44)
        reason = cell.problem or cell.stopped
        font, small = QFont(option.font), QFont(option.font)
        font.setPixelSize(13)
        small.setPixelSize(12)
        painter.setFont(font)
        if reason and index.column():
            draw_problem(painter, inside, reason, "bad" if cell.problem else "muted")
            return
        if cell.image:
            size = cell.image.size().scaled(photo.size(), Qt.AspectRatioMode.KeepAspectRatio)
            draw_thumb(painter, cell.image, QRect(photo.topLeft(), size))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour("raise"))
            blank = QRect(photo.x(), photo.y(), min(photo.width(), photo.height() * 4 // 3), photo.height())
            painter.drawRoundedRect(blank, 4, 4)
            if reason:
                sign = QRect(0, 0, 16, 16)
                sign.moveCenter(blank.center())
                draw_icon(painter, "warn", sign, colour("bad").name())
        row = QRect(inside.x(), photo.bottom() + 8, inside.width(), 18)
        for text, face, name in ((cell.title, font, "text"), (cell.detail, small, "muted")):
            painter.setFont(face)
            painter.setPen(colour(name))
            shown = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, row.width())
            painter.drawText(row, Qt.AlignmentFlag.AlignVCenter, shown)
            row.translate(0, 18)


class Results(QTableView):
    opened = Signal(int, object)  # photo, step

    def __init__(self, model):
        super().__init__()
        self.setObjectName("results")
        self.setAccessibleName("All results")
        self.setModel(model)
        self.setItemDelegate(ResultPainter(self))
        self.setShowGrid(False)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        head = self.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        head.setMinimumSectionSize(184)
        head.setHighlightSections(False)
        head.setSectionsClickable(False)
        self.set_small(False)
        self.clicked.connect(self._open)
        self.activated.connect(self._open)

    def set_small(self, small):
        height = 164 if small else 208
        if self.verticalHeader().defaultSectionSize() != height:
            self.verticalHeader().setDefaultSectionSize(height)

    def _open(self, index):
        cell = index.data(CELL)
        self.opened.emit(index.data(SOURCE), cell.at)


class Stage(QWidget):
    """One large photo. Before and after share the space, with a line between them that can be moved.

    zoom is None for a photo that fits, or how large it is drawn: 1 is one pixel of the photo on one of the screen.
    """

    MOST = 8
    zoomed = Signal()  # it was changed

    def __init__(self):
        super().__init__()
        self.before = self.after = self.frame = None
        self.before_size = self.after_size = None
        self.words, self.size_words, self.message, self.bad, self.split = "", "", "", False, 0.5
        self.area = QRectF()
        self.zoom, self.middle, self.held = None, QPointF(0.5, 0.5), None  # middle: what is in the centre, from 0 to 1
        self.buttons = QWidget(self, objectName="views")
        row = QHBoxLayout(self.buttons)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(0)
        self.fit_button, self.full_button = QPushButton("Fit"), QPushButton("100 %")
        for button, zoom, tip in (
            (self.fit_button, None, "Show the whole photo"),
            (self.full_button, 1, "Show every pixel. You can also scroll on the photo to zoom."),
        ):
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.clicked.connect(lambda _=False, zoom=zoom: self.set_zoom(zoom))
            row.addWidget(button)
        self.fit_button.setAccessibleName("Fit the photo")
        self.full_button.setAccessibleName("Zoom to 100 %")
        self._show_zoom()
        self.setMinimumSize(320, 240)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)

    def show_photo(self, before=None, after=None, frame=None, sizes=(None, None)):
        """after alone is one photo, both is a comparison, and before with a frame is a crop."""
        self.before, self.after, self.frame = before, after, frame
        self.before_size, self.after_size = sizes
        self.message = ""
        self._show_zoom()
        self.update()

    def show_message(self, text, bad=False):
        self.before = self.after = self.frame = None
        self.message, self.bad = text, bad
        self._show_zoom()
        self.update()

    def show_words(self, name, size):
        self.words, self.size_words = name, size
        self.setAccessibleName(", ".join(t for t in (name, size, self.message) if t))
        self.update()

    @property
    def compares(self):
        return bool(self.before and self.after)

    def _room(self):
        return QRectF(self.rect()).adjusted(24, 24, -24, -52)

    # Zooming

    @property
    def size_now(self):
        """The real size of the photo that is shown, or None."""
        return (self.after_size if self.after else self.before_size) if self.after or self.before else None

    def _view(self):
        """The part of this widget that a zoomed photo can fill."""
        return QRectF(self.rect()).adjusted(0, 0, 0, -48)

    def _whole(self, size):
        """The zoom at which an image of this size fits. It is never drawn larger than it is."""
        room, dots = self._room(), self.devicePixelRatioF()
        return min(room.width() * dots / size.width(), room.height() * dots / size.height(), 1)

    def set_zoom(self, zoom, at=None):
        """Zoom, and keep the part of the photo at a point where it is."""
        size = self.size_now
        if not size:
            return
        least = self._whole(size)
        old, at = self._fit(size), at or self._view().center()
        spot = QPointF((at.x() - old.x()) / old.width(), (at.y() - old.y()) / old.height())
        # A small photo fits at 100 %, and is then the same as Fit.
        self.zoom = None if zoom is None or zoom <= least * 1.001 else min(zoom, self.MOST)
        if self.zoom:
            scale, view = self.zoom / self.devicePixelRatioF(), self._view().center()
            self._centre(
                spot.x() + (view.x() - at.x()) / (size.width() * scale),
                spot.y() + (view.y() - at.y()) / (size.height() * scale),
            )
        self._show_zoom()
        self.update()
        self.zoomed.emit()

    def zoom_by(self, by, at=None):
        if self.size_now:
            self.set_zoom((self.zoom or self._whole(self.size_now)) * by, at)

    def _centre(self, x, y):
        """Choose what is in the middle, without moving the photo out of view."""
        size, view, scale = self.size_now, self._view(), self.zoom / self.devicePixelRatioF()
        x_half = min(0.5, view.width() / (size.width() * scale) / 2)
        y_half = min(0.5, view.height() / (size.height() * scale) / 2)
        self.middle = QPointF(max(x_half, min(1 - x_half, x)), max(y_half, min(1 - y_half, y)))

    def pan(self, x, y):
        """Move a zoomed photo by this many points."""
        if self.zoom and self.size_now:
            size, scale = self.size_now, self.zoom / self.devicePixelRatioF()
            self._centre(self.middle.x() - x / (size.width() * scale), self.middle.y() - y / (size.height() * scale))
            self.update()

    def _show_zoom(self):
        self.buttons.setVisible(bool(self.size_now))
        self.fit_button.setChecked(self.zoom is None)
        self.full_button.setChecked(self.zoom == 1)
        self.full_button.setText(f"{round((self.zoom or 1) * 100)} %")
        self.buttons.setFixedHeight(28)
        self.buttons.adjustSize()
        self.buttons.move(16, self.height() - 40)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._show_zoom()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange:
            self._show_zoom()

    def wheelEvent(self, event):
        turn = event.angleDelta().y()
        if turn and self.size_now:
            self.zoom_by(1.0015**turn, event.position())
        event.accept()

    def event(self, event):
        pinch = event.type() == QEvent.Type.NativeGesture and event.gestureType()
        if pinch == Qt.NativeGestureType.ZoomNativeGesture:
            self.zoom_by(1 + event.value(), event.position())
            return True
        return super().event(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.set_zoom(None if self.zoom else 1, event.position())

    def _fit(self, size):
        """Where an image of this real size goes."""
        room, dots = self._room(), self.devicePixelRatioF()
        scale = (self.zoom or self._whole(size)) / dots
        box = QRectF(0, 0, size.width() * scale, size.height() * scale)
        box.moveCenter(room.center())
        if self.zoom:
            view, whole = self._view().center(), self.size_now
            box.moveCenter(
                view
                + QPointF((0.5 - self.middle.x()) * whole.width(), (0.5 - self.middle.y()) * whole.height()) * scale
            )
        return box

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), colour("stage"))
        painter.setPen(colour("text2"))
        left = 28 + self.buttons.width() if self.size_now else 24
        words = self.rect().adjusted(left, self.height() - 40, -24, -12)
        metrics = painter.fontMetrics()
        right = metrics.horizontalAdvance(self.size_words)
        painter.drawText(words, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self.size_words)
        name = metrics.elidedText(self.words, Qt.TextElideMode.ElideMiddle, max(0, words.width() - right - 24))
        painter.drawText(words, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
        if self.zoom:
            painter.setClipRect(self._view())
        if self.message:
            self._message(painter)
        elif self.compares:
            self._compare(painter)
        elif self.before and self.frame:
            self._crop(painter)
        elif self.after:
            draw_image(painter, self._fit(self.after_size), self.after)
        if self.hasFocus() and self.compares:
            painter.setPen(QPen(colour("accent"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.area.adjusted(-3, -3, 3, 3))

    def _message(self, painter):
        room = self._room().toRect()
        width = min(420, room.width())
        flags = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop
        size = painter.fontMetrics().boundingRect(QRect(0, 0, width - 24, 1000), int(flags), self.message)
        box = QRect(0, 0, size.width() + 32, size.height() + 4)
        box.moveCenter(room.center())
        draw_problem(painter, box, self.message, "bad" if self.bad else "text2")

    def _compare(self, painter):
        old, new = self._fit(self.before_size), self._fit(self.after_size)
        self.area = old.united(new)
        if self.zoom:
            self.area = self.area.intersected(self._view())
        x = self.area.x() + self.area.width() * self.split
        for box, image, left, right in (
            (old, self.before, self.area.left(), x),
            (new, self.after, x, self.area.right()),
        ):
            painter.save()
            painter.setClipRect(
                QRectF(left, self.area.top(), right - left, self.area.height()), Qt.ClipOperation.IntersectClip
            )
            draw_image(painter, box, image)
            painter.restore()
        line = QRectF(x - 1, self.area.top(), 2, self.area.height())
        painter.fillRect(line.adjusted(-1, 0, 1, 0), Qt.GlobalColor.darkGray)
        painter.fillRect(line, Qt.GlobalColor.white)
        painter.setPen(Qt.GlobalColor.darkGray)
        painter.setBrush(Qt.GlobalColor.white)
        painter.drawEllipse(QPointF(x, self.area.center().y()), 14, 14)
        for text, side in (("Before", 0), ("After", 1)):
            width = painter.fontMetrics().horizontalAdvance(text) + 16
            tag = QRectF(0, self.area.top() + 12, width, 24)
            tag.moveLeft(self.area.right() - 12 - width if side else self.area.left() + 12)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(Qt.GlobalColor.black)
            painter.setOpacity(0.66)
            painter.drawRoundedRect(tag, 6, 6)
            painter.setOpacity(1)
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)

    def _crop(self, painter):
        box = self._fit(self.before_size)
        draw_image(painter, box, self.before)
        left, top, right, bottom = self.frame
        kept = QRectF(
            box.x() + left * box.width(),
            box.y() + top * box.height(),
            (right - left) * box.width(),
            (bottom - top) * box.height(),
        )
        painter.save()
        painter.setOpacity(0.55)
        for part in (
            QRectF(box.left(), box.top(), box.width(), kept.top() - box.top()),
            QRectF(box.left(), kept.bottom(), box.width(), box.bottom() - kept.bottom()),
            QRectF(box.left(), kept.top(), kept.left() - box.left(), kept.height()),
            QRectF(kept.right(), kept.top(), box.right() - kept.right(), kept.height()),
        ):
            painter.fillRect(part, Qt.GlobalColor.black)
        painter.restore()
        painter.setPen(QPen(Qt.GlobalColor.white, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(kept)

    # Moving the line

    def _move(self, x):
        self.split = max(0.0, min(1.0, x))
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.zoom and not self._on_line(event.position()):
                self.held = event.position()
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            else:
                self._drag(event)

    def mouseReleaseEvent(self, event):
        self.held = None
        self._point(event.position())

    def _on_line(self, point):
        return self.compares and abs(point.x() - self.area.x() - self.area.width() * self.split) <= 16

    def _point(self, point):
        shape = Qt.CursorShape.SplitHCursor if self.compares else Qt.CursorShape.ArrowCursor
        if self.zoom and not self._on_line(point):
            shape = Qt.CursorShape.OpenHandCursor
        self.setCursor(shape)

    def mouseMoveEvent(self, event):
        if self.held is not None:
            by, self.held = event.position() - self.held, event.position()
            self.pan(by.x(), by.y())
        elif event.buttons() & Qt.MouseButton.LeftButton:
            self._drag(event)
        else:
            self._point(event.position())

    def _drag(self, event):
        if self.compares:
            self._move((event.position().x() - self.area.x()) / max(1, self.area.width()))

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Left: -0.05, Qt.Key.Key_Right: 0.05}.get(event.key())
        way = {
            Qt.Key.Key_Left: (60, 0),
            Qt.Key.Key_Right: (-60, 0),
            Qt.Key.Key_Up: (0, 60),
            Qt.Key.Key_Down: (0, -60),
        }.get(event.key())
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if self.zoom and way and (shift or not (self.compares and step)):
            self.pan(*way)  # with Shift where the arrows already move the line
        elif self.compares and step:
            self._move(self.split + step)
        else:
            super().keyPressEvent(event)
