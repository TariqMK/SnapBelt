"""Safe saving, and a journal of each run so the last one can be undone.

Every change is written to the journal before it happens. A file that gets replaced is kept: its
backup is the original file itself, not a copy, so Undo brings back the same bytes, dates and tags.
"""

import errno
import hashlib
import json
import logging
import os
import shutil
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .datafolder import only_one
from .errors import SnapBeltError

log = logging.getLogger(__name__)


def digest(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def move_in_place(temporary, target):
    """Move a finished file to its name, and fail if that name is taken."""
    if os.name == "nt":
        os.rename(temporary, target)  # on Windows this never replaces a file
        return
    try:
        os.link(temporary, target)
    except FileExistsError:
        raise
    except OSError:  # this disk has no hard links, for example a memory card
        if os.path.lexists(target):
            raise FileExistsError(errno.EEXIST, "exists", str(target)) from None
        os.rename(temporary, target)
    else:
        try:
            os.unlink(temporary)
        except OSError:
            os.unlink(target)  # the old name cannot go, so nothing is moved
            raise


def move_file(old, new):
    """Move a file to a free name, also to another disk. Raises FileExistsError if the name is taken."""
    if os.path.lexists(new) and os.path.samefile(old, new):
        os.rename(old, new)  # only capital letters change
        return
    try:
        move_in_place(old, new)
    except OSError as error:
        if error.errno != errno.EXDEV and getattr(error, "winerror", 0) != 17:
            raise
        temporary = Path(new).with_name(f".snapbelt-{uuid.uuid4().hex}.tmp")
        try:
            shutil.copy2(old, temporary)
            if digest(temporary) != digest(old):
                raise SnapBeltError("The copy on the other disk was not the same, so the file was not moved.") from None
            move_in_place(temporary, new)
        finally:
            temporary.unlink(missing_ok=True)
        os.unlink(old)


def send_to_trash(path):
    from send2trash import send2trash

    send2trash(path)


class Journal:
    """The record of one run."""

    def __init__(self, data_folder, join=None):
        """join is the folder of an earlier run that this one finishes, so one Undo covers both."""
        name = f"{datetime.now():%Y%m%d-%H%M%S-%f}"
        self.folder = Path(join) if join else Path(data_folder) / "undo" / name
        self.folder.mkdir(parents=True, exist_ok=bool(join))
        self.file = open(self.folder / "journal.jsonl", "a", encoding="utf-8")
        self.lock = threading.Lock()
        self.created = self.changed = 0
        if join:
            record = read_record(self.folder)
            self.created, self.changed = len(record.created), len(record.changed)

    def write(self, **line):
        with self.lock:
            self.file.write(json.dumps(line, ensure_ascii=False) + "\n")
            self.file.flush()
            os.fsync(self.file.fileno())

    def _temporary(self, target, raw, stamp=None):
        temporary = target.with_name(f".snapbelt-{uuid.uuid4().hex}.tmp")
        self.write(do="temporary", path=str(temporary))
        try:
            with open(temporary, "xb") as file:
                if isinstance(raw, Path):
                    with open(raw, "rb") as made:
                        shutil.copyfileobj(made, file, 1 << 20)
                else:
                    file.write(raw)
                file.flush()
                os.fsync(file.fileno())
            if stamp:
                stamp.put_on(temporary)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return temporary

    def _folders(self, target):
        for folder in reversed([target.parent, *target.parent.parents]):
            if not folder.exists():
                self.write(do="folder", path=str(folder))
                folder.mkdir(exist_ok=True)

    def _backup(self, target, old):
        """Keep the original itself, not a copy, where the disk allows it."""
        backup = self.folder / f"{uuid.uuid4().hex}.original"
        try:
            os.link(target, backup)
        except OSError:  # another disk: keep a checked copy
            shutil.copy2(target, backup)
            if digest(backup) != old:
                raise SnapBeltError("The original could not be backed up, so it was not changed.") from None
        return backup

    def create(self, target, raw, stamp=None):
        """Save a new file. raw is its bytes, or the path of a finished one. FileExistsError if the name is taken."""
        self._folders(target)
        temporary = self._temporary(target, raw, stamp)
        try:
            self.write(
                do="create",
                path=str(target),
                new=digest(raw) if isinstance(raw, Path) else hashlib.sha256(raw).hexdigest(),
            )
            move_in_place(temporary, target)
        except FileExistsError:
            self.write(do="void", path=str(target))  # the file there is not ours
            raise
        finally:
            temporary.unlink(missing_ok=True)
        with self.lock:
            self.created += 1

    def replace(self, target, raw, stamp=None):
        """Save over an existing file, keeping the old one for Undo."""
        target = Path(os.path.realpath(target))  # replace the real file, not a shortcut to it
        if not os.access(target, os.W_OK):
            raise SnapBeltError("The file is read-only, so it was not replaced.")
        old = digest(target)
        temporary = self._temporary(target, raw)
        try:
            shutil.copymode(target, temporary)
            if stamp:
                stamp.put_on(temporary)
            backup = self._backup(target, old)
            self.write(
                do="replace",
                path=str(target),
                backup=backup.name,
                old=old,
                new=digest(raw) if isinstance(raw, Path) else hashlib.sha256(raw).hexdigest(),
            )
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        with self.lock:
            self.changed += 1

    def move(self, old, new):
        """Rename or move an original. Raises FileExistsError if the name is taken."""
        self._folders(new)
        self.write(do="move", path=str(new), was=str(old), new=digest(old))
        try:
            move_file(old, new)
        except FileExistsError:
            self.write(do="void", path=str(new))
            raise
        with self.lock:
            self.changed += 1

    def trash(self, path):
        """Move an original to the Trash. Undo does not need the Trash: the original is kept here too."""
        old = digest(path)
        backup = self._backup(path, old)
        self.write(do="delete", path=str(path), backup=backup.name, old=old)
        try:
            send_to_trash(path)
        except Exception as error:
            log.exception("The Trash refused %s", path)
            raise SnapBeltError(f"It could not be moved to the Trash, so it stays where it is. ({error})") from error
        with self.lock:
            self.changed += 1

    def close(self):
        """Finish the record, and let go of older ones that are no longer needed."""
        try:
            self.write(do="end")
        except OSError:
            pass  # the disk is full: the record still works for Undo without its last line
        self.file.close()
        if not self.created and not self.changed:
            shutil.rmtree(self.folder)
            return
        for record in records(self.folder.parent.parent):
            # Older backups go only when this run changed originals itself.
            older = record.folder.name < self.folder.name
            if older and (self.changed or not record.changed):
                shutil.rmtree(record.folder)


@dataclass
class Record:
    """A past run, read back from its journal."""

    folder: Path
    lines: list = field(default_factory=list)

    @property
    def replaced(self):
        return [line for line in self.lines if line["do"] == "replace"]

    @property
    def moved(self):
        voided = {line["path"] for line in self.lines if line["do"] == "void"}
        return [line for line in self.lines if line["do"] == "move" and line["path"] not in voided]

    @property
    def deleted(self):
        return [line for line in self.lines if line["do"] == "delete"]

    @property
    def changed(self):
        """Everything this run did to originals."""
        return self.replaced + self.moved + self.deleted

    @property
    def created(self):
        return [line for line in self.lines if line["do"] == "create"]

    @property
    def when(self):
        return datetime.strptime(self.folder.name, "%Y%m%d-%H%M%S-%f")

    def backup_size(self):
        return sum(f.stat().st_size for f in self.folder.glob("*.original"))


def read_record(folder):
    """Read one run's journal, or return None if it has none."""
    record = Record(folder)
    try:
        text = (folder / "journal.jsonl").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        try:
            record.lines.append(json.loads(line))
        except ValueError:
            break  # the last line can be cut short by a crash or power cut
    return record


def records(data_folder):
    """Past runs that can be undone, newest first."""
    folders = sorted((Path(data_folder) / "undo").glob("*-*-*"), reverse=True)
    return [record for record in map(read_record, folders) if record]


def clear_leftovers(data_folder):
    """Remove half-written files from a run that was cut short."""
    for record in records(data_folder):
        if record.lines and record.lines[-1]["do"] == "end":
            continue
        for line in record.lines:
            path = Path(line.get("path", ""))
            if line["do"] == "temporary" and path.name.startswith(".snapbelt-") and path.suffix == ".tmp":
                path.unlink(missing_ok=True)


@dataclass
class Undone:
    """What an Undo did."""

    restored: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    moved: list = field(default_factory=list)  # (from, back to)
    left: list = field(default_factory=list)  # (path, why)


def undo_last(data_folder, trash=None, on_progress=None):
    """Put replaced files back and move new files to the Trash. Never touches a file changed since."""
    with only_one(data_folder):
        clear_leftovers(data_folder)
        return _undo(data_folder, trash or send_to_trash, on_progress)


def _undo(data_folder, trash, on_progress):
    found = records(data_folder)
    if not found:
        raise SnapBeltError("There is no run to undo.")
    record, result = found[0], Undone()
    voided = {line["path"] for line in record.lines if line["do"] == "void"}
    work = [
        line
        for line in reversed(record.lines)
        if line["do"] in ("replace", "delete") or (line["do"] in ("create", "move") and line["path"] not in voided)
    ]
    for number, line in enumerate(work, 1):
        path = Path(line["path"])
        try:
            if line["do"] == "create":
                if path.is_file():
                    if digest(path) == line["new"]:
                        trash(path)
                        result.removed.append(path)
                    else:
                        result.left.append((path, "It was changed after the run, so it was left alone."))
            elif line["do"] == "move":
                _move_back(path, Path(line["was"]), line["new"], result)
            elif line["do"] == "delete":
                _bring_back(record.folder / line["backup"], path, line["old"], result)
            else:
                _restore(record.folder / line["backup"], path, line, result)
        except OSError as error:
            result.left.append((path, f"It could not be undone: {error.strerror or error}"))
        if on_progress:
            on_progress(number, len(work), path)
    for line in reversed(record.lines):
        if line["do"] == "folder":
            try:
                os.rmdir(line["path"])  # only works on an empty folder
            except OSError:
                pass
    if any(record.folder.glob("*.original")):
        result.left.append((record.folder, "The originals that were not put back are kept here."))
        # Keep the backups, but do not offer the same Undo again.
        record.folder.rename(record.folder.with_name(f"kept {record.folder.name}"))
    else:
        shutil.rmtree(record.folder)
    return result


def _move_back(path, was, mark, result):
    if not path.is_file():
        if not was.is_file():
            result.left.append((path, "It is no longer there."))
        return  # or the run stopped before it moved this file
    if digest(path) != mark:
        result.left.append((path, "It was changed after the run, so it was left alone."))
        return
    if os.path.lexists(was) and not os.path.samefile(was, path):
        result.left.append((path, f"Another file is now called {was.name}, so it was left alone."))
        return
    was.parent.mkdir(parents=True, exist_ok=True)
    try:
        move_file(path, was)
    except FileExistsError:
        result.left.append((path, f"Another file is now called {was.name}, so it was left alone."))
        return
    result.moved.append((path, was))


def _bring_back(backup, path, old, result):
    if not backup.is_file():
        result.left.append((path, "Its backup is missing."))
    elif os.path.lexists(path):
        if path.is_file() and digest(path) == old:
            backup.unlink()  # it never went to the Trash, or it was already put back
        else:
            result.left.append((path, "Another file now has its name, so it was left alone."))
    elif digest(backup) != old:
        result.left.append((path, "Its backup was changed, so it was not used."))
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            move_file(backup, path)
        except FileExistsError:
            result.left.append((path, "Another file now has its name, so it was left alone."))
            return
        result.restored.append(path)


def _restore(backup, path, line, result):
    if not backup.is_file():
        result.left.append((path, "Its backup is missing."))
        return
    if path.exists():
        now = digest(path)
        if now == line["old"] and now != line["new"]:
            backup.unlink()  # the run stopped before it replaced this file
            return
        if now != line["new"]:
            result.left.append((path, "It was changed after the run, so it was left alone."))
            return
    if digest(backup) != line["old"]:
        result.left.append((path, "Its backup was changed, so it was not used."))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and path.exists():
        os.chmod(path, 0o666)  # Windows does not replace a read-only file
    try:
        os.replace(backup, path)
        backup.unlink(missing_ok=True)  # still there if both names were the same file
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        temporary = path.with_name(f".snapbelt-{uuid.uuid4().hex}.tmp")
        try:
            shutil.copy2(backup, temporary)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        backup.unlink()
    result.restored.append(path)
