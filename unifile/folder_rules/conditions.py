"""UniFile -- folder rules: conditions, their operators and how they are checked."""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from unifile.folder_rules.facts import KINDS, split_name
from unifile.folder_rules.tokens import Uncertain

if TYPE_CHECKING:
    from unifile.folder_rules.facts import FileFacts

# field -> (label, type)
FIELDS: dict[str, tuple[str, str]] = {
    "any": ("Any file", "any"),
    "name": ("Name", "text"),
    "filename": ("Name with extension", "text"),
    "extension": ("Extension", "text"),
    "kind": ("Kind", "kind"),
    "size": ("Size", "size"),
    "created": ("Date created", "date"),
    "modified": ("Date modified", "date"),
    "accessed": ("Date last opened", "date"),
    "taken": ("Date photo taken", "date"),
    "doc_date": ("Document date", "date"),
    "amount": ("Document total", "number"),
    "content": ("Text inside the file", "text"),
    "url": ("Downloaded from", "text"),
    "parent": ("Name of its folder", "text"),
    "path": ("Full path", "text"),
    "artist": ("Artist", "text"),
    "album": ("Album", "text"),
    "title": ("Title", "text"),
    "genre": ("Genre", "text"),
    "camera": ("Camera", "text"),
    "author": ("Author", "text"),
    "width": ("Width in pixels", "number"),
    "height": ("Height in pixels", "number"),
    "duration": ("Length in seconds", "number"),
    "pages": ("Pages", "number"),
}
OPERATORS: dict[str, dict[str, str]] = {
    "any": {"always": "(always matches)"},
    "text": {
        "is": "is", "is_not": "is not", "contains": "contains", "not_contains": "doesn't contain",
        "starts": "starts with", "ends": "ends with", "one_of": "is one of", "not_one_of": "is none of",
        "like": "matches (* and ?)", "not_like": "doesn't match (* and ?)", "regex": "matches pattern (regex)",
        "empty": "is empty", "not_empty": "isn't empty",
    },
    "kind": {"is": "is", "is_not": "is not"},
    "size": {"gt": "is larger than", "lt": "is smaller than", "between": "is between"},
    "number": {"gt": "is more than", "lt": "is less than", "eq": "is exactly", "between": "is between"},
    "date": {
        "older": "is older than", "within": "is in the last", "before": "is before", "after": "is after",
        "on": "is on", "between": "is between", "empty": "is missing", "not_empty": "is known",
    },
}
NO_VALUE = {"always", "empty", "not_empty"}
_ASKING = {"is", "contains", "starts", "ends", "one_of", "like", "regex"}  # the others only rule something out
_TEXT_FIELDS = {"content", "doc_date", "amount"}
_TEXT_TAG = re.compile(r"\{\s*(?:doc_date|amount|vendor)\b", re.IGNORECASE)
_LISTS = re.compile(r"[,;\n]")
_ABSENT = {"is_not", "not_contains", "not_one_of", "not_like", "empty"}  # they match when something isn't there
_SIZE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*(b|bytes?|kb|mb|gb|tb)?\s*", re.IGNORECASE)
_SIZE_UNITS = {"b": 1, "byte": 1, "bytes": 1, "kb": 1024, "mb": 1024**2, "gb": 1024**3, "tb": 1024**4}
_AGE = re.compile(r"\s*(\d+)\s*(minute|hour|day|week|month|year)s?\s*", re.IGNORECASE)
_AGE_UNITS = {"minute": timedelta(minutes=1), "hour": timedelta(hours=1), "day": timedelta(days=1),
              "week": timedelta(weeks=1), "month": timedelta(days=30), "year": timedelta(days=365)}


def parse_size(text: str) -> float:
    match = _SIZE.fullmatch(text)
    if not match:
        raise ValueError("Enter a size such as 10 MB.")
    return float(match[1]) * _SIZE_UNITS[(match[2] or "mb").lower()]


def parse_age(text: str) -> timedelta:
    match = _AGE.fullmatch(text)
    if not match:
        raise ValueError("Enter an age such as 30 days.")
    try:
        age = int(match[1]) * _AGE_UNITS[match[2].lower()]
        datetime.now() - age
    except OverflowError:
        raise ValueError("That age is too large.") from None
    return age


def parse_date(text: str) -> date:
    for pattern in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text.strip(), pattern).date()
        except ValueError:
            continue
    raise ValueError("Enter a date such as 2026-12-31.")


