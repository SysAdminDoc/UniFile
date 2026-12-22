r"""UniFile -- folder rules: templates such as ``Invoices\{created:yyyy-MM}``.

A token is ``{name}``, optionally with ``:options`` and ``|fallback``:

    {artist|Unknown artist}   use the fallback when the file has no artist
    {created:yyyy-MM}         a date in a chosen format
    {name:1:upper}            first character, in capitals
    {counter:3}               next free number, padded to three digits

A token without a value and without a fallback stops the action, so a file never
lands in a half-named folder. A value that could be wrong stops it even with a fallback.
"""
from __future__ import annotations

import os
import re
from collections.abc import Container
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from unifile.folder_rules.facts import FileFacts

# token -> (type, description shown in the app)
TOKENS: dict[str, tuple[str, str]] = {
    "name": ("text", "File name without the extension"),
    "ext": ("text", "Extension without the dot"),
    "path": ("text", "Full path of the file, for programs and notifications"),
    "parent": ("text", "Name of the folder the file is in"),
    "folder": ("text", "Name of the organized folder"),
    "kind": ("text", "Kind of file, such as Image or PDF"),
    "category": ("text", "UniFile category for the extension"),
    "date": ("date", "Date taken for photos, otherwise date modified"),
    "created": ("date", "Date created"),
    "modified": ("date", "Date modified"),
    "accessed": ("date", "Date last opened"),
    "taken": ("date", "Date a photo was taken"),
    "today": ("date", "Today's date"),
    "counter": ("counter", "Next free number"),
    "artist": ("text", "Music artist"),
    "album": ("text", "Music album"),
    "title": ("text", "Title stored in the file"),
    "genre": ("text", "Music genre"),
    "year": ("text", "Year stored in a music file"),
    "track": ("text", "Track number"),
    "camera": ("text", "Camera model"),
    "author": ("text", "Document author"),
    "width": ("text", "Image or video width in pixels"),
    "height": ("text", "Image or video height in pixels"),
    "pages": ("text", "Number of pages"),
    "site": ("text", "Website the file was downloaded from"),
    "doc_date": ("date", "Date on a receipt or an invoice"),
    "amount": ("text", "Total on a receipt or an invoice"),
    "vendor": ("text", "Shop or company on a receipt or an invoice"),
}
# People could already have tags of their own with these names, and theirs win.
RECEIPT_TOKENS = {"doc_date", "amount", "vendor"}
_CASES = {"upper": str.upper, "lower": str.lower, "title": str.title}

_TOKEN = re.compile(r"\{([^{}]*)\}")
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?", re.IGNORECASE)
_DATE_PARTS = re.compile(r"yyyy|YYYY|yy|MMMM|MMM|MM|M|dddd|ddd|dd|DD|d|HH|H|hh|h|mm|m|ss|s|tt")
_DEFAULT_DATE = "yyyy-MM-dd"
# Private marks around a counter that is filled in once the destination is known.
COUNTER_MARK = "\x01"
_COUNTER = re.compile(COUNTER_MARK + r"(\d+)" + COUNTER_MARK)
MAX_SEGMENT = 200


class MissingValue(ValueError):
    """A token had no value for this file and no fallback."""


class Uncertain(MissingValue):
    """There is a value, but it could be the wrong one, so nothing may be done with it."""


def format_date(value: datetime, pattern: str) -> str:
    hour12 = value.hour % 12 or 12
    parts = {
        "yyyy": f"{value.year:04d}", "yy": f"{value.year % 100:02d}",
        "MMMM": value.strftime("%B"), "MMM": value.strftime("%b"),
        "MM": f"{value.month:02d}", "M": str(value.month),
        "dddd": value.strftime("%A"), "ddd": value.strftime("%a"),
        "dd": f"{value.day:02d}", "d": str(value.day),
        "HH": f"{value.hour:02d}", "H": str(value.hour), "hh": f"{hour12:02d}", "h": str(hour12),
        "mm": f"{value.minute:02d}", "m": str(value.minute),
        "ss": f"{value.second:02d}", "s": str(value.second), "tt": "AM" if value.hour < 12 else "PM",
    }
    parts["YYYY"], parts["DD"] = parts["yyyy"], parts["dd"]
    return _DATE_PARTS.sub(lambda match: parts[match.group()], pattern)


