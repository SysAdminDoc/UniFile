"""Folder Rules: the widgets that edit one rule."""
from __future__ import annotations

import copy
import os
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from unifile.accessibility import ensure_accessible_metadata
from unifile.config import get_active_theme
from unifile.folder_rules.conditions import FIELDS, NO_VALUE, OPERATORS
from unifile.folder_rules.facts import KINDS
from unifile.folder_rules.model import ACTIONS, CLASH_ACTIONS, CLASH_MODES, MATCH_MODES
from unifile.folder_rules.shared import LIST_OPS
from unifile.folder_rules.tokens import TOKENS
from unifile.ocr import MAX_PAGES
from unifile.plain_text import QLabel

_HINTS = {"size": "10 MB", "number": "1920", "date": "2026-12-31"}


class _Steady:
    """Makes a field that scrolling past can't change by accident."""

    def wheelEvent(self, event) -> None:
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class _Spin(_Steady, QSpinBox):
    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)


class _Combo(_Steady, QComboBox):
    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(7)  # the longest label must not set the width of the whole editor


def combo(items: dict[str, str], name: str) -> QComboBox:
    """Return a combo box that keeps a key behind every label."""
    box = _Combo()
    box.setAccessibleName(name)
    for key, label in items.items():
        box.addItem(label, key)
    return box


def choose(box: QComboBox, key: str) -> None:
    index = box.findData(key)
    if index < 0:  # keep something this version doesn't know instead of changing it silently
        box.addItem(f"{key} (unknown)", key)
        index = box.count() - 1
    box.setCurrentIndex(index)


def small_button(text: str, tip: str, slot) -> QPushButton:
    button = QPushButton(text)
    button.setProperty("class", "toolbar")
    button.setAutoDefault(False)  # Enter in a text field must not press it
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.clicked.connect(slot)
    return button


class TemplateEdit(QWidget):
    """A text field with a menu of tags and, for folders, a browse button."""

    changed = pyqtSignal()

    def __init__(self, name: str, hint: str, *, browse: bool = False, style: str = "text"):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.line = QLineEdit()
        self.line.setAccessibleName(name)
        self.line.setPlaceholderText(hint)
        self.line.textChanged.connect(self.changed)
        row.addWidget(self.line, 1)
        if browse:
            row.addWidget(small_button("Browse...", "Choose a folder", self._browse))
        self._style = style
        self.btn_tags = small_button("Tags", "Insert a tag", self._show_tags)
        row.addWidget(self.btn_tags)
        self.custom_tags: list[str] = []
        self.folders: list[str] = []

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder", self.line.text())
        if folder:
            self.line.setText(os.path.normpath(folder))

    def _show_tags(self) -> None:
        self.tag_menu().exec(self.btn_tags.mapToGlobal(self.btn_tags.rect().bottomLeft()))

    def tag_menu(self) -> QMenu:
        """Build the menu with only the tags that work in this field."""
        menu = QMenu(self)
        entries = {name: text for name, (_kind, text) in TOKENS.items()
                   if not (name == "path" and self._style != "text") and not (name == "counter" and self._style != "name")}
        entries["part1"] = "First word of the name (part1 to part9)"
        entries.update({name: "Your own tag" for name in self.custom_tags})
        for name, text in entries.items():
            sample = {"counter": "{counter:3}", "date": "{date:yyyy-MM-dd}", "created": "{created:yyyy-MM}",
                      "today": "{today:yyyy}", "doc_date": "{doc_date:yyyy-MM}"}.get(name, f"{{{name}}}")
            if name in self.custom_tags:
                sample = f"{{{name}}}"
            menu.addAction(f"{sample}    {text}").triggered.connect(lambda _checked, value=sample: self.line.insert(value))
        if self._style != "name" and self.folders:
            first = menu.actions()[0]
            for name in self.folders:
                action = QAction(f"{{{name}}}    Shared folder", menu)
                action.triggered.connect(lambda _checked, value=f"{{{name}}}": self._insert_folder(value))
                menu.insertAction(first, action)
            menu.insertSeparator(first)
        return menu

    def _insert_folder(self, value: str) -> None:
        if self._style == "folder":  # it's a full path, so it always goes first
            self.line.setCursorPosition(0)
            value += "" if not self.line.text() or self.line.text()[0] in "\\/" else os.sep
        self.line.insert(value)


