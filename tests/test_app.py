"""Chain files, the command line and the self-test, run the way a user runs them."""

import json
import subprocess
import sys

import pytest
from conftest import chain, make_jpeg

from snapbelt._version import __version__
from snapbelt.engine.chain import Chain
from snapbelt.engine.errors import SnapBeltError

# The app runs as a separate program here, so it gets its own pretend Trash: a folder that is thrown away.
START = """
import pathlib, sys, tempfile
import snapbelt.engine.undo as undo
from snapbelt.__main__ import main
with tempfile.TemporaryDirectory() as folder:
    undo.send_to_trash = lambda p: pathlib.Path(p).rename(pathlib.Path(folder) / pathlib.Path(p).name)
    sys.exit(main())
"""


def app(*arguments):
    done = subprocess.run(
        [sys.executable, "-c", START, *map(str, arguments)],
        check=False,
        capture_output=True,
        text=True,
        errors="replace",  # Windows programs print in the system's own encoding
        timeout=120,
    )
    return done.returncode, done.stdout + done.stderr


@pytest.fixture
def web(tmp_path):
    path = tmp_path / "web.snapbelt"
    chain(("resize", {"width": "30"}), ("save", {})).save(path)
    return path


def test_a_chain_file_opens_as_it_was_saved(tmp_path):
    built = chain(("resize", {"width": "50 %"}), ("future-step", {"a": 1}), web=[("save", {"name": "é"})])
    built.steps[0].on, built.steps[0].note, built.branches[0].from_original = False, "why", True
    built.save(tmp_path / "a.snapbelt")
    assert Chain.load(tmp_path / "a.snapbelt") == built


@pytest.mark.parametrize(
    "text",
    ["", "{", "[]", "{}", '{"snapbelt": 99}', '{"snapbelt": 1, "steps": [5]}', '{"snapbelt": 1, "steps": {}}',
     '{"snapbelt": 1, "branches": [{"name": "a"}, {"name": "A"}]}', '{"snapbelt": 1, "steps": [{"step": "x", "on": 1}]}',
     "[" * 100000],
)  # fmt: skip
def test_damaged_chain_files_are_explained(tmp_path, text):
    (tmp_path / "a.snapbelt").write_text(text)
    with pytest.raises(SnapBeltError):
        Chain.load(tmp_path / "a.snapbelt")


def test_run_check_and_undo(web, photos, tmp_path, data):
    make_jpeg(photos / "a.jpg")
    out = tmp_path / "out"
    code, text = app("run", web, photos, "--out", out, "--check")
    assert code == 0 and "Nothing was changed" in text and "a.jpg" in text and not out.exists()
    code, text = app("run", web, photos, "--out", out, "--data", data)
    assert code == 0 and "Saved 1 file from 1 image" in text and (out / "a.jpg").exists()


def test_exit_codes(web, photos, tmp_path, data):
    assert app("run", web, tmp_path / "missing")[0] == 2
    assert app("run", tmp_path / "missing.snapbelt", photos)[0] == 2
    assert app("run", web, photos)[0] == 2  # no images
    assert app("undo", "--data", data)[0] == 2
    make_jpeg(photos / "a.jpg")
    (photos / "bad.jpg").write_text("x")
    code, text = app("run", web, photos, "--out", tmp_path / "out", "--data", data)
    assert code == 1 and "bad.jpg" in text and "Traceback" not in text


def test_replacing_from_the_command_line_needs_its_own_option(photos, tmp_path, data):
    path = make_jpeg(photos / "a.jpg")
    before = path.read_bytes()
    chain(("resize", {"width": "30"}), ("save", {"to": "original"})).save(tmp_path / "r.snapbelt")
    code, text = app("run", tmp_path / "r.snapbelt", photos, "--data", data)
    assert code == 2 and "--allow-replace" in text and path.read_bytes() == before
    assert app("run", tmp_path / "r.snapbelt", photos, "--data", data, "--allow-replace")[0] == 0
    assert path.read_bytes() != before
    assert app("undo", "--data", data)[0] == 0
    assert path.read_bytes() == before


def test_version_steps_and_self_test():
    assert app("--version") == (0, f"SnapBelt v{__version__}\n")
    assert "Resize (resize)" in app("steps")[1]
    code, text = app("--self-test")
    assert code == 0 and f"SnapBelt v{__version__}" in text.splitlines()


def test_the_engine_does_not_need_qt():
    code = "import sys, snapbelt.cli; sys.exit(any(m.startswith('PySide6') for m in sys.modules))"
    assert subprocess.run([sys.executable, "-c", code], check=False, timeout=60).returncode == 0


def test_chain_files_are_readable(web):
    assert json.loads(web.read_text())["steps"][0] == {"step": "resize", "settings": {"width": "30"}}


def test_each_kind_of_change_needs_its_own_yes(photos, tmp_path, data):
    make_jpeg(photos / "a.jpg")
    chain(("move-original", {"name": "b"})).save(tmp_path / "move.snapbelt")
    chain(("delete-original", {})).save(tmp_path / "delete.snapbelt")
    move, delete = (["run", tmp_path / f"{n}.snapbelt", photos, "--data", data] for n in ("move", "delete"))
    assert "a.jpg -> " in app(*move, "--check")[1]
    for flags in ((), ("--allow-replace",), ("--allow-delete",)):
        assert app(*move, *flags)[0] == 2 and (photos / "a.jpg").exists()
    assert app(*move, "--allow-move")[0] == 0 and (photos / "b.jpg").exists()
    assert app(*delete, "--allow-move")[0] == 2 and app(*delete, "--allow-delete")[0] == 0
    assert not list(photos.glob("*.jpg"))
    assert app("undo", "--data", data)[0] == 0 and (photos / "b.jpg").exists()
