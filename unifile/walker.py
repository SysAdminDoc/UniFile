"""UniFile -- what no scan picks up, whichever part of the app is scanning."""
from __future__ import annotations

import os
import time

from unifile.fileops import TEMP_SUFFIX

PARTIAL_EXTS = {"crdownload", "part", "partial", "download", "opdownload", "!ut", "aria2", "bc!"}
TEMP_EXTS = {"tmp", "temp"}  # browsers start downloads with these, but old ones are only clutter
TEMP_SECONDS = 3600


def is_unfinished(name: str, info: os.stat_result) -> bool:
    """Return whether a file is still being downloaded, copied or edited."""
    ext = os.path.splitext(name)[1].lstrip(".").lower()
    return (ext in PARTIAL_EXTS or name.startswith("~$") or name.endswith(TEMP_SUFFIX)
            or ext in TEMP_EXTS and time.time() - info.st_mtime < TEMP_SECONDS)
