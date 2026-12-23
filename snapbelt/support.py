"""Small jobs for the Help menu: show a file, report a problem, and the licence notices."""

import logging
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlencode

from ._version import __version__
from .app_log import system_name
from .update_check import REPOSITORY

LICENCES = Path(__file__).parent / "assets" / "THIRD-PARTY-LICENSES.txt"
FILE_MANAGER = {"darwin": "Finder", "win32": "File Explorer"}.get(sys.platform, "the file manager")
log = logging.getLogger(__name__)


def reveal_command(path, system=sys.platform):
    """The command that shows a file in the system's file manager."""
    if system == "darwin":
        return ["open", "-R", str(path)]
    if system == "win32":
        return f'explorer /select,"{path}"'  # a list would be quoted in a way that Explorer does not read
    return ["xdg-open", str(Path(path).parent)]


def reveal(path):
    """Show a file in the file manager. Raises OSError if that cannot start."""
    if not Path(path).exists():
        raise FileNotFoundError(2, "The file was not found", str(path))
    # Explorer gives exit code 1 also when it worked, so no exit code is read.
    subprocess.Popen(
        reveal_command(path), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    log.info("Asked %s to show %s", FILE_MANAGER, path)


def report_url(version=__version__, system=None):
    """The bug form on GitHub, with only the version and the system filled in."""
    values = {"template": "bug.yml", "version": version, "os": system or system_name()}
    return f"https://github.com/{REPOSITORY}/issues/new?{urlencode(values)}"


def licences():
    """The licence notices. They are made when the app is built."""
    try:
        return LICENCES.read_text(encoding="utf-8")
    except OSError:
        return ""
