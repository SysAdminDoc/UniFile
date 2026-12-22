"""UniFile -- folder rules: the data model, storage and validation.

A folder rule set belongs to one folder and holds an ordered list of rules. Each
rule has conditions and a list of actions. The behaviour follows ideas described
publicly by RoboBasket and FolderFresh (see ATTRIBUTION.md); the code is original.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from unifile.config import _APP_DATA_DIR, is_protected, load_json_safe, save_json_safe
from unifile.ocr import MAX_PAGES, PAGES

FORMAT_VERSION = 1
RULES_FILE = os.path.join(_APP_DATA_DIR, "folder_rules.json")
FILE_TRIES, FILE_WAIT = 20, 0.05
EXPORT_KIND = "unifile-folder-rules"

MATCH_MODES = {"all": "all of these", "any": "any of these", "none": "none of these"}
CLASH_MODES = {"number": "keep both, add a number", "skip": "leave the file alone",
               "replace": "replace, old file to Recycle Bin"}
UNMATCHED_MODES = {
    "leave": "Leave them where they are",
    "here": "Sort them into category folders inside this folder",
    "library": "Send them to UniFile's category folders",
}
INTERVALS = {0: "Only when files change", 5: "Every 5 minutes", 15: "Every 15 minutes",
             30: "Every 30 minutes", 60: "Every hour", 1440: "Once a day"}

# type -> (label, template parameters that must be filled in)
ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "move": ("Move to folder", ("folder",)),
    "copy": ("Copy to folder", ("folder",)),
    "category": ("Move to its category folder", ()),
    "rename": ("Rename", ("name",)),
    "recycle": ("Send to Recycle Bin", ()),
    "compress": ("Compress to a ZIP in", ("folder",)),
    "extract": ("Extract the archive to", ("folder",)),
    "shortcut": ("Create a shortcut in", ("folder",)),
    "open": ("Open", ()),
    "print": ("Print", ()),
    "run": ("Run a program", ("program",)),
    "notify": ("Show a notification", ("message",)),
    "ignore": ("Leave alone, check no more rules", ()),
}
CLASH_ACTIONS = {"move", "copy", "category", "rename"}

_SET_DEFAULTS: dict[str, Any] = {
    "name": "", "folder": "", "enabled": True, "watch": False, "new_only": False,
    "subfolders": False, "interval": 15, "settle": 5, "unmatched": "leave",
    "skip": [], "notify": True, "limit": 25, "rules": [],
}
_RULE_DEFAULTS: dict[str, Any] = {
    "name": "", "enabled": True, "match": "all", "conditions": [], "except": [],
    "actions": [], "continue": False, "pages": PAGES,
}
TAG_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}")


@dataclass(frozen=True)
class Problem:
    """Something that stops a rule, or a whole folder, from running."""
    message: str
    rule_id: str = ""


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _filled(raw: Any, defaults: dict[str, Any]) -> dict[str, Any]:
    """Return *defaults* updated with the values in *raw* that have the right type."""
    result = copy.deepcopy(defaults)
    if isinstance(raw, dict):
        for key, default in defaults.items():
            value = raw.get(key, default)
            if isinstance(default, bool):
                if isinstance(value, bool):
                    result[key] = value
            elif isinstance(default, int):
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    result[key] = value
            elif isinstance(value, type(default)):
                result[key] = copy.deepcopy(value)
        result["id"] = str(raw.get("id") or new_id())
    else:
        result["id"] = new_id()
    return result


def _clean_row(raw: Any, key: str) -> dict[str, str] | None:
    if not isinstance(raw, dict) or not raw.get(key):
        return None
    return {str(k): "" if v is None else str(v) for k, v in raw.items()}


def normalize_rule(raw: Any) -> dict[str, Any]:
    rule = _filled(raw, _RULE_DEFAULTS)
    if rule["match"] not in MATCH_MODES:
        rule["match"] = "all"
    if not 1 <= rule["pages"] <= MAX_PAGES:
        rule["pages"] = PAGES
    for part, key in (("conditions", "field"), ("except", "field"), ("actions", "type")):
        rule[part] = [row for row in (_clean_row(item, key) for item in rule[part]) if row]
    return rule


def normalize_set(raw: Any) -> dict[str, Any]:
    result = _filled(raw, _SET_DEFAULTS)
    if result["unmatched"] not in UNMATCHED_MODES:
        result["unmatched"] = "leave"
    result["skip"] = [str(p).strip() for p in result["skip"] if str(p).strip()]
    result["rules"] = [normalize_rule(rule) for rule in result["rules"] if isinstance(rule, dict)]
    return result


def normalize_document(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    sets = data.get("sets") if isinstance(data.get("sets"), list) else []

    def named(key: str) -> list[dict[str, str]]:
        rows = data.get(key) if isinstance(data.get(key), list) else []
        return [row for row in (_clean_row(item, "name") for item in rows) if row]

    return {
        "version": FORMAT_VERSION,
        "paused": bool(data.get("paused", False)),
        "sets": [normalize_set(item) for item in sets if isinstance(item, dict)],
        "tags": named("tags"), "lists": named("lists"), "folders": named("folders"),
    }


def new_set(folder: str = "", name: str = "") -> dict[str, Any]:
    folder = os.path.normpath(folder) if folder else ""
    return normalize_set({"folder": folder, "name": name or os.path.basename(folder) or "New folder"})


def new_rule(name: str = "New rule") -> dict[str, Any]:
    return normalize_rule({
        "name": name,
        "conditions": [{"field": "extension", "op": "one_of", "value": ""}],
        "actions": [{"type": "move", "folder": "", "clash": "number"}],
    })


def with_new_ids(item: dict[str, Any]) -> dict[str, Any]:
    """Deep copy a rule or rule set and give every part a fresh id."""
    clone = copy.deepcopy(item)
    clone["id"] = new_id()
    for rule in clone.get("rules", []):
        rule["id"] = new_id()
    return clone


def rule_fingerprint(rule: dict[str, Any]) -> str:
    """Identify what a rule does, so renaming it doesn't make it run again."""
    core = {key: rule.get(key) for key in ("match", "conditions", "except", "actions")}
    if rule.get("pages", PAGES) != PAGES:  # only then, or every older rule would run again
        core["pages"] = rule["pages"]
    raw = json.dumps(core, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def rules_key(ruleset: dict[str, Any], document: dict[str, Any]) -> str:
    """Identify everything that decides what a folder's rules do, so a plan can tell when it's out of date."""
    from unifile.folder_rules.shared import written_out
    raw = json.dumps([written_out(ruleset, document), document.get("tags")], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def folder_problem(folder: str) -> str:
    """Return why *folder* can't be organized, or an empty string."""
    if not folder.strip():
        return "Choose a folder first."
    if not os.path.isabs(folder):
        return "Use the full path of the folder."
    if is_protected(folder):
        return "This is a protected system location, so UniFile won't organize it."
    home = os.path.normcase(os.path.normpath(os.path.expanduser("~")))
    if os.path.normcase(os.path.normpath(folder)) == home:
        return "Choose a folder inside your user folder, not the user folder itself."
    if not os.path.isdir(folder):
        return "The folder isn't available right now."
    return ""


def validate_tag(tag: dict[str, str], others: list[str], shared: dict[str, Any] | None = None) -> str:
    from unifile.folder_rules.tokens import RECEIPT_TOKENS, TOKENS, template_problem

    name = tag.get("name", "")
    if not TAG_NAME.fullmatch(name):
        return f'Tag "{name}": use lowercase letters, numbers and underscores.'
    if name in TOKENS and name not in RECEIPT_TOKENS or re.fullmatch(r"part\d", name):
        return f'Tag "{name}" is already a built-in tag.'
    if others.count(name) > 1:
        return f'Tag "{name}" is defined twice.'
    if any(entry["name"] == name for entry in (shared or {}).get("folders", [])):
        return f'"{name}" is a tag and a shared folder. Rename one of them.'
    problem = template_problem(tag.get("source") or "{name}", kind="text", tags=[])
    if problem:
        return f'Tag "{name}": {problem}'
    try:
        pattern = re.compile(tag.get("find", ""))
    except re.error as exc:
        return f'Tag "{name}": the pattern isn\'t valid ({exc}).'
    if not tag.get("find"):
        return f'Tag "{name}": enter a pattern to find.'
    try:
        re.sub(pattern, tag.get("replace") or r"\1", "")
        # An empty subject may never match, so check group numbers directly too.
        for ref in re.findall(r"\\(\d+)", tag.get("replace") or r"\1"):
            if int(ref) > pattern.groups:
                return f'Tag "{name}": the pattern has no group {ref}.'
    except (re.error, IndexError) as exc:
        return f'Tag "{name}": the result isn\'t valid ({exc}).'
    return ""


def tag_problems(tags: list[dict[str, str]], shared: dict[str, Any] | None = None) -> list[Problem]:
    names = [tag.get("name", "") for tag in tags]
    return [Problem(message) for message in (validate_tag(tag, names, shared) for tag in tags) if message]


def rule_problems(rule: dict[str, Any], tags: list[dict[str, str]],
                  shared: dict[str, Any] | None = None) -> list[Problem]:
    """List everything wrong with one rule. A rule with problems never runs.

    *shared* is the document with the shared lists and folders.
    """
    from unifile.folder_rules.conditions import condition_problem
    from unifile.folder_rules.shared import reference_problems, written_out
    from unifile.folder_rules.tokens import template_problem

    found = reference_problems(rule, shared or {})
    if found:
        return [Problem(message, rule["id"]) for message in found]
    rule = written_out({"rules": [rule]}, shared)["rules"][0]
    if not rule["conditions"]:
        found.append('Add a condition. Use "Any file" to match everything.')
    for row in rule["conditions"] + rule["except"]:
        found.append(condition_problem(row))
    if not rule["actions"]:
        found.append("Add at least one action.")
    names = [tag.get("name", "") for tag in tags]
    for index, action in enumerate(rule["actions"]):
        kind = action.get("type", "")
        if kind not in ACTIONS:
            found.append(f'"{kind}" isn\'t an action UniFile knows.')
            continue
        label, needed = ACTIONS[kind]
        for param in needed:
            if not action.get(param, "").strip():
                found.append(f"{label}: fill in the {param}.")
        for param, style in (("folder", "folder"), ("name", "name"), ("message", "text"), ("args", "text")):
            if action.get(param, "").strip():
                problem = template_problem(action[param], kind=style, tags=names)
                found.append(f"{label}: {problem}" if problem else "")
        if action.get("clash", "number") not in CLASH_MODES and kind in CLASH_ACTIONS:
            found.append(f"{label}: choose what happens when the name is taken.")
        if kind in ("recycle", "ignore") and index < len(rule["actions"]) - 1:
            found.append(f"{label} has to be the last action.")
    return [Problem(message, rule["id"]) for message in found if message]


def set_problems(ruleset: dict[str, Any], tags: list[dict[str, str]],
                 shared: dict[str, Any] | None = None) -> list[Problem]:
    problems = []
    folder = folder_problem(ruleset["folder"])
    if folder:
        problems.append(Problem(folder))
    for rule in ruleset["rules"]:
        problems.extend(rule_problems(rule, tags, shared))
    return problems


class RuleStore:
    """Load and save every folder rule set in one JSON file."""

    def __init__(self, path: str | None = None):
        self.path = path or RULES_FILE
        self._turn = threading.RLock()  # the window saves while the watcher reads

    def _read(self) -> dict[str, Any] | None:
        """Return the file's content, or None when it's missing or damaged.

        Windows refuses to open a file in the moment another program replaces it, so
        a refusal is tried again for a second. After that it's an error: "no rules"
        would be the wrong answer, and it would quietly stop the watcher.
        """
        for attempt in range(FILE_TRIES):
            try:
                with self._turn, open(self.path, encoding="utf-8") as handle:
                    data = json.load(handle)
                return data if isinstance(data, dict) else None
            except (FileNotFoundError, ValueError):
                return None
            except OSError:
                if attempt == FILE_TRIES - 1:
                    raise
                time.sleep(FILE_WAIT)
        return None

    def load(self) -> dict[str, Any]:
        """Return the saved rules. Raises OSError when the file can't be opened."""
        return normalize_document(self._read() or {})

    def stamp(self) -> tuple[int, int]:
        """Return a cheap value that changes when the file is saved."""
        try:
            info = os.stat(self.path)
        except OSError:
            return (0, 0)
        return (info.st_mtime_ns, info.st_size)

    def save(self, document: dict[str, Any]) -> bool:
        # A file that can't be read is kept aside rather than overwritten.
        try:
            if os.path.exists(self.path) and self._read() is None:
                shutil.copy2(self.path, f"{self.path}.unreadable-{int(time.time())}")
        except OSError:
            return False
        content = normalize_document(document)
        for _ in range(FILE_TRIES):  # replacing the file fails while something else reads it
            with self._turn:
                if save_json_safe(self.path, content):
                    return True
            time.sleep(FILE_WAIT)
        return False


def export_sets(path: str, sets: list[dict[str, Any]], tags: list[dict[str, str]],
                shared: dict[str, Any] | None = None) -> bool:
    shared = shared or {}
    return save_json_safe(path, {
        "kind": EXPORT_KIND, "version": FORMAT_VERSION,
        "sets": [normalize_set(item) for item in sets], "tags": copy.deepcopy(tags),
        "lists": copy.deepcopy(shared.get("lists", [])), "folders": copy.deepcopy(shared.get("folders", [])),
    })


def read_export(path: str) -> tuple[dict[str, Any], list[str]]:
    """Read an exported file. Nothing imported may start by itself.

    Watching is switched off, and rules that run a program are switched off too,
    because the file may have come from somebody else.
    """
    data = load_json_safe(path, None, expected_type=dict)
    if data is None or data.get("kind") != EXPORT_KIND:
        raise ValueError("This isn't a UniFile folder rules file.")
    if data.get("version", 1) > FORMAT_VERSION:
        raise ValueError("This file was made by a newer version of UniFile.")
    document = normalize_document(data)
    notes = []
    sets = []
    for item in document["sets"]:
        clone = with_new_ids(item)
        clone["watch"] = False
        for rule in clone["rules"]:
            if rule["enabled"] and any(action["type"] == "run" for action in rule["actions"]):
                rule["enabled"] = False
                notes.append(f'"{rule["name"]}" runs a program, so it was imported switched off.')
        sets.append(clone)
    return {**document, "sets": sets}, notes


def import_sets(path: str) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[str]]:
    document, notes = read_export(path)
    return document["sets"], document["tags"], notes
