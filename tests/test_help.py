"""The log, the update check, Report a Problem and the licence notices. Nothing here uses the internet."""

import io
import json
import logging
import ssl
import subprocess
import sys
import threading
import urllib.error
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from snapbelt import app_log, support, update_check
from snapbelt.update_check import UpdateError, parse_release, summary

LOG = logging.getLogger("snapbelt.test")


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    app_log.start(tmp_path)
    yield tmp_path / app_log.NAME
    app_log.end()
    logging.captureWarnings(False)


def test_the_log_trims_itself_at_a_line(tmp_path):
    path = tmp_path / "a.log"
    path.write_text("".join(f"line {n}\n" for n in range(500)))
    handler = app_log.TrimmedFileHandler(path, max_bytes=2000, keep_bytes=1000)
    handler.emit(logging.makeLogRecord({"msg": "new"}))
    handler.close()
    lines = path.read_text().splitlines()
    assert lines[0] == "--- older entries removed ---" and lines[1].startswith("line ") and lines[-1] == "new"
    assert path.stat().st_size < 1100


def test_the_home_folder_is_hidden():
    assert app_log.hide_home("in /Users/ann/Photos/a.jpg", "/Users/ann") == "in ~/Photos/a.jpg"
    assert app_log.hide_home("in /Users/anna/a.jpg", "/Users/ann") == "in /Users/anna/a.jpg"
    assert app_log.hide_home(r"C:\Users\Ann\a c:/users/ann/b", r"C:\Users\Ann") == r"~\a ~/b"


def test_a_session_starts_with_the_system_and_ends_with_a_mark(log):
    app_log.end()
    text = log.read_text()
    assert "SnapBelt v" in text and app_log.system_name() in text and "Data folder" in text
    assert text.splitlines()[-1].endswith(app_log.ENDED) and str(Path.home()) not in text


def test_a_session_that_did_not_end_is_noticed(tmp_path, log):
    app_log.end()
    log.write_text(log.read_text() + "2026 INFO [x] cut off\n")
    app_log.start(tmp_path)
    assert "did not close normally" in log.read_text()


def test_unexpected_errors_are_logged(log):
    def broken():
        raise RuntimeError(f"broken at {Path.home()}/secret")

    thread = threading.Thread(target=broken, name="worker")
    thread.start()
    thread.join()
    try:
        broken()
    except RuntimeError:
        sys.excepthook(*sys.exc_info())
    text = log.read_text()
    assert text.count("RuntimeError: broken at ~/secret") == 2 and "in worker" in text


def test_a_log_that_cannot_be_written_does_not_stop_the_app(tmp_path):
    app_log.start(tmp_path / "missing")
    assert app_log.file() is None


def test_the_command_for_each_system():
    assert support.reveal_command("/a/b c.log", "darwin") == ["open", "-R", "/a/b c.log"]
    assert support.reveal_command("C:\\a\\b c.log", "win32") == 'explorer /select,"C:\\a\\b c.log"'
    assert support.reveal_command("/a/b.log", "linux") == ["xdg-open", str(Path("/a"))]


def test_showing_a_file_that_is_gone_fails_before_anything_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *_, **__: pytest.fail("started"))
    with pytest.raises(OSError, match="not found"):
        support.reveal(tmp_path / "gone.log")


def test_the_report_has_only_the_version_and_the_system():
    url = urlsplit(support.report_url("0.0.0.dev0", "macOS 26.1 & more"))
    assert url.netloc == "github.com" and url.path == "/TariqMK/SnapBelt/issues/new"
    values = {"template": ["bug.yml"], "version": ["0.0.0.dev0"], "os": ["macOS 26.1 & more"]}
    assert parse_qs(url.query) == values and " " not in url.query


@pytest.mark.parametrize(
    ("current", "latest", "headline", "offer"),
    [("1.2.0", "v1.10.0", "SnapBelt v1.10.0 is available.", True), ("1.2.0", "v1.2.0", "SnapBelt is up to date.", False),
     ("2.0.0", "v1.2.0", "SnapBelt is up to date.", False), ("0.0.0.dev0", "v1.0.0", "This is a development build.", True),
     ("1.3.0-new-sync.2", "v1.2.0", "This is a test build.", True)],
)  # fmt: skip
def test_what_the_check_says(current, latest, headline, offer):
    info = parse_release({"tag_name": latest, "html_url": "https://github.com/x"}, current)
    assert summary(info)[0] == headline and info.offer == offer


def test_only_safe_links_are_opened():
    info = parse_release({"tag_name": "v1.0.0", "html_url": "file:///etc/passwd", "body": None}, "0.9.0")
    assert info.url == update_check.RELEASES_PAGE and info.notes == ""


def test_the_request_names_only_the_app_and_checks_certificates(monkeypatch):
    seen = {}

    def urlopen(request, timeout, context):
        seen.update(request=request, timeout=timeout, context=context)
        return io.BytesIO(json.dumps({"tag_name": "v9.0.0"}).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert update_check.check("1.0.0").newer
    assert seen["request"].full_url == update_check.LATEST_URL and seen["timeout"] == 10
    assert set(seen["request"].headers) == {"User-agent", "Accept"}
    assert seen["context"].verify_mode == ssl.CERT_REQUIRED and seen["context"].check_hostname


@pytest.mark.parametrize(
    ("problem", "words"),
    [(urllib.error.HTTPError("", 404, "", {}, None), "No SnapBelt releases are published yet."),
     (urllib.error.HTTPError("", 429, "", {}, None), "Try again in an hour"),
     (urllib.error.HTTPError("", 500, "", {}, None), "error 500"),
     (urllib.error.URLError(OSError(8, "no address")), "Can't reach GitHub: no address."),
     (TimeoutError("timed out"), "Can't reach GitHub: timed out.")],
)  # fmt: skip
def test_a_failed_check_is_explained(monkeypatch, problem, words):
    def urlopen(*_, **__):
        raise problem

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    with pytest.raises(UpdateError, match=words.replace(".", r"\.")):
        update_check.check()


@pytest.mark.parametrize("raw", [b"<html>", b"[]", b'{"tag_name": 5}', b"\xff"])
def test_an_unreadable_answer_is_explained(monkeypatch, raw):
    monkeypatch.setattr("urllib.request.urlopen", lambda *_, **__: io.BytesIO(raw))
    with pytest.raises(UpdateError, match="can't read"):
        update_check.check()
