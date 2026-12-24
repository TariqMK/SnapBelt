"""Runs: branches, names, replacing originals, Undo, Cancel and crashes."""

import os
import threading

import pytest
from conftest import chain, make_jpeg, picture
from PIL import Image

from snapbelt.engine import undo
from snapbelt.engine.chain import Chain
from snapbelt.engine.datafolder import only_one
from snapbelt.engine.errors import SnapBeltError
from snapbelt.engine.files import find_images
from snapbelt.engine.runner import make_plan, run
from snapbelt.engine.undo import records, undo_last


def snapshot(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


SMALL = ("resize", {"width": "30"})
ORIGINAL = ("save", {"to": "original"})


def test_branches_share_the_main_steps(photos, tmp_path, do):
    make_jpeg(photos / "a.jpg")
    built = chain(("rotate", {"angle": 90}), web=[("resize", {"width": "50 %"}), ("save", {"name": "{name}-web"})])
    built.branches += chain(thumb=[SMALL, ("save", {"name": "{name}-t", "type": "png"})]).branches
    built.branches += chain(first=[("save", {"name": "{name}-o"})]).branches
    built.branches[2].from_original = True
    report = do(built, photos, tmp_path / "out")
    sizes = {p.name: Image.open(p).size for p in report.created}
    assert sizes == {"a-web.jpg": (40, 60), "a-t.png": (30, 45), "a-o.jpg": (120, 80)}


def test_a_filter_stops_only_its_own_branch(photos, tmp_path, do):
    make_jpeg(photos / "a.jpg")
    make_jpeg(photos / "b.jpg", details=False)
    built = chain(
        iso=[("filter", {"condition": "exif.iso >= 400"}), ("save", {"name": "{name}-iso"})],
        all=[("save", {"name": "{name}-all"})],
    )
    report = do(built, photos, tmp_path / "out")
    assert sorted(p.name for p in report.created) == ["a-all.jpg", "a-iso.jpg", "b-all.jpg"]
    assert [(s.path.name, place) for s, place, _ in report.skipped] == [("b.jpg", "iso")]


def test_a_chain_that_saves_nothing_cannot_run(photos):
    make_jpeg(photos / "a.jpg")
    for built in (chain(SMALL), Chain(), chain(SMALL, web=[SMALL])):
        with pytest.raises(SnapBeltError, match=r"Add a Save step|no Save step"):
            make_plan(built, find_images([photos]))


def test_edits_are_not_lost_with_a_step_for_the_original():
    delete, rename, save = ("delete-original", {}), ("move-original", {"name": "b"}), ("save", {})
    for steps in ([SMALL, delete], [("file-date", {}), rename], [SMALL, ("copy-original", {})]):
        assert chain(*steps).unsaved() == [None] and "Add a Save step" in chain(*steps).problems()[0]
        assert not chain(*steps, save).unsaved()
    sized = ("move-original", {"name": "{width}x{height}"})  # here the edit is only for the name
    assert not chain(SMALL, sized).unsaved()
    report = ("csv-report", {})
    assert chain(SMALL, report, delete).unsaved() == [None]  # a report does not keep the photo
    only = ("filter", {"condition": "width > 5"})
    for steps in ([delete], [only, rename], [SMALL, report], [SMALL, ("make-pdf", {}), delete]):
        assert not chain(*steps).unsaved()
    # Main steps are kept if one branch saves them.
    assert not chain(SMALL, web=[save], away=[delete]).unsaved()
    assert not chain(SMALL, save, away=[delete]).unsaved()
    assert chain(SMALL, away=[delete]).unsaved() == [0]
    assert chain(web=[save], away=[SMALL, delete]).unsaved() == [1]
    other = chain(SMALL, web=[save], away=[delete])
    other.branches[0].from_original = True
    assert other.unsaved() == [1]
    other.branches[1].from_original = True
    assert not other.unsaved()


def test_a_plan_changes_nothing_and_matches_the_run(photos, tmp_path, data):
    for name in ("a.jpg", "b.jpg", "sub/a.jpg"):
        (photos / name).parent.mkdir(exist_ok=True)
        make_jpeg(photos / name)
    before = snapshot(tmp_path)
    plan = make_plan(
        chain(SMALL, ("save", {"name": "same", "type": "png"})), find_images([photos], True), tmp_path / "out"
    )
    assert snapshot(tmp_path) == before
    planned = {t.path for t in plan.files("create")}
    assert planned == {tmp_path / "out" / n for n in ("same.png", "same (2).png", "sub/same.png")}
    assert set(run(plan, data).created) == planned


def test_random_and_index_names_match_the_plan(photos, tmp_path, data):
    for i in range(12):
        make_jpeg(photos / f"p{i}.jpg")
    built = chain(("resize", {"width": "random(20, 90)"}), ("save", {"name": "{index:000}-{width}x{height}"}))
    plan = make_plan(built, find_images([photos]), tmp_path / "out")
    planned = {t.path for t in plan.files("create")}
    report = run(plan, data)
    assert set(report.created) == planned
    for path in report.created:
        assert path.stem.partition("-")[2] == "{}x{}".format(*Image.open(path).size)


def test_new_files_go_beside_the_original_by_default(photos, do):
    path = make_jpeg(photos / "a.jpg")
    before = path.read_bytes()
    report = do(chain(SMALL, ("save", {})), photos)
    assert report.created == [photos / "SnapBelt" / "a.jpg"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("exists", ["number", "skip", "replace"])
def test_existing_files(photos, tmp_path, do, exists):
    make_jpeg(photos / "a.jpg")
    out = tmp_path / "out"
    out.mkdir()
    (out / "a.jpg").write_bytes(b"mine")
    report = do(chain(SMALL, ("save", {"exists": exists})), photos, out, allow_changes=exists == "replace")
    assert ((out / "a.jpg").read_bytes() == b"mine") == (exists != "replace")
    assert (len(report.created), len(report.left), len(report.replaced)) == {
        "number": (1, 0, 0), "skip": (0, 1, 0), "replace": (0, 0, 1),
    }[exists]  # fmt: skip


def test_replacing_needs_a_yes(photos, do):
    make_jpeg(photos / "a.jpg")
    before = snapshot(photos)
    with pytest.raises(SnapBeltError, match="change 1 existing"):
        do(chain(SMALL, ORIGINAL), photos)
    assert snapshot(photos) == before


def test_undo_puts_back_the_exact_original(photos, data, do, trash):
    path = make_jpeg(photos / "a.jpg")
    os.utime(path, (1_600_000_000, 1_600_000_000))
    os.chmod(path, 0o640)
    before, stat = snapshot(photos), path.stat()
    report = do(chain(SMALL, ORIGINAL), photos, allow_changes=True)
    assert report.replaced == [path] and snapshot(photos) != before
    assert path.stat().st_mode == stat.st_mode
    result = undo_last(data, trash)
    assert result.restored == [path] and not result.left
    assert snapshot(photos) == before
    assert (path.stat().st_mtime, path.stat().st_mode) == (stat.st_mtime, stat.st_mode)
    with pytest.raises(SnapBeltError, match="no run to undo"):
        undo_last(data, trash)


def test_undo_works_when_files_cannot_be_linked(photos, data, do, trash, monkeypatch):
    """Memory cards and other disks have no hard links, so backups are copies there."""
    make_jpeg(photos / "a.jpg")
    before = snapshot(photos)

    def no_links(*_):
        raise OSError(45, "Operation not supported")

    monkeypatch.setattr(undo.os, "link", no_links)
    do(chain(SMALL, ORIGINAL, ("save", {"name": "new"})), photos, allow_changes=True)
    assert (photos / "SnapBelt" / "new.jpg").exists()
    undo_last(data, trash)
    assert snapshot(photos) == before


def test_undo_moves_new_files_to_the_trash_and_removes_empty_folders(photos, tmp_path, data, do, trash):
    make_jpeg(photos / "a.jpg")
    do(chain(SMALL, ("save", {"folder": "x/y"})), photos, tmp_path / "out")
    undo_last(data, trash)
    assert not (tmp_path / "out").exists()
    assert len(list(trash.folder.iterdir())) == 1


def test_undo_never_touches_a_file_changed_since(photos, tmp_path, data, do, trash):
    path = make_jpeg(photos / "a.jpg")
    original = path.read_bytes()
    do(chain(SMALL, ORIGINAL, ("save", {})), photos, tmp_path / "out", allow_changes=True)
    path.write_bytes(b"edited later")
    (tmp_path / "out" / "a.jpg").write_bytes(b"also edited")
    result = undo_last(data, trash)
    assert path.read_bytes() == b"edited later"
    assert (tmp_path / "out" / "a.jpg").read_bytes() == b"also edited"
    assert len(result.left) == 3
    kept = list((data / "undo").rglob("*.original"))
    assert [k.read_bytes() for k in kept] == [original]


def test_undo_brings_back_a_deleted_result(photos, data, do, trash):
    path = make_jpeg(photos / "a.jpg")
    before = snapshot(photos)
    do(chain(SMALL, ORIGINAL), photos, allow_changes=True)
    path.unlink()
    undo_last(data, trash)
    assert snapshot(photos) == before


def test_backups_stay_until_originals_change_again(photos, tmp_path, data, do, trash):
    make_jpeg(photos / "a.jpg")
    before = snapshot(photos)
    do(chain(SMALL, ORIGINAL), photos, allow_changes=True)
    do(chain(("save", {})), photos, tmp_path / "out")
    do(chain(("save", {})), photos, tmp_path / "out")
    assert len(records(data)) == 2
    undo_last(data, trash)
    undo_last(data, trash)
    assert snapshot(photos) == before
    do(chain(SMALL, ORIGINAL), photos, allow_changes=True)
    do(chain(("resize", {"width": "10"}), ORIGINAL), photos, allow_changes=True)
    assert len(records(data)) == 1


def test_one_run_never_replaces_another_image_in_it(photos, do):
    make_jpeg(photos / "a.jpg")
    make_jpeg(photos / "b.jpg", size=(60, 60))
    before = snapshot(photos)
    built = chain(SMALL, ("save", {"folder": str(photos), "name": "a", "exists": "replace"}))
    report = do(built, [photos / "b.jpg", photos / "a.jpg"], allow_changes=True)
    assert not report.replaced
    assert {k: v for k, v in snapshot(photos).items() if k in before} == before


def test_animations_are_not_flattened_over_the_original(photos, tmp_path, do):
    frames = [Image.new("RGB", (40, 40), c) for c in ("red", "blue")]
    path = photos / "a.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:])
    before = path.read_bytes()
    report = do(chain(SMALL, ORIGINAL), photos, allow_changes=True)
    assert path.read_bytes() == before and "several pictures" in report.failed[0][2]


@pytest.mark.skipif(os.name == "nt", reason="read-only works differently on Windows")
def test_read_only_files_are_respected(photos, do):
    path = make_jpeg(photos / "a.jpg")
    path.chmod(0o444)
    before = path.read_bytes()
    report = do(chain(SMALL, ORIGINAL), photos, allow_changes=True)
    assert path.read_bytes() == before and "read-only" in report.failed[0][2]


def test_a_file_that_appears_during_the_run_is_safe(photos, tmp_path, data, trash):
    make_jpeg(photos / "a.jpg")
    out = tmp_path / "out"
    plan = make_plan(chain(SMALL, ("save", {})), find_images([photos]), out)
    out.mkdir()
    (out / "a.jpg").write_bytes(b"someone else")
    report = run(plan, data)
    assert [p.name for p in report.created] == ["a (2).jpg"]
    result = undo_last(data, trash)
    assert snapshot(out) == {"a.jpg": b"someone else"} and not result.left


def test_cancel_leaves_only_whole_files(photos, tmp_path, data, trash):
    for i in range(40):
        make_jpeg(photos / f"{i}.jpg", size=(400, 300))
    before, cancel = snapshot(photos), threading.Event()
    plan = make_plan(chain(SMALL, ("save", {})), find_images([photos]), tmp_path / "out")
    report = run(plan, data, workers=2, cancel=cancel, on_progress=lambda done, *_: done >= 5 and cancel.set())
    assert report.cancelled and report.not_started > 0
    assert len(report.created) + report.not_started == 40
    files = list((tmp_path / "out").iterdir())
    assert len(files) == len(report.created)
    for path in files:
        Image.open(path).load()
    undo_last(data, trash)
    assert snapshot(photos) == before and not (tmp_path / "out").exists()


@pytest.mark.parametrize("moment", ["replace", "create"])
def test_a_crash_can_be_undone(photos, tmp_path, data, do, trash, monkeypatch, moment):
    """Stop dead at the worst moment: the journal line is written, but the file is not in place."""
    make_jpeg(photos / "a.jpg")
    before = snapshot(photos)

    class PowerCut(BaseException):
        pass

    def stop(*_, **__):
        raise PowerCut

    with monkeypatch.context() as patch:
        patch.setattr(undo.os, "replace", stop) if moment == "replace" else patch.setattr(undo, "move_in_place", stop)
        patch.setattr(undo.Path, "unlink", stop)  # nothing gets tidied in a power cut
        patch.setattr(undo.Journal, "close", lambda self: self.file.close())
        with pytest.raises(PowerCut):
            do(chain(SMALL, ORIGINAL if moment == "replace" else ("save", {})), photos, allow_changes=True)
    assert any(".snapbelt-" in name for name in snapshot(photos))
    undo_last(data, trash)
    assert snapshot(photos) == before


def test_a_full_disk_stops_the_run(photos, tmp_path, data, monkeypatch):
    for i in range(6):
        make_jpeg(photos / f"{i}.jpg")

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(undo.Journal, "_temporary", full)
    report = run(make_plan(chain(SMALL, ("save", {})), find_images([photos]), tmp_path / "out"), data, workers=1)
    assert report.stopped == "The disk is full." and not report.created and not report.cancelled


def test_only_one_run_at_a_time(photos, tmp_path, data, do):
    make_jpeg(photos / "a.jpg")
    with only_one(data), pytest.raises(SnapBeltError, match="already busy"):
        do(chain(("save", {})), photos, tmp_path / "out")


def test_one_worker_and_many_give_the_same_files(photos, tmp_path, do):
    for i in range(20):
        make_jpeg(photos / f"{i}.jpg", size=(200 + i, 150))
    built = chain(("rotate", {"angle": 7}), SMALL, ("save", {"name": "x", "type": "png"}))
    do(built, photos, tmp_path / "one", workers=1)
    do(built, photos, tmp_path / "many", workers=16)
    assert snapshot(tmp_path / "one") == snapshot(tmp_path / "many")


def test_folder_values_cannot_climb_out(photos, tmp_path, do):
    exif = Image.Exif()
    exif[272] = "../../escape"
    Image.fromarray(picture()).save(photos / "a.jpg", exif=exif)
    report = do(chain(("save", {"folder": "{exif.camera}"})), photos, tmp_path / "out")
    assert report.created[0].resolve().is_relative_to((tmp_path / "out").resolve())
    assert "not allowed" in do(chain(("save", {"folder": "../x"})), photos, tmp_path / "out").failed[0][2]
