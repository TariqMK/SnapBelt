"""Asks GitHub for the latest release, only when the user selects it. Nothing is downloaded or installed."""

import json
import logging
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from ._version import __version__

APP = "SnapBelt"
REPOSITORY = "TariqMK/SnapBelt"
LATEST_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
TIMEOUT = 10
USER_AGENT = f"{APP}/{__version__}"
UNREADABLE = f"GitHub sent an answer {APP} can't read. Try again later."
log = logging.getLogger(__name__)


class UpdateError(Exception):
    """Its message is ready to show to the user."""


def parse_version(text):
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(text).strip())
    return tuple(int(n) for n in found.groups()) if found else None


def is_newer(latest, current):
    latest, current = parse_version(latest), parse_version(current)
    return bool(latest and current and latest > current)


@dataclass(frozen=True)
class UpdateInfo:
    current: str
    latest: str
    url: str
    notes: str

    @property
    def branch_build(self):
        return bool(re.fullmatch(r"v?\d+\.\d+\.\d+-[a-z0-9-]+\.\d+", self.current))

    @property
    def dev_build(self):
        return not parse_version(self.current) and not self.branch_build

    @property
    def newer(self):
        return is_newer(self.latest, self.current)

    @property
    def offer(self):
        """True if the release page is worth opening."""
        return self.newer or self.dev_build or self.branch_build


def parse_release(data, current):
    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str) or not parse_version(tag):
        raise UpdateError(UNREADABLE)
    url, notes = data.get("html_url"), data.get("body")
    url = url if isinstance(url, str) and url.startswith("https://") else RELEASES_PAGE
    return UpdateInfo(current, "v" + tag.strip().lstrip("v"), url, notes.strip() if isinstance(notes, str) else "")


def ssl_context():
    """Checks certificates with the operating system's own verifier.

    Python's own check misses Windows root certificates that Windows has not downloaded yet,
    and a built macOS app has no certificate file at all.
    """
    import truststore

    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def check(current=__version__):
    """Ask once. This blocks, so call it from a background thread."""
    started = time.monotonic()
    request = urllib.request.Request(
        LATEST_URL, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    )
    try:
        info = _ask(request, current)
    except UpdateError as error:
        log.warning("Update check with api.github.com failed after %.1f s: %s", time.monotonic() - started, error)
        raise
    log.info("Update check with api.github.com: latest is %s (%.1f s)", info.latest, time.monotonic() - started)
    return info


def _ask(request, current):
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT, context=ssl_context()) as answer:
            data = json.loads(answer.read(5_000_000))
    except urllib.error.HTTPError as error:
        messages = {
            404: f"No {APP} releases are published yet.",
            403: "GitHub limits how often it can be checked. Try again in an hour.",
        }
        code = 403 if error.code == 429 else error.code
        raise UpdateError(messages.get(code, f"GitHub answered with error {code}. Try again later.")) from None
    except OSError as error:  # no connection, a timeout or a certificate problem
        reason = getattr(error, "reason", None) or error
        reason = getattr(reason, "strerror", None) or str(reason) or "no answer"
        raise UpdateError(f"Can't reach GitHub: {reason}. Check the internet connection.") from None
    except ValueError:
        raise UpdateError(UNREADABLE) from None
    return parse_release(data, current)


def _v(text):
    return "v" + text.lstrip("v")


def summary(info):
    """The headline and the detail for the dialog."""
    if info.branch_build or info.dev_build:
        kind = "test" if info.branch_build else "development"
        return (
            f"This is a {kind} build.",
            f"You are running {_v(info.current)}. The latest release is {info.latest}.",
        )
    if info.newer:
        return (
            f"{APP} {info.latest} is available.",
            f"You have {_v(info.current)}. Open the release page to download the new version.",
        )
    return f"{APP} is up to date.", f"{_v(info.current)} is the latest release."
