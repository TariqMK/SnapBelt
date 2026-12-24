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
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .form import Form, marked
from .theme import colour, draw_icon, icon, step_icon, tone

MIME = "application/x-snapbelt-step"
BRANCH = "application/x-snapbelt-branch"
FIX = "Needs a fix"
NO_SAVE = "No Save step"
GAP = 8  # between two steps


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


class Row(QAbstractButton):
    """A row of the chain that can be clicked, and dragged to another place."""

    kind = ""  # what a drag of it carries

    def __init__(self, at):
        super().__init__()
        self.at, self.pressed_at = at, None
        self.ring = False  # True while the keyboard is in use. A click needs no outline.
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def paint_back(self, painter, inside, hover=True):
        """The light behind the pointer, and the outline for the keyboard."""
        if self.underMouse() and hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour("raise"))
            painter.drawRoundedRect(inside, 10, 10)
        if self.hasFocus() and self.ring:
            painter.setPen(QPen(colour("accent"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(inside, 10, 10)

    def focusInEvent(self, event):
        why = Qt.FocusReason
        if event.reason() in (why.TabFocusReason, why.BacktabFocusReason, why.ShortcutFocusReason):
            self.ring = True
        elif event.reason() == why.MouseFocusReason:
            self.ring = False
        super().focusInEvent(event)

    def keyPressEvent(self, event):
        self.ring = True
        self.update()
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        self.pressed_at, self.ring = event.position().toPoint(), False
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        """The first click has opened or closed the row. The second must not take that back."""
        event.accept()

    def mouseMoveEvent(self, event):
        far = self.pressed_at and (event.position().toPoint() - self.pressed_at).manhattanLength()
        if (
            self.kind
            and far
            and far >= QApplication.startDragDistance()
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self.pressed_at = None
            self.setDown(False)
            data, drag = QMimeData(), QDrag(self)
            data.setData(self.kind, repr(self.at).encode())
            drag.setMimeData(data)
            drag.setPixmap(self.grab())
            drag.setHotSpot(QPoint(40, self.height() // 2))
            drag.exec(Qt.DropAction.MoveAction)


class Head(Row):
    """The clickable part of a step: picture, name and settings in a few words."""

    remove = Signal()

    def __init__(self, title, detail, at=None, dim=False, problem="", sign="size"):
        super().__init__(at)
        self.kind = MIME if at else ""
        self.title, self.detail, self.dim, self.problem = title, detail, dim, problem
        self.sign = sign  # the icon that stands in for the picture
        self.image, self.room, self.selection = None, 0, ""
        self.setFixedHeight(64 if at else 52)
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
        if self.at and not self.room:  # the open step has its card around the settings too
            painter.setPen(QPen(colour("grip"), 1))
            painter.setBrush(colour("card"))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        self.paint_back(painter, inside, hover=not self.room)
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
                middle = QRect(0, 0, 20, 20)
                middle.moveCenter(box.center())
                draw_icon(painter, self.sign, middle, colour("text2").name())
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

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and not event.modifiers():
            self.remove.emit()
        else:
            super().keyPressEvent(event)


class BranchHead(Row):
    """The top of a branch. A click hides or shows its steps."""

    kind = BRANCH

    def __init__(self, name, number, closed):
        super().__init__(number)
        self.closed = closed
        self.setFixedHeight(36)
        self.setAccessibleName(f"Branch {name}")
        self.setAccessibleDescription("Steps hidden" if closed else "Steps shown")
        self.setToolTip(
            "Click to show the steps. Drag to move the branch."
            if closed
            else "Click to hide the steps. Drag to move the branch."
        )
        box = QHBoxLayout(self)
        box.setContentsMargins(28, 0, 40, 0)
        self.count = tone(QLabel(), "muted")
        box.addWidget(tone(QLabel(name), "text2"), 1)
        box.addWidget(self.count)
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.paint_back(painter, self.rect().adjusted(1, 1, -1, -1))
        draw_icon(painter, "right" if self.closed else "down", QRect(8, 10, 16, 16), colour("text2").name())


def small_button(name, words, work):
    button = QToolButton()
    button.setIcon(icon(name))
    button.setIconSize(QSize(16, 16))
    button.setFixedSize(28, 28)
    button.setAccessibleName(words)
    button.setToolTip(words)
    button.clicked.connect(work)
    return button


class MenuButton(QPushButton):
    """A button that opens a menu, with an arrow after its words.

    Do not use a right-to-left layout for the arrow: the menu then opens to the left and is mirrored.
    """

    def __init__(self, text="", shade="text"):
        super().__init__(text)
        self.shade = shade
        self.setProperty("arrow", "true")

    def paintEvent(self, event):
        # The words are drawn here too, because Qt ignores the left padding of a button that has a menu.
        painter, option = QStylePainter(self), QStyleOptionButton()
        self.initStyleOption(option)
        words, option.text = option.text, ""
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        shade = colour(self.shade if self.isEnabled() else "muted")
        painter.setPen(shade)
        painter.drawText(self.rect().adjusted(13, 0, -32, 0), Qt.AlignmentFlag.AlignVCenter, words)
        draw_icon(painter, "down", QRect(self.width() - 26, (self.height() - 16) // 2, 16, 16), shade.name())


class ChainPanel(QScrollArea):
    step_menu = Signal(QPoint)
    branch_menu = Signal(int, QPoint)
    add_step = Signal()
    add_branch = Signal()
    ready_made = Signal(str)
    open_chain = Signal()
    clear = Signal()
    drawn = Signal()  # new rows need their pictures

    def __init__(self, document, ready_made, where=lambda at: None, matches=lambda at: None):
        super().__init__()
        self.setObjectName("chain")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)
        self.document, self.templates = document, ready_made
        self.opened = set()  # kinds of step whose lesser settings show, until the app closes
        self.matches = matches  # the same, for how many photos a Filter keeps
        self.where = where  # says where the step at a place puts its files. None if that is not known yet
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
            head.detail, head.problem = self._words(step, not self.document.folded)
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
    def _words(step, is_open=False):
        problems = step.problems()
        detail = "" if problems or not step.type else step.type.summary(step.full_settings())
        if not step.on:
            return "Switched off", ""
        if problems and is_open and marked(step):
            return step.note or detail, FIX  # the form below has the whole message
        return step.note or detail, problems[0] if problems else ""

    def build(self):
        """Make every row again. The rows are few, and this keeps them right."""
        images = {at: head.image for at, head in self.heads.items()}
        focused = QApplication.focusWidget()
        focus = self.widget() and self.widget().isAncestorOf(focused or self)
        ring = getattr(focused, "ring", isinstance(focused, QToolButton))  # only the keyboard focuses a small button
        spot = self.verticalScrollBar().value()
        held = focused.at if isinstance(focused, BranchHead) else None
        self.heads, self.lanes, self.form, self.counts, self.tops = {}, {None: []}, None, {}, {}
        self.notices = {}  # the Add Save buttons, by branch
        inside = QFrame()
        inside.setObjectName("chainInside")
        box = QVBoxLayout(inside)
        box.setContentsMargins(12, 12, 12, 12)
        box.setSpacing(0)
        chain = self.document.chain
        if chain.steps or chain.branches:
            self._rows(box, None, chain.steps)
            for number, branch in enumerate(chain.branches):
                box.addSpacing(GAP)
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
            self.clear_button = self._quiet("Clear Chain", self.clear.emit, "bin")
            self.clear_button.setToolTip("Remove every step and start again. A saved chain file is kept.")
            below = self.clear_button
        else:
            buttons.addWidget(self._quiet("Open Chain", self.open_chain.emit))
            below = self._ready_button()
        buttons.addStretch()
        box.addLayout(buttons)
        second = QHBoxLayout()  # its own row, because three buttons are too wide for a small window
        second.addWidget(below)
        second.addStretch()
        box.addSpacing(4)
        box.addLayout(second)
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
        if focus and held in self.tops:
            self.tops[held].ring = ring
            self.tops[held].setFocus()
        elif head:
            if focus:
                head.ring = ring
                head.setFocus()
            self.ensureWidgetVisible(head.parentWidget() if self.form else head, 0, 24)
            top = head.mapTo(inside, QPoint(0, 0)).y() - 8
            if self.verticalScrollBar().value() > top:  # the step is taller than the panel
                self.verticalScrollBar().setValue(top)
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
        words = tone(QLabel("Add steps to change your photos. They run from top to bottom."), "text2")
        words.setWordWrap(True)
        for widget in (tone(QLabel("Chain"), "head"), words):
            widget.setContentsMargins(8, 4, 8, 4)
            box.addWidget(widget)
        box.addSpacing(8)

    def _ready_button(self):
        """The ready-made chains are in a menu. A list of them looks like steps that are already in the chain."""
        self.ready_button = tone(MenuButton("Ready-Made Chains", "text2"), "quiet", "kind")
        menu = QMenu(self.ready_button)
        for name, (detail, _) in self.templates.items():
            menu.addAction(f"{name}: {detail[0].lower()}{detail[1:]}", lambda name=name: self.ready_made.emit(name))
        self.ready_button.setMenu(menu)
        return self.ready_button

    def _rows(self, box, branch, steps):
        """The steps of a list, and a reminder at the end if they need a Save step."""
        rows = [self._row((branch, number)) for number in range(len(steps))]
        if branch in self.document.chain.unsaved():
            rows.append(self._save_notice(branch))
        for number, row in enumerate(rows):
            if number:
                box.addSpacing(GAP)
            box.addWidget(row)

    def _save_notice(self, branch):
        """A friendly warning where the Save step belongs, with a button that adds it."""
        notice = QFrame()
        notice.setObjectName("needSave")
        box = QVBoxLayout(notice)
        box.setContentsMargins(12, 10, 12, 12)
        box.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        sign = QLabel()
        sign.setPixmap(icon("warn", "accent").pixmap(QSize(16, 16)))
        title = QLabel("Add a Save step to finish")
        title.setStyleSheet("font-weight: 600;")
        top.addWidget(sign)
        top.addWidget(title, 1)
        what = "this chain" if branch is None else "this branch"
        words = tone(QLabel(f"Without one, {what} has nowhere to put your photos, so it can’t run."), "text2")
        words.setWordWrap(True)
        button = QPushButton("Add Save")
        button.setAccessibleDescription(f"{title.text()}. {words.text()}")
        button.clicked.connect(lambda: self.document.add_save(branch))
        box.addLayout(top)
        box.addWidget(words)
        box.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        self.notices[branch] = button
        return notice

    def _row(self, at):
        step = self.document.steps(at[0])[at[1]]
        detail, problem = self._words(step, at == self.document.at and not self.document.folded)
        head = Head(step.label, detail, at, not step.on, problem, step_icon(step))
        head.clicked.connect(lambda: self.document.press(at))
        head.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        head.customContextMenuRequested.connect(lambda point: self._menu(at, point))
        head.remove.connect(lambda: self._remove(at))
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
        head.room = 64
        dots = small_button("dots", f"More for {step.label}", lambda: None)
        dots.setParent(head)
        dots.clicked.connect(lambda: self.step_menu.emit(dots.mapToGlobal(QPoint(0, 30))))
        head.dots = dots
        head.bin = small_button("bin", f"Remove {step.label}", lambda: self._remove(at))
        head.bin.setParent(head)
        head.installEventFilter(self)
        head.setAccessibleDescription("Settings hidden" if self.document.folded else "Settings shown")
        if step.type and not self.document.folded:
            self.form = Form(step, self.opened)
            self.form.changed.connect(self._set)
            self.show_where()
            box.addWidget(self.form)
        return frame

    def show_where(self):
        if self.form:
            self.form.show_where(self.where(self.document.at))
            self.form.show_matches(self.matches(self.document.at))

    def _set(self, key, value):
        self.document.set(key, value)
        if self.form:
            self.form.step = self.document.step

    def _remove(self, at):
        self.document.select(at)
        self.document.remove()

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
        closed = self.document.is_closed(number)
        top = self.tops[number] = BranchHead(branch.name, number, closed)
        top.clicked.connect(lambda: self.document.press_branch(number))
        top.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        top.customContextMenuRequested.connect(lambda point: self.branch_menu.emit(number, top.mapToGlobal(point)))
        self.counts[number] = top.count
        dots = small_button("dots", f"More for {branch.name}", lambda: None)
        dots.clicked.connect(lambda: self.branch_menu.emit(number, dots.mapToGlobal(QPoint(0, 30))))
        dots.setParent(top)
        top.dots = dots
        top.installEventFilter(self)
        box.addWidget(top)
        self.lanes[number] = []
        if not closed:
            self._rows(box, number, branch.steps)
        if not branch.steps and not closed:

            def add():
                self.document.at = (number, None)
                self.add_step.emit()

            box.addWidget(self._quiet("Add Step", add, "plus"))
        lane.setEnabled(True)
        self.lanes[number, "frame"] = lane
        return lane

    def eventFilter(self, head, event):
        if event.type() == QEvent.Type.Resize and hasattr(head, "dots"):
            head.dots.move(head.width() - 36, 8 if hasattr(head, "bin") else 4)
            if hasattr(head, "bin"):
                head.bin.move(head.width() - 64, 8)
        return super().eventFilter(head, event)

    def show_counts(self, counts):
        """counts: branch number -> words such as "8 files"."""
        self.words = counts
        for number, label in self.counts.items():
            branch = self.document.chain.branches[number]
            wrong = branch.on and self.document.is_closed(number) and any(s.on and s.problems() for s in branch.steps)
            unsaved = self.document.is_closed(number) and number in self.document.chain.unsaved()
            words = FIX if wrong else NO_SAVE if unsaved else counts.get(number, "")
            label.setText(words if branch.on else "Off")
            tone(label, "bad" if wrong or unsaved else "muted")

    # Dragging a step or a branch to another place

    def _branch_slots(self):
        """Every place a branch can go, as (height in the view, left edge, number)."""
        found = []
        for number in range(len(self.document.chain.branches)):
            frame = self.lanes[number, "frame"]
            top = frame.mapTo(self.viewport(), QPoint(0, 0))
            found.append((top.y() - 4, top.x(), number))
            low = top.y() + frame.height() + 4
        return [*found, (low, top.x(), len(found))] if found else []

    def _slots(self):
        """Every place a step can go, as (height in the view, left edge, (branch, number))."""
        found = []
        for branch in [None, *range(len(self.document.chain.branches))]:
            heads = self.lanes[branch]
            for number, head in enumerate(heads):
                top = head.mapTo(self.viewport(), QPoint(0, 0))
                found.append((top.y() - GAP // 2, top.x(), (branch, number)))
                bottom = head.parentWidget() if head.at == self.document.at else head
                low = bottom.mapTo(self.viewport(), QPoint(0, bottom.height())).y()
            if heads:
                found.append((low + GAP // 2, top.x(), (branch, len(heads))))
            else:
                frame = self.lanes.get((branch, "frame"))
                if frame:
                    top = frame.mapTo(self.viewport(), QPoint(12, 28))
                    found.append((top.y(), top.x(), (branch, 0)))
        return found

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME) or event.mimeData().hasFormat(BRANCH):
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
        if event.mimeData().hasFormat(BRANCH):
            slots = self._branch_slots()
        elif event.mimeData().hasFormat(MIME):
            slots = self._slots()
        else:
            return None
        return min(slots, key=lambda s: abs(s[0] - event.position().y()), default=None)

    def dragLeaveEvent(self, event):
        self.line.hide()

    def dropEvent(self, event):
        self.line.hide()
        slot = self._nearest(event)
        if slot and event.mimeData().hasFormat(BRANCH):
            event.acceptProposedAction()
            self.document.move_branch(int(bytes(event.mimeData().data(BRANCH))), slot[2])
        elif slot:
            branch, number = bytes(event.mimeData().data(MIME)).decode().strip("()").split(", ")
            origin = None if branch == "None" else int(branch), int(number)
            event.acceptProposedAction()
            self.document.move(origin, slot[2])


class Grip(QWidget):
    """The edge of the chain. Drag it, or use the arrow keys, to make the chain wider. Double-click for the normal width."""

    moved = Signal(int)  # the new width
    reset = Signal()

    def __init__(self, panel):
        super().__init__()
        self.panel, self.start = panel, None
        self.setFixedWidth(6)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName("Width of the chain")
        self.setToolTip("Drag to change the width. Double-click for the normal width.")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), colour("panel"))
        painter.fillRect(0, self.panel.height(), self.width(), 1, colour("line"))  # joins the line below the chain
        strong = self.hasFocus() or self.start is not None
        wide = 2 if strong else 1
        painter.fillRect(self.width() - wide, 0, wide, self.height(), colour("accent" if strong else "line"))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.start = event.globalPosition().x() - self.panel.width()
            self.update()

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.moved.emit(round(event.globalPosition().x() - self.start))

    def mouseReleaseEvent(self, event):
        self.start = None
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.reset.emit()

    def keyPressEvent(self, event):
        by = {Qt.Key.Key_Left: -16, Qt.Key.Key_Right: 16}.get(event.key())
        if by:
            self.moved.emit(self.panel.width() + by)
        else:
            super().keyPressEvent(event)


def draw_problem(painter, box, text, name="bad"):
    """A warning sign and a reason, inside a box."""
    draw_icon(painter, "warn", QRect(box.x(), box.y() + 1, 16, 16), colour(name).name())
    painter.setPen(colour(name))
    flags = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop
    painter.drawText(box.adjusted(24, 0, 0, 0), int(flags), text)
