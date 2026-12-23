"""UniFile — Settings files that survive a crash, a power cut and a damaged disk.

A save goes to a new file first, which then takes the old one's place, so stopping the app halfway leaves the old
file as it was. Beside it stays a copy of the same save, ``name.json.bak``. That's the newest save on purpose: an
older one could bring back a server user who was removed, or an API key that has moved to the keyring since.

A file that can't be read any more becomes ``name.json.bad``, the copy takes its place, and whoever called
``listen`` hears about it in plain words.
"""
from __future__ import annotations

import glob
import json
import logging
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

_log = logging.getLogger(__name__)

# Windows refuses to open or replace a file in the moment another program has it open.
TRIES, WAIT = 20, 0.05
_OLD_LEFTOVER = 24 * 3600

_WHAT = {
    "accessibility.json": "Your text size",
    "active_profile.json": "Your scan profile settings",
    "ai_providers.json": "Your AI provider settings",
    "cloud_remotes.json": "Your list of cloud remotes",
    "collaboration.json": "The server's users and access rules",
    "corrections.json": "Your category corrections",
    "custom_categories.json": "Your own categories",
    "duplicate_keep_rules.json": "Your rules for which duplicate to keep",
    "face_db.json": "The people in your Face Library",
    "folder_rules.json": "Your Folder Rules",
    "folder_rules.json.draft": "Your unsaved Folder Rules changes",
    "headless_jobs.json": "Your scheduled jobs",
    "inbox.json": "Your inbox folder setting",
    "learning_patterns.json": "What UniFile learned from your corrections",
    "libraries.json": "Your list of libraries",
    "ollama_settings.json": "Your AI model settings",
    "pc_categories.json": "Your PC Files categories",
    "photo_settings.json": "Your photo settings",
    "protected_paths.json": "Your list of protected folders",
    "query_history.json": "Your search history",
    "rules.json": "Your classification rules",
    "saved_searches.json": "Your saved searches",
    "sort_rules.csv": "Your sort rules",
    "theme.json": "Your theme choice",
    "trusted_plugins.json": "Your list of trusted plugins",
    "watch_history.json": "The history of your watched folders",
    "watch_jobs.json": "The files waiting in your watched folders",
    "watch_settings.json": "Your watched folders",
}

_locks: dict[str, threading.RLock] = {}
# How each file looked when it was last loaded or saved here. None means it couldn't be used.
_seen: dict[str, tuple[int, int] | None] = {}
_swept: set[str] = set()
_stuck: set[str] = set()
_news_lock = threading.Lock()
_listeners: list[Callable[[str], None]] = []
_waiting: list[str] = []


class Damaged(ValueError):
    """A settings file can't be used any more, and there's no good copy of it."""


# ── Reading ──────────────────────────────────────────────────────────────────

def read_settings(path: str, fits: Callable[[Any], bool] | None = None, *, parse: Callable[[bytes], Any] = json.loads,
                  aside: str = ".bad", leave: bool = False, tries: int = TRIES) -> Any:
    """Return what the settings file holds, from its copy when the file itself is damaged.

    *fits* checks what was read. *leave* keeps a damaged file where it is as long as there's no copy to go back to.
    Raises FileNotFoundError when there's no file, OSError when it can't be opened, and Damaged when nothing's left.
    """
    path = os.fspath(path)
    key = _key(path)
    with _lock(key):
        broken = False
        data = None
        try:
            data, stamp = _look(path, parse, tries)
        except FileNotFoundError:
            _seen.pop(key, None)
            raise
        except OSError:
            _seen[key] = None
            raise
        except (ValueError, RecursionError):
            broken = True
        if not broken and (fits is None or fits(data)):
            _seen[key] = stamp
            _stuck.discard(key)
            return data
        _seen[key] = None
        copy = _copy(path, parse, fits)
        if copy is not None:
            _go_back(path, copy[1], aside)
            return copy[0]
        if broken and not leave:
            _start_over(path, aside)
        raise Damaged(f"{path} is damaged")