def parse_number(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        raise ValueError("Enter a number.") from None


@lru_cache(maxsize=512)
def _wildcards(text: str) -> tuple[re.Pattern, ...]:
    """Compile ``*.pdf; invoice?`` style patterns. Brackets are ordinary characters."""
    return tuple(
        re.compile(re.escape(part.strip()).replace(r"\*", ".*").replace(r"\?", "."), re.IGNORECASE | re.DOTALL)
        for part in re.split(r"[;\n]", text) if part.strip()
    )


@lru_cache(maxsize=512)
def _list(text: str, extension: bool) -> frozenset[str]:
    items = (part.strip().casefold() for part in _LISTS.split(text))
    return frozenset(item.lstrip("*").lstrip(".") if extension else item for item in items if item)


def list_items(text: str) -> frozenset[str]:
    """Return what an "is one of" list holds, however it's written."""
    return _list(text, False)


def _parser(kind: str, op: str) -> Callable[[str], Any] | None:
    if kind == "size":
        return parse_size
    if kind == "number":
        return parse_number
    if kind == "date":
        return parse_age if op in ("older", "within") else parse_date
    return None


def condition_problem(row: dict[str, str]) -> str:
    """Explain what is wrong with a condition, or return an empty string."""
    field = row.get("field", "")
    if field not in FIELDS:
        return f'"{field}" isn\'t something UniFile can check.'
    label, kind = FIELDS[field]
    op = row.get("op", "")
    if op not in OPERATORS[kind]:
        return f"{label}: choose how to compare."
    if op in NO_VALUE:
        return ""
    value = row.get("value", "")
    if kind == "kind":
        return "" if value in KINDS else f"{label}: choose a kind of file."
    if not value.strip():
        return f"{label}: enter a value."
    if op == "regex":
        try:
            re.compile(value)
        except re.error as exc:
            return f"{label}: the pattern isn't valid ({exc})."
    if op in ("one_of", "not_one_of") and not _list(value, field == "extension"):
        return f"{label}: enter a value."
    parser = _parser(kind, op)
    if parser:
        try:
            first = parser(value)
            if op == "between" and parser(row.get("value2", "")) < first:
                return f"{label}: the second value has to be the larger one."
        except ValueError as exc:
            return f"{label}: {exc}"
    return ""


def _reads_text(row: dict[str, str]) -> bool:
    return row["field"] in _TEXT_FIELDS


def needs_text(rule: dict[str, Any], tags: list[dict[str, str]]) -> bool:
    """Return whether a rule looks at the text in a file, in a condition or through a tag."""
    values = " ".join(value for action in rule["actions"] for value in action.values())
    used = " ".join(tag.get("source", "") for tag in tags
                    if re.search(r"\{\s*" + re.escape(tag["name"]) + r"\b", values, re.I))
    return any(map(_reads_text, rule["conditions"] + rule["except"])) or bool(_TEXT_TAG.search(f"{values} {used}"))


def field_value(facts: FileFacts, field: str) -> Any:
    """Return the value a condition looks at. None means the file doesn't have one."""
    simple = {"name": "stem", "filename": "filename", "extension": "ext", "size": "size", "path": "path",
              "created": "created", "modified": "modified", "accessed": "accessed", "taken": "taken",
              "doc_date": "doc_date", "content": "text", "url": "source_url", "kind": "kinds"}
    if field in simple:
        return getattr(facts, simple[field])
    if field == "parent":
        return os.path.basename(facts.folder)
    if field == "amount":
        return None if facts.amount is None else float(facts.amount)
    text = facts.detail("camera_model" if field == "camera" else field)
    if FIELDS[field][1] == "number":
        try:
            return float(text)
        except ValueError:
            return None
    return text


def _text_matches(actual: str, op: str, value: str, extension: bool) -> bool:
    if op in ("empty", "not_empty"):
        return bool(actual.strip()) == (op == "not_empty")
    if op == "regex":
        return re.search(value, actual, re.IGNORECASE) is not None
    if op in ("like", "not_like"):
        return any(pattern.fullmatch(actual) for pattern in _wildcards(value)) == (op == "like")
    if op in ("one_of", "not_one_of"):
        return (actual.casefold() in _list(value, extension)) == (op == "one_of")
    left, right = actual.casefold(), value.strip().casefold()
    if extension:
        right = right.lstrip("*").lstrip(".")
    if op == "is":
        return left == right
    if op == "is_not":
        return left != right
    if op == "contains":
        return right in left
    if op == "not_contains":
        return right not in left
    return left.startswith(right) if op == "starts" else left.endswith(right)


def matches(row: dict[str, str], facts: FileFacts, now: datetime, *, applies: bool = True) -> bool:
    """Check one valid condition. A value the file doesn't have never matches a comparison.

    *applies* is the answer that lets the rule apply, which is no for an exception.
    """
    field, op, value = row["field"], row["op"], row.get("value", "")
    kind = FIELDS[field][1]
    if kind == "any":
        return True
    actual = field_value(facts, field)
    if kind == "kind":
        return (value in actual) == (op == "is")
    if kind == "text":
        answer = _text_matches(actual or "", op, value, field == "extension")
        # What isn't in the text can be in the part that wasn't read. Pages the rule doesn't look at only
        # count when the rule would apply because of it.
        if field == "content" and op != "starts" and (op == "ends" or answer == (op in _ABSENT)) \
                and (facts.file_text.cut or answer == applies and facts.goes_on):
            raise Uncertain("The document is too long to read to the end, so what it says isn't certain.")
        return answer
    if op in ("empty", "not_empty"):
        return (actual is not None) == (op == "not_empty")
    if actual is None:
        return False
    parser = _parser(kind, op)
    first = parser(value)
    second = parser(row["value2"]) if op == "between" else None
    if kind == "date":
        if op == "older":
            return actual < now - first
        if op == "within":
            return now - first <= actual <= now
        actual = actual.date()
        if op in ("before", "after"):
            return actual < first if op == "before" else actual > first
        return first <= actual <= (second or first)
    if op == "between":
        return first <= actual <= second
    return {"gt": actual > first, "lt": actual < first, "eq": actual == first}[op]


def describe(row: dict[str, str]) -> str:
    """Return a condition as a short readable phrase."""
    label, kind = FIELDS.get(row.get("field", ""), (row.get("field", "?"), "text"))
    op = row.get("op", "")
    phrase = f"{label} {OPERATORS[kind].get(op, op)}"
    if op in NO_VALUE:
        return label if op == "always" else phrase
    value = KINDS[row["value"]][0] if kind == "kind" and row.get("value") in KINDS else row.get("value", "")
    return f"{phrase} {value} and {row.get('value2', '')}" if op == "between" else f"{phrase} {value}"


def rule_matches(rule: dict[str, Any], facts: FileFacts, now: datetime) -> bool:
    """Check a rule's conditions, then its exceptions.

    A condition about an uncertain value raises Uncertain, but only when the other
    conditions don't settle the answer without it.
    """
    doubts: list[Uncertain] = []
    easy_exceptions = [row for row in rule["except"] if not _reads_text(row)]

    def check(rows: list[dict[str, str]], applies: bool) -> Iterator[bool]:
        # Lazy, and text comes last. Reading a scan takes a second, and often the answer is known before.
        for row in sorted(rows, key=_reads_text):
            if _reads_text(row) and any(matches(other, facts, now) for other in easy_exceptions):
                return  # an exception applies, whatever the text says
            try:
                yield matches(row, facts, now, applies=applies)
            except Uncertain as exc:
                doubts.append(exc)

    mode = rule["match"]
    results = check(rule["conditions"], mode != "none")
    hit = any(results) if mode == "any" else not any(results) if mode == "none" else all(results)
    if hit == (mode == "any"):  # one clear answer was enough
        doubts.clear()
    if not hit and not doubts or any(check(rule["except"], False)):
        return False
    if doubts:
        raise doubts[0]
    return True


def asks_for(rule: dict[str, Any], name: str, main: str) -> bool:
    """Whether a rule was written for files like the companion *name* and not for its main file.

    A rule for .srt files is. One for .mkv and .srt files takes both together. Only the conditions
    about the name count, so no file has to be read.
    """
    rows = [row for row in rule["conditions"] if row["field"] in ("filename", "extension")
            and not condition_problem(row)]

    def fits(row: dict[str, str], filename: str) -> bool:
        extension = row["field"] == "extension"
        return _text_matches(split_name(filename)[1] if extension else filename, row["op"], row["value"], extension)

    named = any(row["op"] in _ASKING and fits(row, name) and not fits(row, main) for row in rows)
    return named and (rule["match"] == "any" or rule["match"] == "all" and all(fits(row, name) for row in rows))


def explain(rule: dict[str, Any], facts: FileFacts, now: datetime) -> list[tuple[str, bool | None]]:
    """List every condition with its answer, for the rule tester. None means it isn't certain."""
    answers: list[tuple[str, bool | None]] = []
    for start, rows, applies in (("", rule["conditions"], rule["match"] != "none"), ("Except when: ", rule["except"], False)):
        for row in rows:
            try:
                answers.append((start + describe(row), matches(row, facts, now, applies=applies)))
            except Uncertain as exc:
                answers.append((f"{start}{describe(row)}. {exc}", None))
    return answers
