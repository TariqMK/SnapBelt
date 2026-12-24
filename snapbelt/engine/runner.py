"""Planning a run without changing anything, then doing it."""

import errno
import logging
import os
import shutil
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2

from . import datafolder
from .errors import Cancelled, SkipImage, SnapBeltError, UnknownYet
from .files import check_encoded, open_picture
from .settings import Values
from .stamps import Stamp
from .undo import Journal, clear_leftovers

# Images already run side by side, so OpenCV must not start more threads for each one.
cv2.setNumThreads(1)

log = logging.getLogger(__name__)
CREATE, REPLACE, LEAVE, LATER = "create", "replace", "leave", "later"
DONE = "original done"  # in a retry: the original was moved the first time
MOVE, DELETE = "move", "delete"  # what happens to an original, after everything else worked for it


@dataclass
class Target:
    """One file a run would save."""

    source: object
    place: str
    path: Path | None  # None if the name depends on the finished image
    kind: str | None
    action: str
    note: str = ""
    shape: object = None  # the size of the saved image
    shared: "Shared | None" = None  # if this file is made from many photos
    several: bool = False  # for LATER: it stands for one file or more


@dataclass(eq=False)
class Shared:
    """One group of photos that go into the same file, or the same few files."""

    place: str
    step: object
    name: tuple  # the folder and file name that these photos have in common
    values: object  # the settings, worked out for the first photo
    members: list = field(default_factory=list)  # sources, in list order
    targets: list = field(default_factory=list)


@dataclass
class Part:
    """What one photo gives to a shared file."""

    source: object
    info: object  # small things, such as a caption
    file: Path | None = None  # larger things, in a temporary file
    raw: bytes | None = None  # or in memory, for a preview

    def read(self):
        return self.file.read_bytes() if self.file else self.raw


@dataclass
class Plan:
    """What a run would do. Nothing has been changed yet."""

    chain: object
    sources: list
    out: Path | None
    targets: dict = field(default_factory=dict)  # (source index, step place) -> list of Target
    skipped: list = field(default_factory=list)  # (source, branch, why)
    filtered: dict = field(default_factory=dict)  # place of a Filter -> [photos that match, photos that do not]
    failed: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    blocked: dict = field(default_factory=dict)  # (source index, step place) -> why it cannot be done
    shared: list = field(default_factory=list)  # every Shared file
    refused: list = field(default_factory=list)  # like failed, for shared files that cannot be made
    unshared: list = field(default_factory=list)  # the Shared files of refused
    kept: set = field(default_factory=set)  # indexes of photos for those files. Their originals stay

    def files(self, *actions, place=None):
        """Each file once, also if many photos go into it."""
        found = {
            id(t): t
            for (_, here), group in self.targets.items()
            for t in [*group, *(o for s in {t.shared for t in group if t.shared} for o in s.targets)]
            if t.action in actions and place in (None, here)
        }
        return list(found.values())

    @property
    def new(self):
        return self.files(CREATE, LATER)

    def more(self, place=None):
        """True if some photos can give more files than the plan shows."""
        return any(t.several for t in self.files(LATER, place=place))

    @property
    def replaces(self):
        return self.files(REPLACE)

    @property
    def moves(self):
        return self.files(MOVE)

    @property
    def deletes(self):
        return self.files(DELETE)

    @property
    def changes(self):
        """Everything that must be confirmed first."""
        return self.replaces + self.moves + self.deletes


@dataclass
class Report:
    """What a run did."""

    created: list = field(default_factory=list)
    replaced: list = field(default_factory=list)
    moved: list = field(default_factory=list)  # (old path, new path)
    deleted: list = field(default_factory=list)
    left: list = field(default_factory=list)  # existing files left alone
    skipped: list = field(default_factory=list)  # (source, branch, why)
    failed: list = field(default_factory=list)  # (source, branch, why)
    not_started: int = 0
    cancelled: bool = False
    stopped: str = ""  # why the whole run stopped early, for example a full disk
    unmade: list = field(default_factory=list)  # shared files that were not made because the run stopped
    seconds: float = 0.0
    record: Path | None = None  # its Undo record, or None if nothing was saved


