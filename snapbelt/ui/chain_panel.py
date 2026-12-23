"""The chain on the left: steps with the photo as it leaves each one, branches, and settings."""

from functools import lru_cache

from PySide6.QtCore import QEvent, QMimeData, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QBitmap, QBrush, QColor, QDrag, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
)

from .form import Form
from .theme import colour, draw_icon, icon, tone

MIME = "application/x-snapbelt-step"


SELECTION = {"limits": "In the selection: ", "clears": "Ends the selection. "}


def draw_image(painter, box, image):
    """Draw an image, with grey squares behind its transparent parts."""
    if image.hasAlphaChannel():
        painter.save()
        painter.setClipRect(QRectF(box), Qt.ClipOperation.IntersectClip)
        painter.fillRect(box, QColor("#d9d9d9"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrushOrigin(QRectF(box).topLeft())
        painter.fillRect(box, QBrush(QColor("#bdbdbd"), squares()))
        painter.restore()
    painter.drawImage(box, image)


@lru_cache(1)
def squares():
    """An 8 pixel chequer pattern."""
    pattern = QBitmap(16, 16)
    pattern.fill(Qt.GlobalColor.color0)
    painter = QPainter(pattern)
    for x, y in ((0, 0), (8, 8)):
        painter.fillRect(x, y, 8, 8, Qt.GlobalColor.color1)
    painter.end()
    return pattern


def draw_thumb(painter, image, box, radius=4):
    """Draw an image inside a box, as large as it fits, with round corners. Returns where it is."""
    size = image.size().scaled(box.size(), Qt.AspectRatioMode.KeepAspectRatio)
    size = size.expandedTo(QSize(1, 1))
    place = QRect(QPoint(0, 0), size)
    place.moveCenter(box.center())
    path = QPainterPath()
    path.addRoundedRect(QRectF(place), radius, radius)
    painter.save()
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    painter.setClipPath(path)
    draw_image(painter, place, image)
    painter.restore()
    return place


class Head(QAbstractButton):
    """The clickable part of a step: picture, name and settings in a few words."""

    def __init__(self, title, detail, at=None, dim=False, problem=""):
        super().__init__()
        self.title, self.detail, self.at, self.dim, self.problem = title, detail, at, dim, problem
        self.image, self.pressed_at, self.room, self.selection = None, None, 0, ""
        self.setFixedHeight(64 if at else 52)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.describe()

    @property
    def words(self):
        return self.problem or SELECTION.get(self.selection, "") + self.detail

    def describe(self):
        self.setAccessibleName(", ".join(t for t in (self.title, self.words) if t))
        self.setToolTip(self.problem)
        self.update()

    def sizeHint(self):
        return QSize(200, self.height())

    def show_image(self, image):
        self.image = image
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        inside = self.rect().adjusted(1, 1, -1, -1)
        if self.underMouse() and not self.room:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour("raise"))
            painter.drawRoundedRect(inside, 10, 10)
        if self.hasFocus():
            painter.setPen(QPen(colour("accent"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(inside, 10, 10)
        left = 8
        if self.at:
            box = QRect(8, 8, 72, 48)
            painter.setOpacity(0.45 if self.dim else 1)
            if self.image:
                draw_thumb(painter, self.image, box)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(colour("raise"))
                painter.drawRoundedRect(box, 4, 4)
            painter.setOpacity(1)
            left = 92
        wide = self.width() - left - 8 - self.room
        title, small = QFont(self.font()), QFont(self.font())
        title.setPixelSize(13)
        title.setWeight(QFont.Weight.Medium)
        small.setPixelSize(12)
        top = self.height() // 2 - 19
        for font, text, name, y in (
            (title, self.title, "muted" if self.dim else "text", top),
            (small, self.words, "bad" if self.problem else "muted", top + 20),
        ):
            painter.setFont(font)
            painter.setPen(colour(name))
            text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, wide)
            painter.drawText(QRect(left, y, wide, 18), Qt.AlignmentFlag.AlignVCenter, text)

    def mousePressEvent(self, event):
        self.pressed_at = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        far = self.pressed_at and (event.position().toPoint() - self.pressed_at).manhattanLength()
        if self.at and far and far >= QApplication.startDragDistance() and event.buttons() & Qt.MouseButton.LeftButton:
            self.pressed_at = None
            self.setDown(False)
            data, drag = QMimeData(), QDrag(self)
            data.setData(MIME, repr(self.at).encode())
            drag.setMimeData(data)
            drag.setPixmap(self.grab())
            drag.setHotSpot(QPoint(40, 32))
            drag.exec(Qt.DropAction.MoveAction)


def small_button(name, words, work):
    button = QToolButton()
    button.setIcon(icon(name))
    button.setIconSize(QSize(16, 16))
    button.setFixedSize(28, 28)
    button.setAccessibleName(words)
    button.setToolTip(words)
    button.clicked.connect(work)
    return button


class ChainPanel(QScrollArea):
    step_menu = Signal(QPoint)
    branch_menu = Signal(int, QPoint)
    add_step = Signal()
    add_branch = Signal()
    ready_made = Signal(str)
    open_chain = Signal()
    drawn = Signal()  # new rows need their pictures

    def __init__(self, document, ready_made):
        super().__init__()
        self.setObjectName("chain")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)
        self.document, self.templates = document, ready_made
        self.heads, self.lanes, self.form, self.counts, self.words = {}, {}, None, {}, {}
        self.line = QFrame(self.viewport())
        self.line.setObjectName("dropLine")
        self.line.hide()
        document.changed.connect(self._changed)
        document.selected.connect(self.build)
        self.build()

    def _changed(self, rebuild):
        if rebuild:
            self.build()
            return
        head, step = self.heads.get(self.document.at), self.document.step
        if head and step:
            head.detail, head.problem = self._words(step)
            head.describe()
        self._show_selections()

    def _show_selections(self):
        """Say which steps the selection limits, and which step ends it. One setting can change this for many."""
        found = self.document.chain.selections()
        for at, head in self.heads.items():
            if head.selection != found.get(at, ""):
                head.selection = found.get(at, "")
                head.describe()

    @staticmethod
    def _words(step):
        problems = step.problems()
        detail = "" if problems or not step.type else step.type.summary(step.full_settings())
        if not step.on:
            return "Switched off", ""
        return step.note or detail, problems[0] if problems else ""

    def build(self):
        """Make every row again. The rows are few, and this keeps them right."""
        images = {at: head.image for at, head in self.heads.items()}
        focus = self.widget() and self.widget().isAncestorOf(QApplication.focusWidget() or self)
        spot = self.verticalScrollBar().value()
        self.heads, self.lanes, self.form, self.counts = {}, {None: []}, None, {}
        inside = QFrame()
        inside.setObjectName("chainInside")
        box = QVBoxLayout(inside)
        box.setContentsMargins(12, 12, 12, 12)
        box.setSpacing(0)
        chain = self.document.chain
        if chain.steps or chain.branches:
            for number in range(len(chain.steps)):
                box.addWidget(self._row((None, number)))
            for number, branch in enumerate(chain.branches):
                box.addSpacing(8)
                box.addWidget(self._lane(number, branch))
            box.addSpacing(12)
        else:
            self._start(box)
        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        self.add_button = self._quiet("Add Step", self.add_step.emit, "plus")
        buttons.addWidget(self.add_button)
        if chain.steps or chain.branches:
            buttons.addWidget(self._quiet("Add Branch", self.add_branch.emit, "plus"))
        else:
            buttons.addWidget(self._quiet("Open Chain", self.open_chain.emit))
        buttons.addStretch()
        box.addLayout(buttons)
        box.addStretch()
        old = self.takeWidget()
        self.setWidget(inside)
        if old:
            old.deleteLater()
        for at, head in self.heads.items():
            head.image = images.get(at)
        self._show_selections()
        inside.layout().activate()
        self.verticalScrollBar().setValue(spot)
        head = self.heads.get(self.document.at)
        if head:
            if focus:
                head.setFocus()
            self.ensureWidgetVisible(head.parentWidget() if self.form else head, 0, 24)
        self.show_counts(self.words)
        self.line.raise_()
        self.drawn.emit()

    def _quiet(self, text, work, sign=None):
        button = tone(QPushButton(text), "quiet", "kind")
        if sign:
            button.setIcon(icon(sign, "text2"))
        button.clicked.connect(lambda: work())
        return button

    def _start(self, box):
        """What an empty chain offers."""
        words = tone(QLabel("Start with a ready-made chain, or add your own steps"), "text2")
        words.setWordWrap(True)
        for widget in (tone(QLabel("Chain"), "head"), words):
            widget.setContentsMargins(8, 4, 8, 4)
            box.addWidget(widget)
        for name, (detail, _) in self.templates.items():
            head = Head(name, detail)
            head.clicked.connect(lambda _=False, name=name: self.ready_made.emit(name))
            box.addWidget(head)
        box.addSpacing(8)

    def _row(self, at):
        step = self.document.steps(at[0])[at[1]]
        detail, problem = self._words(step)
        head = Head(step.label, detail, at, not step.on, problem)
        head.clicked.connect(lambda: self.document.select(at))
        head.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        head.customContextMenuRequested.connect(lambda point: self._menu(at, point))
        self.heads[at] = head
        self.lanes[at[0]].append(head)
        if at != self.document.at:
            return head
        frame = QFrame()
        frame.setObjectName("open")
        box = QVBoxLayout(frame)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(head)
        head.room = 36
        dots = small_button("dots", f"More for {step.label}", lambda: None)
        dots.setParent(head)
        dots.clicked.connect(lambda: self.step_menu.emit(dots.mapToGlobal(QPoint(0, 30))))
        head.dots = dots
        head.installEventFilter(self)
        if step.type:
            self.form = Form(step)
            self.form.changed.connect(self._set)
            box.addWidget(self.form)
        return frame

    def _set(self, key, value):
        self.document.set(key, value)
        if self.form:
            self.form.step = self.document.step

    def _menu(self, at, point):
        where = self.heads[at].mapToGlobal(point)
        self.document.select(at)
        self.step_menu.emit(where)

    def _lane(self, number, branch):
        lane = QFrame()
        lane.setObjectName("lane")
        box = QVBoxLayout(lane)
        box.setContentsMargins(10, 0, 0, 0)
        box.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(8, 0, 4, 0)
        name = tone(QLabel(branch.name), "text2")
        count = tone(QLabel(), "muted")
        self.counts[number] = count
        dots = small_button("dots", f"More for {branch.name}", lambda: None)
        dots.clicked.connect(lambda: self.branch_menu.emit(number, dots.mapToGlobal(QPoint(0, 30))))
        top.addWidget(name, 1)
        top.addWidget(count)
        top.addWidget(dots)
        box.addLayout(top)
        self.lanes[number] = []
        for step in range(len(branch.steps)):
            box.addWidget(self._row((number, step)))
        if not branch.steps:

            def add():
                self.document.at = (number, None)
                self.add_step.emit()

            box.addWidget(self._quiet("Add Step", add, "plus"))
        lane.setEnabled(True)
        self.lanes[number, "frame"] = lane
        return lane

    def eventFilter(self, head, event):
        if event.type() == QEvent.Type.Resize and hasattr(head, "dots"):
            head.dots.move(head.width() - 36, 8)
        return super().eventFilter(head, event)

    def show_counts(self, counts):
        """counts: branch number -> words such as "8 files"."""
        self.words = counts
        for number, label in self.counts.items():
            branch = self.document.chain.branches[number]
            label.setText("Off" if not branch.on else counts.get(number, ""))

    # Dragging a step to another place

    def _slots(self):
        """Every place a step can go, as (height in the view, left edge, (branch, number))."""
        found = []
        for branch in [None, *range(len(self.document.chain.branches))]:
            heads = self.lanes[branch]
            for number, head in enumerate(heads):
                top = head.mapTo(self.viewport(), QPoint(0, 0))
                found.append((top.y(), top.x(), (branch, number)))
                bottom = head.parentWidget() if head.at == self.document.at else head
                low = bottom.mapTo(self.viewport(), QPoint(0, bottom.height())).y()
            if heads:
                found.append((low, top.x(), (branch, len(heads))))
            else:
                frame = self.lanes.get((branch, "frame"))
                if frame:
                    top = frame.mapTo(self.viewport(), QPoint(12, 28))
                    found.append((top.y(), top.x(), (branch, 0)))
        return found

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()
        else:
            event.ignore()  # photos dropped here go to the window

    def dragMoveEvent(self, event):
        slot = self._nearest(event)
        if slot:
            y, x, _ = slot
            self.line.setGeometry(x, y - 1, self.viewport().width() - x - 12, 3)
            self.line.show()
            event.acceptProposedAction()
        edge, bar = event.position().y(), self.verticalScrollBar()
        if edge < 32 or edge > self.viewport().height() - 32:
            bar.setValue(bar.value() + (-12 if edge < 32 else 12))

    def _nearest(self, event):
        if not event.mimeData().hasFormat(MIME):
            return None
        return min(self._slots(), key=lambda s: abs(s[0] - event.position().y()), default=None)

    def dragLeaveEvent(self, event):
        self.line.hide()

    def dropEvent(self, event):
        self.line.hide()
        slot = self._nearest(event)
        if slot:
            branch, number = bytes(event.mimeData().data(MIME)).decode().strip("()").split(", ")
            origin = None if branch == "None" else int(branch), int(number)
            event.acceptProposedAction()
            self.document.move(origin, slot[2])


def draw_problem(painter, box, text, name="bad"):
    """A warning sign and a reason, inside a box."""
    draw_icon(painter, "warn", QRect(box.x(), box.y() + 1, 16, 16), colour(name).name())
    painter.setPen(colour(name))
    flags = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop
    painter.drawText(box.adjusted(24, 0, 0, 0), int(flags), text)
