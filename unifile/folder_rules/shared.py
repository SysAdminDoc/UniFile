"""UniFile -- folder rules: lists and folders that many rules share.

A rule names them instead of repeating them: ``{list:images}`` in "is one of", and
``{archive}`` at the start of a path. They're written out before a rule is planned, so
changing one counts as changing every rule that uses it.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from unifile.folder_rules.conditions import list_items
from unifile.folder_rules.model import TAG_NAME, read_export
from unifile.folder_rules.tokens import TOKENS, template_problem

VALUE = {"lists": "items", "folders": "path"}
LIST_OPS = ("one_of", "not_one_of")
_LIST = re.compile(r"\{\s*list:\s*([^{}]*?)\s*\}", re.IGNORECASE)
_ALMOST_LIST = re.compile(r"\{\s*lists?\b", re.IGNORECASE)
_NAME = re.compile(r"\{\s*(\w+)\s*\}")
_PATHS = ("folder", "program", "args", "message")
_SLASH = r"[\\/]+"


# Checking ---------------------------------------------------------------------
def name_problem(key: str, name: str, document: dict[str, Any]) -> str:
    """Explain why a new list or folder can't be called *name*, or return an empty string."""
    if not TAG_NAME.fullmatch(name):
        return "Use lowercase letters, numbers and underscores, and start with a letter."
    if any(entry["name"] == name for entry in document.get(key, [])):
        return f'"{name}" is taken already.'
    if key == "folders" and _is_tag(name, document):
        return f'"{name}" is a tag already.'
    return ""


def _is_tag(name: str, document: dict[str, Any]) -> bool:
    return (name in TOKENS or re.fullmatch(r"part\d", name) is not None
            or any(tag.get("name") == name for tag in document.get("tags", [])))


def entry_problem(key: str, entry: dict[str, str], document: dict[str, Any]) -> str:
    """Explain what's wrong with a shared list or folder, or return an empty string."""
    name, value = entry["name"], entry.get(VALUE[key], "").strip()
    others = {**document, key: [other for other in document.get(key, []) if other is not entry]}
    problem = name_problem(key, name, others)
    if not problem and key == "lists":
        if not list_items(value):
            problem = "Enter at least one item."
        elif _LIST.search(value):
            problem = "A list can't contain another list."
    elif not problem:
        if not value:
            problem = "Choose a folder."
        elif "{" in value or "}" in value:
            problem = "Tags don't work here. Put them after the name in the rule."
        else:
            problem = template_problem(value, kind="folder", tags=[]) or (
                "" if os.path.isabs(os.path.expanduser(value)) else "Use the full path of the folder.")
    return f'{"List" if key == "lists" else "Folder"} "{name}": {problem}' if problem else ""


def reference_problems(rule: dict[str, Any], document: dict[str, Any]) -> list[str]:
    """List the shared names a rule uses that don't exist, are broken or are in the wrong place."""
    found = []
    lists = {entry["name"]: entry for entry in document.get("lists", [])}
    for name in _list_names(rule):
        found.append(entry_problem("lists", lists[name], document) if name in lists
                     else f'There\'s no shared list called "{name}".')
    for row in rule["conditions"] + rule["except"]:
        text = f"{row.get('value', '')} {row.get('value2', '')}"
        if row.get("op") not in LIST_OPS:
            found += ['A shared list only works with "is one of" and "is none of".'
                      for name in _LIST.findall(text) + _NAME.findall(text) if name.lower() in lists]
        else:
            rest = _LIST.sub("", text)
            if _ALMOST_LIST.search(rest) or any(name.lower() in lists for name in _NAME.findall(rest)):
                found.append("Write a shared list as {list:name}.")
    for entry in document.get("folders", []):
        if _is_tag(entry["name"], document):
            continue
        for action in rule["actions"]:
            for param in ("name", *_PATHS):
                text = action.get(param, "").strip()
                spots = [match.start() for match in _NAME.finditer(text) if match[1].lower() == entry["name"]]
                if spots and param == "name":
                    found.append(f"{{{entry['name']}}} is a folder, so it doesn't work in a file name.")
                elif spots and param in ("folder", "program") and spots != [0]:
                    found.append(f"{{{entry['name']}}} is a full path, so it has to come first.")
                elif spots:
                    found.append(entry_problem("folders", entry, document))
    return [message for message in dict.fromkeys(found) if message]


