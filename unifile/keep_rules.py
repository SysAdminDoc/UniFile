"""UniFile -- which copy of a duplicate stays. The first rule that tells the copies apart decides."""
from __future__ import annotations

import os
from typing import Any

from unifile.config import _APP_DATA_DIR, load_json_safe, save_json_safe
from unifile.fileops import path_key

_RULES_FILE = os.path.join(_APP_DATA_DIR, "duplicate_keep_rules.json")
_VERSION = 1

FOLDER_KINDS = ("protected", "folder")
CHOICES = {"size": ("largest", "smallest"), "date": ("newest", "oldest"),
           "path": ("shortest path", "longest path")}
_WORDS = {"protected": "protected folder", "folder": "preferred folder", "resolution": "highest resolution",
          "bitrate": "highest bitrate", "format": "preferred format"}
FORMATS = ["cr3", "cr2", "nef", "arw", "dng", "raf", "orf", "rw2", "tif", "tiff", "png", "heic", "jpg", "jpeg",
           "webp", "gif", "flac", "wav", "aiff", "ape", "m4a", "opus", "ogg", "mp3", "wma", "mkv", "mp4", "mov",
           "webm", "avi", "wmv"]
# What UniFile always went by, the largest and then the newest, is what's on at first.
_DEFAULTS: tuple[tuple[str, bool, Any], ...] = (
    ("protected", True, []), ("folder", True, []), ("resolution", False, None), ("bitrate", False, None),
    ("format", False, FORMATS), ("size", True, "largest"), ("date", True, "newest"),
    ("path", False, "shortest path"))


def _clean(kind: str, value: Any, default: Any) -> Any:
    if kind in CHOICES:
        return value if value in CHOICES[kind] else default
    if default is None:
        return None
    if not isinstance(value, list):
        return list(default)
    texts = [item.strip() for item in value if isinstance(item, str) and item.strip()]
    if kind == "format":
        texts = [text.lstrip(".").lower() for text in texts] or list(default)
    return list(dict.fromkeys(texts))


def normalize(rules: Any) -> list[dict[str, Any]]:
    """Return every rule exactly once, in the order given, with anything unusable put right."""
    defaults = {kind: (on, value) for kind, on, value in _DEFAULTS}
    known: dict[str, dict[str, Any]] = {}
    for rule in rules if isinstance(rules, list) else []:
        kind = rule.get("kind") if isinstance(rule, dict) else None
        if isinstance(kind, str) and kind in defaults and kind not in known:
            on, value = defaults[kind]
            known[kind] = {"kind": kind, "on": bool(rule.get("on", on)),
                           "value": _clean(kind, rule.get("value"), value)}
    for kind, on, value in _DEFAULTS:
        known.setdefault(kind, {"kind": kind, "on": on, "value": _clean(kind, value, value)})
    return list(known.values())


def load_rules(path: str | None = None) -> list[dict[str, Any]]:
    return normalize(load_json_safe(path or _RULES_FILE, {}, expected_type=dict).get("rules"))


def save_rules(rules: list[dict[str, Any]], path: str | None = None) -> bool:
    return save_json_safe(path or _RULES_FILE, {"version": _VERSION, "rules": normalize(rules)})


def _inside(path: str, folder: str) -> bool:
    """Return whether *path* is *folder* or something in it."""
    return f"{path_key(path).rstrip(os.sep)}{os.sep}".startswith(path_key(folder).rstrip(os.sep) + os.sep)


def _is_protected(path: str, folders: list[str]) -> bool:
    """Return whether *path* is in one of *folders*, or is a folder with one of them in it."""
    return any(_inside(path, folder) or _inside(folder, path) for folder in folders)


def _place(path: str, folders: list[str]) -> int:
    """Return which of *folders* holds *path*, or how many there are when none does."""
    return next((number for number, folder in enumerate(folders) if _inside(path, folder)), len(folders))


def _extension(path: str) -> str:
    return os.path.splitext(path)[1].lstrip(".").lower()


def _rank(rule: dict[str, Any], path: str, info: Any) -> int:
    """Return how well a copy does by one rule. More is better, and what isn't known counts as least."""
    kind, value = rule["kind"], rule["value"]
    if kind == "protected":
        return int(_is_protected(path, value))
    if kind == "folder":
        return -_place(path, value)
    if kind == "resolution":
        return info.pixels
    if kind == "bitrate":
        return info.bitrate
    if kind == "format":
        return -value.index(_extension(path)) if _extension(path) in value else -len(value)
    size, changed = info.stamp or (0, 0)
    amount = {"size": size, "date": changed, "path": -len(path)}[kind]
    return amount if value == CHOICES[kind][0] else -amount


def _reason(rule: dict[str, Any], path: str) -> str:
    kind, value = rule["kind"], rule["value"]
    if kind == "folder":
        folder = value[_place(path, value)]
        return f"{os.path.basename(folder.rstrip(os.sep)) or folder} folder"
    if kind == "format" and _extension(path):
        return f"{_extension(path).upper()} format"
    return _WORDS.get(kind) or value


def describe(rules: list[dict[str, Any]]) -> str:
    """Say in one line what the rules do, in their order."""
    active = [_WORDS.get(rule["kind"]) or rule["value"] for rule in rules
              if rule["on"] and not (rule["kind"] in FOLDER_KINDS and not rule["value"])]
    return ", then ".join(active) or "first in the list"


def settle(members: list[tuple[str, Any]], rules: list[dict[str, Any]]) -> None:
    """Mark which one of *members* stays and why. Each is a path with what the scan found out about it.

    There's always exactly one. Copies in a protected folder stay as well, whichever rule decides. A file in a folder
    that's listed as a whole goes or stays with that one, so what's outside of such a folder is what can go.
    """
    left, reasons = [member for member in members if member[1].with_folder], []
    if left:
        reasons.append("whole folder")
    else:
        left = members
    for rule in rules:
        if not rule["on"] or len(left) < 2:
            continue
        ranks = [_rank(rule, path, info) for path, info in left]
        best = max(ranks)
        if min(ranks) < best:
            left = [member for member, rank in zip(left, ranks, strict=True) if rank == best]
            reasons.append(_reason(rule, left[0][0]))
    kept, kept_info = left[0]
    if len(left) > 1:
        reasons.append("first in the list")
    protected = next((rule["value"] for rule in rules if rule["kind"] == "protected" and rule["on"]), [])
    shared = kept_info.linked_to or kept  # hard links are listed under one of their names, so make it this one
    for path, info in members:
        info.is_original = path == kept
        info.reason = ", then ".join(reasons)
        info.protected = _is_protected(path, protected)
        if kept_info.linked_to and shared in (path, info.linked_to):
            info.linked_to = kept
    if kept_info.linked_to:
        kept_info.linked_to = ""
