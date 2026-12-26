"""The window, used the way a person uses it, without showing it."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from conftest import chain, make_jpeg
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDropEvent, QFont, QFontMetrics, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from snapbelt.engine.chain import Branch, Chain, Step
from snapbelt.engine.files import find_images
from snapbelt.engine.preview import look
from snapbelt.ui import chain_panel
from snapbelt.ui import picker as picker_module
from snapbelt.ui import window as module
from snapbelt.ui.chain_panel import BRANCH, FIX, MIME, NO_SAVE, Head
from snapbelt.ui.document import Document
from snapbelt.ui.form import Choice, FontChoice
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

    def ask(title, texts, buttons=("OK",), default=0):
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
    assert (
        window.save_button.text() == "Save Photos"
        and "4 new files" in window.line1.text()
        and "Originals stay" in window.line2.text()
    )
    window.save_files()
    settle(window)
    saved = photos / "SnapBelt"
    assert len(list(saved.iterdir())) == 4 and window.line1.text() == "4 files saved" and not window.asked
    assert window.undo_button.text() == "Undo Save" and window.save_button.text() == "Save Again"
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


def three():
    made = Chain("x", [Step("flip"), Step("rotate")])
    made.branches = [Branch(name, [Step("resize"), Step("save")]) for name in ("Web", "Print", "Social")]
    return made


def names(window):
    return [b.name for b in window.document.chain.branches]


def test_a_click_on_a_branch_hides_its_steps(window):
    document, panel = window.document, window.panel
    document.open(three())
    QApplication.processEvents()
    left = Qt.MouseButton.LeftButton
    document.select((1, 0))
    QTest.mouseClick(panel.tops[0], left)
    assert (0, 0) not in panel.heads and (1, 0) in panel.heads and panel.form  # the open step stays
    QTest.mouseClick(panel.tops[1], left)
    assert (1, 0) not in panel.heads and document.at == (None, 1) and panel.form is None
    assert not document.dirty
    QTest.mouseDClick(panel.tops[1], left)  # the second half of a double-click
    assert (1, 0) not in panel.heads
    QTest.keyClick(panel.tops[1], Qt.Key.Key_Space)
    assert (1, 0) in panel.heads and panel.tops[1].hasFocus() and panel.tops[1].ring
    document.rename_branch(0, "Small")
    assert (0, 0) not in panel.heads  # still hidden under its new name
    document.select((0, 1))
    assert (0, 1) in panel.heads and panel.form  # a selected step is never hidden
    document.open(three())
    assert len(panel.heads) == 8


def test_a_hidden_problem_shows_on_the_branch(window):
    broken = three()
    broken.branches[2].steps[0].settings["width"] = "abc!"
    window.document.open(broken)
    window.document.press_branch(2)
    assert window.panel.counts[2].text() == FIX
    window.document.press_branch(2)
    assert window.panel.counts[2].text() != FIX


def test_moving_a_branch(window):
    document, panel = window.document, window.panel
    document.open(three())
    QApplication.processEvents()
    document.select((0, 1))
    document.press_branch(2)
    data = QMimeData()
    data.setData(BRANCH, b"0")
    view = panel.viewport()
    drop(panel, data, panel.tops[2].mapTo(view, QPoint(20, 40)))  # below the last branch
    assert names(window) == ["Print", "Social", "Web"]
    assert document.at == (2, 1) and panel.form  # the same step stays open
    assert (1, 0) not in panel.heads  # Social is still hidden
    document.stack.undo()
    assert names(window) == ["Web", "Print", "Social"] and document.at == (0, 1)
    QApplication.processEvents()
    data.setData(BRANCH, b"2")
    drop(panel, data, panel.tops[0].mapTo(view, QPoint(20, 0)))
    assert names(window) == ["Social", "Web", "Print"]
    document.stack.undo()
    for target in (1, 2):  # its own place
        document.move_branch(1, target)
        assert names(window) == ["Web", "Print", "Social"]
    document.move_branch(0, 2)
    assert names(window) == ["Print", "Web", "Social"]


def test_dragging_the_top_of_a_branch_moves_it(window, monkeypatch):
    document, panel = window.document, window.panel
    document.open(three())
    QApplication.processEvents()

    def let_go(drag, _):  # the pointer is released above the first branch
        drop(panel, drag.mimeData(), panel.tops[0].mapTo(panel.viewport(), QPoint(20, 0)))

    monkeypatch.setattr(chain_panel.QDrag, "exec", let_go)
    top, left = panel.tops[2], Qt.MouseButton.LeftButton
    QTest.mousePress(top, left, pos=QPoint(60, 18))
    for y in (10, -20):
        move = QMouseEvent(
            QEvent.Type.MouseMove, QPointF(60, y), top.mapToGlobal(QPointF(60, y)), left, left, Qt.KeyboardModifier(0)
        )
        QApplication.sendEvent(top, move)
    assert names(window) == ["Social", "Web", "Print"]
    assert len(panel.heads) == 8  # a drag is not a click, so nothing is hidden


def test_a_step_dropped_on_a_hidden_branch_opens_it(window):
    document, panel = window.document, window.panel
    document.open(three())
    document.press_branch(1)
    QApplication.processEvents()
    data = QMimeData()
    data.setData(MIME, b"(None, 0)")
    drop(panel, data, panel.tops[1].mapTo(panel.viewport(), QPoint(20, 28)))
    assert [s.kind for s in document.chain.branches[1].steps] == ["flip", "resize", "save"]
    assert document.at == (1, 0) and (1, 0) in panel.heads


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


def test_the_start_offers_ready_made_chains_in_a_menu_only(window):
    assert not window.panel.heads and not window.panel.findChildren(Head)
    window.panel.ready_button.menu().actions()[1].trigger()
    assert window.document.chain.name == "Remove personal details" and len(window.panel.heads) == 2


def test_the_chain_fits_its_panel_in_a_small_window(window):
    window.resize(window.minimumSize())
    for name in (None, *module.READY_MADE):
        if name:
            window.use_ready_made(name)
        QApplication.processEvents()
        assert window.panel.widget().width() <= window.panel.viewport().width()


def test_steps_can_be_removed_with_the_button_and_the_delete_key(window):
    window.use_ready_made("Remove personal details")
    QTest.mouseClick(window.panel.heads[None, 0].bin, Qt.MouseButton.LeftButton)
    assert [s.kind for s in window.document.chain.steps] == ["save"]
    QTest.keyClick(window.panel.heads[None, 0], Qt.Key.Key_Delete)
    assert not window.document.chain.steps and window.name_button.text() == "New chain"
    window.document.stack.undo()
    window.document.stack.undo()
    assert len(window.document.chain.steps) == 2 and window.document.chain.name == "Remove personal details"


def test_delete_in_a_setting_does_not_remove_the_step(window):
    window.document.open(both(name="x"))
    edit = window.panel.form.control(window.panel.form.rows["width"][2])
    edit.selectAll()
    QTest.keyClick(edit, Qt.Key.Key_Delete)
    QTest.keyClick(edit, Qt.Key.Key_Backspace)  # the field is empty now
    assert [s.kind for s in window.document.chain.steps] == ["resize"]


def test_clear_empties_the_chain_and_asks_only_after_a_change(window):
    window.use_ready_made("Web photos")
    window.panel.clear_button.click()
    assert not window.document.chain.steps and not window.asked and window.name_button.text() == "New chain"
    window.use_ready_made("Web photos")
    window.document.set("width", "50")
    window.panel.clear_button.click()
    assert window.document.chain.steps and "Save the changes" in window.asked[0][0]


def test_a_saved_chain_keeps_its_name_after_undo(qt, tmp_path):
    d = Document()
    d.open(both(name="x"))
    d.add("rotate")
    d.save(tmp_path / "Mine.snapbelt")
    d.stack.undo()
    assert d.chain.name == "Mine"


def test_save_chain_shows_only_while_there_is_something_to_save(window, tmp_path, monkeypatch):
    button = window.save_chain_button
    assert button.isHidden()
    window.document.add("resize")
    assert not button.isHidden()
    path = tmp_path / "Mine.snapbelt"
    monkeypatch.setattr(module.QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    button.click()
    assert button.isHidden() and len(Chain.load(path).steps) == 1 and window.name_button.text() == "Mine"
    window.document.set("width", "50")
    assert not button.isHidden()
    window.document.stack.undo()
    assert button.isHidden()


def test_the_bar_fits_a_small_window_with_every_button(window, photos):
    load(window, photos, chain(("resize", {"width": "60"}), ("save", {})))
    window.document.chain.name = "A chain with quite a long name"
    window.resize(900, 620)
    window.document.set("width", "50")
    settle(window)
    assert not window.save_chain_button.isHidden() and window.bar.minimumSizeHint().width() <= 900
    window.save_files()
    settle(window)
    assert window.bar.minimumSizeHint().width() <= 900 and window.width() == 900


def kinds(steps):
    return [s.kind for s in steps]


def test_save_is_only_added_by_the_user_and_nothing_lands_after_it(qt):
    d = Document()
    d.open(Chain())
    d.add("resize")
    assert kinds(d.chain.steps) == ["resize"] and d.chain.unsaved() == [None]
    d.add("rotate")
    d.select((None, 0))
    d.add("save")  # the first Save goes last, or Rotate would be lost
    assert kinds(d.chain.steps) == ["resize", "rotate", "save"] and d.at == (None, 2) and not d.chain.problems()
    d.add("flip")  # with Save selected
    assert kinds(d.chain.steps) == ["resize", "rotate", "flip", "save"] and d.at == (None, 2)
    d.select((None, 3))
    d.add("save-for-web")  # another file from the same photo
    assert kinds(d.chain.steps)[-2:] == ["save", "save-for-web"]
    d.add_branch("Web")
    assert d.chain.branches[0].steps == [] and d.chain.unsaved() == [0]
    d.add("save")
    assert d.chain.branches[0].steps[0].settings == {"name": "{name}-web"} and not d.chain.problems()


def test_a_missing_save_step_is_shown_until_it_is_added(window, photos):
    panel, d = window.panel, window.document
    assert not panel.notices  # an empty chain has nothing to finish
    load(window, photos, chain(("resize", {"width": "60"})))
    assert window.line1.text() == "Not ready to save" and window.line2.text() == "Add a Save step"
    assert not window.save_button.isEnabled() and list(panel.notices) == [None]
    QTest.mouseClick(panel.notices[None], Qt.MouseButton.LeftButton)
    settle(window)
    assert kinds(d.chain.steps) == ["resize", "save"] and not panel.notices and window.save_button.isEnabled()
    d.switch()  # a Save that is off saves nothing
    assert list(panel.notices) == [None]
    d.switch()
    d.add_branch("Web")
    settle(window)
    assert list(panel.notices) == [0] and window.line2.text() == "Add a Save step to Web"
    d.press_branch(0)
    assert not panel.notices and panel.counts[0].text() == NO_SAVE  # hidden steps still say it
    d.press_branch(0)
    panel.notices[0].click()
    settle(window)
    assert not panel.notices and window.save_button.isEnabled()


def test_the_folder_button_and_the_words_below_it(window, photos, tmp_path, monkeypatch):
    window.document.open(chain(("save", {})))
    form = window.panel.form
    assert form.place_words.accessibleName() == "Saves to a SnapBelt folder beside each photo"
    load(window, photos, chain(("save", {})))
    form = window.panel.form
    assert form.place_words.accessibleName() == f"Saves to {photos / 'SnapBelt'}"
    chosen = tmp_path / "My {best} photos"
    chosen.mkdir()
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *a: str(chosen))
    form.folder_button.click()
    settle(window)
    assert window.panel.form.place_words.accessibleName() == f"Saves to {chosen}"
    window.save_files()
    settle(window)
    assert len(list(chosen.iterdir())) == 2 and not (photos / "SnapBelt").exists()
    window.panel._set("to", "original")
    window.panel.form.refresh()
    assert window.panel.form.place.isHidden()


@pytest.mark.parametrize("kind", ["image-watermark", "background"])
def test_a_click_in_an_empty_file_field_asks_for_the_file(window, tmp_path, monkeypatch, kind):
    window.document.open(chain((kind, {}), ("save", {})))
    window.document.select((None, 0))
    form, left = window.panel.form, Qt.MouseButton.LeftButton
    edit = form.control(form.rows["file"][2])
    logo, asked, answers = str(tmp_path / "logo.png"), [], ["", str(tmp_path / "logo.png")]
    make_jpeg(tmp_path / "logo.png")
    monkeypatch.setattr(module.QFileDialog, "getOpenFileName", lambda *a: asked.append(a) or (answers.pop(0), ""))
    QTest.mouseClick(edit, Qt.MouseButton.RightButton)
    edit.setFocus()
    assert not asked  # the menu and the Tab key leave the field free for typing
    QTest.mouseClick(edit, left)
    assert len(asked) == 1 and edit.text() == "" and form.rows["file"][3].text()  # cancelled
    QTest.mouseClick(edit, left)
    assert len(asked) == 2 and edit.text() == logo and not form.rows["file"][3].text()
    assert window.document.chain.steps[0].settings["file"] == logo
    QTest.mouseClick(edit, left)
    assert len(asked) == 2  # a path that is there can be edited


def test_the_chain_can_be_made_wider_and_stays_so(window, data):
    normal = window.panel.width()
    window.grip.moved.emit(400)
    assert window.panel.width() == 400
    window.grip.moved.emit(50)
    assert window.panel.width() == module.NARROW
    QTest.keyClick(window.grip, Qt.Key.Key_Right)
    window.memory.save()
    again = Window(data)
    assert again.panel.width() == window.panel.width() == module.NARROW + 16
    again.previews.close()
    again.deleteLater()
    window.grip.reset.emit()
    assert window.panel.width() == normal


def test_lists_of_choices_are_not_cut_off(window):
    from snapbelt.steps import STEPS

    window.resize(window.minimumSize())
    too_long = {"change-selection"}  # ends in "…" in the narrowest chain, and is whole in the open list
    for kind in STEPS:
        window.document.open(Chain("", [Step(kind)]))
        QApplication.processEvents()
        assert window.panel.widget().width() <= window.panel.viewport().width(), kind
        for box in window.panel.form.findChildren(Choice):
            if box.isVisible() and not isinstance(box, FontChoice) and kind not in too_long:
                assert box.width() >= box.need() - 4, (kind, box.accessibleName())


def test_every_step_has_an_icon_that_draws(window):
    from snapbelt.steps import STEPS
    from snapbelt.ui.theme import ICONS, icon, step_icon

    for kind in STEPS:
        assert step_icon(Step(kind)) in ICONS
    assert step_icon(Step("from-the-future")) == "warn"
    for name in ICONS:
        picture = icon(name).pixmap(64, 64).toImage()
        assert any(picture.pixelColor(x, y).alpha() for x in range(64) for y in range(64)), name


def test_a_typing_mistake_is_explained_once(window, photos):
    load(window, photos, both(name="{name}-o"))
    edit = window.panel.form.control(window.panel.form.rows["width"][2])
    edit.selectAll()
    QTest.keyClicks(edit, "oops")
    settle(window)
    assert window.panel.form.rows["width"][3].text() == "Type a size, such as 800 px or 50 %."
    assert window.panel.heads[None, 0].words == "Needs a fix"
    assert window.stage.message == "Fix the setting in red to see this photo" and window.line2.text() == "Fix Resize"
    window.document.select((0, 0))
    settle(window)
    assert window.stage.message == "Fix Resize to see this photo"
    assert "Type a size" in window.panel.heads[None, 0].words  # this step is closed, so it says it itself


def test_save_again_makes_the_files_again(window, photos):
    load(window, photos, chain(("resize", {"width": "60"}), ("save", {})))
    window.save_button.setFocus()
    window.save_button.click()
    settle(window)
    assert window.save_button.isVisible() and window.save_button.isEnabled()
    assert window.focusWidget() is window.save_button
    window.save_button.click()
    settle(window)
    assert len(list((photos / "SnapBelt").iterdir())) == 4 and window.save_button.text() == "Save Again"


def test_enter_presses_the_blue_button(window):
    del window.ask  # the real one
    seen = []

    def look():
        dialog = QApplication.activeModalWidget()
        blue = [b.text() for b in dialog.findChildren(QPushButton) if b.property("kind") == "main"]
        seen.append((blue, [b.text() for b in dialog.findChildren(QPushButton) if b.isDefault()]))
        QTest.keyClick(dialog, Qt.Key.Key_Return)

    window.document.add("resize")
    for work, name in (
        (window._may_leave, "Save"),
        (window.show_about, "Close"),
        (lambda: window.ask("Replace 2 originals?", [], ("Cancel", "Replace")), "Cancel"),
    ):
        window.save_chain = lambda: True
        QTimer.singleShot(50, look)
        work()
        assert seen[-1] == ([name], [name])


def test_zoom(window, photos):
    make_jpeg(photos / "big.jpg", (3000, 2000))
    window.document.open(chain(("brightness", {"brightness": 20}), ("save", {})))
    window.add_paths([photos])
    settle(window)
    stage = window.stage
    assert stage.zoom is None and stage.fit_button.isChecked() and stage.after.width() < 3000
    point = QPointF(120, 90)

    def under():
        box = stage._fit(stage.size_now)
        return (point.x() - box.x()) / box.width(), (point.y() - box.y()) / box.height()

    stage.set_zoom(1)
    settle(window)
    assert stage.full_button.isChecked() and stage.after.width() == stage.before.width() == 3000
    was = under()
    stage.zoom_by(2, point)
    assert stage.zoom == 2 and under() == pytest.approx(was) and stage.full_button.text() == "200 %"
    stage.pan(100000, 100000)
    box = stage._fit(stage.size_now)
    assert (box.x(), box.y()) == pytest.approx((0, 0))  # it stops at the corner of the photo
    stage.grab()
    split = stage.split
    QTest.mousePress(stage, Qt.MouseButton.LeftButton, pos=QPoint(60, 60))
    QTest.mouseMove(stage, QPoint(40, 50))
    QTest.mouseRelease(stage, Qt.MouseButton.LeftButton, pos=QPoint(40, 50))
    assert stage._fit(stage.size_now).x() == pytest.approx(-20) and stage.split == split
    stage.zoom_by(0.001)
    assert stage.zoom is None and stage.fit_button.isChecked()


def test_a_zoomed_preview_keeps_few_large_pictures(photos):
    make_jpeg(photos / "a.jpg", (600, 400))
    steps = [("brightness", {"brightness": n}) for n in (5, 10, 15, 20)]
    source = find_images([photos])[0]
    whole, lean = look(chain(*steps), source, 600), look(chain(*steps), source, 600, last=2)
    assert [v.pixels.shape[1] for v in lean.after.values()] == [1, 1, 600, 600]
    assert (lean.after["/3"].pixels == whole.after["/3"].pixels).all()


def test_menus_open_below_their_button_and_are_not_mirrored(window):
    window.move(0, 0)
    for button in (window.name_button, window.panel.ready_button):
        seen = []

        def look(button=button, seen=seen):
            menu = button.menu()
            seen.append((menu.x(), menu.layoutDirection()))
            menu.close()

        QTimer.singleShot(50, look)
        button.click()
        until(lambda seen=seen: seen)
        assert seen == [(button.mapToGlobal(QPoint(0, 0)).x(), Qt.LayoutDirection.LeftToRight)]
    actions = [a for a in window.name_button.menu().actions() if not a.isSeparator()]
    assert len(actions) == 6 and all(a.shortcut().isEmpty() for a in actions)
    window.document.open(both(name="x"))
    actions[0].trigger()
    assert not window.document.chain.steps


def test_the_picker_lists_every_step_in_a_category(window):
    from snapbelt.steps import STEPS

    assert set(picker_module.ABOUT) == set(STEPS)
    window.pick_step()
    picker = window.picker
    assert [b.kind for b in picker.buttons] == list(picker_module.COMMON) and picker.categories["Common"].isChecked()
    found = []
    for name, button in picker.categories.items():
        button.click()
        assert picker.categories[name].isChecked() and picker.buttons
        found += [b.kind for b in picker.buttons] if name != "Common" else []
        QApplication.processEvents()
        for row in picker.buttons:
            font = QFont(row.font())
            font.setPixelSize(12)
            assert QFontMetrics(font).horizontalAdvance(row.about) <= row.width() - 48, row.about
    assert sorted(found) == sorted(STEPS)
    picker.search.setText("hide")
    assert [b.kind for b in picker.buttons] == ["mosaic"] and not picker.categories["Common"].isChecked()
    picker.categories["Common"].click()
    assert picker.search.text() == "" and len(picker.buttons) == len(picker_module.COMMON)
    picker.search.setFocus()
    QTest.keyClick(picker, Qt.Key.Key_Down)
    QTest.keyClick(picker, Qt.Key.Key_Down)
    QTest.keyClick(picker.buttons[1], Qt.Key.Key_Return)
    assert window.document.chain.steps[0].kind == picker_module.COMMON[1]


def test_a_filter_is_set_with_lists(window, photos):
    make_jpeg(photos / "wide.jpg", (300, 100))
    load(window, photos, chain(("filter", {"condition": "width >= 200"}), ("save", {})))
    lists = window.panel.form.conditions
    assert lists.rows == [("width", "at least", "200 px")] and lists.count.text() == "1 of 3 photos match"
    window.photo = 0
    window._show_stage()
    settle(window)
    assert window.stage.message == "This photo stops here. Width is 120 px, not at least 200 px"
    lists.values[0].selectAll()
    QTest.keyClicks(lists.values[0], "100")
    settle(window)
    assert window.document.step.settings["condition"] == "width >= 100" and lists.count.text() == "3 of 3 photos match"
    lists.values[0].selectAll()
    QTest.keyClicks(lists.values[0], "wide")
    settle(window)
    assert lists.values[0].property("wrong") == "true" and lists.count.text() == ""
    assert window.panel.form.rows["condition"][3].text() == "Width: type a number, such as 2400 px."
    lists.values[0].selectAll()
    QTest.keyClicks(lists.values[0], "250")
    lists.add_button.click()
    lists._detail(1, "shape")
    lists._join("or")
    settle(window)
    assert window.document.step.settings["condition"] == "width >= 250 or width > height"
    assert (
        lists.count.text() == "3 of 3 photos match" and window.panel.widget().width() <= window.panel.viewport().width()
    )
    lists._remove(0)
    window.document.stack.undo()
    settle(window)
    assert window.panel.form.conditions.rows


def test_a_filter_that_lists_cannot_show_stays_typed(window):
    text = "width * height > 1000000 and not has(exif.iso)"
    window.document.open(chain(("filter", {"condition": text}), ("save", {})))
    lists = window.panel.form.conditions
    assert lists.typing and lists.main.text() == text and not lists.switch.isEnabled()
    window.activateWindow()
    lists.main.setFocus()
    until(lists.main.hasFocus)
    lists.main.selectAll()
    QTest.keyClicks(lists.main, "height > 50")
    assert lists.main.text() == "height > 50"
    assert lists.switch.isEnabled()
    lists.switch.click()
    assert lists.rows == [("height", "more than", "50 px")]
    lists.switch.click()
    assert lists.typing and lists.main.text() == "height > 50"


def test_the_add_menu_has_photos_and_folder(window, photos, monkeypatch):
    load(window, photos, chain(("save", {})))
    chosen = []
    monkeypatch.setattr(window, "add_photos", lambda: chosen.append("photos"))
    monkeypatch.setattr(window, "add_folder", lambda: chosen.append("folder"))
    for width in (900, 1280):
        window.resize(width, 620)
        assert not window.add_button.isHidden() and window.add_button.text() == "Add"
    actions = window.add_button.menu().actions()
    assert [a.text() for a in actions] == ["Photos…", "Folder…"]
    for action in actions:
        action.trigger()
    assert chosen == ["photos", "folder"]


def test_a_long_step_shows_its_name_when_it_opens(window):
    from snapbelt.steps import STEPS

    window.resize(window.minimumSize())
    for kind in STEPS:
        window.document.open(chain(("rotate", {}), ("flip", {}), (kind, {}), ("save", {})))
        window.document.select((None, 2))
        QApplication.processEvents()
        head = window.panel.heads[None, 2]
        top = head.mapTo(window.panel.viewport(), QPoint(0, 0)).y()
        assert 0 <= top <= window.panel.viewport().height() - head.height(), kind


def test_a_click_on_an_open_step_hides_its_settings(window, photos):
    load(window, photos, chain(("resize", {"mode": "smaller", "smaller": 0}), ("flip", {}), ("save", {})))
    document, panel = window.document, window.panel
    first, second = (None, 0), (None, 1)

    def click(at):
        QTest.mouseClick(panel.heads[at], Qt.MouseButton.LeftButton)

    document.select(second)
    click(first)
    assert document.at == first and panel.form and panel.heads[first].problem == FIX
    click(first)
    assert document.at == first and panel.form is None  # still selected
    assert panel.heads[first].problem not in ("", FIX)  # the whole message, as no form says it now
    assert not document.dirty  # nothing in the chain changed
    click(first)
    assert panel.form
    click(first)
    document.switch()
    document.move(first, (None, 2))
    assert document.at == second and panel.form is None
    document.stack.undo()
    assert document.at == first and panel.form  # an undo shows what it changed
    click(first)
    click(second)
    assert document.at == second and panel.form
    QTest.keyClick(panel.heads[second], Qt.Key.Key_Space)
    assert panel.form is None
    document.add("rotate")
    assert document.step.kind == "rotate" and panel.form
    click(document.at)
    QTest.mouseDClick(panel.heads[document.at], Qt.MouseButton.LeftButton)
    assert document.step.kind == "rotate" and panel.form is None  # one click counts, not two
    document.open(chain(("flip", {}), ("save", {})))
    assert panel.form


def test_only_the_keyboard_outlines_a_step(window, photos):
    load(window, photos, chain(("resize", {}), ("flip", {}), ("save", {})))
    panel, at = window.panel, (None, 1)
    QTest.mouseClick(panel.heads[at], Qt.MouseButton.LeftButton)
    assert panel.heads[at].hasFocus() and not panel.heads[at].ring
    QTest.keyClick(panel.heads[at], Qt.Key.Key_Space)
    assert panel.heads[at].hasFocus() and panel.heads[at].ring  # also on the new row
    QTest.mouseClick(panel.heads[at], Qt.MouseButton.LeftButton)
    assert not panel.heads[at].ring
    panel.heads[None, 0].setFocus(Qt.FocusReason.TabFocusReason)
    assert panel.heads[None, 0].ring


def test_resize_by_a_percentage(window, photos):
    from PIL import Image

    load(window, photos, chain(("resize", {}), ("save", {})))
    window.document.select((None, 0))
    form = window.panel.form
    choice = form.rows["mode"][2]
    choice.setCurrentIndex(choice.findData("smaller"))
    choice.activated.emit(choice.currentIndex())
    shown = {key for key, (_, _, control, _) in form.rows.items() if not control.isHidden()}
    assert shown == {"mode", "smaller", "method"}
    edit = form.rows["smaller"][2].main
    edit.setFocus()
    edit.selectAll()
    QTest.keyClicks(edit, "40")
    settle(window)
    assert window.document.step.settings["smaller"] == 40 and window.panel.heads[None, 0].detail == "40 % smaller"
    window.save_files()
    settle(window)
    made = sorted((photos / "SnapBelt").iterdir())
    with Image.open(made[0]) as image:
        assert image.size == (72, 48)


def test_the_lesser_watermark_settings_are_under_more(window):
    built = chain(("text-watermark", {}), ("flip", {}), ("save", {}))
    window.document.open(built)
    window.document.select((None, 0))
    form = window.panel.form
    more = set(window.document.step.type.more)
    assert more < {f.key for f in window.document.step.type.fields}

    def shown(form):
        return {key for key, (_, _, control, _) in form.rows.items() if not control.isHidden()}

    assert shown(form) == {"text", "font", "size", "colour", "opacity", "position"}
    form.more_button.click()
    assert {"bold", "outline", "shadow", "angle"} <= shown(form) and form.more_button.text() == "Fewer Settings"
    window.document.select((None, 1))
    assert window.panel.form.more_button is None
    window.document.select((None, 0))
    assert "bold" in shown(window.panel.form)  # it stays open
    window.panel.form.more_button.click()
    assert not more & shown(window.panel.form)
    for value in ("3 px", "wrong"):  # one that is changed, and one with a mistake
        window.panel.opened.clear()
        window.document.open(chain(("text-watermark", {"outline": value}), ("save", {})))
        window.document.select((None, 0))
        assert "outline" in shown(window.panel.form)


def test_outlines_of_controls_stand_out():
    from PySide6.QtGui import QColor

    from snapbelt.ui import theme

    def light(name):
        parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in QColor(name).getRgbF()[:3]]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    for colours in (theme.LIGHT, theme.DARK):
        for around in ("card", "panel", "raise", "bg", "stage"):
            high, low = sorted((light(colours["edge"]), light(colours[around])), reverse=True)
            assert (high + 0.05) / (low + 0.05) >= 3, around


def test_clear_lines_up_with_add_step_and_the_strip_has_a_margin(window, photos):
    load(window, photos, chain(("save", {})))
    panel = window.panel
    assert panel.clear_button.text() == "Clear Chain" and not panel.clear_button.icon().isNull()
    left = [b.mapTo(panel, QPoint(0, 0)).x() for b in (panel.add_button, panel.clear_button)]
    assert left[0] == left[1]
    assert window.strip.viewport().x() >= 8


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
    d.add_save(2)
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
    assert window.save_button.text() == "Save Photos" and "2 new files" in window.line1.text()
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
    assert window.save_button.text() == "Save Photos" and "or more new files" in window.line1.text()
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


def test_the_log_does_not_say_why_a_photo_was_skipped(window, photos, caplog):
    built = chain(("filter", {"condition": 'contains(name, "Private")'}), ("save", {}))
    with caplog.at_level("INFO"):
        load(window, photos, built)
        window.save_files()
        settle(window)
        make_jpeg(photos / "Private.jpg")
        load(window, photos, built, 3)
        window.save_files()
        settle(window)
    said = [r.getMessage() for r in caplog.records]
    assert any("was skipped by a filter" in line for line in said)
    assert not any("contain" in line and "Private" in line for line in said)


def test_the_window_fits_a_small_screen(qt, data):
    room = qt.primaryScreen().availableGeometry()
    (data / "settings.json").write_text('{"window": [19000, 19000]}')
    window = Window(data)
    least = window.minimumSize()
    assert window.width() == max(room.width() - 16, least.width())
    assert window.height() == max(room.height() - 40, least.height())
    window.previews.close()
    window.deleteLater()