def _key(path):
    """The same key for names that Windows or macOS treat as the same file."""
    return unicodedata.normalize("NFC", os.path.normcase(os.path.abspath(path))).casefold()


class Names:
    """Hands out file names, so two images in a run never get the same one."""

    def __init__(self, sources):
        self.taken = set()
        self.originals = {_key(s.path) for s in sources} | {_key(s.path.resolve()) for s in sources}
        self.lock = threading.Lock()

    def claim(self, path):
        """Only one step can replace, move or delete an original."""
        if _key(path) in self.taken:
            raise SnapBeltError("The chain would replace, move or delete this original more than once.")
        self.taken.add(_key(path))

    def choose_move(self, old, path, exists):
        """Return (path, action) for an original's new name."""
        with self.lock:
            self.claim(old)
            if str(path) == str(old):
                return path, LEAVE
            same = _key(path) == _key(old) and (not os.path.lexists(path) or os.path.samefile(old, path))
            if same:
                return path, MOVE  # only capital letters change
            if exists == "skip" and os.path.lexists(path):
                return path, LEAVE
            path = self._free(path)
            return path, MOVE

    def _free(self, path):
        wanted, number = path, 2
        while _key(path) in self.taken or os.path.lexists(path):
            path = wanted.with_name(f"{wanted.stem} ({number}){wanted.suffix}")
            number += 1
        self.taken.add(_key(path))
        return path

    def choose(self, path, exists):
        """Return (path, action) for a wanted name."""
        with self.lock:
            free = _key(path) not in self.taken
            if exists == "original":
                self.claim(path)
                return path, REPLACE
            if free and os.path.lexists(path) and exists != "number":
                if exists == "skip":
                    return path, LEAVE
                if _key(path) in self.originals or _key(Path(path).resolve()) in self.originals:
                    raise SnapBeltError(f"This would replace {path.name}, which is one of the images in this run.")
                if not path.is_file():
                    raise SnapBeltError(f"A folder already has this name: {path}")
                self.taken.add(_key(path))
                return path, REPLACE
            return self._free(path), CREATE


def _choose(names, step, source, values, out):
    """What an output step does, as (path, type, action)."""
    for path, kind, exists in step.type.targets(source, values, out):
        if step.type.original == DELETE:
            names.claim(source.path)
            yield source.path, None, DELETE
        elif step.type.original == MOVE:
            path, action = names.choose_move(source.path, path, exists)
            yield path, None, action
        else:
            path, action = names.choose(path, exists)
            yield path, kind, action


def _values(step, source, shape, place, seed):
    return Values(
        step.type.fields,
        step.full_settings(),
        lambda name: source.look_up(name, shape),
        f"{seed}|{source.path}|{source.index}|{place}",
        image=shape,
    )


def retry_of(plan, report):
    """What a retry must do, as {source index: names of branches or steps}, for make_plan().

    A shared file is made again from all its photos, not only from those that failed.
    """
    only = {}
    for source, place, _ in report.failed:
        only.setdefault(source.index, set()).add(place)
    changed = {new for _, new in report.moved} | {old for old, _ in report.moved}
    for shared in plan.shared:
        lane = shared.place.rpartition("/")[0]
        if any(place in ("", lane, shared.place) for _, place, _ in report.failed):
            for source in shared.members:
                if source.path not in report.deleted and source.index not in only:
                    only[source.index] = {shared.place} | ({DONE} if source.path in changed else set())
                elif source.index in only:
                    only[source.index].add(shared.place)
    return only


