"""UniFile -- folder rules: ready-made rules people can add and then change."""
from __future__ import annotations

from typing import Any

from unifile.folder_rules.model import normalize_rule, with_new_ids


def _rule(name: str, conditions: list[tuple], actions: list[dict[str, str]], **extra: Any) -> dict[str, Any]:
    rows = [dict(zip(("field", "op", "value", "value2"), row, strict=False)) for row in conditions]
    return {"name": name, "conditions": rows, "actions": actions, **extra}


def _move(folder: str, **extra: str) -> dict[str, str]:
    return {"type": "move", "folder": folder, "clash": "number", **extra}


def _rename(name: str) -> dict[str, str]:
    return {"type": "rename", "name": name, "clash": "number"}


# name -> (description, rules)
PACKS: dict[str, tuple[str, list[dict[str, Any]]]] = {
    "Tidy Downloads": ("Sorts new downloads into a few folders and puts old installers in the Recycle Bin.", [
        _rule("Old installers", [("kind", "is", "program"), ("modified", "older", "60 days")], [{"type": "recycle"}]),
        _rule("Pictures", [("kind", "is", "image")], [_move("Pictures")]),
        _rule("Videos and music", [("kind", "is", "video"), ("kind", "is", "audio")], [_move("Media")], match="any"),
        _rule("Documents", [("kind", "is", "document"), ("kind", "is", "ebook")], [_move("Documents")], match="any"),
        _rule("Archives", [("kind", "is", "archive"), ("kind", "is", "disc")], [_move("Archives")], match="any"),
        _rule("Installers", [("kind", "is", "program")], [_move("Installers")]),
    ]),
    "Receipts by month": ("Files PDFs that mention a receipt or an invoice by the year and month printed on them.", [
        _rule("Receipts and invoices", [("kind", "is", "pdf"), ("content", "regex", r"\b(receipt|invoice|order total)\b")],
              [_move(r"Receipts\{doc_date:yyyy}\{doc_date:MM MMMM}")]),
    ]),
    "Screenshots by date": ("Moves screenshots into a folder for each month.", [
        _rule("Screenshots", [("name", "like", "screenshot*; screen shot*; screen capture*; snip*; capture*"),
                              ("kind", "is", "image")], [_move(r"Screenshots\{created:yyyy-MM}")]),
    ]),
    "Photos by date taken": ("Renames camera photos by date and sorts them by year and month.", [
        _rule("Photos", [("kind", "is", "image"), ("taken", "not_empty", "")],
              [_rename("{taken:yyyy-MM-dd HH.mm.ss}"), _move(r"Photos\{taken:yyyy}\{taken:yyyy-MM}")]),
    ]),
    "Music by artist": ("Sorts tagged music into artist and album folders.", [
        _rule("Tagged music", [("kind", "is", "audio"), ("artist", "not_empty", "")],
              [_move(r"Music\{artist}\{album|Singles}")]),
    ]),
    "Client intake": ("Numbers new documents and files them by the first word of their name.", [
        _rule("Client documents", [("kind", "is", "document"), ("name", "like", "*-*")],
              [_move(r"Clients\{part1:title}\{today:yyyy}"), _rename("{today:yyyy-MM-dd} {part1:title} {counter:3}")]),
    ]),
    "Watch for big files": ("Tells you about files over 1 GB and leaves them where they are.", [
        _rule("Large file", [("size", "gt", "1 GB")],
              [{"type": "notify", "message": "{name}.{ext} is over 1 GB."}], **{"continue": True}),
    ]),
}


def pack_rules(name: str) -> list[dict[str, Any]]:
    """Return fresh copies of a pack's rules."""
    return [with_new_ids(normalize_rule(rule)) for rule in PACKS[name][1]]
