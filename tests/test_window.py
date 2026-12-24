"""The window, used the way a person uses it, without showing it."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from conftest import chain, make_jpeg
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from snapbelt.engine.chain import Chain, Step
from snapbelt.ui import window as module
from snapbelt.ui.chain_panel import MIME
from snapbelt.ui.document import Document
from snapbelt.ui.photos import CELL
from snapbelt.ui.window import IDLE, Window


@pytest.fixture(scope="session")
def qt():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    module.dress(app)
    return app


@pytest.fixture
def window(qt, data):
    w = Window(data)
    w.asked, w.answers = [], []

    def ask(title, texts, buttons=("OK",)):
        w.asked.append((title, " ".join(texts)))
        return w.answers.pop(0) if w.answers else 0

    w.ask = ask
    w.show()
    yield w
    w.document.stack.setClean()
    w.close()
    w.deleteLater()
    qt.processEvents()


def until(ready, seconds=10):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "it took too long"
        QApplication.processEvents()
        time.sleep(0.002)


def settle(w):
    """Wait until the plan and every picture is ready."""
    calm = [0]

    def ready():
        busy = w.mode != IDLE or w.planner or w.plan_timer.isActive() or w.previews.waiting or w.redraw_timer.isActive()
        calm[0] = 0 if busy else calm[0] + 1
        return calm[0] > 5

    until(ready)


def load(w, photos, built, count=2):
    for number in range(count):
        make_jpeg(photos / f"{number}.jpg")
    w.document.open(built)
    w.add_paths([photos])
    settle(w)


def both(**save):
    return chain(("resize", {"width": "60"}), web=[("save", {"name": "{name}-w"})], other=[("save", save)])


def test_save_and_undo(window, photos, trash):
    load(window, photos, both(name="{name}-o"))
    assert window.save_button.text() == "Save 4 Files" and "Originals stay" in window.line2.text()
    window.save_files()
    settle(window)
    saved = photos / "SnapBelt"
    assert len(list(saved.iterdir())) == 4 and window.line1.text() == "4 files saved" and not window.asked
    assert window.undo_button.isVisible() and not window.save_button.isVisible()
    assert "saved" in window.model.index(0, 1).data(CELL).detail
    window.undo_save()
    settle(window)
    assert not saved.exists() and len(list(trash.folder.iterdir())) == 4
    assert window.save_button.isEnabled() and "4 files moved to the" in window.line2.text()


def test_replacing_asks_first_and_undo_restores(window, photos):
    load(window, photos, both(to="original"))
    before = [p.read_bytes() for p in sorted(photos.glob("*.jpg"))]
    window.save_files()
    settle(window)
    assert window.asked[0][0] == "Replace 2 originals?" and "2 new files" in window.asked[0][1]
    assert [p.read_bytes() for p in sorted(photos.glob("*.jpg"))] == before and not (photos / "SnapBelt").exists()
    window.answers = [1]
    window.save_files()
    settle(window)
    assert [p.read_bytes() for p in sorted(photos.glob("*.jpg"))] != before and window.line1.text() == "4 files saved"
    window.document.select((None, 0))
    window.answers = [1]
    window.undo_save_later()
    settle(window)
    assert [p.read_bytes() for p in sorted(photos.glob("*.jpg"))] == before


def test_a_failed_photo_is_shown_first_and_can_be_retried(window, photos):
    (photos / "9.jpg").write_text("damaged")
    load(window, photos, both(name="{name}-o"))
    assert "1 photo cannot be saved" in window.line2.text()
    window.save_files()
    settle(window)
    assert window.line1.text() == "4 files saved" and window.line2.text() == "1 photo failed"
    assert window.pages.currentIndex() == 2 and "damaged" in window.model.index(0, 1).data(CELL).problem
    make_jpeg(photos / "9.jpg")
    window.retry()
    settle(window)
    assert window.line1.text() == "6 files saved" and window.line2.text() == "No problems"
    assert len(list((photos / "SnapBelt").iterdir())) == 6


def test_cancel_stops_and_leaves_nothing_half_done(window, photos, monkeypatch):
    load(window, photos, both(name="{name}-o"), 30)
    real = module.run
    monkeypatch.setattr(module, "run", lambda *a, **k: real(*a, workers=1, **k))
    window.save_files()
    until(lambda: window.mode == "saving" and window.progress.value() > 0)
    window.cancel()
    settle(window)
    assert window.line1.text().startswith("Stopped") and "not started" in window.line2.text()
    assert not list(photos.rglob("*.tmp"))


def test_pictures_reach_every_view(window, photos):
    load(window, photos, both(name="{name}-o"))
    window.strip.grab()
    settle(window)
    assert all(head.image for head in window.panel.heads.values())
    assert window.stage.after and "60 × 40 px" in window.stage.size_words
    assert window.model.index(1, 0).data(CELL).image
    window.show_view("results")
    window.results.grab()
    settle(window)
    cell = window.model.index(1, 2).data(CELL)
    assert cell.image and cell.title == "1-o.jpg" and "60 × 40 px" in cell.detail
    window._open_result(1, cell.at)
    assert window.document.at == (1, 0) and window.photo == 1 and window.pages.currentIndex() == 1


def test_filter_and_crop_views(window, photos):
    built = chain(("crop", {"mode": "ratio"}), ("filter", {"condition": "width > 500"}), ("save", {}))
    load(window, photos, built)
    assert window.stage.frame and window.stage.before
    window.document.select((None, 1))
    settle(window)
    assert "stops here" in window.stage.message
    assert not window.save_button.isEnabled() and "2 skipped" in window.line2.text()


def test_a_wrong_setting_is_explained_and_stops_saving(window, photos):
    load(window, photos, both(name="{name}-o"))
    edit = window.panel.form.control(window.panel.form.rows["width"][2])
    edit.selectAll()
    QTest.keyClicks(edit, "nonsense")
    settle(window)
    assert not window.save_button.isEnabled() and window.line1.text() == "Not ready to save"
    assert window.panel.heads[None, 0].problem and window.panel.form.rows["width"][3].text()
    window.document.stack.undo()
    settle(window)
    assert window.save_button.isEnabled() and window.document.step.settings["width"] == "60"


def test_lists_keep_their_place_while_a_setting_changes(window, photos):
    load(window, photos, both(name="{name}-o"), 12)
    window.show_view("results")
    QApplication.processEvents()
    window.results.verticalScrollBar().setValue(300)
    window.document.set("width", "50")
    settle(window)
    assert window.results.verticalScrollBar().value() == 300


def test_remove_photos_only_changes_the_list(window, photos):
    load(window, photos, both(name="{name}-o"), 3)
    window.strip.setCurrentIndex(window.model.index(1, 0))
    window.remove_photos()
    settle(window)
    assert [s.path.name for s in window.sources] == ["0.jpg", "2.jpg"] and [s.index for s in window.sources] == [1, 2]
    assert len(list(photos.glob("*.jpg"))) == 3
    window.add_paths([photos])
    settle(window)
    assert len(window.sources) == 3
    window.clear_photos()
    assert window.pages.currentIndex() == 0


def drop(target, data, point):
    event = QDropEvent(
        QPointF(point), Qt.DropAction.MoveAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    )
    target.dropEvent(event)


def test_dropping_photos_and_a_chain(window, photos, tmp_path):
    make_jpeg(photos / "a.jpg")
    both(name="x").save(tmp_path / "Mine.snapbelt")
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(p)) for p in (photos, tmp_path / "Mine.snapbelt")])
    drop(window, data, QPoint(500, 300))
    until(lambda: window.sources)
    assert window.document.chain.name == "Mine" and window.memory.recent() == [str(tmp_path / "Mine.snapbelt")]


def test_dragging_a_step_into_a_branch(window):
    window.document.open(both(name="x"))
    QApplication.processEvents()
    panel, data = window.panel, QMimeData()
    data.setData(MIME, b"(None, 0)")
    head = panel.heads[1, 0]
    drop(panel, data, head.mapTo(panel.viewport(), QPoint(20, 2)))
    assert [s.kind for s in window.document.chain.branches[1].steps] == ["resize", "save"]
    assert window.document.chain.steps == [] and window.document.at == (1, 0)


def test_the_picker_searches_and_adds(window):
    window.document.open(both(name="x"))
    window.pick_step()
    window.picker.search.setText("angle")
    assert "text-watermark" in [b.kind for b in window.picker.buttons]
    window.picker.search.setText("rotate")
    assert [b.kind for b in window.picker.buttons] == ["rotate"]
    QTest.keyClick(window.picker.search, Qt.Key.Key_Return)
    assert [s.kind for s in window.document.chain.steps] == ["resize", "rotate"]


def test_a_changed_chain_is_not_lost(window, tmp_path, monkeypatch):
    window.use_ready_made("Web photos")
    window.document.set("width", "50")
    event = QEvent(QEvent.Type.Close)
    assert not window.close() and "Save the changes" in window.asked[0][0]
    path = tmp_path / "Kept.snapbelt"
    monkeypatch.setattr(module.QFileDialog, "getSaveFileName", lambda *a: (str(path.with_suffix("")), ""))
    window.answers = [2]
    window.new_chain()
    assert Chain.load(path).steps[0].settings["width"] == "50" and window.document.chain.steps == []
    assert event.isAccepted()


def test_every_step_shows_its_settings(window):
    from snapbelt.steps import STEPS

    for kind in STEPS:
        window.document.open(Chain("", [Step(kind)]))
        assert window.panel.form.rows or window.document.step.type.about
        head = window.panel.heads[None, 0]
        assert head.detail or head.problem
    window.document.open(Chain("", [Step("from-the-future")]))
    assert "not available" in window.panel.heads[None, 0].problem


def test_broken_settings_are_kept(qt, data):
    (data / "settings.json").write_text("{broken")
    w = Window(data)
    assert w.memory.problem and next(data.glob("settings.broken-*.json")).read_text() == "{broken"
    w.close()
    assert (data / "settings.json").read_text() != "{broken"


def test_every_chain_change_can_be_undone(qt):
    d = Document()
    d.open(both(name="x"))
    start = d.chain.to_dict()
    d.add("rotate")
    d.duplicate()
    d.move_by(1)
    assert d.at == (0, 0)
    d.move_by(-1)
    d.switch()
    d.note("why")
    d.remove()
    d.add_branch("Third {x}")
    d.duplicate_branch(0)
    d.change_branch(0, "Rename", lambda b: setattr(b, "name", "Zed"))
    d.remove_branch(1)
    end = d.chain.to_dict()
    assert Chain.from_dict(end) and not d.chain.problems()
    count = d.stack.count()
    for _ in range(count):
        d.stack.undo()
    assert d.chain.to_dict() == start and not d.dirty
    for _ in range(count):
        d.stack.redo()
    assert d.chain.to_dict() == end


def test_typing_in_one_field_is_one_undo(qt):
    d = Document()
    d.open(both(name="x"))
    for text in ("6", "61", "612"):
        d.set("width", text)
    assert d.stack.count() == 1
    d.stack.undo()
    assert d.step.settings["width"] == "60"


def test_renaming_asks_follows_and_undoes(window, photos):
    load(window, photos, chain(("move-original", {"name": "trip-{index}"})))
    assert window.save_button.text() == "Move 2 Files" and window.line2.text() == "You will be asked first"
    window.show_view("results")
    window.results.grab()
    settle(window)
    cell = window.model.index(0, 1).data(CELL)
    assert cell.title == "trip-1.jpg" and cell.image
    window.save_files()
    settle(window)
    assert window.asked[0][0] == "Move 2 originals?" and (photos / "0.jpg").exists()
    window.answers = [1]
    window.save_files()
    settle(window)
    assert window.line1.text() == "2 moved" and [s.path.name for s in window.sources] == ["trip-1.jpg", "trip-2.jpg"]
    window.undo_save()
    settle(window)
    assert [s.path.name for s in window.sources] == ["0.jpg", "1.jpg"] and (photos / "0.jpg").exists()


def test_deleting_shows_it_and_undo_brings_the_photo_back(window, photos):
    load(window, photos, chain(("save", {}), ("delete-original", {})))
    window.answers = [1]
    window.save_files()
    settle(window)
    assert window.asked[0][0] == "Delete 2 originals?" and "2 new files" in window.asked[0][1]
    assert "In the" in window.model.index(0, 0).data(CELL).detail and "Undo" in window.stage.message
    window.undo_save()
    settle(window)
    assert len(window.sources) == 2 and (photos / "0.jpg").exists() and window.stage.after
    window.answers = [1]
    window.save_files()
    settle(window)
    window.document.set("name", "x") if window.document.step.kind == "save" else window.document.add("invert")
    settle(window)
    assert window.sources == [] and window.pages.currentIndex() == 0


def test_the_curve_editor(window, photos):
    load(window, photos, chain(("curves", {}), ("save", {})))
    window.document.select((None, 0))
    editor = window.panel.form.rows["curve"][2]
    QTest.mouseClick(editor, Qt.MouseButton.LeftButton, pos=editor._place((128, 200)).toPoint())
    points = window.document.step.settings["curve"]
    assert len(points) == 3 and abs(points[1][1] - 200) <= 2
    QTest.keyClick(editor, Qt.Key.Key_Up)
    assert window.document.step.settings["curve"][1][1] == points[1][1] + 1
    QTest.keyClick(editor, Qt.Key.Key_Delete)
    assert len(window.document.step.settings["curve"]) == 2
    QTest.keyClick(editor, Qt.Key.Key_Insert)
    assert len(window.document.step.settings["curve"]) == 3
    window.document.stack.undo()
    assert not window.document.step.problems()


def test_fine_sliders_fonts_and_lines(window, photos):
    load(window, photos, chain(("exposure", {}), ("text-watermark", {}), ("save", {})))
    window.document.select((None, 0))
    from PySide6.QtWidgets import QSlider

    window.panel.form.rows["exposure"][2].findChild(QSlider).setValue(25)
    assert window.document.step.settings["exposure"] == 1.25
    window.document.select((None, 1))
    fonts = window.panel.form.rows["font"][2]
    fonts.fill()
    assert fonts.count() >= 1 and fonts.currentText() == "Built-in font"
    window.panel.form.rows["text"][2].main.setPlainText("One\nTwo")
    assert window.document.step.settings["text"] == "One\nTwo"
    settle(window)
    assert window.save_button.isEnabled()


def test_the_window_shows_selections(window, photos):
    load(window, photos, chain(("select-area", {}), ("invert", {}), ("resize", {"width": "50 %"}), ("save", {})))
    heads = window.panel.heads
    assert "In the selection" in heads[None, 1].accessibleName() and "Ends the selection" in heads[None, 2].words
    window.document.select((None, 0))
    settle(window)
    before = window.stage.after.copy()
    window.document.set("width", "20 %")
    settle(window)
    assert window.stage.after != before
    window.document.select((None, 2))
    settle(window)
    assert "selection ends here" in window.stage.size_words
    window.document.select((None, 0))
    window.document.switch()
    settle(window)
    assert not any(h.selection for h in window.panel.heads.values())


def test_clear_parts_get_grey_squares(window, photos):
    load(window, photos, chain(("round-corners", {"radius": "50 %"}), ("save", {"type": "png"})))
    window.document.select((None, 0))
    settle(window)
    seen = window.stage.grab().toImage()
    box, dots = window.stage._fit(window.stage.after_size), window.stage.devicePixelRatioF()
    corner = {
        seen.pixelColor(int((box.x() + i) * dots), int((box.y() + 1) * dots)).name() for i in range(1, 20)
    }  # fmt: skip
    assert corner & {"#d9d9d9", "#bdbdbd"}


def test_one_file_from_many_photos_in_the_window(window, photos):
    load(window, photos, chain(("make-pdf", {"page": "a4"}), ("contact-sheet", {"columns": 2})), 3)
    assert window.save_button.text() == "Save 2 Files" and "2 new files" in window.line1.text()
    cell = window.model.index(1, 1).data(CELL)
    assert cell.title == "Photos.pdf" and "Photo 2 of 3 in this file" in cell.detail
    window.document.select((None, 0))
    settle(window)
    assert window.stage.after and "a page of" in window.stage.size_words
    window.document.select((None, 1))
    settle(window)
    assert "Contact sheet: 3 photos" in window.stage.size_words
    window.save_files()
    settle(window)
    assert window.line1.text() == "2 files saved" and "saved" in window.model.index(2, 2).data(CELL).detail


def test_many_files_from_one_photo_in_the_window(window, photos):
    load(window, photos, chain(("split", {}), ("separate", {}), ("save-vector", {})))
    assert window.save_button.text() == "Save Files" and "or more new files" in window.line1.text()
    assert "and 8 more files" in window.model.index(0, 1).data(CELL).detail
    assert window.model.index(0, 2).data(CELL).detail == "One file or more"
    window.document.select((None, 2))
    settle(window)
    assert "drawn as shapes" in window.stage.size_words and window.stage.after


def test_a_shared_file_that_fails_can_be_retried(window, photos):
    load(window, photos, chain(("panorama", {})))
    window.save_files()
    settle(window)
    assert window.line1.text() == "0 files saved" and window.line2.text() == "1 photo failed"
    assert all("overlap" in window.model.index(n, 1).data(CELL).problem for n in (0, 1))
    window.retry()
    settle(window)
    assert "failed" in window.line2.text() and not window.asked


# PDF and SVG, and the Help menu


def test_pdf_pages_are_photos_and_the_size_can_be_undone(window, tmp_path, monkeypatch):
    from PIL import Image

    pages = [Image.new("RGB", (200, 100), c) for c in ("#c00", "#0c0")]
    pages[0].save(tmp_path / "a.pdf", save_all=True, append_images=pages[1:])
    window.document.open(chain(("save", {"type": "png"})))
    window.add_paths([tmp_path / "a.pdf"])
    settle(window)
    assert [s.title for s in window.sources] == ["a.pdf, page 1", "a.pdf, page 2"]
    monkeypatch.setattr(window, "ask_text", lambda *_: "1,000")
    window.vector_action.trigger()
    settle(window)
    assert window.sources[0].shape.width == 1000 == window.document.chain.vector
    window.document.stack.undo()
    assert window.sources[0].shape.width == 3000
    monkeypatch.setattr(window, "ask_text", lambda *_: "5")
    window.vector_action.trigger()
    assert window.asked[-1][0] == "The size was not changed" and window.document.chain.vector == 3000
    window.set_photos(window.sources[:1])
    window.add_paths([tmp_path / "a.pdf"])  # a page that was removed can come back
    settle(window)
    assert len(window.sources) == 2


def test_the_version_button_checks_for_updates(window, monkeypatch):
    said, opened, answers = [], [], [1]

    def talk(title, texts, *rest, **more):
        said.append(title)
        return answers.pop() if answers else 0

    monkeypatch.setattr(window, "talk", talk)
    monkeypatch.setattr(module.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    info = module.update_check.UpdateInfo("1.0.0", "v2.0.0", "https://github.com/release", "Notes")
    monkeypatch.setattr(module.update_check, "check", lambda: info)
    button = window.version_button
    assert not button.hasFocus() and button.accessibleName().startswith("Version v")
    button.click()
    assert button.text() == "checking…" and not button.isEnabled()
    until(lambda: button.isEnabled())
    assert said == ["SnapBelt v2.0.0 is available."] and opened == ["https://github.com/release"]
    assert button.property("newer") and "v2.0.0" in button.toolTip()

    def offline():
        raise module.update_check.UpdateError("Can't reach GitHub: x.")

    monkeypatch.setattr(module.update_check, "check", offline)
    button.click()
    until(lambda: button.isEnabled())
    assert said[-1] == "The check did not work" and len(opened) == 1


def test_the_help_menu(window, monkeypatch):
    said, opened = [], []
    monkeypatch.setattr(window, "talk", lambda title, *_, **__: said.append(title) or 1)
    monkeypatch.setattr(module.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    window.report_problem()
    assert "template=bug.yml" in opened[0]
    window.view_logs()  # no log in the tests, so it says where the file belongs
    assert said == ["View Logs"] and QApplication.clipboard().text().endswith("SnapBelt.log")


def test_the_log_never_has_text_that_the_user_typed():
    words = module.chain_words(chain(("text-watermark", {"text": "Private words"}), ("resize", {"width": "30"})))
    assert "Private" not in words and "text-watermark" in words and "resize" in words


def test_the_window_fits_a_small_screen(qt, data):
    room = qt.primaryScreen().availableGeometry()
    (data / "settings.json").write_text('{"window": [19000, 19000]}')
    window = Window(data)
    least = window.minimumSize()
    assert window.width() == max(room.width(), least.width())
    assert window.height() == max(room.height() - 40, least.height())
    window.previews.close()
    window.deleteLater()