class ConditionRow(QWidget):
    """One editable condition."""

    changed = pyqtSignal()
    removed = pyqtSignal(object)

    def __init__(self, row: dict[str, str], lists: list[str] | None = None):
        super().__init__()
        self._lists = lists or []
        self._extra = {key: value for key, value in row.items() if key not in ("field", "op", "value", "value2")}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.field = combo({key: label for key, (label, _kind) in FIELDS.items()}, "What to check")
        self.op = combo({}, "How to compare")
        self.value = QLineEdit(row.get("value", ""))
        self.value.setAccessibleName("Value")
        self.kind = combo({key: label for key, (label, _exts) in KINDS.items()}, "Kind of file")
        self.lbl_and = QLabel("and")
        self.value2 = QLineEdit(row.get("value2", ""))
        self.value2.setAccessibleName("Second value")
        choose(self.field, row.get("field", "name"))
        self._fill_operators(row.get("op", ""))
        if self._type() == "kind" and row.get("value"):
            choose(self.kind, row["value"])
        for widget, stretch in ((self.field, 2), (self.op, 2), (self.value, 3), (self.kind, 3), (self.lbl_and, 0),
                                (self.value2, 2)):
            layout.addWidget(widget, stretch)
        self.btn_lists = small_button("Lists", "Use a shared list", self._show_lists)
        layout.addWidget(self.btn_lists)
        layout.addWidget(small_button("Remove", "Remove this condition", lambda: self.removed.emit(self)))
        self._arrange()
        self.field.currentIndexChanged.connect(self._field_changed)
        self.op.currentIndexChanged.connect(self._op_changed)
        self.kind.currentIndexChanged.connect(self.changed)
        self.value.textChanged.connect(self.changed)
        self.value2.textChanged.connect(self.changed)

    def _show_lists(self) -> None:
        self.list_menu().exec(self.btn_lists.mapToGlobal(self.btn_lists.rect().bottomLeft()))

    def list_menu(self) -> QMenu:
        menu = QMenu(self)
        for name in self._lists:
            menu.addAction(name).triggered.connect(lambda _checked, value=f"{{list:{name}}}": self._add_list(value))
        return menu

    def _add_list(self, value: str) -> None:
        before = self.value.text().rstrip(" ,;")
        self.value.setText(f"{before}, {value}" if before else value)

    def _type(self) -> str:
        return FIELDS.get(self.field.currentData(), ("", "text"))[1]

    def _fill_operators(self, wanted: str) -> None:
        self.op.blockSignals(True)
        self.op.clear()
        for key, label in OPERATORS[self._type()].items():
            self.op.addItem(label, key)
        if wanted:
            choose(self.op, wanted)
        self.op.blockSignals(False)

    def _field_changed(self) -> None:
        kept = self.op.currentData()
        self._fill_operators(kept if kept in OPERATORS[self._type()] else "")
        self._op_changed()

    def _op_changed(self) -> None:
        self._arrange()
        self.changed.emit()

    def _arrange(self) -> None:
        kind, op = self._type(), self.op.currentData()
        needs_value = op not in NO_VALUE
        self.op.setVisible(kind != "any")
        self.value.setVisible(needs_value and kind != "kind")
        self.kind.setVisible(kind == "kind")
        self.lbl_and.setVisible(op == "between")
        self.value2.setVisible(op == "between")
        self.btn_lists.setVisible(op in LIST_OPS and bool(self._lists))
        hint = "30 days" if op in ("older", "within") else _HINTS.get(kind, "")
        if self.field.currentData() == "extension":
            hint = "pdf, docx, txt"
        elif self.field.currentData() == "amount":
            hint = "100"
        elif op in ("one_of", "not_one_of"):
            hint = "first, second, third"
        elif op in ("like", "not_like"):
            hint = "invoice*; receipt-????"
        self.value.setPlaceholderText(hint)
        self.value2.setPlaceholderText(hint)

    def data(self) -> dict[str, str]:
        row = {**self._extra, "field": self.field.currentData(), "op": self.op.currentData()}
        if row["op"] not in NO_VALUE:
            row["value"] = self.kind.currentData() if self._type() == "kind" else self.value.text()
        if row["op"] == "between":
            row["value2"] = self.value2.text()
        return row


_FOLDER_HINTS = {"compress": "Zipped, or a full path", "extract": "{name}, or a full path"}


