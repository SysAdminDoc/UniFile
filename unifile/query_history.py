"""UniFile — Search query history.

Persists the last N search queries so the user can cycle through them
with Up/Down arrow keys in the search bar, or pick from the autocomplete
dropdown.
"""
from __future__ import annotations

import os

from unifile.settings_file import load_json_safe, remove_settings, save_json_safe

_HISTORY_FILE = os.path.join(os.environ.get("APPDATA", ""), "UniFile", "query_history.json")
_MAX_HISTORY = 20


def load_history() -> list[str]:
    return [str(q) for q in load_json_safe(_HISTORY_FILE, [], expected_type=list) if q][:_MAX_HISTORY]


def add_to_history(query: str) -> None:
    query = query.strip()
    if not query:
        return
    history = load_history()
    if query in history:
        history.remove(query)
    history.insert(0, query)
    save_json_safe(_HISTORY_FILE, history[:_MAX_HISTORY])


def clear_history() -> None:
    remove_settings(_HISTORY_FILE)
