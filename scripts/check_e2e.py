"""End-to-end check of a finished SnapBelt: every step, branches, PDF and SVG, damaged files, replacing, deleting, Undo.

It runs the app's command line as a user does, and checks the files on disk, not only the reply.
It only touches made-up files in the work folder. Standard library only, so it runs on any test machine.

Usage:
  python scripts/check_e2e.py --app <path of SnapBelt> --work <new empty folder>
  Leave out --work to use a new temporary folder.
  Add --trash on a test machine. It also checks Delete original and Undo, which put made-up files in the real Trash.
"""

import argparse
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

APP_NAME = "SnapBelt"
# These steps need a setting, an original to change or several photos. Other checks use some of them.
NOT_ALONE = {
    "background", "image-watermark", "filter", "save", "save-for-web", "save-as-vector", "save-vector", "copy-original",
    "move-original", "delete-original", "split", "separate", "make-pdf", "make-gif", "contact-sheet", "panorama",
    "join-scans", "csv-report", "file-date", "shift-date", "set-metadata",
}  # fmt: skip
failures = []


def check(name, ok, detail=""):
    """Print PASS or FAIL for one step and remember failures."""
    print(("PASS " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""), flush=True)
    if not ok:
        failures.append(name)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_work_folder(path):
    """Use a new temporary folder, or the given one only if it is new or empty, so real files are never touched."""
    if path is None:
        return Path(tempfile.mkdtemp(prefix="check_e2e_"))
    folder = Path(path).absolute()
    if folder.exists() and any(folder.iterdir()):
        sys.exit(f"Work folder must be new or empty: {folder}")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def app(*arguments):
    """Run SnapBelt. Returns (exit code, everything it printed)."""
    done = subprocess.run(
        [args.app, *map(str, arguments)],
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )  # fmt: skip
    return done.returncode, done.stdout + done.stderr


def run(chain, images, name, *options):
    out = work / "out" / name
    code, text = app("run", chain, *images, "--out", out, "--data", data, "--quiet", *options)
    return code, text, sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())


def step(kind, on=True, **settings):
    return {"step": kind, "settings": settings, "on": on}


def write_chain(name, steps, branches=(), **more):
    path = work / f"{name}.snapbelt"
    made = [{"name": b, "steps": s} for b, s in branches]
    path.write_text(json.dumps({"snapbelt": 1, "name": name, "steps": steps, "branches": made, **more}), "utf-8")
    return path