class ActionRow(QWidget):
    """One editable action."""

    changed = pyqtSignal()
    removed = pyqtSignal(object)
    moved = pyqtSignal(object)

    def __init__(self, action: dict[str, str], custom_tags: list[str], folders: list[str]):
        super().__init__()
        self._original = dict(action)
        rows = QVBoxLayout(self)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(4)
        layout, details = QHBoxLayout(), QHBoxLayout()
        for line in (layout, details):
            line.setSpacing(6)
            rows.addLayout(line)
        self.type = combo({key: label for key, (label, _needed) in ACTIONS.items()}, "Action")
        layout.addWidget(self.type, 2)
        self.folder = TemplateEdit("Folder", r"Invoices\{created:yyyy}, or a full path", browse=True, style="folder")
        self.name = TemplateEdit("New name", "{created:yyyy-MM-dd} {name}", style="name")
        self.message = TemplateEdit("Message", "{name} arrived")
        self.program = QLineEdit()
        self.program.setAccessibleName("Program")
        self.program.setPlaceholderText("Full path of the program")
        self.args = TemplateEdit("Arguments", "{path}")
        self.where = combo({"here": "inside this folder", "library": "UniFile's own category folders"}, "Where")
        self.clash = combo(CLASH_MODES, "If the name is taken")
        self.clash.setToolTip("What to do when a file with that name is already there")
        for param, widget in self._fields().items():
            line = widget.line if isinstance(widget, TemplateEdit) else widget
            if isinstance(widget, TemplateEdit):
                widget.custom_tags, widget.folders = custom_tags, folders
            line.setText(action.get(param, ""))
            (widget.changed if isinstance(widget, TemplateEdit) else widget.textChanged).connect(self.changed)
            layout.addWidget(widget, 3)
        self.lbl_clash = QLabel("If the name is taken")
        details.addWidget(self.where, 3)
        details.addWidget(self.lbl_clash)
        details.addWidget(self.clash, 3)
        self.lbl_original = QLabel("The original stays. To remove it, add Send to Recycle Bin after this.")
        details.addWidget(self.lbl_original)
        details.addStretch(1)
        layout.addWidget(small_button("Up", "Do this action earlier", lambda: self.moved.emit(self)))
        layout.addWidget(small_button("Remove", "Remove this action", lambda: self.removed.emit(self)))
        choose(self.type, action.get("type", "move"))
        choose(self.where, action.get("where") or "here")
        choose(self.clash, action.get("clash") or "number")
        self._arrange()
        self.type.currentIndexChanged.connect(self._type_changed)
        self.where.currentIndexChanged.connect(self.changed)
        self.clash.currentIndexChanged.connect(self.changed)

    def _fields(self) -> dict[str, Any]:
        return {"folder": self.folder, "name": self.name, "message": self.message, "program": self.program,
                "args": self.args}

    def _shown(self) -> set[str]:
        kind = self.type.currentData()
        return set(ACTIONS.get(kind, ("", ()))[1]) | ({"args"} if kind == "run" else set())

    def _type_changed(self) -> None:
        self._arrange()
        self.changed.emit()

    def _arrange(self) -> None:
        for param, widget in self._fields().items():
            widget.setVisible(param in self._shown())
        kind = self.type.currentData()
        self.folder.line.setPlaceholderText(_FOLDER_HINTS.get(kind, r"Invoices\{created:yyyy}, or a full path"))
        self.where.setVisible(kind == "category")
        self.lbl_original.setVisible(kind in _FOLDER_HINTS)
        for widget in (self.lbl_clash, self.clash):
            widget.setVisible(kind in CLASH_ACTIONS)

    def data(self) -> dict[str, str]:
        kind = self.type.currentData()
        result = dict(self._original) if kind == self._original.get("type") else {}
        result["type"] = kind
        for param, widget in self._fields().items():
            if param in self._shown():
                result[param] = (widget.line if isinstance(widget, TemplateEdit) else widget).text()
        if kind == "category":
            result["where"] = self.where.currentData()
        if kind in CLASH_ACTIONS:
            result["clash"] = self.clash.currentData()
        return result


