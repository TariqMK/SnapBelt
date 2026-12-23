"""The command line: run a chain, check it first, undo the last run and list the steps."""

import argparse
import sys
import threading
import time
from pathlib import Path

from ._version import __version__
from .engine import datafolder
from .engine.chain import Chain
from .engine.errors import SnapBeltError
from .engine.files import find_images
from .engine.runner import CREATE, DELETE, LATER, LEAVE, MOVE, REPLACE, make_plan, run
from .engine.undo import undo_last
from .steps import STEPS

DONE, SOME_FAILED, NOT_STARTED = 0, 1, 2


class Progress:
    """One line that updates in a terminal, or a line now and then in a log."""

    def __init__(self, verb, quiet):
        self.verb, self.quiet = verb, quiet
        self.live = sys.stderr.isatty()
        self.last, self.lock, self.shown = 0.0, threading.Lock(), 0

    def __call__(self, done, total, source=None):
        now = time.monotonic()
        with self.lock:
            if self.quiet or (now - self.last < (0.1 if self.live else 5) and done < total):
                return
            self.last = now
            text = f"{self.verb} {done:,} of {total:,}"
            if self.live:
                print("\r" + text.ljust(self.shown), end="", file=sys.stderr, flush=True)
                self.shown = len(text)
            else:
                print(text, file=sys.stderr, flush=True)

    def end(self):
        if self.live and self.shown:
            print("\r" + " " * self.shown + "\r", end="", file=sys.stderr, flush=True)


def plural(number, word="image"):
    return f"{number:,} {word}{'' if number == 1 else 's'}"


def _reasons(title, items):
    if items:
        print(f"\n{title}:")
        for source, branch, why in items:
            page = f", page {source.page + 1}" if source.pages > 1 else ""
            print(f"  {source.path}{page}{f' [{branch}]' if branch.partition('/')[0] else ''}: {why}")


def _show_plan(plan):
    words = {
        CREATE: "Create  ",
        REPLACE: "Replace ",
        LEAVE: "Leave   ",
        LATER: "Later   ",
        MOVE: "Move    ",
        DELETE: "Delete  ",
    }
    for target in plan.files(*words):
        place = target.path or f"{target.source.title}: the name depends on the finished image"
        if target.several:
            place = f"{target.source.title}: one file or more, which depends on the finished image"
        if target.action == MOVE:
            place = f"{target.source.path} -> {target.path or 'a name that depends on the finished image'}"
        if target.shared:
            place = f"{place} (from {plural(sum(target in group for group in plan.targets.values()))})"
        print(f"{words[target.action]} {place}")
    _reasons("Skipped by a filter", plan.skipped)
    _reasons("Cannot be done", plan.failed)
    _reasons("Note", plan.notes)
    print(
        f"\n{plural(len(plan.sources))}: {len(plan.new):,}{' or more' if plan.more() else ''} new, "
        f"{len(plan.replaces):,} replaced, "
        f"{len(plan.moves):,} moved, {len(plan.deletes):,} deleted, {len(plan.files(LEAVE)):,} left alone, "
        f"{len(plan.skipped):,} skipped, {len(plan.failed):,} cannot be done."
    )


