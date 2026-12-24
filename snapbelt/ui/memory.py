"""What the window remembers between uses, in SnapBelt-data/settings.json."""

import json
import logging
import os
import shutil
from datetime import datetime

log = logging.getLogger(__name__)


class Memory:
    def __init__(self, folder=None):
        self.path = folder / "settings.json" if folder else None
        self.values, self.problem = {}, ""
        if not self.path or not self.path.exists():
            return
        try:
            values = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if not isinstance(values, dict):
                raise TypeError("not a list of settings")
            self.values = values
        except (OSError, TypeError, ValueError, RecursionError):
            log.exception("The settings file could not be read. Using the defaults.")
            kept = self.path.with_name(f"settings.broken-{datetime.now():%Y-%m-%d-%H%M%S}.json")
            try:
                shutil.copy2(self.path, kept)
                self.problem = (
                    f"The settings file could not be read, so SnapBelt uses its defaults. A copy is at {kept}."
                )
            except OSError:
                self.path = None  # it cannot be copied, so do not write over it either
                self.problem = (
                    "The settings file could not be read. SnapBelt uses its defaults and leaves the file alone."
                )

    def size(self):
        value = self.values.get("window")
        fits = isinstance(value, list) and len(value) == 2 and all(type(n) is int and 0 < n < 20000 for n in value)
        return value if fits else [1280, 800]

    def panel(self):
        """The width that the user gave the chain, or None."""
        value = self.values.get("panel")
        return value if type(value) is int and 0 < value < 20000 else None

    def recent(self):
        value = self.values.get("recent")
        return [p for p in value if isinstance(p, str)][:8] if isinstance(value, list) else []

    def remember(self, path):
        self.values["recent"] = [str(path), *(p for p in self.recent() if p != str(path))][:8]
        self.save()

    def save(self):
        if not self.path:
            return
        temporary = self.path.with_name(".settings.tmp")
        try:
            temporary.write_text(json.dumps(self.values, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            log.warning("The settings could not be saved: %s", error)  # losing the window size is not worth a message
