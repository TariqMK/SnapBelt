"""The main window: chain on the left, photos on the right, and one bar that says what happens next."""

import json
import logging
import sys
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import (
    QByteArray,
    QItemSelectionModel,
    QLocale,
    QPoint,
    QSize,
    Qt,
    QTimer,
    QtMsgType,
    QUrl,
    qInstallMessageHandler,
    qVersion,
)
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QImage, QKeySequence, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import app_log, support, update_check
from .._version import __version__
from ..engine import datafolder
from ..engine.chain import SUFFIX, Chain, Step
from ..engine.errors import SnapBeltError
from ..engine.files import OPENS, find_images
from ..engine.preview import Look, Opened, look, look_together, up_to
from ..engine.runner import CREATE, DELETE, LATER, LEAVE, MOVE, REPLACE, make_plan, retry_of, run
from ..engine.undo import records, undo_last
from ..engine.vectors import LARGEST, SMALLEST
from .chain_panel import ChainPanel, Grip, MenuButton
from .document import Document
from .form import marked
from .memory import Memory
from .photos import SOURCE, Cell, Photos, Results, Stage, Strip
from .picker import Picker
from .theme import dress, tone, window_icon
from .work import Overtaken, Previews, Task, draw_svg, to_image

log = logging.getLogger(__name__)
READY_MADE = {
    "Web photos": (
        "Resize, then save as JPEG",
        [
            Step("resize", {"width": "1920 px", "height": "1920 px"}),
            Step("save", {"type": "jpeg", "quality": 85, "name": "{name}-web"}),
        ],
    ),
    "Remove personal details": (
        "Remove metadata, then save",
        [Step("remove-metadata"), Step("save", {"name": "{name}-clean"})],
    ),
}
MOST_DETAIL = 6000  # the longest side of a zoomed preview, in pixels
NARROW = 304  # the least width of the chain
KEPT = "Undo can bring them back, until the next time you change originals."
TRASH = "Recycle Bin" if sys.platform == "win32" else "Trash"
MOST_LINES = 100  # of each kind in the log, for one run
IDLE, ADDING, CHECKING, SAVING, UNDOING = "idle", "adding", "checking", "saving", "undoing"


def many(number, word):
    return f"{number:,} {word}{'' if number == 1 else 's'}"


def pixels(shape, about=False):
    return f"{'About ' if about else ''}{shape.width} × {shape.height} px" if shape and shape.width else ""


def and_list(words):
    """ "a", "b" and "c" as "a, b and c"."""
    return " and ".join(p for p in (", ".join(words[:-1]), *words[-1:]) if p)


class Pictures(dict):
    """Finished preview images by step place. first is the original."""

    first = None
    skipped, failed = {}, {}
    bytes = 0

    def __init__(self):
        super().__init__()
        self.sketches = {}  # step place -> (image, words), where an output looks different from the picture

    def output(self, place):
        """How the output of a step looks."""
        return self.sketches[place][0] if place in self.sketches else self[place][0]


def paint_looks(chain, source, limit, opened, last=0):
    """Run a chain on a reduced copy, and turn every stage into an image."""
    looks, made, seen = look(chain, source, limit, opened, last=last), Pictures(), {}

    def image(item):
        # A step that changes no pixels, such as Save, shares its picture with the one before.
        key = id(item.pixels), id(item.mask)
        if key not in seen:
            seen[key] = to_image(item)
            made.bytes += seen[key].sizeInBytes()
        return seen[key], item.shape, item.frame, item.about

    made.first = image(looks.first)
    for place, item in looks.after.items():
        made[place] = image(item)
        if item.sketch:
            drawn, words = item.sketch
            height, width = item.pixels.shape[:2]
            if isinstance(drawn, bytes):
                drawn = draw_svg(drawn, width, height)
            else:
                drawn = to_image(replace(item, pixels=drawn, mask=None))
            made.sketches[place] = drawn, words
            made.bytes += drawn.sizeInBytes()
    made.skipped, made.failed = looks.skipped, looks.failed
    return made


def paint_together(chain, place, members, limit, opened, tick):
    """The preview of a file that is made from many photos."""
    drawn, words = look_together(chain, place, members, limit, opened, tick)
    made = Pictures()
    made.sketches[place] = to_image(Look(drawn, None, None)), words
    made.bytes = made.sketches[place][0].sizeInBytes()
    return made


def paint_photo(source, limit, opened):
    picture = opened(source, min(limit, max(source.shape.width, source.shape.height)))
    made = Pictures()
    made.first = to_image(Look(picture.pixels, picture.profile, source.shape)), source.shape, None, False
    made.bytes = made.first[0].sizeInBytes()
    return made


