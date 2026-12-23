"""The log file, SnapBelt-data/SnapBelt.log. The window keeps it. It trims itself and never leaves this computer."""

import atexit
import faulthandler
import logging
import os
import platform
import re
import sys
import threading
from datetime import datetime
from pathlib import Path

from ._version import __version__

NAME, ENDED = "SnapBelt.log", "Session ended"
log = logging.getLogger("snapbelt")


class TrimmedFileHandler(logging.FileHandler):
    """One log file that drops its oldest lines when it grows past max_bytes."""

    def __init__(self, path, max_bytes=1_000_000, keep_bytes=500_000):
        super().__init__(path, encoding="utf-8")
        self.max_bytes, self.keep_bytes = max_bytes, keep_bytes
        self._trim()

    def emit(self, record):
        super().emit(record)
        try:
            if self.stream and os.fstat(self.stream.fileno()).st_size > self.max_bytes:
                self._trim()
        except OSError:
            pass  # logging never breaks the app

    def handleError(self, record):
        pass

    def _trim(self):
        path = Path(self.baseFilename)
        if path.stat().st_size > self.max_bytes:
            tail = path.read_bytes()[-self.keep_bytes :]
            tail = tail[tail.find(b"\n") + 1 :]
            # Written in place, so that the crash handler keeps its hold on the same file.
            with open(path, "r+b") as file:
                file.write(b"--- older entries removed ---\n" + tail)
                file.truncate()


def hide_home(text, home=None):
    """Show the home folder as ~, so the user's name is not in the log."""
    home = str(home or Path.home())
    if len(home) < 4:
        return text
    parts = [re.escape(p) for p in re.split(r"[\\/]+", home)]
    ignore = re.IGNORECASE if os.name == "nt" or "\\" in home else 0
    return re.sub(r"[\\/]+".join(parts) + r"(?![\w-])", "~", text, flags=ignore)


class Lines(logging.Formatter):
    def format(self, record):
        area = record.name.rpartition(".")[2]
        when = datetime.fromtimestamp(record.created).astimezone()
        zone = f"{when:%z}"
        text = f"{when:%Y-%m-%d %H:%M:%S}.{when.microsecond // 1000:03} {zone[:3]}:{zone[3:5]} "
        text += f"{record.levelname:<7} [{area}] {record.getMessage()}"
        if record.exc_info:
            text += "\n" + self.formatException(record.exc_info)
        return hide_home(text)


def file():
    """The path of the log file, or None if there is none."""
    handler = next((h for h in logging.getLogger().handlers if isinstance(h, TrimmedFileHandler)), None)
    return Path(handler.baseFilename) if handler else None


def flush():
    for handler in logging.getLogger().handlers:
        handler.flush()


def _ended(path):
    """False if the last session in the file did not close normally."""
    try:
        with open(path, "rb") as old:
            old.seek(max(0, path.stat().st_size - 20_000))
            lines = old.read().splitlines()
    except OSError:
        return True
    return not lines or ENDED.encode() in lines[-1]


def _build():
    kind = "development" if "dev" in __version__ else "branch build" if "-" in __version__ else "release"
    return f"{kind}, {'built app' if getattr(sys, 'frozen', False) else 'run from source'}"


def start(folder):
    """Start the log, before the window opens. The app works without it if the file cannot be written."""
    if file():
        return
    path = Path(folder) / NAME
    fine = _ended(path)
    try:
        handler = TrimmedFileHandler(path)
    except OSError:
        return
    handler.setFormatter(Lines())
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.captureWarnings(True)
    log.info("-" * 60)
    if not fine:
        log.warning("The session before this one did not close normally.")
    log.info("SnapBelt v%s (%s)", __version__, _build())
    log.info("%s, %s, Python %s", system_name(), platform.machine(), platform.python_version())
    log.info("Data folder: %s", folder)
    _catch_errors()
    try:
        faulthandler.enable(open(path, "a", encoding="utf-8"))
    except (OSError, ValueError):
        pass
    atexit.register(end)


def _catch_errors():
    def main(kind, error, trace):
        if not issubclass(kind, KeyboardInterrupt):
            log.error("An unexpected error.", exc_info=(kind, error, trace))

    def thread(args):
        if args.exc_type is not SystemExit:
            name = args.thread.name if args.thread else "a thread"
            log.error("An unexpected error in %s.", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook, threading.excepthook = main, thread


def end():
    """The last line of a session that closed normally."""
    root = logging.getLogger()
    if not file():
        return
    log.info(ENDED)
    for handler in [h for h in root.handlers if isinstance(h, TrimmedFileHandler)]:
        faulthandler.disable()
        root.removeHandler(handler)
        handler.close()


def system_name():
    """The system and its version, for example macOS 26.1 or Windows 11."""
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]}"
    if sys.platform == "win32":
        build = sys.getwindowsversion().build
        return f"Windows {'11' if build >= 22000 else platform.release()} (build {build})"
    try:
        return platform.freedesktop_os_release().get("PRETTY_NAME", "Linux")
    except OSError:
        return f"Linux {platform.release()}"
