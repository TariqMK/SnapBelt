"""The date and the read-only mark of a saved file."""

import os
import re
import stat
from dataclasses import dataclass
from datetime import datetime

from .errors import SnapBeltError


@dataclass(frozen=True)
class Stamp:
    modified: datetime | None = None
    read_only: bool = False

    def put_on(self, path):
        if self.modified:
            try:
                seconds = self.modified.timestamp()
                os.utime(path, (seconds, seconds))  # macOS also moves the created date back
                if os.name == "nt":
                    _set_created(path, seconds)
            except (OSError, OverflowError, ValueError):
                raise SnapBeltError(f"A file cannot have this date: {self.modified:%Y-%m-%d %H:%M:%S}") from None
        if self.read_only:
            os.chmod(path, os.stat(path).st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def _set_created(path, seconds):
    """Windows keeps a created date that Python cannot set."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]  # fmt: skip
    kernel.SetFileTime.argtypes = [wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 3]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    ticks = int((seconds + 11_644_473_600) * 10_000_000)
    when = wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)
    handle = kernel.CreateFileW(str(path), 0x0100, 7, None, 3, 0, None)  # only the right to change its dates
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.SetFileTime(handle, ctypes.byref(when), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def parse_date(text):
    """Read 2026-05-01, or 2026-05-01 14:30 with or without seconds."""
    text = re.sub(r"\s+", " ", text.strip())
    for style in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, style)
        except ValueError:
            pass
    raise SnapBeltError(f'"{text}" is not a date. Use a form such as 2026-05-01 14:30:00.')