def load_json_safe(path: str, default: Any, *, expected_type: type | tuple[type, ...] | None = None) -> Any:
    """Return what the settings file holds, or *default* when there's none or nothing can be read. Never raises.

    Only for UniFile's own settings: a damaged file is renamed. Read a file the user picked with ``open``.
    """
    if not path:
        return default

    def fits(data: Any) -> bool:
        return expected_type is None or isinstance(data, expected_type)

    try:
        return read_settings(path, fits)
    except FileNotFoundError:
        return default
    except ValueError:
        return default
    except OSError as exc:
        copy = _copy(path, json.loads, fits)
        if copy is None:
            _tell_once(_key(path), f"{_what(path)} couldn't be opened, so UniFile goes on without it for now: {exc}")
            return default
        _seen.pop(_key(path), None)  # nothing was lost, so a later save may replace the file
        return copy[0]


def _look(path: str, parse: Callable[[bytes], Any], tries: int) -> tuple[Any, tuple[int, int]]:
    """Read the file. An editor or an older version may be halfway through writing it, so bad news gets a second look."""
    for last in ([True] if tries <= 1 else [False, True]):
        raw, stamp = _again(lambda: _bytes(path), tries)
        try:
            return parse(raw), stamp
        except (ValueError, RecursionError):
            if last:
                raise
            time.sleep(WAIT)
    raise AssertionError("unreachable")


def _bytes(path: str) -> tuple[bytes, tuple[int, int]]:
    with open(path, "rb") as handle:
        info = os.fstat(handle.fileno())
        return handle.read(), (info.st_mtime_ns, info.st_size)


def _copy(path: str, parse: Callable[[bytes], Any], fits: Callable[[Any], bool] | None) -> tuple[Any, bytes] | None:
    try:
        raw = _bytes(path + ".bak")[0]
        data = parse(raw)
    except (OSError, ValueError, RecursionError):
        return None
    return (data, raw) if fits is None or fits(data) else None


# ── Writing ──────────────────────────────────────────────────────────────────

def save_json_safe(path: str, data: Any, *, indent: int | None = 2) -> bool:
    """Save a settings file and its copy. Returns False when that failed, and then the old file is still there."""
    try:
        return save_settings(path, _dumps(data, indent)) if path else False
    except (TypeError, ValueError):
        return False


def save_settings(path: str, raw: bytes, parse: Callable[[bytes], Any] = json.loads) -> bool:
    """Save a settings file that isn't JSON, or is JSON already."""
    path = os.fspath(path)
    key = _key(path)
    with _lock(key):
        try:
            _keep_unread(path, key, parse)
            write_file(path, raw)
        except OSError as exc:
            _tell_once(key, f"{_what(path)} couldn't be saved: {exc}")
            return False
        _seen[key] = _stamp(path)
        _stuck.discard(key)
        try:
            write_file(path + ".bak", raw)
        except OSError as exc:
            _log.warning("%s has no copy: %s", path, exc)
        _sweep(path, key)
    return True


def write_json(path: str, data: Any, *, indent: int | None = 2) -> bool:
    """Write a report, an export or a cache: whole or not at all, and with no copy beside it."""
    try:
        write_file(os.fspath(path), _dumps(data, indent))
    except (OSError, TypeError, ValueError):
        return False
    return True


