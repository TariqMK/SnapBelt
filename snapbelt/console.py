"""Makes print() safe in every kind of build and terminal."""

import os
import sys


def connect():
    """Never let output crash the app, even with no terminal or one that cannot show a character."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:  # opened with a double-click
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
        elif hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