def make_png(path, width, height, shift=0):
    """A colourful made-up picture."""
    rows = b"".join(
        b"\0" + bytes(v for x in range(width) for v in ((x + shift) % 256, y * 255 // height, (x * y + shift) % 256))
        for y in range(height)
    )

    def part(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + part(b"IHDR", head) + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")
    )
    return path


def png_size(path):
    return struct.unpack(">II", Path(path).read_bytes()[16:24])


parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--app", required=True, help="Path of the SnapBelt program")
parser.add_argument("--work", help="New or empty work folder; default is a new temporary folder")
parser.add_argument("--trash", action="store_true", help="Also check Delete original and Undo, with the real Trash")
args = parser.parse_args()
args.app = os.path.abspath(args.app)

work = make_work_folder(args.work)
data, photos = work / "data", work / "photos"
photos.mkdir()
images = [make_png(photos / n, 320, 200, i * 40) for i, n in enumerate(("one.png", "två é.png", "three 3.png"))]
before = {p: sha(p) for p in images}
print(f"Work folder: {work}")

code, text = app("--self-test")
check("Self-test", code == 0 and re.search(rf"^{APP_NAME} v\S+$", text, re.MULTILINE), text[-400:])

code, text = app("steps")
listed = text
kinds = re.findall(r"^\S.* \(([\w-]+)\)$", text, re.MULTILINE)
check("All steps are listed", code == 0 and len(kinds) >= 68, len(kinds))

alone = [k for k in kinds if k not in NOT_ALONE]
FIRST = {"change-selection": [step("select-area")]}
every = write_chain(
    "every", [], [(k, [*FIRST.get(k, []), step(k), step("save", type="png", name="{name}-" + k)]) for k in alone]
)
code, text, files = run(every, images[:1], "every")
missing = [k for k in alone if not any(f.endswith(f"-{k}.png") for f in files)]
check(f"{len(alone)} steps each make a file", code == 0 and not missing, f"{missing} {text[-600:]}")

types = ("jpeg", "png", "webp", "tiff", "bmp", "gif", "heic", "avif", "jpeg2000", "pdf")
known = [t for t in types if re.search(rf"\b{t}\b", listed)]
save = write_chain("types", [], [(t, [step("save", type=t, name="{name}-" + t)]) for t in known])
code, text, files = run(save, images[:1], "types")
check(f"{len(known)} file types are saved", code == 0 and len(files) == len(known) >= 8, f"{files} {text[-400:]}")
code, text, again = run(write_chain("back", [step("save", type="png")]), [work / "out" / "types"], "back")
check("Every saved type opens again", code == 0 and len(again) == len(files), f"{again} {text[-400:]}")

branches = [("Small", [step("resize", width="100 px"), step("save", type="png", name="{name}-small")]),
            ("Sheet", [step("make-pdf", name="all"), step("contact-sheet", name="sheet"), step("csv-report", name="list"),
                       step("make-gif", name="moving")])]  # fmt: skip
code, text, files = run(
    write_chain("branches", [step("text-watermark", text="© Example")], branches), images, "branches"
)
check("Branches and one file from many photos", code == 0 and len(files) == 7, f"{files} {text[-400:]}")
small = work / "out" / "branches" / "två é-small.png"
check("Resize gives the exact size, also with accents in the name", small.exists() and png_size(small) == (100, 62))

svg = work / "drawing.svg"
svg.write_text(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 40"><rect width="80" height="40" fill="#1f5fbf"/>'
    '<text x="8" y="28" font-size="20" fill="#fff">Text</text></svg>',
    "utf-8",
)
pdf = work / "out" / "branches" / "all.pdf"
vectors = write_chain("vectors", [step("save", type="png")], vector_size=400)
code, text, files = run(vectors, [svg, pdf], "vectors")
check("PDF pages and an SVG open", files == ["all-1.png", "all-2.png", "all-3.png", "drawing.png"], f"{files} {text}")
check("They open at the chosen size", bool(files) and png_size(work / "out/vectors" / files[-1])[0] == 400)

bad = work / "bad.jpg"
bad.write_bytes(b"\xff\xd8\xff not a photo")
code, text, files = run(vectors, [bad, images[0]], "bad")
check("A damaged photo is explained and the others are saved", code != 0 and files == ["one.png"], f"{code} {text}")

check("The originals are unchanged", all(sha(p) == h for p, h in before.items()))

replace = write_chain("replace", [step("invert"), step("save", type="same", to="original")])
code, text, _ = run(replace, images, "replace")
check("Replacing originals needs permission", code != 0 and all(sha(p) == h for p, h in before.items()), text)
if args.trash:
    code, text, _ = run(replace, images, "replace", "--allow-replace")
    check("Originals are replaced", code == 0 and all(sha(p) != h for p, h in before.items()), text)
    code, text = app("undo", "--data", data, "--quiet")
    check("Undo restores the exact bytes", code == 0 and all(sha(p) == h for p, h in before.items()), text)

    delete = write_chain("delete", [step("save", type="png"), step("delete-original")])
    code, text, files = run(delete, images, "delete", "--allow-delete")
    gone = not any(p.exists() for p in images)
    check("Originals go to the Trash after saving", code == 0 and gone and len(files) == 3, text)
    code, text = app("undo", "--data", data, "--quiet")
    back = all(p.exists() and sha(p) == h for p, h in before.items())
    left = list((work / "out" / "delete").rglob("*.png"))
    check("Undo brings them back and removes the new files", code == 0 and back and not left, f"{text} {left}")

print(f"RESULT: {'FAIL' if failures else 'PASS'} ({len(failures)} failed)")
sys.exit(1 if failures else 0)
