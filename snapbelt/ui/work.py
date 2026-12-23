"""Work off the main thread: one long task at a time, and small preview jobs that can be overtaken."""

import logging
import threading
import time
from collections import OrderedDict

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QColorSpace, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from ..engine.errors import Cancelled, SnapBeltError

log = logging.getLogger(__name__)


class Overtaken(Exception):
    """A preview that nobody waits for any more."""


class Task(QObject):
    """work(task) runs on its own thread. Exactly one of done, failed or stopped follows."""

    done = Signal(object)
    failed = Signal(str)
    stopped = Signal()
    progress = Signal(int, int, str)

    def __init__(self, work, parent=None):
        super().__init__(parent)
        self.work, self.cancel, self.last = work, threading.Event(), 0.0
        self.thread_ = threading.Thread(target=self._go, daemon=True)

    def start(self):
        self.thread_.start()
        return self

    def report(self, done, total, text=""):
        """Tell the window how far the work is, at most 15 times a second."""
        if self.cancel.is_set():
            raise Cancelled
        self.tell(done, total, text)

    def tell(self, done, total, text=""):
        now = time.monotonic()
        if now - self.last > 1 / 15 or done == total:
            self.last = now
            self.progress.emit(done, total, text)

    def _go(self):
        try:
            result = self.work(self)
        except Cancelled:
            self._send(self.stopped)
        except SnapBeltError as error:
            self._send(self.failed, str(error))
        except Exception as error:
            log.exception("A task stopped with an unexpected error.")
            self._send(self.failed, f"An unexpected problem stopped this. ({type(error).__name__}: {error})")
        else:
            self._send(self.done, result)

    @staticmethod
    def _send(signal, *values):
        try:
            signal.emit(*values)
        except RuntimeError:
            pass  # the window has closed


def to_image(look):
    """A Look as an image Qt can draw, in screen colours."""
    pixels = look.shown
    height, width, channels = pixels.shape
    form = QImage.Format.Format_RGBA8888 if channels == 4 else QImage.Format.Format_RGB888
    image = QImage(pixels.data, width, height, width * channels, form).copy()
    if look.profile:
        space = QColorSpace.fromIccProfile(look.profile)
        if space.isValid():
            image.setColorSpace(space)
            image.convertToColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb))
    return image


def draw_svg(raw, width, height):
    """An SVG as an image, with these sizes in pixels."""
    renderer, image = QSvgRenderer(raw), QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    return image


class _Job(QRunnable):
    def __init__(self, owner, key, work, needed):
        super().__init__()
        self.owner, self.key, self.work, self.needed = owner, key, work, needed

    def run(self):
        result = None
        try:
            if self.needed():
                result = self.work()
        except Overtaken:
            pass
        except SnapBeltError as error:
            result = error
        except Exception as error:
            log.exception("A preview stopped with an unexpected error.")
            result = SnapBeltError(f"The preview could not be made. ({error})")
        Task._send(self.owner.finished, self.key, result)


class Previews(QObject):
    """Makes and remembers preview pictures. ready(key) says that get(key) now has an answer."""

    ready = Signal(object)
    finished = Signal(object, object)
    STAGE, CHAIN, LIST = 3, 2, 1  # which jobs go first

    def __init__(self, parent=None, limit=300_000_000):
        super().__init__(parent)
        self.kept, self.waiting, self.limit, self.size = OrderedDict(), set(), limit, 0
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(2, min(6, QThreadPool.globalInstance().maxThreadCount() - 2)))
        self.finished.connect(self._keep)

    def get(self, key, work, order, needed=lambda: True):
        """The finished result (often a dict of images, or an error), or None while it is being made."""
        if key in self.kept:
            self.kept.move_to_end(key)
            return self.kept[key][0]
        if key not in self.waiting:
            self.waiting.add(key)
            self.pool.start(_Job(self, key, work, needed), order)
        return None

    def _keep(self, key, result):
        self.waiting.discard(key)
        if result is None:
            return
        size = getattr(result, "bytes", 1000)
        self.kept[key] = result, size
        self.size += size
        while self.size > self.limit and len(self.kept) > 1:
            self.size -= self.kept.popitem(last=False)[1][1]
        self.ready.emit(key)

    def close(self):
        self.pool.clear()
        self.pool.waitForDone(5000)