def _list_names(rule: dict[str, Any]) -> list[str]:
    return [name.lower() for row in rule["conditions"] + rule["except"] if row.get("op") in LIST_OPS
            for name in _LIST.findall(row.get("value", ""))]


def uses(rule: dict[str, Any], key: str, name: str) -> bool:
    """Return whether a rule uses this shared list or folder."""
    if key == "lists":
        return name in _list_names(rule)
    return any(match.lower() == name for action in rule["actions"] for param in _PATHS
               for match in _NAME.findall(action.get(param, "")))


# Writing out and renaming -----------------------------------------------------
def written_out(ruleset: dict[str, Any], document: dict[str, Any] | None) -> dict[str, Any]:
    """Return *ruleset* with every working shared list and folder in place of its name."""
    document = document or {}
    values = {key: {entry["name"]: entry[value].strip() for entry in document.get(key, [])
                    if not entry_problem(key, entry, document)} for key, value in VALUE.items()}
    if not any(values.values()):
        return ruleset

    def condition(row: dict[str, str]) -> dict[str, str]:
        if row.get("op") not in LIST_OPS or "{" not in row.get("value", ""):
            return row
        return {**row, "value": _LIST.sub(lambda match: values["lists"].get(match[1].lower(), match[0]), row["value"])}

    def path(text: str, param: str) -> str:
        def fill(match: re.Match) -> str:
            before, folder = text[:match.start()], values["folders"].get(match[1].lower())
            if folder is None or (param in ("folder", "program") and before.strip()):
                return match[0]
            # An argument with a space in it has to stay one argument.
            return f'"{folder}"' if param == "args" and before.count('"') % 2 == 0 else folder
        return _NAME.sub(fill, text)

    return {**ruleset, "rules": [{
        **rule, "conditions": [condition(row) for row in rule["conditions"]],
        "except": [condition(row) for row in rule["except"]],
        "actions": [{key: path(text, key) if key in _PATHS else text for key, text in action.items()}
                    for action in rule["actions"]]} for rule in ruleset["rules"]]}


def rename(sets: list[dict[str, Any]], key: str, old: str, new: str) -> None:
    """Change the name of a shared list, a shared folder or a tag in every rule that uses it."""
    pattern = re.compile(rf"(\{{\s*list:\s*){re.escape(old)}(?=\s*\}})" if key == "lists" else
                         rf"(\{{\s*){re.escape(old)}(?=\s*[}}:|])", re.IGNORECASE)
    for rule in (rule for ruleset in sets for rule in ruleset["rules"]):
        rows = [(row, "value") for row in rule["conditions"] + rule["except"] if row.get("op") in LIST_OPS] \
            if key == "lists" else [(action, param) for action in rule["actions"] for param in ("name", *_PATHS)]
        for row, param in rows:
            if row.get(param):
                row[param] = pattern.sub(rf"\g<1>{new}", row[param])


def free_name(wanted: str, taken: Callable[[str], Any]) -> str:
    """Return *wanted* as a valid name, with a number when it's taken."""
    name = re.sub(r"[^a-z0-9_]+", "_", wanted.lower()).strip("_")[:28]
    name = name if TAG_NAME.fullmatch(name) else "folder"
    return next(option for option in (name, *(f"{name}_{number}" for number in range(2, 1000))) if not taken(option))


# Replacing a folder everywhere ------------------------------------------------
@dataclass(frozen=True)
class FolderUse:
    """One place where a folder is used, and what it would say after replacing it."""
    where: tuple[str, str, str, int, str]
    label: str
    before: str
    after: str


def _places(document: dict[str, Any]) -> Iterator[tuple[tuple[str, str, str, int, str], str, dict[str, Any]]]:
    """Yield (where, label, row) for everything that can hold a path."""
    for index, entry in enumerate(document.get("folders", [])):
        yield ("", "", "shared", index, "path"), f"Shared folder {entry['name']}", entry
    for ruleset in document["sets"]:
        yield (ruleset["id"], "", "set", 0, "folder"), f"{ruleset['name']}, the folder itself", ruleset
        for rule in ruleset["rules"]:
            label = f"{ruleset['name']}, {rule['name'] or 'Unnamed rule'}"
            for part in ("conditions", "except"):
                for index, row in enumerate(rule[part]):
                    if row.get("field") == "path" and row.get("op") != "regex":
                        for param in ("value", "value2"):
                            yield (ruleset["id"], rule["id"], part, index, param), label, row
            for index, row in enumerate(rule["actions"]):
                for param in ("folder", "program", "args"):
                    yield (ruleset["id"], rule["id"], "actions", index, param), label, row