def make_plan(chain, sources, out=None, seed="", on_progress=None, cancel=None, only=None):
    """Work out what a run would do, from file headers only. Changes nothing.

    only is for a retry: {source index: names of the branches or steps that save again}. "" means everything.
    """
    problems = chain.problems()
    if problems:
        raise SnapBeltError("\n".join(problems))
    if not sources:
        raise SnapBeltError("There are no images to process.")
    out = Path(out).expanduser().absolute() if out else None
    plan, names = Plan(chain, sources, out), Names(sources)
    plan.names, plan.seed = names, seed
    for source in sources:
        source.vector = chain.vector
    groups = {}  # (step place, folder, file name) -> Shared

    def read(source):
        if cancel and cancel.is_set():
            raise Cancelled
        try:
            return source.shape
        except SnapBeltError as error:
            return error

    def plan_one(source, shape):
        def act(step, place, shape):
            values = _values(step, source, shape, place, seed)
            try:
                try:
                    shape = step.type.expect(shape, values)
                except SkipImage:
                    plan.filtered.setdefault(place, [0, 0])[1] += 1
                    raise
                if step.kind == "filter":
                    plan.filtered.setdefault(place, [0, 0])[0] += 1
                if not step.type.output:
                    return shape
                # An original is moved only when all went well, so a retry always has that still to do.
                last = step.type.original in (MOVE, DELETE)
                wants = only[source.index] if only else {""}
                if DONE in wants if last else not {"", place.rpartition("/")[0], place} & wants:
                    plan.targets[source.index, place] = []  # it was saved the first time
                    return shape
                if step.type.collects:
                    try:
                        name = step.type.shared_name(values)
                    except UnknownYet:
                        raise SnapBeltError(
                            "A file made from many photos cannot be named after a finished size."
                        ) from None
                    if (place, *name) not in groups:
                        groups[place, *name] = Shared(place, step, name, values)
                        plan.shared.append(groups[place, *name])
                    groups[place, *name].members.append(source)
                    return shape
                wanted = list(_choose(names, step, source, values, out))
            except UnknownYet as reason:
                if step.type.output:
                    action = MOVE if step.type.original == MOVE else LATER  # a move must still be confirmed
                    plan.targets[source.index, place] = [
                        Target(source, place, None, None, action, str(reason), several=bool(step.type.names))
                    ]
                return shape
            except SnapBeltError as error:
                plan.blocked[source.index, place] = str(error)
                raise
            if step.type.original and source.pages > 1:
                why = "This PDF has several pages, so the whole file cannot be copied, moved or deleted here."
                plan.blocked[source.index, place] = why
                raise SnapBeltError(why)
            made = []
            for path, kind, action in wanted:
                if action == REPLACE and source.header["frames"] > 1 and _key(path) == _key(source.path):
                    why = "This file has several pictures in it. Only the first would be kept, so it was not replaced."
                    plan.blocked[source.index, place] = why
                    raise SnapBeltError(why)
                made.append(Target(source, place, path, kind, action, shape=shape))
            plan.targets[source.index, place] = made
            return shape

        chain.follow(
            shape,
            act,
            lambda place, why: plan.skipped.append((source, place, why)),
            lambda place, step, why: plan.failed.append((source, place, f"{step.label}: {why}")),
        )

    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        for number, (source, shape) in enumerate(zip(sources, pool.map(read, sources), strict=True), 1):
            if isinstance(shape, SnapBeltError):
                plan.failed.append((source, "", str(shape)))
            else:
                if source.header["frames"] > 1:
                    plan.notes.append(
                        (source, "It has several pictures in it. If it is edited, only the first is saved.")
                    )
                plan_one(source, shape)
            if on_progress:
                on_progress(number, len(sources), source)
    for shared in list(plan.shared):
        _plan_shared(plan, shared, names)
    return plan


