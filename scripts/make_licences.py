"""Writes snapbelt/assets/THIRD-PARTY-LICENSES.txt: the licence notices of everything inside a SnapBelt build.

The release workflow runs this before each build. It fails if a package has no licence text.
"""

import re
import sys
from importlib.metadata import distribution
from pathlib import Path

from packaging.requirements import Requirement

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "snapbelt" / "assets" / "THIRD-PARTY-LICENSES.txt"
TEXTS = HERE / "licences"
# Packages that do not include their own licence text. scripts/licences/ has it.
QT = ["lgpl-3.0.txt"]
MISSING = {"pyside6-essentials": QT, "shiboken6": QT, "vtracer": ["vtracer.txt"]}
NOTES = {
    "pyside6-essentials": "Qt and Qt for Python, copyright The Qt Company Ltd and other contributors, used under the "
    "GNU LGPL version 3. The GNU GPL version 3, which it refers to, is at the start of this file.\n"
    "Source code: https://download.qt.io/official_releases/QtForPython/",
    "resvg-py": "It contains resvg, copyright the Resvg Authors, used under the MIT licence.\n"
    "Source code: https://github.com/linebender/resvg",
}
LINE = "=" * 60


def key(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def packages(name, found):
    """The package and everything it needs on this system."""
    if key(name) in found:
        return found
    found[key(name)] = package = distribution(name)
    for text in package.requires or []:
        need = Requirement(text)
        if not need.marker or need.marker.evaluate({"extra": ""}):
            packages(need.name, found)
    return found


def texts(name, package):
    pattern = re.compile(r"(^|/)(licen[cs]es?|copying|notice)([^/]*$|/)", re.IGNORECASE)
    files = [f for f in package.files or [] if pattern.search(f.as_posix()) and f.suffix not in (".py", ".pyc")]
    kept = dict.fromkeys(Path(f.locate()).read_text(encoding="utf-8", errors="replace").strip() for f in files)
    return [*kept, *((TEXTS / t).read_text(encoding="utf-8").strip() for t in MISSING.get(name, []))]


def main():
    parts = [
        (
            "SnapBelt is free software under the GNU General Public License version 3. That licence comes first.\n"
            "After it are the licences of the other software inside SnapBelt."
        ),
        f"{LINE}\nSnapBelt\n{LINE}\n\n" + (HERE.parent / "LICENSE").read_text(encoding="utf-8").strip(),
        f"{LINE}\nPython\n{LINE}\n\n" + (TEXTS / "python.txt").read_text(encoding="utf-8").strip(),
    ]
    found = packages("snapbelt", {})
    # The build tool puts its own small starter program in the app.
    found |= {"pyinstaller": distribution("pyinstaller")}
    without = []
    for name, package in sorted(found.items()):
        if name == "snapbelt":
            continue
        own = texts(name, package)
        if not own:
            without.append(name)
        about = package.metadata.get("License-Expression") or ""
        title = f"{package.metadata['Name']} {package.version}" + (f" ({about})" if about else "")
        parts.append("\n\n".join([f"{LINE}\n{title}\n{LINE}", *([NOTES[name]] if name in NOTES else []), *own]))
    if without:
        sys.exit(f"No licence text for: {', '.join(without)}. Add it to scripts/licences/ and MISSING.")
    OUT.write_text("\n\n\n".join(parts) + "\n", encoding="utf-8")
    print(f"Wrote {OUT.name}: {len(found) - 1} packages")


if __name__ == "__main__":
    main()