def folder_uses(document: dict[str, Any], old: str, new: str) -> list[FolderUse]:
    """List every place that names the folder *old* or something inside it."""
    old, new = old.strip().rstrip("\\/"), new.strip()
    if not old:
        return []
    whole = new if "{" in new or not new else os.path.normpath(new)
    body = _SLASH.join(re.escape(part) for part in re.split(_SLASH, old))
    flags = re.IGNORECASE if os.name == "nt" else 0
    patterns = {
        "path": re.compile(rf"(^\s*){body}(?=[\\/]|\s*$)", flags),
        "args": re.compile(rf'(^|[\s"=]){body}(?=[\\/"\s]|$)', flags),
        "value": re.compile(rf"(^|[,;\n])(\s*){body}(?=[\\/*,;\n]|\s*$)", flags),
    }
    found = []
    for where, label, row in _places(document):
        text, param = row.get(where[4], ""), where[4]
        if not text or ("{" in new and not where[1]):
            continue

        def swap(match: re.Match, text: str = text, param: str = param) -> str:
            after = text[match.end():match.end() + 1]
            if param == "args" and after.isspace() and text[:match.end()].count('"') % 2:
                return match[0]  # inside quotes the folder's name goes on after the space
            return "".join(match.groups()) + (whole.rstrip("\\/") if after in ("\\", "/") else whole)

        kind = "args" if param == "args" else "value" if param.startswith("value") else "path"
        changed = patterns[kind].sub(swap, text)
        if changed != text:
            found.append(FolderUse(where, label, text, changed))
    return found


def put(document: dict[str, Any], changes: Iterable[FolderUse], *, back: bool = False) -> int:
    """Make the changes, or take them *back*. A place that was edited since is left alone."""
    rows = {where: row for where, _label, row in _places(document)}
    done = 0
    for change in changes:
        row, (now, then) = rows.get(change.where), (change.before, change.after)[::-1 if back else 1]
        if row is not None and row.get(change.where[4]) == now:
            row[change.where[4]] = then
            done += 1
    return done


# Importing --------------------------------------------------------------------
def add_import(document: dict[str, Any], path: str) -> tuple[int, list[str]]:
    """Add an exported file to *document*. Returns the number of folders and notes for the user.

    A shared name that already means something else here gets a new one, so neither the
    imported rules nor the ones that were here change what they do.
    """
    incoming, notes = read_export(path)
    known = {tag["name"] for tag in document["tags"]}
    names = {key: {entry["name"] for entry in document[key] + incoming[key]} for key in VALUE}
    names["folders"] |= known | {tag["name"] for tag in incoming["tags"]} | TOKENS.keys()
    here = {tag["name"]: _meaning(tag) for tag in document["tags"]}
    for tag in incoming["tags"]:
        old = tag["name"]
        if here.get(old) == _meaning(tag):
            continue
        if old in here or any(entry["name"] == old for entry in document["folders"]):
            tag["name"] = _renamed(incoming["sets"], "tags", old, names["folders"])
            notes.append(f'You already have "{old}", so the imported one is called "{tag["name"]}".')
        document["tags"].append(tag)
    for key, value in VALUE.items():
        for entry in incoming[key]:
            here = next((item for item in document[key] if item["name"] == entry["name"]), None)
            if here and _same(key, here.get(value, ""), entry.get(value, "")):
                continue
            if here or (key == "folders" and entry["name"] in known):
                old, entry["name"] = entry["name"], _renamed(incoming["sets"], key, entry["name"], names[key])
                notes.append(f'You already have "{old}", so the imported one is called "{entry["name"]}".')
            document[key].append(entry)
    document["sets"] += incoming["sets"]
    return len(incoming["sets"]), notes


def _renamed(sets: list[dict[str, Any]], key: str, old: str, taken: set[str]) -> str:
    new = free_name(old, taken.__contains__)
    taken.add(new)
    rename(sets, key, old, new)
    return new


def _meaning(tag: dict[str, str]) -> tuple[str, str, str]:
    return tag.get("source") or "{name}", tag.get("find", ""), tag.get("replace") or r"\1"


def _same(key: str, one: str, other: str) -> bool:
    if key == "lists":
        return list_items(one) == list_items(other)
    return os.path.normcase(os.path.normpath(one)) == os.path.normcase(os.path.normpath(other))