class RuleEditor(QWidget):
    """Edit a rule. ``changed`` fires after every edit; ``data()`` returns the rule."""

    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        theme = get_active_theme()
        self._rule: dict[str, Any] = {}
        self._loading = False
        self._tags: list[str] = []
        self._lists: list[str] = []
        self._folders: list[str] = []
        self.rows: dict[str, list[Any]] = {"conditions": [], "except": [], "actions": []}
        self._boxes: dict[str, QVBoxLayout] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 12, 4)
        layout.setSpacing(8)

        top = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setAccessibleName("Rule name")
        self.name.setPlaceholderText("Rule name")
        self.name.textChanged.connect(self._edited)
        top.addWidget(self.name, 1)
        layout.addLayout(top)

        match_row = QHBoxLayout()
        match_row.addWidget(self._heading("When a file matches", theme))
        self.match = combo(MATCH_MODES, "How conditions combine")
        self.match.currentIndexChanged.connect(self._edited)
        match_row.addWidget(self.match)
        match_row.addStretch(1)
        layout.addLayout(match_row)
        self._section(layout, "conditions", "Add condition", {"field": "name", "op": "contains", "value": ""})
        layout.addWidget(self._heading("Except when", theme))
        self._section(layout, "except", "Add exception", {"field": "name", "op": "contains", "value": ""})
        layout.addWidget(self._build_pages())
        layout.addWidget(self._heading("Do this, in order", theme))
        self._section(layout, "actions", "Add action", {"type": "move", "folder": "", "clash": "number"})

        self.keep_going = QCheckBox("Then keep checking the rules below")
        self.keep_going.setToolTip("Normally the first rule that matches is the only one that runs.")
        self.keep_going.toggled.connect(self._edited)
        layout.addWidget(self.keep_going)
        self.problems = QLabel("")
        self.problems.setWordWrap(True)
        self.problems.setStyleSheet(f"color: {theme['danger_fg']};")
        layout.addWidget(self.problems)
        layout.addStretch(1)

    def _build_pages(self) -> QWidget:
        self.box_pages = QWidget()
        row = QHBoxLayout(self.box_pages)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("To find text, read at most"))
        self.pages = _Spin()
        self.pages.setRange(1, MAX_PAGES)
        self.pages.setAccessibleName("Most pages to read")
        self.pages.setAccessibleDescription("How many pages of a PDF or a scan this rule reads to find text")
        self.pages.setToolTip("Scans take about a second a page. A total is only used when the whole document was read.")
        self.pages.valueChanged.connect(self._edited)
        row.addWidget(self.pages)
        row.addWidget(QLabel("pages of a PDF or a scan"))
        row.addStretch(1)
        return self.box_pages

    @staticmethod
    def _heading(text: str, theme: dict[str, str]) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet(f"color: {theme['fg_bright']}; font-weight: 700;")
        label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        return label

    def _section(self, layout: QVBoxLayout, part: str, text: str, blank: dict[str, str]) -> None:
        box = QVBoxLayout()
        box.setSpacing(6)
        self._boxes[part] = box
        layout.addLayout(box)
        line = QHBoxLayout()
        line.addWidget(small_button(text, text, lambda: self._add(part, dict(blank))))
        line.addStretch(1)
        layout.addLayout(line)

    def _add(self, part: str, row: dict[str, str]) -> None:
        widget = ActionRow(row, self._tags, self._folders) if part == "actions" else ConditionRow(row, self._lists)
        widget.changed.connect(self._edited)
        widget.removed.connect(lambda target: self._remove(part, target))
        if part == "actions":
            widget.moved.connect(self._move_up)
        ensure_accessible_metadata(widget, "Rule editor")
        self.rows[part].append(widget)
        self._boxes[part].addWidget(widget)
        self._edited()

    def _remove(self, part: str, widget: QWidget) -> None:
        self.rows[part].remove(widget)
        self._boxes[part].removeWidget(widget)
        widget.hide()
        widget.deleteLater()
        self._edited()

    def _move_up(self, widget: QWidget) -> None:
        rows = self.rows["actions"]
        index = rows.index(widget)
        if index:
            rows.insert(index - 1, rows.pop(index))
            self._boxes["actions"].insertWidget(index - 1, widget)
            self._edited()

    def _edited(self) -> None:
        if not self._loading:
            self.changed.emit()

    def load(self, rule: dict[str, Any], tags: list[str], lists: list[str] | None = None,
             folders: list[str] | None = None) -> None:
        self._loading = True
        self._rule = copy.deepcopy(rule)
        self._tags, self._lists, self._folders = tags, lists or [], folders or []
        self.name.setText(rule["name"])
        choose(self.match, rule["match"])
        self.keep_going.setChecked(rule["continue"])
        self.pages.setValue(rule["pages"])
        for part in self.rows:
            for widget in list(self.rows[part]):
                self._remove(part, widget)
            for row in rule[part]:
                self._add(part, row)
        self._loading = False

    def show_problems(self, messages: list[str]) -> None:
        self.problems.setText("\n".join(messages))
        self.problems.setVisible(bool(messages))

    def show_pages(self, shown: bool) -> None:
        """Offer the page limit only to a rule that looks at the text in files."""
        self.box_pages.setVisible(shown)

    def data(self) -> dict[str, Any]:
        return {**self._rule, "name": self.name.text(), "match": self.match.currentData(),
                "continue": self.keep_going.isChecked(), "pages": self.pages.value(),
                **{part: [row.data() for row in rows] for part, rows in self.rows.items()}}