def clean_segment(value: str) -> str:
    """Make *value* safe as one file or folder name. May return an empty string."""
    cleaned = _ILLEGAL.sub("_", value).strip().rstrip(". ")[:MAX_SEGMENT].rstrip(". ")
    return f"_{cleaned}" if _RESERVED.fullmatch(cleaned) else cleaned


def _style(name: str, tags: Container[str]) -> str:
    return "text" if name in tags else TOKENS.get(name, ("text", ""))[0]


def _split_token(body: str, tags: Container[str] = ()) -> tuple[str, list[str], str | None]:
    body, bar, fallback = body.partition("|")
    name, colon, options = body.partition(":")
    name = name.strip().lower()
    if _style(name, tags) == "date":
        return name, [options] if colon else [], fallback if bar else None
    return name, [part.strip().lower() for part in options.split(":")] if colon else [], fallback if bar else None


def template_problem(template: str, *, kind: str, tags: list[str]) -> str:
    """Explain what is wrong with a template. *kind* is ``folder``, ``name`` or ``text``."""
    for match in _TOKEN.finditer(template):
        name, options, _fallback = _split_token(match.group(1), tags)
        if name not in TOKENS and name not in tags and not re.fullmatch(r"part[1-9]", name):
            return f"{{{match.group(1)}}} isn't a tag UniFile knows."
        style = _style(name, tags)
        if name == "path" and kind != "text":
            return "{path} only works in a notification or when running a program."
        if style == "date" and options:
            left = _DATE_PARTS.sub("", options[0])
            if not options[0] or re.search(r"[A-Za-z]", left):
                return f'"{options[0]}" isn\'t a date format. Try yyyy-MM-dd.'
            if kind != "folder" and re.search(r"[\\/]", left):
                return "A date with slashes only works in a folder."
        elif style == "counter":
            if kind != "name":
                return "{counter} only works in a file name."
            if options and not re.fullmatch(r"[1-9]", options[0]):
                return "{counter:3} takes a number of digits from 1 to 9."
        elif style == "text":
            for option in options:
                if option not in _CASES and not re.fullmatch(r"[1-9]\d?", option):
                    return f'"{option}" isn\'t an option. Use upper, lower, title or a number of characters.'
    literal = _TOKEN.sub("x", template)
    if "{" in literal or "}" in literal:
        return "A { or } has no partner."
    if kind == "text":
        return ""
    if kind == "name":
        if re.search(r"[\\/]", literal):
            return "A file name can't contain a slash. Use Move to folder for that."
        return "A file name can't contain < > : \" | ? *" if _ILLEGAL.search(literal) else ""
    drive, rest = os.path.splitdrive(os.path.expanduser(literal))
    if re.search(r'[<>:"|?*]', rest):
        return 'A folder can\'t contain < > : " | ? *'
    if ".." in re.split(r"[\\/]", rest):
        return "Use a full path instead of .. in a folder."
    if drive and not re.match(r"[\\/]", rest):
        return "Put a slash after the drive letter."
    if not drive and os.name == "nt" and re.match(r"[\\/]", rest):
        return "Start with a drive letter, or leave off the first slash."
    return ""


