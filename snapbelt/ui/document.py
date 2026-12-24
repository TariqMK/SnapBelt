"""The chain being edited, what is selected in it, and undo for every change."""

import time
from copy import deepcopy

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from ..engine.chain import Branch, Chain, Step
from ..steps import STEPS


class _Edit(QUndoCommand):
    def __init__(self, document, label, before, after, merge):
        super().__init__(label)
        self.document, self.before, self.after, self.merge = document, before, after, merge
        self.when, self.first = time.monotonic(), True

    def id(self):
        return 1

    def mergeWith(self, other):
        """Typing in one field, or moving one slider, is undone in one go."""
        if not self.merge or self.merge != other.merge or other.when - self.when > 1.5:
            return False
        self.after, self.when = other.after, other.when
        return True

    def redo(self):
        if not self.first:
            self.document.folded = False
        self.document._show(self.after, rebuild=not (self.first and self.merge))
        self.first = False

    def undo(self):
        self.document.folded = False  # show what the undo changed
        self.document._show(self.before, rebuild=True)


class Document(QObject):
    """at is the selection: (branch number or None, step number or None)."""

    changed = Signal(bool)  # True if steps were added, moved or removed, or a change was undone
    selected = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.chain, self.at, self.path = Chain(), (None, None), None
        self.folded = False  # True if the settings of the selected step are hidden
        self.closed = set()  # names of the branches whose steps are hidden. Not kept in the chain file
        self.stack = QUndoStack(self)

    def open(self, chain, path=None):
        self.chain, self.path = chain, path
        self.at, self.folded = (None, 0) if chain.steps else (None, None), False
        self.closed = set()
        self.stack.clear()
        self.changed.emit(True)

    def save(self, path):
        self.chain.name = path.stem
        self.chain.save(path)
        self.path = path
        self.stack.setClean()

    @property
    def dirty(self):
        return not self.stack.isClean()

    # Looking at the chain

    def steps(self, branch):
        return self.chain.steps if branch is None else self.chain.branches[branch].steps

    @property
    def step(self):
        """The selected step, or None."""
        branch, number = self.at
        return None if number is None else self.steps(branch)[number]

    @staticmethod
    def place(chain, at):
        """The engine's name for a step."""
        branch, number = at
        return f"{'' if branch is None else chain.branches[branch].name}/{number}"

    # Changing it

    def _show(self, state, rebuild):
        chain, self.at = state
        name = self.chain.name
        self.chain = deepcopy(chain)
        if self.path:
            self.chain.name = name  # the file's name, also after an undo
        self.changed.emit(rebuild)

    def edit(self, label, change, merge=None, keep=False):
        """change(chain) edits a copy and can return a new selection. keep leaves a folded step folded."""
        chain = deepcopy(self.chain)
        at = change(chain) or self.at
        if not (self.path or chain.steps or chain.branches):
            chain.name = ""  # nothing is left of the ready-made chain it was named after
        if chain != self.chain:
            self.folded = self.folded and keep
            self.stack.push(_Edit(self, label, (deepcopy(self.chain), self.at), (chain, at), merge))

    def select(self, at):
        if at != self.at:
            self.at, self.folded = at, False
            self.selected.emit()

    def press(self, at):
        """Open a step, or hide or show the settings of the step that is already selected."""
        if at != self.at:
            self.select(at)
        else:
            self.folded = not self.folded
            self.selected.emit()

    def press_branch(self, number):
        """Hide or show the steps of a branch. A hidden step does not stay selected."""
        name = self.chain.branches[number].name
        self.closed ^= {name}
        if name in self.closed and self.at[0] == number:
            self.at, self.folded = (None, len(self.chain.steps) - 1 if self.chain.steps else None), True
        self.selected.emit()

    def is_closed(self, number):
        """A branch opens by itself when one of its steps is selected, for example after an undo."""
        name = self.chain.branches[number].name
        if self.at[0] == number and self.at[1] is not None:
            self.closed.discard(name)
        return name in self.closed

    def _list(self, chain, branch):
        return chain.steps if branch is None else chain.branches[branch].steps

    def add(self, kind):
        """Add a step after the selected one. The first step of a chain gets a Save step after it."""
        branch, number = self.at
        place = (len(self.steps(branch)) if branch is None else 0) if number is None else number + 1

        def change(chain):
            if not (chain.steps or chain.branches or STEPS[kind].output):
                chain.steps.append(Step("save"))
            self._list(chain, branch).insert(place, Step(kind))
            return branch, place

        self.edit("Add Step", change)

    def set(self, key, value):
        branch, number = self.at

        def change(chain):
            self._list(chain, branch)[number].settings[key] = value

        label = next(f.label for f in self.step.type.fields if f.key == key)
        self.edit(f"Change {label}", change, merge=(self.at, key))

    def move(self, origin, target):
        """Move a step to a place in any list. The target counts the places before the move."""
        if target == origin or target == (origin[0], origin[1] + 1):
            return

        def change(chain):
            step = self._list(chain, origin[0]).pop(origin[1])
            branch, number = target
            number -= branch == origin[0] and number > origin[1]
            self._list(chain, branch).insert(number, step)
            return branch, number

        self.edit("Move Step", change, keep=True)

    def move_by(self, by):
        """Move the selected step up or down, also out of or into a branch next to it."""
        branch, number = self.at
        if 0 <= number + by < len(self.steps(branch)):
            self.move(self.at, (branch, number + (2 if by > 0 else -1)))
        elif by < 0 and branch is not None:
            above = None if branch == 0 else branch - 1
            self.move(self.at, (above, len(self.steps(above))))
        elif by > 0 and (0 if branch is None else branch + 1) < len(self.chain.branches):
            self.move(self.at, (0 if branch is None else branch + 1, 0))

    def can_move(self, by):
        branch, number = self.at
        if number is None:
            return False
        if by < 0:
            return number > 0 or branch is not None
        return number + 1 < len(self.steps(branch)) or (0 if branch is None else branch + 1) < len(self.chain.branches)

    def duplicate(self):
        branch, number = self.at

        def change(chain):
            steps = self._list(chain, branch)
            steps.insert(number + 1, deepcopy(steps[number]))
            return branch, number + 1

        self.edit("Duplicate Step", change)

    def remove(self):
        branch, number = self.at

        def change(chain):
            steps = self._list(chain, branch)
            del steps[number]
            return branch, min(number, len(steps) - 1) if steps else None

        self.edit("Remove Step", change)

    def switch(self):
        branch, number = self.at

        def change(chain):
            step = self._list(chain, branch)[number]
            step.on = not step.on

        self.edit("Switch Off Step" if self.step.on else "Switch On Step", change, keep=True)

    def note(self, text):
        branch, number = self.at

        def change(chain):
            self._list(chain, branch)[number].note = text

        self.edit("Change Note", change, keep=True)

    # Branches

    def name_problem(self, name, branch=None):
        if not name:
            return "Type a name."
        others = [b.name.casefold() for i, b in enumerate(self.chain.branches) if i != branch]
        return "Another branch has this name." if name.casefold() in others else ""

    def free_name(self, start="Branch"):
        number = 1
        while self.name_problem(f"{start} {number}"):
            number += 1
        return f"{start} {number}"

    def add_branch(self, name):
        tag = "".join(c for c in name.lower() if c not in "{}").strip()

        def change(chain):
            save = Step("save", {"name": f"{{name}}-{tag}"} if tag else {})
            chain.branches.append(Branch(name, [save]))
            return len(chain.branches) - 1, None

        self.edit("Add Branch", change)

    def move_branch(self, origin, target):
        """Move a branch to another place. The target counts the places before the move."""
        order = list(range(len(self.chain.branches)))
        order.insert(target - (target > origin), order.pop(origin))

        def change(chain):
            chain.branches[:] = [chain.branches[n] for n in order]
            branch, number = self.at
            return (None if branch is None else order.index(branch)), number

        self.edit("Move Branch", change, keep=True)

    def rename_branch(self, number, name):
        old = self.chain.branches[number].name
        if old in self.closed:
            self.closed.add(name)
        self.change_branch(number, "Rename Branch", lambda branch: setattr(branch, "name", name))

    def change_branch(self, number, label, change):
        self.edit(label, lambda chain: change(chain.branches[number]), keep=True)

    def remove_branch(self, number):
        def change(chain):
            del chain.branches[number]
            return None, len(chain.steps) - 1 if chain.steps else None

        self.edit("Remove Branch", change)

    def duplicate_branch(self, number):
        name = self.free_name(f"{self.chain.branches[number].name} copy")

        def change(chain):
            copy = deepcopy(chain.branches[number])
            copy.name = name
            chain.branches.insert(number + 1, copy)
            return number + 1, None

        self.edit("Duplicate Branch", change)