def _run(args):
    chain = Chain.load(args.chain)
    problems = chain.problems()
    if problems:
        raise SnapBeltError("This chain cannot run yet:\n  " + "\n  ".join(problems))
    sources = find_images(args.images, args.subfolders)
    if not sources:
        raise SnapBeltError("No images were found there. Add --subfolders to look inside subfolders.")
    checking = Progress("Checking", args.quiet)
    plan = make_plan(chain, sources, args.out, on_progress=checking)
    checking.end()
    if args.check:
        _show_plan(plan)
        for (branch, number), what in chain.selections().items():
            if what == "clears":
                steps = chain.steps if branch is None else chain.branches[branch].steps
                where = "" if branch is None else f'Branch "{chain.branches[branch].name}", '
                print(f"{where}{'S' if not where else 's'}tep {number + 1} ({steps[number].label}) ends the selection.")
        print("Nothing was changed.")
        return SOME_FAILED if plan.failed else DONE
    for files, allowed, word in (
        (plan.replaces, args.allow_replace, "replace"),
        (plan.moves, args.allow_move, "move"),
        (plan.deletes, args.allow_delete, "delete"),
    ):
        if files and not allowed:
            raise SnapBeltError(
                f"This run would {word} {plural(len(files), 'existing file')}. "
                f"Use --check to see which, then add --allow-{word} to go ahead."
            )
    data = datafolder.open_folder(args.data)
    cancel, progress, result = threading.Event(), Progress("Processed", args.quiet), {}

    choices = ((REPLACE, args.allow_replace), (MOVE, args.allow_move), (DELETE, args.allow_delete))
    allow = {action for action, on in choices if on}

    def work():
        try:
            result["report"] = run(plan, data, allow, args.workers, cancel, progress)
        except BaseException as error:
            result["error"] = error

    thread = threading.Thread(target=work)
    thread.start()
    while thread.is_alive():
        try:
            thread.join(0.2)
        except KeyboardInterrupt:
            print("\nStopping after the images in progress...", file=sys.stderr)
            cancel.set()
    progress.end()
    if "error" in result:
        raise result["error"]
    report = result["report"]
    _reasons("Skipped by a filter", report.skipped if not args.quiet else [])
    _reasons("Failed", report.failed)
    saved = len(report.created) + len(report.replaced)
    parts = [f"Saved {plural(saved, 'file')} from {plural(len(sources))} in {report.seconds:.1f} s"]
    if report.replaced:
        parts.append(f"{len(report.replaced):,} replaced")
    if report.moved:
        parts.append(f"{len(report.moved):,} moved")
    if report.deleted:
        parts.append(f"{len(report.deleted):,} deleted")
    if report.left:
        parts.append(f"{len(report.left):,} left alone")
    parts += [f"{len(report.skipped):,} skipped", f"{len(report.failed):,} failed"]
    print(", ".join(parts) + ".")
    if report.cancelled or report.stopped:
        print(f"{report.stopped or 'You stopped the run.'} {plural(report.not_started)} not started.")
    for path in report.unmade:
        print(f"Not made: {path}")
    if saved or report.moved or report.deleted:
        print("To undo this run: SnapBelt undo")
    return SOME_FAILED if report.failed or report.not_started or report.unmade else DONE


def _undo(args):
    data = datafolder.open_folder(args.data)
    progress = Progress("Undone", args.quiet)
    result = undo_last(data, on_progress=progress)
    progress.end()
    print(
        f"Put back {plural(len(result.restored) + len(result.moved), 'original')} and moved "
        f"{plural(len(result.removed), 'new file')} to the {'Recycle Bin' if sys.platform == 'win32' else 'Trash'}."
    )
    for path, why in result.left:
        print(f"  {path}: {why}")
    return SOME_FAILED if result.left else DONE


def _steps(args):
    for step in STEPS.values():
        print(f"{step.label} ({step.kind})")
        for f in step.fields:
            choices = f" [{', '.join(str(c[0]) for c in f.choices)}]" if f.choices else ""
            print(f"  {f.key:14} {f.label}{choices}, default: {f.default if f.default != '' else 'empty'}")
        print()
    return DONE


def _workers(text):
    number = int(text)
    if not 1 <= number <= 256:
        raise argparse.ArgumentTypeError("use a number from 1 to 256")
    return number


def main(arguments):
    parser = argparse.ArgumentParser(prog="SnapBelt", description="Apply a chain of image steps to many images.")
    parser.add_argument("--version", action="version", version=f"SnapBelt v{__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def add(name, work, text):
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(work=work, quiet=False)
        return command

    command = add("run", _run, "Run a saved chain on images.")
    command.add_argument("chain", type=Path, help="the .snapbelt file")
    command.add_argument("images", type=Path, nargs="+", help="images, or folders of images")
    command.add_argument("--out", type=Path, help="output folder (normally a SnapBelt folder beside each image)")
    command.add_argument("--subfolders", action="store_true", help="also look inside subfolders")
    command.add_argument("--check", action="store_true", help="show what would happen and change nothing")
    command.add_argument("--allow-replace", action="store_true", help="allow existing files to be replaced")
    command.add_argument("--allow-move", action="store_true", help="allow originals to be renamed or moved")
    command.add_argument("--allow-delete", action="store_true", help="allow originals to be moved to the Trash")
    command.add_argument("--workers", type=_workers, help="how many images to process at once")
    undo = add("undo", _undo, "Undo the last run.")
    for c in (command, undo):
        c.add_argument("--data", type=Path, help="data folder (normally SnapBelt-data beside the app)")
        c.add_argument("--quiet", action="store_true", help="show only the result")
    add("steps", _steps, "List every step and its settings.")

    args = parser.parse_args(arguments)
    try:
        return args.work(args)
    except SnapBeltError as error:
        print(f"SnapBelt: {error}", file=sys.stderr)
        return NOT_STARTED
    except OSError as error:
        print(f"SnapBelt: {error.strerror or error}: {error.filename or ''}", file=sys.stderr)
        return NOT_STARTED