class Expander:
    """Fill in templates for files of one rule set."""

    def __init__(self, tags: list[dict[str, str]], category_of, now: datetime | None = None):
        self._tags = {tag["name"]: tag for tag in tags}
        self._category_of = category_of
        self._now = now or datetime.now()

    def _text_value(self, name: str, facts: FileFacts) -> str:
        if name in self._tags:
            return self._custom(self._tags[name], facts)
        if name.startswith("part") and name[4:].isdigit():
            index = int(name[4:]) - 1
            return facts.parts[index] if index < len(facts.parts) else ""
        if name == "name":
            return facts.stem
        if name == "ext":
            return facts.ext
        if name == "path":
            return facts.path
        if name == "parent":
            return os.path.basename(facts.folder)
        if name == "folder":
            return os.path.basename(os.path.normpath(facts.root))
        if name == "kind":
            return facts.kind_label
        if name == "category":
            return self._category_of(facts)
        if name == "site":
            return facts.site
        if name == "vendor":
            return facts.vendor
        if name == "amount":
            return "" if facts.amount is None else f"{facts.amount:.2f}"
        value = facts.detail({"camera": "camera_model"}.get(name, name))
        if name == "year":
            return value[:4]
        if name == "track":  # stored as "3" or "3/12"
            number = value.partition("/")[0].strip()
            return number.zfill(2) if number.isdigit() else number
        return value

    def _date_value(self, name: str, facts: FileFacts) -> datetime | None:
        if name == "today":
            return self._now
        if name == "date":
            return facts.taken or facts.modified
        return getattr(facts, name)

    def _custom(self, tag: dict[str, str], facts: FileFacts) -> str:
        try:
            source = self.expand(tag.get("source") or "{name}", facts, kind="text")
        except Uncertain:
            raise
        except MissingValue:
            return ""
        match = re.search(tag.get("find", ""), source, re.IGNORECASE)
        return match.expand(tag.get("replace") or r"\1") if match else ""

    def expand(self, template: str, facts: FileFacts, *, kind: str) -> str:
        """Fill in *template*. Values can't add folders, except a date format with slashes."""
        def fill(match: re.Match) -> str:
            name, options, fallback = _split_token(match.group(1), self._tags)
            style = _style(name, self._tags)
            if style == "counter":
                return f"{COUNTER_MARK}{options[0] if options else 1}{COUNTER_MARK}"
            if style == "date":
                moment = self._date_value(name, facts)
                value = format_date(moment, options[0] if options else _DEFAULT_DATE) if moment else ""
                if value and kind == "folder":
                    return os.sep.join(part for part in map(clean_segment, re.split(r"[\\/]", value)) if part)
            else:
                value = self._text_value(name, facts)
                for option in options:
                    value = _CASES[option](value) if option in _CASES else value[:int(option)]
            if kind != "text":
                value = clean_segment(value)
                fallback = clean_segment(fallback) if fallback else fallback
            if not value:
                if fallback is None:
                    raise MissingValue(f"This file has no value for {{{name}}}. Add a fallback, "
                                       f"for example {{{name}|Unknown}}.")
                value = fallback
            return value
        return _TOKEN.sub(fill, template)

    def folder(self, template: str, facts: FileFacts) -> str:
        """Return an absolute folder. A relative template starts at the organized folder."""
        path = os.path.expanduser(self.expand(template.strip(), facts, kind="folder"))
        drive, rest = os.path.splitdrive(path)
        segments = [clean_segment(part) for part in re.split(r"[\\/]", rest) if part.strip() not in ("", ".")]
        if any(not part for part in segments):
            raise MissingValue("Part of the folder name came out empty.")
        if os.path.isabs(path):
            return os.path.normpath(os.path.join(drive + os.sep, *segments))
        return os.path.normpath(os.path.join(facts.root, *segments))

    def filename(self, template: str, facts: FileFacts) -> str:
        """Return a file name, which may still hold a counter mark."""
        value = self.expand(template.strip(), facts, kind="name")
        ext = os.path.splitext(facts.filename)[1]
        names_ext = any(_split_token(m.group(1))[0] == "ext" for m in _TOKEN.finditer(template))
        if ext and not names_ext and not value.lower().endswith(ext.lower()):
            value += ext
        value = value.strip().rstrip(". ")
        stem, suffix = os.path.splitext(value)
        if not stem.strip() or stem.startswith(".") and not suffix:
            raise MissingValue("The new name came out empty.")
        if len(value) > MAX_SEGMENT:
            value = stem[:MAX_SEGMENT - len(suffix)].rstrip(". ") + suffix
        return f"_{value}" if _RESERVED.fullmatch(value) else value


def has_counter(name: str) -> bool:
    return bool(_COUNTER.search(name))


def fill_counter(name: str, number: int) -> str:
    return _COUNTER.sub(lambda match: str(number).zfill(int(match.group(1))), name)