class Window(QMainWindow):
    def __init__(self, data=None):
        super().__init__()
        self.data_folder, self.memory = data, Memory(data)
        self.document = Document(self)
        self.sources, self.photo, self.versions = [], 0, {}
        self.mode, self.task, self.tasks, self.came_from = IDLE, None, set(), None
        self.plan, self.plan_problem, self.planner = None, "", None
        self.report, self.saved, self.gone, self.undone = None, set(), set(), ""
        self.opened, self.previews, self.recent_keys = Opened(), Previews(self), {}
        self.previews.ready.connect(self._drawn)
        self.stage_key = self.chain_key = self.whole_key = None

        self.setWindowTitle(f"SnapBelt v{__version__}[*]")
        self.setMinimumSize(900, 620)
        # The last window may have been on a larger screen. Leave room for the title bar and Windows' borders.
        room, (width, height) = self.screen().availableGeometry(), self.memory.size()
        self.resize(min(width, room.width() - 16), min(height, room.height() - 40))
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)

        self.plan_timer = QTimer(self, singleShot=True, interval=200)
        self.plan_timer.timeout.connect(self._make_plan)
        self.redraw_timer = QTimer(self, singleShot=True, interval=40)
        self.redraw_timer.timeout.connect(lambda: self.model.redraw())

        self._build()
        self._menus()
        self.document.changed.connect(self._chain_changed)
        self.document.selected.connect(self._selected)
        self.document.stack.cleanChanged.connect(self._clean_changed)
        QApplication.styleHints().colorSchemeChanged.connect(self._restyle)
        self._show_all()
        self.panel.setFocus()

    # Building

    def _build(self):
        self.bar = QWidget(objectName="bar")
        self.bar.setFixedHeight(52)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(16, 0, 16, 0)
        row.setSpacing(8)

        def button(text, work, kind="plain"):
            made = tone(QPushButton(text), kind, "kind")
            made.clicked.connect(lambda: work())
            return made

        self.name_button = tone(MenuButton(), "name", "kind")
        self.save_chain_button = button("Save Chain", self.save_chain)
        self.save_chain_button.setToolTip("Save these steps in a file, to use them again. This saves no photos.")
        self.add_button = MenuButton("Add")
        self.add_button.setAccessibleName("Add photos or a folder")
        add_menu = QMenu(self.add_button)
        add_menu.addAction("Photos…", lambda: self.add_photos())
        add_menu.addAction("Folder…", lambda: self.add_folder())
        self.add_button.setMenu(add_menu)
        self.views = QWidget(objectName="views")
        self.views.setFixedHeight(32)
        both = QHBoxLayout(self.views)
        both.setContentsMargins(2, 2, 2, 2)
        both.setSpacing(0)
        self.photo_button = button("One Photo", lambda: self.show_view("photo"))
        self.results_button = button("All Results", lambda: self.show_view("results"))
        for b in (self.photo_button, self.results_button):
            b.setCheckable(True)
            both.addWidget(b)
        self.photo_button.setChecked(True)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.line1, self.line2 = QLabel(), tone(QLabel(), "muted")
        for label in (self.line1, self.line2):
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            label.setTextFormat(Qt.TextFormat.PlainText)
            words.addWidget(label)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.save_button = button("Save Photos", self.save_files, "main")
        self.retry_button = button("Retry Failed", self.retry)
        self.show_button = button("Show Files", self.show_files)
        self.undo_button = button("Undo Save", self.undo_save)
        self.cancel_button = button("Cancel", self.cancel)
        for widget in (self.name_button, self.save_chain_button, self.add_button, self.views):
            row.addWidget(widget)
        row.addStretch(1)
        row.addLayout(words)
        for widget in (self.progress, self.save_button, self.retry_button, self.show_button, self.undo_button):
            row.addWidget(widget)
        row.addWidget(self.cancel_button)

        self.panel = ChainPanel(self.document, READY_MADE, self._where, self._matches)
        self.panel.add_step.connect(self.pick_step)
        self.panel.add_branch.connect(self.add_branch)
        self.panel.open_chain.connect(self.open_chain)
        self.panel.clear.connect(self.new_chain)
        self.panel.ready_made.connect(self.use_ready_made)
        self.panel.step_menu.connect(lambda point: self.step_menu.exec(point))
        self.panel.branch_menu.connect(self._branch_menu)
        self.panel.drawn.connect(self._chain_pictures)

        self.stage = Stage()
        self.stage.zoomed.connect(self._show_stage)
        self.model = Photos(self, self._cell)
        self.strip, self.results = Strip(self.model), Results(self.model)
        self.strip.selectionModel().currentChanged.connect(self._photo_chosen)
        self.results.opened.connect(self._open_result)
        one = QWidget()
        column = QVBoxLayout(one)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.stage, 1)
        column.addWidget(self.strip)
        self.pages = QStackedWidget()
        for page in (self._drop_page(button), one, self.results):
            self.pages.addWidget(page)

        body = QWidget()
        across = QHBoxLayout(body)
        across.setContentsMargins(0, 0, 0, 0)
        across.setSpacing(0)
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(self.panel, 1)
        foot = QWidget(objectName="foot")
        foot.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        foot.setFixedHeight(32)
        row = QHBoxLayout(foot)
        row.setContentsMargins(12, 0, 12, 0)
        self.version = f"v{__version__}"
        self.version_button = QPushButton(self.version, objectName="version")
        self.version_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.version_button.setToolTip("Check for updates")
        self.version_button.setAccessibleName(f"Version {self.version}")
        self.version_button.setAccessibleDescription("Check GitHub for a newer release.")
        self.version_button.clicked.connect(lambda: self.check_updates())
        row.addWidget(self.version_button)
        row.addStretch()
        left.addWidget(foot)
        across.addLayout(left)
        self.grip = Grip(self.panel)
        self.grip.moved.connect(self._set_panel)
        self.grip.reset.connect(lambda: self._set_panel(None))
        across.addWidget(self.grip)
        across.addWidget(self.pages, 1)
        whole = QWidget()
        down = QVBoxLayout(whole)
        down.setContentsMargins(0, 0, 0, 0)
        down.setSpacing(0)
        down.addWidget(self.bar)
        down.addWidget(body, 1)
        self.setCentralWidget(whole)

    def _drop_page(self, button):
        page = QFrame(objectName="drop")
        around = QVBoxLayout(page)
        around.setContentsMargins(24, 24, 24, 24)
        box = QFrame(objectName="dropBox")
        around.addWidget(box)
        column = QVBoxLayout(box)
        column.setSpacing(8)
        column.addStretch()
        for text, name in (("Drop photos or folders here", "big"), ("They stay on this computer", "text2")):
            column.addWidget(tone(QLabel(text), name), 0, Qt.AlignmentFlag.AlignHCenter)
        row = QHBoxLayout()
        row.setContentsMargins(0, 12, 0, 0)
        row.setSpacing(8)
        row.addStretch()
        row.addWidget(button("Add Photos", self.add_photos, "main"))
        row.addWidget(button("Add Folder", self.add_folder))
        row.addStretch()
        column.addLayout(row)
        column.addStretch()
        return page

    def _menus(self):
        def add(menu, text, work, keys=None):
            action = QAction(text, self)
            action.triggered.connect(lambda: work())
            if keys:
                action.setShortcut(QKeySequence(keys))
            menu.addAction(action)
            return action

        K, bar, d = QKeySequence.StandardKey, self.menuBar(), self.document
        file = bar.addMenu("File")
        chain_menu = QMenu(self)
        new = add(file, "New Chain", self.new_chain, K.New)
        open_ = add(file, "Open Chain…", self.open_chain, K.Open)
        self.recent_menu = file.addMenu("Open Recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        ready = file.addMenu("Ready-Made Chains")
        for name in READY_MADE:
            add(ready, name, lambda name=name: self.use_ready_made(name))
        save = add(file, "Save Chain", self.save_chain, K.Save)
        save_as = add(file, "Save Chain As…", self.save_chain_as, "Ctrl+Shift+S")

        def plain(action):
            """The same command without its shortcut, which is in the File menu."""
            chain_menu.addAction(action.text(), action.trigger)

        plain(new)
        plain(open_)
        chain_menu.addMenu(self.recent_menu)
        chain_menu.addMenu(ready)
        chain_menu.addSeparator()
        plain(save)
        plain(save_as)
        self.name_button.setMenu(chain_menu)
        file.addSeparator()
        self.add_action = add(file, "Add Photos…", self.add_photos, "Ctrl+Shift+O")
        self.folder_action = add(file, "Add Folder…", self.add_folder)
        self.remove_photo_action = add(file, "Remove Photos From List", self.remove_photos)
        self.remove_photo_action.setShortcuts([QKeySequence(Qt.Key.Key_Delete), QKeySequence(Qt.Key.Key_Backspace)])
        self.remove_photo_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        self.strip.addAction(self.remove_photo_action)
        self.strip.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.clear_action = add(file, "Remove All Photos From List", self.clear_photos)
        file.addSeparator()
        self.save_action = add(file, "Save Photos", self.save_files, "Ctrl+Return")
        self.show_action = add(file, "Show Files", self.show_files)
        self.undo_save_action = add(file, "Undo Last Save…", self.undo_save_later)
        file.aboutToShow.connect(self._file_menu_opens)
        file.addSeparator()
        leave = add(file, "Quit", self.close, K.Quit)
        leave.setMenuRole(QAction.MenuRole.QuitRole)

        edit = bar.addMenu("Edit")
        undo, redo = d.stack.createUndoAction(self, "Undo"), d.stack.createRedoAction(self, "Redo")
        undo.setShortcut(QKeySequence(K.Undo))
        redo.setShortcut(QKeySequence(K.Redo))
        edit.addActions([undo, redo])

        chain = bar.addMenu("Chain")
        self.pick_action = add(chain, "Add Step…", self.pick_step, "Ctrl+Shift+A")
        self.branch_action = add(chain, "Add Branch…", self.add_branch)
        self.vector_action = add(chain, "Size for PDF and SVG…", self.choose_vector_size)
        chain.addSeparator()
        self.up_action = add(chain, "Move Up", lambda: d.move_by(-1), "Alt+Up")
        self.down_action = add(chain, "Move Down", lambda: d.move_by(1), "Alt+Down")
        self.copy_action = add(chain, "Duplicate", d.duplicate, "Ctrl+D")
        self.note_action = add(chain, "Add Note…", self.edit_note)
        chain.addSeparator()
        self.switch_action = add(chain, "Switch Off", d.switch)
        self.remove_action = add(chain, "Remove Step", d.remove, "Ctrl+Backspace")
        self.step_menu = QMenu(self)
        self.step_menu.addActions([self.up_action, self.down_action, self.copy_action, self.note_action])
        self.step_menu.addSeparator()
        self.step_menu.addActions([self.switch_action, self.remove_action])

        view = bar.addMenu("View")
        group = QActionGroup(self)
        self.photo_action = add(view, "One Photo", lambda: self.show_view("photo"), "Ctrl+1")
        self.results_action = add(view, "All Results", lambda: self.show_view("results"), "Ctrl+2")
        for action in (self.photo_action, self.results_action):
            action.setCheckable(True)
            group.addAction(action)
        self.photo_action.setChecked(True)
        view.addSeparator()
        self.zoom_actions = [
            add(view, "Zoom In", lambda: self.stage.zoom_by(1.5), K.ZoomIn),
            add(view, "Zoom Out", lambda: self.stage.zoom_by(1 / 1.5), K.ZoomOut),
            add(view, "Zoom to 100 %", lambda: self.stage.set_zoom(1), "Ctrl+Shift+0"),
            add(view, "Fit Photo", lambda: self.stage.set_zoom(None), "Ctrl+0"),
        ]
        view.addSeparator()
        self.back_action = add(view, "Previous Photo", lambda: self.step_photo(-1), "Ctrl+[")
        self.next_action = add(view, "Next Photo", lambda: self.step_photo(1), "Ctrl+]")

        help_ = bar.addMenu("Help")
        logs = add(help_, "View Logs", self.view_logs)
        logs.setToolTip(f"Show the log file in {support.FILE_MANAGER}")
        help_.setToolTipsVisible(True)
        add(help_, "Report a Problem…", self.report_problem)
        help_.addSeparator()
        add(help_, "Check for Updates…", self.check_updates)
        add(help_, "Licences…", self.show_licences)
        about = add(help_, "About SnapBelt", self.show_about)
        about.setMenuRole(QAction.MenuRole.AboutRole)

    # Questions and messages. Tests replace ask().

    def ask(self, title, texts, buttons=("OK",), default=0):
        """Show a question. Returns the number of the button, or 0 for the first one, which is always safe.

        default is the button that Enter presses. Leave it at 0 where another button changes or removes files.
        """
        return self.talk(title, texts, buttons, default=default)

    def talk(self, title, texts, buttons=("Close",), window=None, more="", details="", default=0):
        """A dialog. more is the name of a button that opens details, a long text."""
        if texts and title.startswith(("SnapBelt could", "SnapBelt cannot")):
            log.warning("Told the user: %s: %s", title, " ".join(texts))
        dialog = QDialog(self)
        dialog.setWindowTitle(window or title)
        dialog.setAccessibleName(title)
        column = QVBoxLayout(dialog)
        column.setContentsMargins(24, 24, 24, 24)
        column.setSpacing(12)
        for text, name in [(title, "ask"), *((t, "text2") for t in texts)]:
            label = tone(QLabel(text), name)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setFixedWidth(392)
            column.addWidget(label)
        row = QHBoxLayout()
        row.setContentsMargins(0, 8, 0, 0)
        row.setSpacing(8)
        if details:
            text = QPlainTextEdit(details)
            text.setReadOnly(True)
            text.setAccessibleName(more or title)
            text.setMinimumSize(392 if more else 620, 200 if more else 420)
            column.addWidget(text, 1)
            if more:
                text.hide()
                toggle = tone(QPushButton(more), "quiet", "kind")
                toggle.setCheckable(True)
                toggle.setAutoDefault(False)
                toggle.toggled.connect(lambda on: (text.setVisible(on), dialog.adjustSize()))
                row.addWidget(toggle)
        row.addStretch()
        for number, text in enumerate(buttons):
            button = tone(QPushButton(text), "main" if number == default else "plain", "kind")
            button.clicked.connect(lambda _=False, number=number: dialog.done(number))
            button.setAutoDefault(number == default)
            button.setDefault(number == default)
            if number == default:
                first = button
            row.addWidget(button)
        column.addLayout(row)
        first.setFocus()
        return dialog.exec()

    def ask_text(self, title, label, text):
        """Ask for one line of text. Returns None if the user cancels."""
        value, ok = QInputDialog.getText(self, title, label, QLineEdit.EchoMode.Normal, text)
        return value.strip() if ok else None

    # Long tasks

    def _start(self, mode, work, done):
        """Run work(task) in the background. The bar shows it, with Cancel."""
        task = self._background(work, done, self._task_failed, self._task_stopped)
        self.mode, self.task, self.began, self.undone = mode, task, time.monotonic(), ""
        if mode != SAVING:  # that follows CHECKING, which already hid the button
            self.came_from = self.focusWidget()
        task.progress.connect(self._show_progress)
        self._show_progress(0, 0, "")
        self._show_bar()
        task.start()

    def _background(self, work, done, failed, stopped=lambda: None):
        task = Task(work, self)
        self.tasks.add(task)
        for signal, then in ((task.done, done), (task.failed, failed), (task.stopped, stopped)):
            signal.connect(lambda *result, then=then: self._finish(task, then, result))
        return task

    def _finish(self, task, then, result):
        self.tasks.discard(task)
        ours = task is self.task
        if ours:
            self.task, self.mode = None, IDLE
        then(*result)
        task.deleteLater()
        self._show_bar()
        if ours and self.mode == IDLE and self.came_from in (self.save_button, self.retry_button, self.undo_button):
            # The button was hidden during the task, so the keyboard went to another control.
            (self.save_button if self.save_button.isVisible() else self.show_button).setFocus()

    def _task_failed(self, text):
        self.ask("SnapBelt could not do this", [text])

    def _task_stopped(self):
        self._plan_soon()

    def cancel(self):
        if self.task:
            self.task.cancel.set()
            self.cancel_button.setEnabled(False)
            self.line2.setText("Stopping…")

    def _show_progress(self, done, total, text):
        if self.task and self.task.cancel.is_set():
            return
        self.progress.setRange(0, total)
        self.progress.setValue(done)
        first = {
            ADDING: f"Found {many(done, 'photo')}" if done else "Looking for photos",
            CHECKING: f"Checking {done:,} of {total:,}" if total else "Checking",
            SAVING: f"Saved {done:,} of {many(total, 'photo')}" if total else "Saving",
            UNDOING: f"Undoing {done:,} of {total:,}" if total else "Undoing",
        }.get(self.mode, "")
        past = time.monotonic() - getattr(self, "began", 0)
        if self.mode == SAVING and 0 < done < total and past > 1:
            left = round(past / done * (total - done)) or 1
            first += f", {left} s left" if left < 90 else f", {round(left / 60)} min left"
        self.line1.setText(first)
        self.line2.setText(text)

    # Photos

    def add_photos(self):
        endings = " ".join(f"*{e}" for e in sorted(OPENS))
        paths, _ = QFileDialog.getOpenFileNames(self, "Add Photos", "", f"Images ({endings})")
        self.add_paths(paths)

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Add Folder")
        self.add_paths([folder] if folder else [])

    def add_paths(self, paths):
        """Add images, and the images in folders and their subfolders."""
        if not paths or self.mode != IDLE:
            return
        paths, known = [Path(p) for p in paths], {(s.path.resolve(), s.page) for s in self.sources}

        def work(task):
            found = find_images(paths, True, lambda number: task.report(number, 0))
            return len(found), [s for s in found if (s.path.resolve(), s.page) not in known]

        def done(result):
            number, new = result
            log.info("Added %d of %d images found in %d items, in %.1f s",
                     len(new), number, len(paths), time.monotonic() - self.began)  # fmt: skip
            if not number:
                self.ask(
                    "No photos were found there",
                    ["SnapBelt opens JPEG, PNG, HEIC, TIFF, camera RAW, PDF, SVG and more."],
                )
            elif new:
                self.set_photos(self.sources + new, self.photo if self.sources else 0)

        self._start(ADDING, work, done)

    def set_photos(self, sources, photo=0):
        count = len(sources)
        self.sources = [s.again(i, count) for i, s in enumerate(sources, 1)]
        for source in self.sources:
            source.vector = self.document.chain.vector
        self.photo = max(0, min(photo, count - 1))
        self._forget_run()
        self.plan = None
        self._show_all()

    def remove_photos(self):
        gone = {index.data(SOURCE) for index in self.strip.selectionModel().selectedIndexes()} or {self.photo}
        if self.sources and self.mode == IDLE:
            kept = [s for i, s in enumerate(self.sources) if i not in gone]
            self.set_photos(kept, min(gone))

    def clear_photos(self):
        if self.mode == IDLE:
            self.set_photos([])

    def step_photo(self, by):
        if self.sources:
            row = self.model.order.index(self.photo) + by
            if 0 <= row < len(self.sources):
                self.strip.setCurrentIndex(self.model.index(row, 0))

    def _photo_chosen(self, index, _=None):
        if index.isValid():
            self.photo = index.data(SOURCE)
            self._show_stage()
            self._chain_pictures()
            self.panel.show_where()

    def _show_current(self):
        if self.sources:
            index = self.model.index(self.model.order.index(self.photo), 0)
            choose = QItemSelectionModel.SelectionFlag.ClearAndSelect
            self.strip.selectionModel().setCurrentIndex(index, choose)
            self.strip.scrollTo(index)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and self.mode == IDLE:
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        event.acceptProposedAction()
        chains = [p for p in paths if p.suffix.lower() == SUFFIX]
        # Let the other program finish the drag before a question can open.
        QTimer.singleShot(0, lambda: self._dropped(chains, [p for p in paths if p not in chains]))

    def _dropped(self, chains, photos):
        if chains:
            self.open_path(chains[0])
        self.add_paths(photos)

    # The chain

    def _may_leave(self):
        """Offer to save a changed chain. Returns False if the user wants to stay."""
        if not self.document.dirty or not (self.document.chain.steps or self.document.chain.branches):
            return True
        name = self.document.chain.name or "New chain"
        answer = self.ask(
            f"Save the changes to “{name}”?", ["They are lost if you do not."], ("Cancel", "Don’t Save", "Save"), 2
        )
        return answer == 1 or (answer == 2 and self.save_chain())

    def new_chain(self):
        if self._may_leave():
            self.document.open(Chain())

    def use_ready_made(self, name):
        if self._may_leave():
            self.document.open(Chain(name, deepcopy(READY_MADE[name][1])))

    def open_chain(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Chain", "", f"SnapBelt chains (*{SUFFIX})")
        if path:
            self.open_path(Path(path))

    def open_path(self, path):
        if not self._may_leave():
            return
        try:
            chain = Chain.load(path)
        except SnapBeltError as error:
            log.warning("The chain %s could not be opened: %s", path, error)
            self.ask("The chain could not be opened", [str(error)])
            return
        log.info("Opened the chain %s", path)
        chain.name = path.stem  # the file may have been renamed
        self.document.open(chain, path)
        self.memory.remember(path)

    def save_chain(self):
        return self._write_chain(self.document.path) if self.document.path else self.save_chain_as()

    def save_chain_as(self):
        name = (self.document.chain.name or "New chain") + SUFFIX
        path, _ = QFileDialog.getSaveFileName(self, "Save Chain", name, f"SnapBelt chains (*{SUFFIX})")
        if not path:
            return False
        path = Path(path)
        return self._write_chain(path if path.suffix.lower() == SUFFIX else path.with_name(path.name + SUFFIX))

    def _write_chain(self, path):
        try:
            self.document.save(path)
        except OSError as error:
            log.warning("The chain could not be saved: %s", error)
            self.ask("The chain could not be saved", [error.strerror or str(error)])
            return False
        log.info("Saved the chain %s", path)
        self.memory.remember(path)
        self._show_bar()
        return True

    def _fill_recent(self):
        self.recent_menu.clear()
        for path in self.memory.recent():
            self.recent_menu.addAction(Path(path).stem, lambda path=path: self.open_path(Path(path)))
        if self.recent_menu.isEmpty():
            self.recent_menu.addAction("None Yet").setEnabled(False)

    def pick_step(self):
        step = self.document.step
        branch = self.document.at[0]
        last = step and self.document.at[1] == len(self.document.steps(branch)) - 1
        # A step added after the last Save goes before it, so do not promise a place there.
        where = f" after {step.label}" if step and not (last and step.type and step.type.output) else ""
        if not step and branch is not None:
            where = f" to {self.document.chain.branches[branch].name}"
        self.picker = Picker(self, f"Add a step{where}")
        self.picker.chosen.connect(self.document.add)
        self.picker.open_at(self, self.panel.mapToGlobal(QPoint(12, 12)))

    def add_branch(self):
        name = self.document.free_name()
        while True:
            name = self.ask_text("Add Branch", "Name:", name)
            if name is None:
                return
            problem = self.document.name_problem(name)
            if not problem:
                self.document.add_branch(name)
                return
            self.ask(problem, ["Each branch needs its own name."])

    def _branch_menu(self, number, point):
        d, menu = self.document, QMenu(self)
        branch = d.chain.branches[number]

        def rename():
            name = branch.name
            while True:
                name = self.ask_text("Rename Branch", "Name:", name)
                if name is None:
                    return
                problem = d.name_problem(name, number)
                if not problem:
                    d.rename_branch(number, name)
                    return
                self.ask(problem, ["Each branch needs its own name."])

        def flip(what, label):
            d.change_branch(number, label, lambda b: setattr(b, what, not getattr(b, what)))

        menu.addAction("Rename…", rename)
        menu.addAction("Duplicate Branch", lambda: d.duplicate_branch(number))
        up = menu.addAction("Move Branch Up", lambda: d.move_branch(number, number - 1))
        up.setEnabled(number > 0)
        down = menu.addAction("Move Branch Down", lambda: d.move_branch(number, number + 2))
        down.setEnabled(number + 1 < len(d.chain.branches))
        original = menu.addAction("Start From the Original Photo", lambda: flip("from_original", "Change Branch Start"))
        original.setCheckable(True)
        original.setChecked(branch.from_original)
        menu.addSeparator()
        words = "Switch Off Branch" if branch.on else "Switch On Branch"
        menu.addAction(words, lambda: flip("on", words))
        menu.addAction("Remove Branch", lambda: d.remove_branch(number))
        menu.exec(point)

    def edit_note(self):
        if self.document.step:
            text = self.ask_text("Note", "Note for this step:", self.document.step.note)
            if text is not None:
                self.document.note(text)

    def choose_vector_size(self):
        """PDF and SVG files have no size in pixels. The chain says how large they open."""
        label = f"Longest side of each PDF page or SVG, in pixels ({SMALLEST} to {LARGEST:,}):"
        text = self.ask_text("Size for PDF and SVG", label, str(self.document.chain.vector))
        if text is None:
            return
        text = text.replace(",", "").removesuffix("px").strip()
        if not text.isdecimal() or not SMALLEST <= int(text) <= LARGEST:
            self.ask("The size was not changed", [f"Type a whole number from {SMALLEST} to {LARGEST:,}."])
            return
        self.document.edit("Change Size for PDF and SVG", lambda chain: setattr(chain, "vector", int(text)), keep=True)

    def _chain_changed(self, rebuild):
        for source in self.sources:
            source.vector = self.document.chain.vector
        self._forget_run()
        self._show_actions()
        self._plan_soon()
        self._show_stage()
        if not rebuild:
            self._chain_pictures()
        self._show_columns()
        self._show_bar()

    def _selected(self):
        self._show_actions()
        self._show_stage()

    # What a save would do

    def _plan_soon(self):
        self.plan_timer.start()

    def _make_plan(self):
        """Work out in the background what would be saved. This changes nothing."""
        if self.planner:
            self.planner.cancel.set()
            self.planner = None
        if self.mode in (CHECKING, SAVING, UNDOING):
            return
        problems = self.document.chain.problems()
        self.plan_problem = problems[0] if problems else ""
        if problems or not self.sources:
            self.plan = None
            self._planned()
            return
        chain, sources = deepcopy(self.document.chain), list(self.sources)

        def done(plan):
            if self.planner is task:
                self.planner, self.plan = None, plan
                self._planned()

        def failed(text):
            if self.planner is task:
                self.planner, self.plan, self.plan_problem = None, None, text
                self._planned()

        task = self.planner = self._background(lambda t: make_plan(chain, sources, cancel=t.cancel), done, failed)
        task.start()

    def _where(self, at):
        """Where the step at a place puts its files, in words. None while the plan is being made."""
        step = self.document.steps(at[0])[at[1]]
        if not step.type or not any(f.key == "folder" for f in step.type.fields):
            return ""
        verb = "Moves" if step.type.original == MOVE else "Saves"
        if self.sources and not self.plan and not self.plan_problem:
            return None
        if self.plan:
            place, index = Document.place(self.document.chain, at), self.sources[self.photo].index
            folders = {i: ts[0].path.parent for (i, p), ts in self.plan.targets.items() if p == place and ts[0].path}
            if folders:
                here = folders.get(index) or next(iter(folders.values()))
                more = " Other photos go to other folders." if len(set(folders.values())) > 1 else ""
                return f"{verb} to {here}{'.' if more else ''}{more}"
        text = str(step.full_settings()["folder"]).strip()
        if Path(text).expanduser().is_absolute():
            return f"{verb} to {text.replace('{{', '{').replace('}}', '}')}"
        if verb == "Moves":
            return f"Moves to a folder “{text}” beside each photo" if text else "Stays in its own folder"
        whose = "the first photo" if step.type.collects else "each photo"
        inside = f"“{text}”, in a SnapBelt folder" if text else "a SnapBelt folder"
        return f"Saves to {inside} beside {whose}"

    def _matches(self, at):
        """How many photos the Filter at a place keeps, in words. None while the plan is being made."""
        if self.sources and not self.plan and not self.plan_problem:
            return None
        found = self.plan.filtered.get(Document.place(self.document.chain, at)) if self.plan else None
        return f"{found[0]:,} of {many(sum(found), 'photo')} match" if found else ""

    def _planned(self):
        self.panel.show_where()
        self._show_columns()
        self._show_bar()
        step = self.document.step
        if step and step.type and step.type.whole:
            self._show_stage()  # the plan says which photos go into the file

    def _outputs(self):
        """Every step that saves files, as (place, selection, title)."""
        chain, found = self.document.chain, []
        for branch in [None, *range(len(chain.branches))]:
            if branch is not None and not chain.branches[branch].on:
                continue
            steps = [(n, s) for n, s in enumerate(self.document.steps(branch)) if s.on and s.type and s.type.output]
            title = "Result" if branch is None else chain.branches[branch].name
            count = 0
            for number, step in steps:
                at = branch, number
                count += not step.type.original
                words = title if count == 1 else f"{title} {count}"
                if step.type.original or (len(steps) > 1 and step.kind not in ("save", "save-web")):
                    words = step.label  # it says more than the name of the branch
                found.append((Document.place(chain, at), at, words))
        return found

    def _count_words(self, new, replaced, moved, gone, more):
        files = f"{new:,} or more files" if more else many(new, "file")
        parts = files, f"replaces {replaced:,}", f"moves {moved:,}", f"deletes {gone:,}"
        words = ", ".join(w for w, n in zip(parts, (new, replaced, moved, gone), strict=True) if n)
        return words or ("no files" if self.plan else "")

    def _show_columns(self):
        """The columns of All Results, and the number of files for each branch."""
        self.outputs, counts, titles = self._outputs(), {}, []
        for place, (branch, _), title in self.outputs:
            new, replaced, moved, gone = (
                len(self.plan.files(*actions, place=place)) if self.plan else 0
                for actions in ((CREATE, LATER), (REPLACE,), (MOVE,), (DELETE,))
            )
            here = new, replaced, moved, gone, bool(self.plan and self.plan.more(place))
            counts[branch] = tuple(map(sum, zip(counts.get(branch, (0,) * 5), here, strict=True)))
            titles.append(f"{title}   {self._count_words(*here)}")
        self.panel.show_counts({branch: self._count_words(*numbers) for branch, numbers in counts.items()})
        self.reasons = {}
        stops = [(f, "problem") for f in self.plan.failed] if self.plan else []
        stops += [(f, "stopped") for f in self.plan.skipped] if self.plan else []
        if self.report:
            stops = [(f, "problem") for f in self.report.failed] + [(f, "stopped") for f in self.report.skipped]
        for (source, branch, why), kind in stops:
            self.reasons[source.index, branch] = kind, why
            for shared in [*self.plan.shared, *self.plan.unshared] if self.plan else ():
                if shared.place == branch and source.index in (indexes := [s.index for s in shared.members]):
                    # The file is missing for all its photos.
                    self.reasons.update({(i, branch): (kind, why) for i in indexes if (i, "") not in self.reasons})
        first = {i - 1 for (i, _), (kind, _) in self.reasons.items() if kind == "problem"} if self.report else ()
        if self.model.show(self.sources, titles, first):
            self._show_current()

    # Drawing. Everything slow happens in Previews, and _drawn puts it on screen.

    def _photo_key(self, source):
        size = self.document.chain.vector if source._header and source._header["own"] else 0
        return str(source.path), source.page, size, self.versions.get(source.path, 0)

    @staticmethod
    def _chain_text(chain):
        return json.dumps(chain.to_dict()["steps"] + chain.to_dict()["branches"], sort_keys=True, default=str)

    def _list_picture(self, key, work):
        """A picture for a list. A job whose row has scrolled far away is dropped."""
        self.recent_keys.pop(key, None)
        self.recent_keys[key] = True
        while len(self.recent_keys) > 120:
            self.recent_keys.pop(next(iter(self.recent_keys)))
        return self.previews.get(key, work, Previews.LIST, lambda: key in self.recent_keys)

    def _cell(self, number, column, draw=True):
        """One place in the strip or in All Results."""
        source, opened = self.sources[number], self.opened
        whole = self.reasons.get((source.index, ""))
        photo = self._photo_key(source)
        if column == 0:
            cell = Cell(source.title, pixels(source.shape) if source._header else "")
            if source.path in self.gone:
                cell.detail = f"In the {TRASH}"
                return cell
            made = None
            if draw:
                key = ("photo", *photo)
                made = self._list_picture(key, lambda: paint_photo(source, 420, opened))
            if isinstance(made, SnapBeltError):
                cell.problem = str(made)
            elif made is not None:
                cell.image = made.first[0]
            if whole and whole[0] == "problem" and source._header is None:
                cell.problem = whole[1]
            if cell.problem:
                cell.detail = "Not opened"
            return cell
        place, at, _ = self.outputs[column - 1]
        cell = Cell(at=at)
        reason = whole or self.reasons.get((source.index, place.rpartition("/")[0]))
        reason = reason or self.reasons.get((source.index, place))
        if reason:
            setattr(cell, *reason)
            return cell
        targets = self.plan.targets.get((source.index, place)) if self.plan else None
        if targets:
            target = targets[0]
            words = [pixels(target.shape)]
            if target.action in (MOVE, DELETE):
                done = bool(self.report)
                words = [("Moved" if done else "Moves") + f" to the {TRASH}"]
                if target.action == MOVE:
                    here = target.path is None or target.path.parent == target.source.path.parent
                    words = ["Renamed" if done else "New name"] if here else [
                        ("Moved" if done else "Moves") + f" to {target.path.parent.name}"
                    ]  # fmt: skip
            cell.title = target.path.name if target.path else "Named when it is saved"
            if target.action in (MOVE, DELETE):
                pass
            elif target.path in self.saved:
                words.append("saved")
            elif target.action == REPLACE:
                words.append("replaces the original" if target.path == source.path else "replaces a file")
            elif target.action == LEAVE:
                words.append("already there, left alone")
            if target.shared:
                inside = [s.index for s in target.shared.members
                          if self.plan.targets.get((s.index, place), [None])[0] is target]  # fmt: skip
                if source.index in inside:
                    words[0] = f"Photo {inside.index(source.index) + 1:,} of {len(inside):,} in this file"
            elif len(targets) > 1:
                words[0] = f"and {many(len(targets) - 1, 'more file')}"
            elif target.several:
                words = ["One file or more"]
            cell.detail = ", ".join(w for w in words if w)
        kind = self.document.steps(at[0])[at[1]].type.original
        if draw and kind and kind != DELETE:  # these work on the untouched file, so that is what they show
            made = self._list_picture(("photo", *photo), lambda: paint_photo(source, 420, opened))
            if made is not None and not isinstance(made, SnapBeltError):
                cell.image = made.first[0]
        elif draw and not kind:
            chain = deepcopy(self.document.chain)
            key = ("row", *photo, source.index, source.count, self._chain_text(chain))
            made = self._list_picture(key, lambda: paint_looks(chain, source, 420, opened))
            if made and not isinstance(made, SnapBeltError) and place in made:
                cell.image = made.output(place)
        return cell

    def _chain_pictures(self):
        """The small pictures beside the steps."""
        heads = self.panel.heads
        if not self.sources:
            for head in heads.values():
                head.show_image(None)
            return
        source, chain, opened = self.sources[self.photo], self.document.chain, self.opened
        key = self.chain_key = ("chain", *self._photo_key(source), source.index, source.count, self._chain_text(chain))
        copy = deepcopy(chain)
        made = self.previews.get(
            key, lambda: paint_looks(copy, source, 160, opened), Previews.CHAIN, lambda: self.chain_key == key
        )
        if made is None:
            return
        for at, head in heads.items():
            if isinstance(made, SnapBeltError):
                head.show_image(None)
            else:
                here, _ = self._around(made, at)
                place = Document.place(chain, at)
                drawn = made.sketches.get(place) if self.document.steps(at[0])[at[1]].on else None
                head.show_image((drawn or here)[0] if here else None)

    def _around(self, made, at):
        """The picture after a step, and the one before it. None if the photo does not get that far."""
        chain, (branch, number) = self.document.chain, at
        route = [] if branch is not None and chain.branches[branch].from_original else [(None, chain.steps)]
        if branch is None:
            route = [(None, chain.steps[: number + 1])]
        else:
            route.append((branch, chain.branches[branch].steps[: number + 1]))
        after = before = made.first
        for part, steps in route:
            for n, step in enumerate(steps):
                before = after
                if step.on:
                    after = made.get(Document.place(chain, (part, n)))
                    if after is None:
                        return None, before
        return after, before

    def _route(self, at):
        """The steps that a photo goes through, up to one step."""
        chain, (branch, number) = self.document.chain, at
        if branch is None:
            return chain.steps[: number + 1]
        first = [] if chain.branches[branch].from_original else chain.steps
        return [*first, *chain.branches[branch].steps[: number + 1]]

    def _limit(self):
        """How detailed the large preview must be, in steps so that resizing the window does not redo it."""
        step = self.document.step
        if self.stage.zoom and not (step and step.type and step.type.whole):
            return MOST_DETAIL
        edge = max(self.stage.width(), self.stage.height()) * self.stage.devicePixelRatioF()
        return max(800, min(3200, int(-(-edge // 800) * 800)))

    def _show_stage(self):
        if not self.sources:
            return
        source, at, opened = self.sources[self.photo], self.document.at, self.opened
        step = self.document.step
        chain = up_to(deepcopy(self.document.chain), *at) if step else Chain(vector=self.document.chain.vector)
        for number, earlier in enumerate(self._route(at) if step else ()):
            if earlier.on and marked(earlier):
                here = number == len(self._route(at)) - 1
                self.stage_key = None
                self.stage.show_message(
                    "Fix the setting in red to see this photo" if here else f"Fix {earlier.label} to see this photo"
                )
                self.stage.show_words(source.title, "")
                return
        limit = self._limit()
        key = self.stage_key = (
            "stage", *self._photo_key(source), source.index, source.count, self._chain_text(chain), at, limit
        )  # fmt: skip
        made = self.previews.get(
            key,
            lambda: paint_looks(chain, source, limit, opened, 2 if limit == MOST_DETAIL else 0),
            Previews.STAGE,
            lambda: self.stage_key == key,
        )
        name = source.title
        if source.path in self.gone:
            self.stage.show_message(f"This photo is in the {TRASH}. Undo puts it back.")
            self.stage.show_words(name, "")
            return
        if step and step.on and step.type and step.type.whole and made and not isinstance(made, SnapBeltError):
            made = self._show_whole(source, step, at, chain, limit, made)
        if made is None:
            self.stage.show_words(name, "Updating…")
            return
        if isinstance(made, SnapBeltError):
            self.stage.show_message(str(made), bad=True)
            self.stage.show_words(name, "")
            return
        if not step:
            self.stage.show_photo(after=made.first[0], sizes=(None, self._real(made.first[1])))
            self.stage.show_words(name, f"Original: {pixels(made.first[1])}")
            return
        after, before = self._around(made, at)
        if after is None:
            reasons = [*made.failed.values()], [*made.skipped.values()]
            text = reasons[0][0] if reasons[0] else f"This photo stops here. {(reasons[1] or [''])[0]}"
            self.stage.show_message(text, bad=bool(reasons[0]))
            self.stage.show_words(name, "")
            return
        drawn = made.sketches.get(Document.place(self.document.chain, at)) if step.on else None
        if drawn:
            grow = after[1].width / max(1, after[0].width())
            size = QSize(round(drawn[0].width() * grow), round(drawn[0].height() * grow))
            self.stage.show_photo(after=drawn[0], sizes=(None, size))
            self.stage.show_words(name, f"{step.label}: {drawn[1]}")
            return
        sizes = self._real(before[1]), self._real(after[1])
        compare = step.type.compare if step.type and step.on else "after"
        if compare == "split":
            self.stage.show_photo(before[0], after[0], sizes=sizes)
        elif compare == "frame" and after[2]:
            self.stage.show_photo(before=before[0], frame=after[2], sizes=sizes)
        else:
            self.stage.show_photo(after=after[0], sizes=sizes)
        words = f"After {step.label.lower()}: " if step.on else f"{step.label} is switched off: "
        cleared = ". The selection ends here" if self.document.chain.selections().get(at) == "clears" else ""
        self.stage.show_words(name, words + pixels(after[1], after[3]) + cleared)

    def _show_whole(self, source, step, at, chain, limit, made):
        """Add the preview of a file made from many photos. None while it is being made."""
        place = Document.place(self.document.chain, at)
        if place not in made or (self.plan is None and not self.plan_problem):
            return made if place not in made else None
        members = [source] if self.plan else self.sources  # no plan: another step is not ready yet
        for shared in self.plan.shared if self.plan else ():
            if shared.place == place and source.index in (inside := [s.index for s in shared.members]):
                here = step.type.page(inside.index(source.index), shared.values)
                members = [s for n, s in enumerate(shared.members) if step.type.page(n, shared.values) == here]
        key = self.whole_key = ("whole", self._chain_text(chain), at, limit,
                                tuple((*self._photo_key(s), s.index, s.count) for s in members))  # fmt: skip
        opened = self.opened

        def tick():
            if self.whole_key != key:
                raise Overtaken

        whole = self.previews.get(
            key,
            lambda: paint_together(chain, place, members, limit, opened, tick),
            Previews.STAGE,
            lambda: self.whole_key == key,
        )
        if whole is None or isinstance(whole, SnapBeltError):
            return whole
        both = Pictures()
        both.update(made)
        both.first, both.sketches = made.first, {**made.sketches, **whole.sketches}
        return both

    @staticmethod
    def _real(shape):
        return QSize(shape.width, shape.height)

    def _drawn(self, key):
        if key in (self.stage_key, self.whole_key):
            self._show_stage()
        elif key == self.chain_key:
            self._chain_pictures()
        elif not self.redraw_timer.isActive():
            self.redraw_timer.start()

    # Saving

    def _fresh(self, sources):
        """The same photos, but read again, in case a file changed since it was added."""
        return [replace_source(s) for s in sources]

    def save_files(self, sources=None, only=None):
        if self.mode != IDLE or not self.sources:
            return
        problems = self.document.chain.problems()
        if problems:
            self.ask("The chain is not ready", problems[:5])
            return
        chain, sources = deepcopy(self.document.chain), self._fresh(sources or self.sources)

        def work(task):
            return make_plan(
                chain,
                sources,
                on_progress=lambda done, total, s: task.report(done, total, s.title),
                cancel=task.cancel,
                only=only,
            )

        self._start(CHECKING, work, lambda plan: self._confirm(plan, bool(only)))

    def _confirm(self, plan, again):
        """Ask before anything is replaced, then save."""
        if plan.changes:
            originals = {s.path for s in plan.sources}
            old = sum(t.path in originals for t in plan.replaces)
            files = len(plan.replaces) - old
            what = and_list([many(n, w) for n, w in ((old, "original"), (files, "file")) if n])
            new = len(plan.new)

            def some(targets):
                more = len(targets) - 3
                names = [t.source.path.name if t.action in (MOVE, DELETE) else t.path.name for t in targets[:3]]
                return ", ".join(names) + (f" and {more:,} more" if more > 0 else "")

            texts, tasks, verbs = [], [], []
            if plan.replaces:
                texts.append(f"This saves over {some(plan.replaces)}.")
                tasks.append(f"replace {what}")
                verbs.append("Replace")
            if plan.moves:
                texts.append(f"This renames or moves {some(plan.moves)}.")
                tasks.append(f"move {many(len(plan.moves), 'original')}")
                verbs.append("Move")
            if plan.deletes:
                texts.append(f"This moves {some(plan.deletes)} to the {TRASH}.")
                tasks.append(f"delete {many(len(plan.deletes), 'original')}")
                verbs.append("Delete")
            if new:
                texts[-1] += f" It also makes {self._new_words(plan)}."
            title = and_list(tasks)
            yes = f"{verbs[0]} and Save" if new or plan.replaces else verbs[0]
            if self.ask(f"{title[:1].upper()}{title[1:]}?", [*texts, KEPT], ("Cancel", yes)) != 1:
                self._plan_soon()
                return
        data = self._data()
        if not data:
            return
        join = self.report.record if again and self.report else None
        log.info("Saving from %s%s: %d new, %d replaced, %d moved, %d deleted. Chain: %s",
                 many(len(plan.sources), "image"), " (retry)" if again else "", len(plan.new), len(plan.replaces),
                 len(plan.moves), len(plan.deletes), chain_words(plan.chain))  # fmt: skip

        def work(task):
            def tell(done, total, source):
                task.tell(done, total, getattr(source, "title", source.path.name))

            return run(plan, data, {t.action for t in plan.changes}, cancel=task.cancel, on_progress=tell, join=join)

        self._start(SAVING, work, lambda report: self._saved(plan, report, again))

    def _data(self):
        """The data folder. Undo needs it, so nothing is saved without it."""
        try:
            self.data_folder = datafolder.open_folder(self.data_folder)
        except SnapBeltError as error:
            return self.choose_data(str(error))
        return self.data_folder

    def choose_data(self, problem):
        """Offer another data folder for this session."""
        use = "SnapBelt keeps its settings and Undo files there. A folder you choose here is used until you quit."
        if self.ask("SnapBelt cannot use its data folder", [problem, use], ("Cancel", "Choose Folder"), 1) != 1:
            return None
        folder = QFileDialog.getExistingDirectory(self, "Choose a Data Folder")
        if not folder:
            return None
        try:
            self.data_folder = datafolder.open_folder(Path(folder) / datafolder.NAME)
            app_log.start(self.data_folder)
        except SnapBeltError as error:
            self.ask("SnapBelt cannot use that folder", [str(error)])
            return None
        return self.data_folder

    def _saved(self, plan, report, again):
        log_report(report)
        if again and self.report:
            old = self.report
            report = replace(
                report,
                created=old.created + report.created,
                replaced=old.replaced + report.replaced,
                moved=old.moved + report.moved,
                deleted=old.deleted + report.deleted,
                left=old.left + report.left,
                skipped=old.skipped + report.skipped,
            )
            self.plan.targets.update({k: v for k, v in plan.targets.items() if v})
        else:
            self.plan = plan
        for source in plan.sources:
            self.sources[source.index - 1]._header = source._header
        self.report, self.saved = report, {*report.created, *report.replaced}
        self.gone = set(report.deleted)
        self._follow(dict(report.moved))
        if report.moved or report.deleted:
            self._show_stage()
        if report.failed:
            self.show_view("results")
        self._show_columns()
        if report.failed:
            self.results.scrollToTop()

    @staticmethod
    def _new_words(plan):
        return f"{len(plan.new):,} or more new files" if plan.more() else many(len(plan.new), "new file")

    def _follow(self, moves):
        """Keep showing photos whose files were renamed or moved."""
        for source in self.sources:
            if source.path in moves:
                source.path = moves[source.path]

    def retry(self):
        if self.report and self.report.failed:
            only = retry_of(self.plan, self.report)
            self.save_files([s for s in self.sources if s.index in only], only)

    def show_files(self):
        files = (
            [*self.report.created, *self.report.replaced, *(new for _, new in self.report.moved)] if self.report else []
        )
        path = next((p for p in files if p.exists()), None)
        if not path:
            return
        try:
            support.reveal(path)
        except OSError as error:
            log.warning("%s did not open: %s", support.FILE_MANAGER, error)
            self.ask(f"SnapBelt could not open {support.FILE_MANAGER}", [f"The file is at {path}."])

    # Help

    def view_logs(self):
        path = app_log.file()
        app_log.flush()
        try:
            if not path:
                raise OSError("there is no log file")
            support.reveal(path)
        except OSError as error:
            log.warning("View Logs failed: %s", error)
            path = path or (self.data_folder or datafolder.app_folder() / datafolder.NAME) / app_log.NAME
            texts = [f"The log file could not be shown. ({error.strerror or error})", f"It belongs at {path}."]
            if self.talk("View Logs", texts, ("Close", "Copy Path")) == 1:
                QApplication.clipboard().setText(str(path))

    def report_problem(self):
        """Open the bug form in the browser. The user sends it there, or not."""
        log.info("Opened the bug form in the browser")
        QDesktopServices.openUrl(QUrl(support.report_url()))

    def check_updates(self):
        button = self.version_button
        if not button.isEnabled():
            return  # a check is already running
        button.setEnabled(False)
        button.setText("checking…")

        def restore():
            button.setText(self.version)
            button.setEnabled(True)

        def work(_):
            try:
                return update_check.check()
            except update_check.UpdateError as error:
                return error

        def done(result):
            restore()
            title = "Check for updates"
            if isinstance(result, update_check.UpdateError):
                self.talk("The check did not work", [str(result)], window=title)
                return
            button.setProperty("newer", result.newer)
            button.style().unpolish(button)
            button.style().polish(button)
            tip = f"{result.latest} is available. Click for details." if result.newer else "Check for updates"
            button.setToolTip(tip)
            headline, detail = update_check.summary(result)
            if not result.offer:
                self.talk(headline, [detail], window=title)
                return
            notes = result.notes
            buttons = ("Close", "Open Release Page")
            if self.talk(headline, [detail], buttons, title, "Release Notes" if notes else "", notes, default=1) == 1:
                QDesktopServices.openUrl(QUrl(result.url))

        def failed(text):
            restore()
            self.talk("The check failed", [text], window="Check for updates")

        self._background(work, done, failed).start()

    def show_licences(self):
        text = support.licences()
        about = [] if text else ["This list is made when the app is built, so it is not here when you run the source."]
        self.talk("Licences", about, details=text)

    def show_about(self):
        texts = [
            f"Version {__version__}",
            "Applies a chain of steps to many photos at once. Your photos stay on this computer.",
            "SnapBelt is free software under the GNU General Public License, version 3. It comes with no warranty.",
        ]
        if self.talk("SnapBelt", texts, ("Close", "Licences"), "About SnapBelt") == 1:
            self.show_licences()

    def undo_save(self):
        data = self._data()
        if not data or self.mode != IDLE:
            return

        def work(task):
            return undo_last(data, on_progress=lambda done, total, path: task.tell(done, total, path.name))

        def done(result):
            restored, removed = len(result.restored) + len(result.moved), len(result.removed)
            log.info("Undo: %d originals put back, %d new files moved to the Trash", restored, removed)
            for path, why in result.left[:MOST_LINES]:
                log.warning("Undo left %s: %s", path, why)
            self._follow(dict(result.moved))
            self._forget_run()
            for source in self.sources:
                self.versions[source.path] = self.versions.get(source.path, 0) + 1
            self.sources = self._fresh(self.sources)
            self._show_all()
            parts = [f"{many(restored, 'original')} put back" if restored else "",
                     f"{many(removed, 'file')} moved to the {TRASH}" if removed else ""]  # fmt: skip
            self.undone = ", ".join(p for p in parts if p) or "Nothing to undo"
            if result.left:
                texts = [f"{path.name}: {why}" for path, why in result.left[:8]]
                more = len(result.left) - 8
                self.ask("Some files were left as they are", texts + ([f"And {more:,} more."] if more > 0 else []))

        self._start(UNDOING, work, done)

    def undo_save_later(self):
        """From the menu, also after a restart. It says which save it means first."""
        found = records(self.data_folder) if self.data_folder else []
        if not found:
            return
        last = found[0]
        files, originals = len(last.created), len(last.replaced)
        texts = [f"You saved on {last.when:%d %B %Y at %H:%M}."]
        if files:
            texts.append(f"{many(files, 'new file')} will move to the {TRASH}.")
        moved = len(last.moved) + len(last.deleted)
        if moved:
            texts.append(f"{many(moved, 'original')} will go back to {'its' if moved == 1 else 'their'} old place.")
        if originals:
            texts.append(
                f"{many(originals, 'replaced file')} will be put back as {'it was' if originals == 1 else 'they were'}."
            )
        if self.ask("Undo the last save?", texts, ("Cancel", "Undo Save")) == 1:
            self.undo_save()

    def _forget_run(self):
        """The chain or photos changed, so the last result no longer describes them."""
        if self.report:
            for path in self.report.replaced:
                self.versions[path] = self.versions.get(path, 0) + 1
            gone = set(self.report.replaced)
            self.sources = [replace_source(s) if s.path in gone else s for s in self.sources]
            if any(s.path in self.gone and not s.path.exists() for s in self.sources):
                self.sources = [s.again() for s in self.sources if s.path not in self.gone or s.path.exists()]
                for number, source in enumerate(self.sources, 1):
                    source.index, source.count = number, len(self.sources)
                self.photo = max(0, min(self.photo, len(self.sources) - 1))
                self.model.show(self.sources, self.model.columns[1:])
                if not self.sources:
                    self.pages.setCurrentIndex(0)
        self.report, self.saved, self.gone, self.undone = None, set(), set(), ""

    # Showing the state

    def show_view(self, view):
        results = view == "results"
        for control in (self.photo_button, self.photo_action):
            control.setChecked(not results)
        for control in (self.results_button, self.results_action):
            control.setChecked(results)
        if self.sources:
            self.pages.setCurrentIndex(2 if results else 1)
        if not results:
            self._show_current()
            self._show_stage()

    def _open_result(self, number, at):
        self.photo = number
        if at != (None, None):
            self.document.select(at)
        self.show_view("photo")

    def _show_all(self):
        self._show_columns()
        if self.sources:
            self.show_view("results" if self.results_button.isChecked() else "photo")
        else:
            self.pages.setCurrentIndex(0)
        self._chain_pictures()
        self._show_actions()
        self._show_bar()
        self._plan_soon()

    def _show_actions(self):
        d, idle = self.document, self.mode in (IDLE, ADDING)
        step = d.step
        for action in (self.copy_action, self.note_action, self.switch_action, self.remove_action):
            action.setEnabled(bool(step) and idle)
        self.up_action.setEnabled(idle and d.can_move(-1))
        self.down_action.setEnabled(idle and d.can_move(1))
        self.switch_action.setText("Switch On" if step and not step.on else "Switch Off")
        self.note_action.setText("Edit Note…" if step and step.note else "Add Note…")
        for action in (self.pick_action, self.branch_action):
            action.setEnabled(idle)

    def _file_menu_opens(self):
        free = self.mode == IDLE
        self.undo_save_action.setEnabled(free and bool(self.data_folder and records(self.data_folder)))
        self.show_action.setEnabled(
            bool(self.report and (self.report.created or self.report.replaced or self.report.moved))
        )
        for action in (self.remove_photo_action, self.clear_action):
            action.setEnabled(free and bool(self.sources))

    def _clean_changed(self, clean):
        self.setWindowModified(not clean)
        self._show_bar()

    def _show_save_chain(self):
        """The button is there while the chain has changes that are not in a file."""
        chain, narrow = self.document.chain, self.width() < 1100
        shown = self.document.dirty and bool(chain.steps or chain.branches)
        # After a save, a small window needs the room for Show Files and Undo.
        self.save_chain_button.setVisible(shown and not (narrow and self.report))
        self.save_chain_button.setEnabled(self.mode == IDLE)

    def _set_panel(self, width):
        """Keep the width of the chain. None is the normal width."""
        if width is None:
            self.memory.values.pop("panel", None)
        else:
            self.memory.values["panel"] = max(NARROW, min(width, max(NARROW, self.width() - 480)))
        self._show_bar()

    def _show_bar(self):
        chain, plan, report, busy = self.document.chain, self.plan, self.report, self.mode != IDLE
        small = self.width() < 1100
        name = chain.name or "New chain"
        self._show_save_chain()
        wide = 110 if small and (report or not self.save_chain_button.isHidden()) else 200
        self.name_button.setText(self.name_button.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, wide))
        self.name_button.setToolTip(name)
        self.name_button.setAccessibleName(f"Chain: {name}")
        self.name_button.setEnabled(not busy)
        self.add_button.setVisible(bool(self.sources))
        self.add_button.setEnabled(not busy)
        self.add_action.setEnabled(not busy)
        self.folder_action.setEnabled(not busy)
        self.views.setVisible(bool(self.sources))
        self.panel.setEnabled(self.mode in (IDLE, ADDING))
        most = max(NARROW, self.width() - 480)  # the photos need room too
        self.panel.setFixedWidth(max(NARROW, min(self.memory.panel() or (NARROW if small else 344), most)))
        self.strip.setFixedHeight(80 if small else 104)
        self.results.set_small(small)
        self.progress.setVisible(busy)
        self.progress.setFixedWidth(88 if small else 200)
        self.cancel_button.setVisible(busy and self.mode != UNDOING)
        self.cancel_button.setEnabled(not (self.task and self.task.cancel.is_set()))
        files = bool(report and (report.created or report.replaced or report.moved))
        self.retry_button.setVisible(not busy and bool(report and report.failed))
        self.show_button.setVisible(not busy and files)
        self.undo_button.setVisible(not busy and bool(files or (report and report.deleted)))
        # Not after a failure, where Retry Failed is the next step, or when the originals are somewhere else now.
        again = bool(report and not (report.failed or report.moved or report.deleted))
        self.save_button.setVisible(not busy and (again or not report))
        self._show_actions()
        if busy:
            self.save_action.setEnabled(False)
            return
        number = 0
        if report:
            first, second = self._result_words(report)
        elif self.undone:
            first, second = "Undone", self.undone
        elif not self.sources:
            first, second = ("", "") if not chain.steps else ("Add photos to start", "")
        elif not (chain.steps or chain.branches):
            first, second = many(len(self.sources), "photo"), "Add a step to start"
        elif self.plan_problem:
            first, second = "Not ready to save", self._what_to_fix() or self._save_to_add() or self.plan_problem
        elif not plan:
            first, second = many(len(self.sources), "photo"), "Checking…"
        else:
            first, second, number = self._plan_words(plan)
        if self.undone and plan:
            number = self._plan_words(plan)[2]
        words = "Save Photos"
        if plan and not report and not number and (plan.moves or plan.deletes):
            number = len(plan.moves) + len(plan.deletes)
            words = f"{'Delete' if not plan.moves else 'Move'} {many(number, 'File')}"
        self.save_button.setText("Save Again" if report else words)
        room = 260 if small else 420
        if small:
            others = (self.name_button, self.save_chain_button, self.add_button, self.views, self.save_button,
                      self.retry_button, self.show_button, self.undo_button)  # fmt: skip
            used = sum(w.sizeHint().width() + 8 for w in others if not w.isHidden())
            room = max(90, min(room, self.width() - used - 48))
        self.line1.setText(self.line1.fontMetrics().elidedText(first, Qt.TextElideMode.ElideRight, room))
        self.line1.setToolTip(first)
        self.line2.setText(self.line2.fontMetrics().elidedText(second, Qt.TextElideMode.ElideRight, room))
        self.line2.setToolTip(second)
        self.save_button.setEnabled(bool(number or again))
        self.save_action.setText("Save Again" if report else words)
        self.save_action.setEnabled(bool(number or report))

    def _what_to_fix(self):
        """The first step with a mistake in a setting, in a few words. The step itself has the whole message."""
        chain = self.document.chain
        for branch in (None, *chain.branches):
            for step in chain.steps if branch is None else branch.steps if branch.on else ():
                if step.on and marked(step):
                    return f"Fix {step.label}{f' in {branch.name}' if branch else ''}"
        return ""

    def _save_to_add(self):
        """Where a Save step is missing, in a few words. The chain has the whole message."""
        chain = self.document.chain
        if any(
            s.on and s.problems() for steps in (chain.steps, *(b.steps for b in chain.branches if b.on)) for s in steps
        ):
            return ""  # that message is more useful
        for branch in chain.unsaved():
            return "Add a Save step" + ("" if branch is None else f" to {chain.branches[branch].name}")
        return ""

    def _plan_words(self, plan):
        replaced = len(plan.replaces)
        new, words = len(plan.new), self._new_words(plan)
        first = f"{many(len(self.sources), 'photo')}, {words}"
        second = "Originals stay as they are"
        if replaced:
            first = f"{words}, {replaced:,} replaced" if new else f"{many(replaced, 'file')} replaced"
            second = "You will be asked first"
        originals = [
            f"{len(plan.moves):,} moved" if plan.moves else "",
            f"{len(plan.deletes):,} deleted" if plan.deletes else "",
        ]
        if any(originals):
            parts = [words if new else "", f"{replaced:,} replaced" if replaced else "", *originals]
            first, second = ", ".join(p for p in parts if p), "You will be asked first"
        extra = [
            f"{many(len({s.index for s, *_ in plan.failed}), 'photo')} cannot be saved" if plan.failed else "",
            f"{len(plan.skipped):,} skipped by a filter" if plan.skipped else "",
            f"{len(plan.files(LATER)):,} named later" if plan.files(LATER) else "",
        ]
        extra = [e for e in extra if e]
        return first, ", ".join(extra) if extra and not plan.changes else ", ".join([second, *extra]), new + replaced

    @staticmethod
    def _result_words(report):
        saved = len(report.created) + len(report.replaced)
        done = [
            f"{many(saved, 'file')} saved" if saved or not (report.moved or report.deleted) else "",
            f"{len(report.moved):,} moved" if report.moved else "",
            f"{len(report.deleted):,} deleted" if report.deleted else "",
        ]
        first = ", ".join(d for d in done if d)
        parts = []
        if report.stopped:
            parts.append(report.stopped.rstrip("."))
        elif report.cancelled:
            first = f"Stopped, {first}"
        if report.unmade:
            parts.append(f"{', '.join(p.name for p in report.unmade[:3])} not made")
        if report.not_started:
            parts.append(f"{many(report.not_started, 'photo')} not started")
        if report.failed:
            parts.append(f"{many(len({s.index for s, *_ in report.failed}), 'photo')} failed")
        if report.skipped:
            parts.append(f"{len(report.skipped):,} skipped by a filter")
        if report.left:
            parts.append(f"{len(report.left):,} left alone")
        return first, ", ".join(parts) or "No problems"

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "pages"):
            self._show_bar()
            self._show_stage()

    def _restyle(self):
        dress(QApplication.instance())
        self.panel.build()
        self.model.redraw()

    def closeEvent(self, event):
        if self.mode == SAVING:
            texts = ["Files that are already saved stay. You can undo them later."]
            if self.ask("Stop saving and quit?", texts, ("Keep Saving", "Stop and Quit")) != 1:
                event.ignore()
                return
        if not self._may_leave():
            event.ignore()
            return
        self.plan_timer.stop()
        for task in list(self.tasks):
            task.cancel.set()
        for task in list(self.tasks):
            task.thread_.join(60)
        self.previews.close()
        self.memory.values["window"] = [self.width(), self.height()]
        self.memory.save()
        event.accept()


def chain_words(chain):
    """The chain for the log: steps and settings, but nothing that the user typed as text."""

    def words(step):
        kept = {}
        for f in step.type.fields if step.type else ():
            value = step.settings.get(f.key, f.default)
            if value != f.default:
                kept[f.key] = value if f.kind in ("choice", "switch", "colour") or type(value) in (int, float) else "…"
        return f"{step.kind}{'' if step.on else ' (off)'}{kept or ''}"

    parts = [", ".join(map(words, chain.steps)) or "no steps"]
    parts += [f"branch: {', '.join(map(words, b.steps))}" for b in chain.branches if b.on]
    return "; ".join(parts)


def log_report(report):
    log.log(
        logging.WARNING if report.failed or report.stopped else logging.INFO,
        "Saving ended after %.1f s: %d created, %d replaced, %d moved, %d deleted, %d left alone, %d skipped, "
        "%d failed, %d not started%s",
        report.seconds, len(report.created), len(report.replaced), len(report.moved), len(report.deleted),
        len(report.left), len(report.skipped), len(report.failed), report.not_started,
        f". {report.stopped}" if report.stopped else " (cancelled)" if report.cancelled else "",
    )  # fmt: skip
    if report.created:
        log.info("New files are in %s", ", ".join(dict.fromkeys(str(p.parent) for p in report.created[:MOST_LINES])))
    lines = [f"Replaced {p}" for p in report.replaced] + [f"Moved {a} to {b}" for a, b in report.moved]
    lines += [f"Moved {p} to the Trash" for p in report.deleted]
    for line in lines[:MOST_LINES]:
        log.info(line)
    for source, _, why in report.failed[:MOST_LINES]:
        log.warning("%s failed: %s", source.path, why)
    for source, _, _ in report.skipped[:MOST_LINES]:
        log.info("%s was skipped by a filter", source.path)  # the reason can have text that the user typed


def replace_source(source):
    return source.again(read=True)


def check_window():
    """Build the window without showing it, and draw an SVG. Used by the self-test."""
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    dress(app)
    window = Window()
    window.use_ready_made("Web photos")
    window.grab()
    svg = QByteArray(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"><rect width="8" height="8"/></svg>')
    renderer = QSvgRenderer(svg)
    image = QImage(QSize(8, 8), QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    window.previews.close()
    window.deleteLater()
    app.processEvents()
    if not renderer.isValid() or image.pixelColor(4, 4).alpha() != 255:
        raise RuntimeError("SVG images cannot be drawn")


def log_qt(kind, _, text):
    levels = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO}
    levels |= {QtMsgType.QtWarningMsg: logging.WARNING}
    logging.getLogger("qt").log(levels.get(kind, logging.ERROR), text)


def show(data=None):
    started = time.monotonic()
    qInstallMessageHandler(log_qt)
    app = QApplication(sys.argv[:1])
    screens = [f"{s.size().width()} x {s.size().height()} at {s.devicePixelRatio():g}x" for s in app.screens()]
    log.info("Qt %s, %s, screens: %s", qVersion(), QLocale.system().name(), ", ".join(screens))
    app.setApplicationName("SnapBelt")
    app.setStyle("Fusion")
    dress(app)
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        app.setWindowIcon(window_icon())  # a built Mac app already has its icon, with the margin macOS expects
    problem = ""
    try:
        data = datafolder.open_folder(data)
    except SnapBeltError as error:
        data, problem = None, str(error)
    window = Window(data)
    window.show()
    log.info("Window %d x %d, %d recent chains, opened in %.1f s",
             *window.memory.size(), len(window.memory.recent()), time.monotonic() - started)  # fmt: skip
    if problem:
        QTimer.singleShot(0, lambda: window.choose_data(problem))
    elif window.memory.problem:
        QTimer.singleShot(0, lambda: window.ask("The settings were reset", [window.memory.problem]))
    try:
        return app.exec()
    finally:
        window.deleteLater()
        qInstallMessageHandler(None)
        app_log.end()