def write_file(path: str, raw: bytes) -> None:
    """Put *raw* in the file, or raise OSError and leave the old file as it was."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fresh = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(fresh, "xb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        _again(lambda: os.replace(fresh, path), TRIES)
    except BaseException:
        try:
            os.remove(fresh)
        except OSError:
            pass
        raise


def remove_settings(path: str) -> None:
    """Delete a settings file with its copies, so nothing the user removed stays behind."""
    key = _key(path)
    with _lock(key):
        for suffix in (".bak", ".bad", ""):
            try:
                _again(lambda suffix=suffix: os.remove(path + suffix), TRIES)
            except FileNotFoundError:
                pass
        _seen.pop(key, None)


def _dumps(data: Any, indent: int | None) -> bytes:
    try:
        return json.dumps(data, indent=indent, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # Windows allows half an emoji in a file name
        return json.dumps(data, indent=indent).encode("ascii")


def _keep_unread(path: str, key: str, parse: Callable[[bytes], Any]) -> None:
    """Set the old file aside when UniFile never got to use what's in it."""
    try:
        now = _stamp(path)
    except FileNotFoundError:
        return
    if key in _seen and _seen[key] == now:
        return
    if key not in _seen or _seen[key] is not None:  # somebody else's save is fine to replace
        try:
            parse(_again(lambda: _bytes(path), TRIES)[0])
            return
        except (ValueError, RecursionError):
            pass
    _again(lambda: os.replace(path, path + ".bad"), TRIES)
    _tell(f"{_what(path)} couldn't be read before this save. The old file is kept as {path}.bad.")


# ── A damaged file ───────────────────────────────────────────────────────────

def _go_back(path: str, raw: bytes, aside: str) -> None:
    key = _key(path)
    try:
        shutil.copyfile(path, path + aside)
        write_file(path, raw)
    except OSError as exc:
        _tell_once(key, f"{_what(path)} couldn't be read, so UniFile uses the last good copy. "
                        f"The damaged file {path} couldn't be replaced: {exc}")
        return
    _seen[key] = _stamp(path)
    _tell(f"{_what(path)} couldn't be read, so UniFile went back to the last good copy. "
          f"The damaged file is kept as {path}{aside}.")


def _start_over(path: str, aside: str) -> None:
    lost = f"{_what(path)} couldn't be read and there's no good copy, so UniFile starts over without it. "
    try:
        _again(lambda: os.replace(path, path + aside), TRIES)
    except OSError as exc:
        _tell_once(_key(path), f"{lost}The damaged file {path} couldn't be set aside: {exc}")
        return
    _tell(f"{lost}The damaged file is kept as {path}{aside}.")


def listen(tell: Callable[[str], None]) -> Callable[[], None]:
    """Call *tell* with every message about a damaged file, earlier ones too. It may come from any thread.

    Returns a function that ends this.
    """
    with _news_lock:
        earlier, _waiting[:] = list(_waiting), []
        _listeners.append(tell)
    for text in earlier:
        tell(text)

    def stop() -> None:
        with _news_lock:
            if tell in _listeners:
                _listeners.remove(tell)
    return stop


def _tell(text: str) -> None:
    _log.warning("%s", text)
    with _news_lock:
        listeners = list(_listeners)
        if not listeners:
            _waiting.append(text)
    for tell in listeners:
        tell(text)


def _tell_once(key: str, text: str) -> None:
    if key not in _stuck:
        _stuck.add(key)
        _tell(text)


def _what(path: str) -> str:
    name = os.path.basename(path)
    return _WHAT.get(name, f"The settings file {name}")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _again(action: Callable[[], Any], tries: int) -> Any:
    for left in range(max(1, tries) - 1, -1, -1):
        try:
            return action()
        except PermissionError:
            if not left or os.name != "nt":
                raise
            time.sleep(WAIT)
    raise AssertionError("unreachable")


def _stamp(path: str) -> tuple[int, int]:
    info = os.stat(path)
    return info.st_mtime_ns, info.st_size


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _lock(key: str) -> threading.RLock:
    return _locks.setdefault(key, threading.RLock())


def _sweep(path: str, key: str) -> None:
    """Delete what saves that were cut short left behind."""
    if key in _swept:
        return
    _swept.add(key)
    for leftover in glob.glob(glob.escape(path) + ".*.tmp"):
        try:
            if time.time() - os.path.getmtime(leftover) > _OLD_LEFTOVER:
                os.remove(leftover)
        except OSError:
            pass