def _plan_shared(plan, shared, names):
    """Choose the names of a shared file, now that all its photos are known."""
    kind, first, count = shared.step.type, shared.members[0], len(shared.members)
    try:
        if count < kind.least:
            raise SnapBeltError(f"This needs at least {kind.least} photos.")
        for path, form, exists in kind.shared_targets(shared, plan.out):
            path, action = names.choose(path, exists)
            shared.targets.append(Target(first, shared.place, path, form, action, shared=shared))
        for number, source in enumerate(shared.members):
            page = min(kind.page(number, shared.values), len(shared.targets) - 1)
            plan.targets[source.index, shared.place] = [shared.targets[page]]
    except SnapBeltError as error:
        plan.shared.remove(shared)
        plan.unshared.append(shared)
        plan.refused.append((first, shared.place, f"{shared.step.label}: {error}"))
        plan.failed.append(plan.refused[-1])
        plan.kept |= {source.index for source in shared.members}


def total_memory():
    if os.name == "nt":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong)
                for name in ["total", "free", "page_total", "page_free", "virtual", "virtual_free", "extra"]
            ]

        status = Status(length=ctypes.sizeof(Status))
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.total
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


class MemoryGate:
    """Lets images in only while their combined size fits in the memory set aside for them."""

    def __init__(self, limit):
        self.limit, self.used = limit, 0
        self.changed = threading.Condition()

    def enter(self, size, cancel):
        with self.changed:
            # One image is always let in, even if it is larger than the limit on its own.
            while self.used and self.used + size > self.limit:
                if cancel.is_set():
                    raise Cancelled
                self.changed.wait(0.2)
            self.used += size

    def leave(self, size):
        with self.changed:
            self.used -= size
            self.changed.notify_all()


def check_space(plan, data_folder):
    """Refuse a run whose backups clearly cannot fit."""
    needed = {}
    for target in plan.replaces:
        size = target.path.stat().st_size
        needed.setdefault(target.path.parent, 0)
        needed[target.path.parent] += size
        if target.path.stat().st_dev != os.stat(data_folder).st_dev:
            needed[data_folder] = needed.get(data_folder, 0) + size
    for target in plan.deletes:
        if target.path.stat().st_dev != os.stat(data_folder).st_dev:
            needed[data_folder] = needed.get(data_folder, 0) + target.path.stat().st_size
    for folder, size in needed.items():
        if shutil.disk_usage(folder).free < size:
            raise SnapBeltError(f"There is not enough free space in {folder} to replace these files safely.")


