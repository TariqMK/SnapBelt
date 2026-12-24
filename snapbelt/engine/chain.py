"""A chain: the main steps, then optional branches. Also its .snapbelt file."""

import json
import os
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from .._version import __version__
from .errors import SkipImage, SnapBeltError
from .expressions import Template
from .vectors import LARGEST, SIZE, SMALLEST

FORMAT = 1
SUFFIX = ".snapbelt"


@dataclass
class Step:
    """One use of a step type in a chain."""

    kind: str
    settings: dict = field(default_factory=dict)
    on: bool = True
    note: str = ""

    @property
    def type(self):
        from ..steps import STEPS

        return STEPS.get(self.kind)

    @property
    def label(self):
        return self.type.label if self.type else self.kind

    @property
    def keeps(self):
        """True if it saves the edited picture. A report, or a step for the original file, does not."""
        return bool(self.type and self.type.output and self.type.pixels)

    @property
    def names_by_picture(self):
        """True if a new name for the original uses the edited picture, such as {width}x{height} after a crop."""
        if not self.type or self.type.original not in ("copy", "move"):
            return False
        settings = self.full_settings()
        try:
            used = {name for key in ("name", "folder") for name in Template(settings[key]).names}
        except SnapBeltError:
            return False  # problems() explains the mistake
        return bool(used & {"width", "height", "ratio", "dpi", "alpha"})

    @property
    def edits(self):
        """True if its work is lost without a step that keeps it. A filter or a selection changes no photo."""
        return bool(self.type and not self.type.output and self.type.pixels and self.type.group != "Selection")

    def full_settings(self):
        """The settings with defaults filled in."""
        return {f.key: self.settings.get(f.key, f.default) for f in self.type.fields}

    def problems(self):
        if not self.type:
            return [f'"{self.kind}" is not available in this version of SnapBelt.']
        settings = self.full_settings()
        found = [
            f'It has a setting this version does not know: "{key}".' for key in self.settings if key not in settings
        ]
        # Choices first, because they decide which other settings are used.
        for f in sorted(self.type.fields, key=lambda f: f.kind != "choice"):
            try:
                if f.used(settings):
                    f.check(settings[f.key])
            except SnapBeltError as error:
                found.append(f"{f.label}: {error}")
        return found or self.type.problems(settings)


@dataclass
class Branch:
    """A named list of steps that starts from the main result or from the original image."""

    name: str
    steps: list = field(default_factory=list)
    from_original: bool = False
    on: bool = True


