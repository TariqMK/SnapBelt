"""The SnapBelt-data folder, kept beside the app so everything moves with it."""

import os
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

from .errors import SnapBeltError

NAME = "SnapBelt-data"


def app_folder():
    """The folder that holds the app, or the project folder when run from source."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[2]
    program = Path(sys.executable).resolve()
    if sys.platform == "darwin" and program.parent.parent.name == "Contents":
        return program.parents[3]  # beside SnapBelt.app, not inside it
    return program.parent


def open_folder(chosen=None):
    """Create the data folder if needed and check that it can be written to."""
    folder = Path(chosen).expanduser().absolute() if chosen else app_folder() / NAME
    if "/AppTranslocation/" in str(folder):
        raise SnapBeltError(
            "macOS is running SnapBelt from a temporary place. Move SnapBelt to another folder, then open it again."
        )
    test = folder / f".test-{uuid.uuid4().hex}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        test.write_bytes(b"")
        test.unlink()
    except OSError as error:
        raise SnapBeltError(
            f"SnapBelt cannot write to its data folder: {folder} ({error.strerror}). "
            "Move SnapBelt to a folder you can write to, or use another data folder."
        ) from None
    return folder


@contextmanager
def only_one(folder):
    """Allow one run or Undo at a time. The system lets go of the lock if SnapBelt crashes."""
    with open(folder / "run.lock", "a+b") as file:
        try:
            if os.name == "nt":
                import msvcrt

                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SnapBeltError("SnapBelt is already busy with another run. Wait for it to finish.") from None
        try:
            yield
        finally:
            if os.name == "nt":
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