def run(plan, data_folder, allow_changes=False, workers=None, cancel=None, on_progress=None, join=None):
    """Do the plan. allow_changes is True, or the kinds of change that were confirmed, such as {REPLACE}.

    on_progress(done, total, source) is called as images finish. join: see Journal."""
    allowed = {REPLACE, MOVE, DELETE} if allow_changes is True else set(allow_changes or ())
    if any(t.action not in allowed for t in plan.changes):
        raise SnapBeltError(f"This run would change {len(plan.changes)} existing files. Confirm that first.")
    cancel = cancel or threading.Event()
    started, report, lock = time.monotonic(), Report(), threading.Lock()
    failed_before = {s.index for s, place, _ in plan.failed if place == "" and (s._header is None)}
    report.failed += [f for f in plan.failed if f[0].index in failed_before] + plan.refused
    work = [s for s in plan.sources if s.index not in failed_before]
    gate = MemoryGate(total_memory() // 2)
    need = max([20, *(s.type.memory for _, steps in plan.chain.paths() for s in steps)])

    def save(journal, target, raw, stamp):
        if target.kind:
            check_encoded(raw, target.kind)
        if target.action == REPLACE and target.path.exists():
            if not stamp and isinstance(raw, bytes) and target.path.read_bytes() == raw:
                return report.left  # nothing changed, so the file stays as it is
            journal.replace(target.path, raw, stamp)
            return report.replaced
        while True:
            try:
                journal.create(target.path, raw, stamp)
                return report.created
            except FileExistsError:  # it appeared after the plan was made
                target.path, _ = plan.names.choose(target.path, "number")

    def change_original(journal, source, target):
        if target.action == DELETE:
            journal.trash(source.path)
            return report.deleted, source.path
        while True:
            try:
                journal.move(source.path, target.path)
                return report.moved, (source.path, target.path)
            except FileExistsError:
                target.path, _ = plan.names.choose(target.path, "number")

    @contextmanager
    def explained():
        """Turn every kind of failure into words."""
        try:
            yield
        except (SnapBeltError, SkipImage, Cancelled):
            raise
        except MemoryError:
            raise SnapBeltError("There was not enough memory for this image.") from None
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(error, "winerror", 0) == 112:
                report.stopped = "The disk is full."
                cancel.set()
                raise SnapBeltError("The disk is full.") from error
            raise SnapBeltError(f"{error.strerror or error}") from error
        except Exception as error:
            log.exception("A step stopped with an unexpected error.")
            raise SnapBeltError(f"An unexpected problem stopped this step. ({error})") from error

    shared_by = {(s.index, shared.place): shared for shared in plan.shared for s in shared.members}
    parts, waiting = {}, []  # parts: (source index, place) -> Part. waiting: photos in a shared file, and what is last
    folder = Path(data_folder) / "parts"

    def collect(step, place, source, picture, values):
        """Keep what this photo gives to a shared file until all photos are ready."""
        shared = shared_by.get((source.index, place))
        if shared and any(t.action != LEAVE for t in shared.targets):
            raw, info = step.type.part(picture, values)
            part = Part(source, info)
            if raw is not None:
                part.file = folder / uuid.uuid4().hex
                part.file.write_bytes(raw)
            parts[source.index, place] = part

    def change_originals(source, last, journal):
        for place, step, target in last:
            try:
                into, item = change_original(journal, source, target)
                with lock:
                    into.append(item)
            except (SnapBeltError, OSError) as error:
                why = error if isinstance(error, SnapBeltError) else error.strerror or error
                with lock:
                    report.failed.append((source, place, f"{step.label}: {why}"))

    def build(shared, journal):
        """Make a shared file from its parts. Returns False if that did not work."""
        ready = [parts[s.index, shared.place] for s in shared.members if (s.index, shared.place) in parts]
        if all(t.action == LEAVE for t in shared.targets):
            report.left += [t.path for t in shared.targets]
            return True
        if not ready:
            return True  # every photo was skipped or failed, and that is reported already

        def tick():
            if cancel.is_set():
                raise Cancelled

        try:
            with explained():
                if len(ready) < shared.step.type.least:
                    raise SnapBeltError(f"This needs at least {shared.step.type.least} photos.")
                files = shared.step.type.build(ready, shared.values, folder, tick)
                for target, raw in zip(shared.targets, files, strict=False):  # it can need fewer files than planned
                    tick()
                    if target.action == LEAVE:
                        report.left.append(target.path)
                    else:
                        save(journal, target, raw, None).append(target.path)
        except SnapBeltError as error:
            report.failed.append((ready[0].source, shared.place, f"{shared.step.label}: {error}"))
            return False
        return True

    def build_all(journal):
        broken = set()
        for shared in plan.shared:
            if cancel.is_set():
                report.unmade += [t.path for t in shared.targets if t.action != LEAVE]
                broken |= {s.index for s in shared.members}
                continue
            if on_progress:
                on_progress(len(work), len(work), shared.targets[0])
            try:
                done = build(shared, journal)
            except Cancelled:
                report.unmade += [t.path for t in shared.targets if t.action != LEAVE]
                done = False
            if not done:
                broken |= {s.index for s in shared.members}
            for source in shared.members:
                part = parts.pop((source.index, shared.place), None)
                if part and part.file:
                    part.file.unlink(missing_ok=True)
        # An original changes only after every file made from it is safe.
        for source, last in waiting:
            if source.index not in broken and not cancel.is_set():
                change_originals(source, last, journal)

    def one(source, journal):
        if cancel.is_set():
            raise Cancelled
        problems, last = [], []  # last: what happens to the original itself

        def act(step, place, picture):
            if cancel.is_set():
                raise Cancelled
            if (source.index, place) in plan.blocked:
                raise SnapBeltError(plan.blocked[source.index, place])
            values = _values(step, source, picture, place, plan.seed)
            with explained():
                if not step.type.output:
                    return step.type.do(picture, values)
                if step.type.collects:
                    collect(step, place, source, picture, values)
                    return picture
                targets = plan.targets.get((source.index, place))
                if targets is None or any(t.path is None for t in targets):
                    targets = []
                    for path, kind, action in _choose(plan.names, step, source, values, plan.out):
                        if action in (REPLACE, MOVE, DELETE) and action not in allowed:
                            raise SnapBeltError(f"This would change {path}, which was not confirmed.")
                        targets.append(Target(source, place, path, kind, action))
                wanted = [t for t in targets if t.action != LEAVE]
                with lock:
                    report.left += [t.path for t in targets if t.action == LEAVE]
                if not wanted:
                    return picture
                if step.type.original in (MOVE, DELETE):
                    last.extend((place, step, t) for t in wanted)
                    return picture
                if step.type.original:  # an exact copy, with its date
                    files = [source.path.read_bytes()]
                    stamp = Stamp(datetime.fromtimestamp(source.path.stat().st_mtime))
                else:
                    files, stamp = step.type.render(picture, values, [t.kind for t in targets]), picture.stamp
                for target, raw in zip(targets, files, strict=True):
                    if target.action != LEAVE:
                        if cancel.is_set():
                            raise Cancelled
                        into = save(journal, target, raw, stamp)
                        with lock:
                            into.append(target.path)
                return picture

        def note(into):
            def add(place, *rest):
                with lock:
                    if into is report.failed:
                        problems.append(place)
                    into.append((source, place, rest[-1] if len(rest) == 1 else f"{rest[0].label}: {rest[1]}"))

            return add

        size = source.shape.width * source.shape.height * need
        gate.enter(size, cancel)
        try:
            steps = [s for _, steps in plan.chain.paths() for s in steps]
            picture = open_picture(source) if any(s.type.pixels for s in steps) else source.shape
            plan.chain.follow(picture, act, note(report.skipped), note(report.failed))
            if last and not problems and source.index not in plan.kept:
                if any((source.index, shared.place) in shared_by for shared in plan.shared):
                    waiting.append((source, last))
                else:
                    change_originals(source, last, journal)
        except SnapBeltError as error:
            note(report.failed)("", str(error))
        finally:
            gate.leave(size)

    with datafolder.only_one(data_folder):
        clear_leftovers(data_folder)
        check_space(plan, data_folder)
        shutil.rmtree(folder, ignore_errors=True)  # from a run that was cut short
        folder.mkdir()
        journal = Journal(data_folder, join)
        try:
            with ThreadPoolExecutor(workers or min(os.cpu_count() or 1, 16)) as pool:
                jobs = {pool.submit(one, source, journal): source for source in work}
                done = 0
                try:
                    for job in as_completed(jobs):
                        try:
                            job.result()
                        except Cancelled:
                            report.not_started += 1
                            continue
                        done += 1
                        if on_progress:
                            on_progress(done, len(work), jobs[job])
                except BaseException:
                    cancel.set()  # Ctrl+C: let the running images stop cleanly
                    raise
            waiting.sort(key=lambda w: w[0].index)
            build_all(journal)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            journal.close()
            report.record = journal.folder if journal.folder.exists() else None
    report.cancelled = cancel.is_set() and not report.stopped and (report.not_started > 0 or bool(report.unmade))
    report.failed.sort(key=lambda f: f[0].index)
    report.skipped.sort(key=lambda f: f[0].index)
    report.seconds = time.monotonic() - started
    return report


__all__ = ["Plan", "Report", "SkipImage", "Target", "make_plan", "run"]