@dataclass
class Chain:
    name: str = ""
    steps: list = field(default_factory=list)
    branches: list = field(default_factory=list)
    vector: int = SIZE  # the longest side of SVG and PDF files, in pixels

    def paths(self):
        """Each enabled route through the chain, as (name, steps that are on)."""
        main = [s for s in self.steps if s.on]
        yield "Main steps", main
        for branch in self.branches:
            if branch.on:
                yield f'Branch "{branch.name}"', [s for s in branch.steps if s.on]

    def unsaved(self):
        """Where a Save step is missing: the numbers of branches, or None for the main steps.

        Renaming, moving, copying or deleting the original needs no Save, unless edits would be lost with it.
        """
        lanes = [b for b in self.branches if b.on]
        main = [s for s in self.steps if s.on]
        kept = any(s.keeps for s in main) or any(
            s.on and s.keeps for b in lanes if not b.from_original for s in b.steps
        )
        wasted = any(s.edits for s in main) and not kept  # edits in the main steps that no branch saves

        def lost(steps, wasted=False):
            outputs = [s for s in steps if s.on and s.type and s.type.output]
            if any(s.keeps or s.names_by_picture for s in outputs):
                return False
            if any(s.type.original for s in outputs):
                return wasted or any(s.on and s.edits for s in steps)
            return not outputs

        if lanes:
            return [n for n, b in enumerate(self.branches) if b.on and lost(b.steps, wasted and not b.from_original)]
        return [None] if lost(main) else []

    def problems(self):
        """Everything that stops this chain from running, in words."""
        found, unsaved = [], self.unsaved()
        for place, steps in self.paths():
            for number, step in enumerate(steps, 1):
                found += [f"{place}, step {number} ({step.label}): {p}" for p in step.problems()]
        found += [
            f'Branch "{self.branches[n].name}" has no Save step, so its result would be lost.'
            for n in unsaved
            if n is not None
        ]
        if None in unsaved and not found:
            found.append("Add a Save step, or nothing is saved.")
        return found

    def follow(self, first, act, on_skip, on_error):
        """Send one image through every step and branch.

        act(step, seed_name, state) returns the next state. It is used both to predict a run
        (with sizes only) and to do it (with pixels), so the two always take the same route.
        """

        def go(place, steps, state):
            try:
                for number, step in enumerate(steps):
                    if step.on:
                        state = act(step, f"{place}/{number}", state)
                return state
            except SkipImage as reason:
                on_skip(place, str(reason))
            except SnapBeltError as error:
                on_error(place, step, str(error))
            return None

        result = go("", self.steps, first)
        if result is None:
            return
        for branch in self.branches:
            if branch.on:
                go(branch.name, branch.steps, first if branch.from_original else result)

    def selections(self):
        """What the selection does at each step, as {(branch or None, step): "limits" or "clears"}."""
        found = {}

        def go(lane, steps, on):
            for number, step in enumerate(steps):
                if not step.on or not step.type:
                    continue
                if step.type.selects:
                    on = step.settings.get("change") != "clear"
                elif on and step.type.local:
                    found[lane, number] = "limits"
                elif on and step.type.moves(step.full_settings()):
                    found[lane, number], on = "clears", False
            return on

        after = go(None, self.steps, False)
        for number, branch in enumerate(self.branches):
            go(number, branch.steps, after and not branch.from_original)
        return found

    # Saving and opening

    def to_dict(self):
        def steps(items):
            return [
                {"step": s.kind, "settings": s.settings}
                | ({} if s.on else {"on": False})
                | ({"note": s.note} if s.note else {})
                for s in items
            ]

        return {
            "snapbelt": FORMAT,
            "app": __version__,
            "name": self.name,
            "steps": steps(self.steps),
            "branches": [
                {"name": b.name, "from": "original" if b.from_original else "main", "on": b.on, "steps": steps(b.steps)}
                for b in self.branches
            ],
        } | ({"vector_size": self.vector} if self.vector != SIZE else {})

    @classmethod
    def from_dict(cls, data):
        def need(condition):
            if not condition:
                raise SnapBeltError("This is not a SnapBelt chain, or it is damaged.")

        def steps(items):
            need(isinstance(items, list))
            made = []
            for item in items:
                need(isinstance(item, dict) and isinstance(item.get("step"), str))
                settings, on, note = item.get("settings", {}), item.get("on", True), item.get("note", "")
                need(isinstance(settings, dict) and isinstance(on, bool) and isinstance(note, str))
                made.append(Step(item["step"], dict(settings), on, note))
            return made

        need(isinstance(data, dict) and type(data.get("snapbelt")) is int)
        if data["snapbelt"] > FORMAT:
            raise SnapBeltError("This chain was made by a newer version of SnapBelt. Update SnapBelt to use it.")
        need(isinstance(data.get("name", ""), str) and isinstance(data.get("branches", []), list))
        chain = cls(data.get("name", ""), steps(data.get("steps", [])))
        chain.vector = data.get("vector_size", SIZE)
        need(type(chain.vector) is int and SMALLEST <= chain.vector <= LARGEST)
        for item in data.get("branches", []):
            need(
                isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("on", True), bool)
            )
            need(item.get("from", "main") in ("main", "original"))
            chain.branches.append(
                Branch(item["name"], steps(item.get("steps", [])), item.get("from") == "original", item.get("on", True))
            )
        names = [b.name.casefold() for b in chain.branches]
        if len(set(names)) != len(names) or "" in names:
            raise SnapBeltError("Each branch needs its own name.")
        return chain

    @classmethod
    def load(cls, path):
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            raise SnapBeltError(f"The chain file was not found: {path}") from None
        except OSError as error:
            raise SnapBeltError(f"The chain file could not be opened: {error.strerror}") from None
        except (ValueError, RecursionError):
            raise SnapBeltError(f"{path.name} is not a SnapBelt chain, or it is damaged.") from None
        try:
            chain = cls.from_dict(data)
        except SnapBeltError as error:
            raise SnapBeltError(f"{path.name}: {error}") from None
        chain.name = chain.name or path.stem
        for step, key in chain._files():
            step.settings[key] = str(path.absolute().parent / Path(step.settings[key]).expanduser())
        return chain

    def _files(self):
        """Every setting that names a file."""
        for step in [*self.steps, *(s for b in self.branches for s in b.steps)]:
            for f in step.type.fields if step.type else ():
                value = step.settings.get(f.key)
                if f.kind == "file" and isinstance(value, str) and value:
                    yield step, f.key

    def save(self, path):
        """Write beside the target first, so a failure never damages an existing chain.

        Files in the chain's own folder are named from there, so the folder can move.
        """
        path, copy = Path(path), deepcopy(self)
        for step, key in copy._files():
            file = Path(step.settings[key])
            if file.is_relative_to(path.absolute().parent):
                step.settings[key] = file.relative_to(path.absolute().parent).as_posix()
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_text(json.dumps(copy.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, path)
