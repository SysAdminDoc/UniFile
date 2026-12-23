"""Labels and message boxes that show text as it is.

Qt guesses whether a text is HTML. With a picture tag in a file's title, a tag or an online result, it
would load that picture from wherever the tag says, a network share included. So take these classes from
here and not from PyQt6, and pass tooltips with outside text through plain().
"""
from __future__ import annotations

from html import escape
from typing import Any

from PyQt6 import QtWidgets
from PyQt6.QtCore import Qt


def plain(text: str) -> str:
    """Return text for the places that have no switch for plain text, such as tooltips."""
    if "<" in text or "&lt;" in text:  # nothing else makes Qt read it as HTML
        return f"<div style='white-space:pre-wrap'>{escape(text)}</div>"
    return text


class QLabel(QtWidgets.QLabel):
    def __init__(self, *args: Any, **options: Any) -> None:
        text = options.pop("text", None)
        if args and isinstance(args[0], str):
            text, args = args[0], args[1:]
        super().__init__(*args, **options)
        self.setTextFormat(Qt.TextFormat.PlainText)
        if text is not None:
            self.setText(text)


def _message(icon: str) -> Any:
    """Make one of the functions that ask something. Ctrl+C copies the text, so it can't go through plain()."""
    known = QtWidgets.QMessageBox.StandardButton
    offered = known.Yes | known.No if icon == "Question" else known.Ok

    def ask(parent: QtWidgets.QWidget | None, title: str, text: str, /,
            buttons: Any = offered, defaultButton: Any = known.NoButton) -> Any:
        box = QtWidgets.QMessageBox(parent)
        box.setIcon(QtWidgets.QMessageBox.Icon[icon])
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setStandardButtons(buttons)
        if defaultButton != known.NoButton:
            box.setDefaultButton(defaultButton)
        try:
            box.exec()
            return box.standardButton(box.clickedButton())
        finally:
            box.deleteLater()  # or it would live as long as its parent
    return staticmethod(ask)


class QMessageBox(QtWidgets.QMessageBox):
    critical = _message("Critical")
    information = _message("Information")
    question = _message("Question")
    warning = _message("Warning")


def _plain_text(box: type, name: str) -> Any:
    """Wrap one of the functions that take a parent, a title and a text."""
    def ask(parent: QtWidgets.QWidget | None, title: str, text: str, /, *args: Any, **options: Any) -> Any:
        return getattr(box, name)(parent, title, plain(text), *args, **options)
    return staticmethod(ask)


class QInputDialog(QtWidgets.QInputDialog):
    getItem = _plain_text(QtWidgets.QInputDialog, "getItem")
    getMultiLineText = _plain_text(QtWidgets.QInputDialog, "getMultiLineText")
    getText = _plain_text(QtWidgets.QInputDialog, "getText")
