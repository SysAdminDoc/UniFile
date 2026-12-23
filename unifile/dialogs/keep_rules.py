"""Keep Rules: put in order what decides which copy of a duplicate stays."""
from __future__ import annotations

import os

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from unifile.accessibility import ensure_accessible_metadata
from unifile.config import get_active_stylesheet, get_active_theme
from unifile.dialogs.folder_rule_editor import small_button
from unifile.keep_rules import CHOICES, FOLDER_KINDS, normalize
from unifile.plain_text import QLabel, plain

_NAMES = {"protected": "Protected folders", "folder": "Preferred folders", "resolution": "Highest resolution",
          "bitrate": "Highest bitrate", "format": "Preferred format", "size": "File size", "date": "Date",
          "path": "Path length"}
_HELP = {
    "protected": "Copies in these folders are never ticked, wherever this rule is in the list. When it comes "
                 "first, the copies in other folders are the ones to go.",
    "folder": "Keeps the copy in the first of these folders, or in the next one when there's none.",
    "resolution": "Keeps the photo or video with the most pixels. Exact copies always have the same number.",
    "bitrate": "Keeps the audio or video with the highest bitrate. Exact copies always have the same one.",
    "format": "Keeps the format that comes first here. Put commas between them.",
    "size": "Exact copies always have the same size, so this one is for files that only look or sound alike.",
    "date": "Goes by the day and time a file was last changed.",
    "path": "Counts the letters in the whole path, folders included.",
}


class KeepRulesDialog(QDialog):
    def __init__(self, rules, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Keep Rules")
        self.setMinimumSize(720, 470)
        self.setStyleSheet(get_active_stylesheet())
        self.rules = normalize(rules)
        theme = get_active_theme()
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        title = QLabel("Which copy to keep")
        title.setStyleSheet(f"color: {theme['fg_bright']}; font-size: 16px; font-weight: 700;")
        root.addWidget(title)
        hint = QLabel("UniFile goes down the ticked rules until one of them tells the copies apart. "
                      "One copy always stays.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme['muted']};")
        root.addWidget(hint)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        left = QVBoxLayout()
        self.lst_rules = QListWidget()
        self.lst_rules.setAccessibleName("Keep rules, checked from top to bottom")
        self.lst_rules.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.lst_rules.currentRowChanged.connect(self._show_rule)
        self.lst_rules.itemChanged.connect(self._toggle)
        left.addWidget(self.lst_rules, 1)
        row = QHBoxLayout()
        self.btn_up = small_button("Up", "Check this rule earlier", lambda: self._move(-1))
        self.btn_down = small_button("Down", "Check this rule later", lambda: self._move(1))
        row.addWidget(self.btn_up)
        row.addWidget(self.btn_down)
        row.addStretch(1)
        row.addWidget(small_button("Start over", "Go back to the rules UniFile came with", self._reset))
        left.addLayout(row)
        columns.addLayout(left, 1)

        right = QVBoxLayout()
        self.lbl_rule = QLabel("")
        self.lbl_rule.setStyleSheet(f"color: {theme['fg_bright']}; font-weight: 700;")
        right.addWidget(self.lbl_rule)
        self.lbl_help = QLabel("")
        self.lbl_help.setWordWrap(True)
        self.lbl_help.setStyleSheet(f"color: {theme['muted']};")
        right.addWidget(self.lbl_help)
        self.cmb_choice = QComboBox()
        self.cmb_choice.setAccessibleName("What this rule keeps")
        self.cmb_choice.activated.connect(lambda _index: self._set(self.cmb_choice.currentData()))
        right.addWidget(self.cmb_choice)
        self.txt_formats = QLineEdit()
        self.txt_formats.setAccessibleName("Formats, best first")
        self.txt_formats.setPlaceholderText("tif, png, jpg")
        self.txt_formats.textEdited.connect(lambda text: self._set(text.split(",")))
        right.addWidget(self.txt_formats)
        self.lst_folders = QListWidget()
        self.lst_folders.setAccessibleName("Folders for this rule")
        self.lst_folders.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.lst_folders.currentRowChanged.connect(lambda number: self.btn_drop.setEnabled(number >= 0))
        right.addWidget(self.lst_folders, 1)
        row = QHBoxLayout()
        self.btn_add = small_button("Add folder...", "Add a folder to this rule", self._add_folder)
        self.btn_drop = small_button("Remove", "Take this folder off the rule", self._drop_folder)
        self.btn_drop.setEnabled(False)
        row.addWidget(self.btn_add)
        row.addWidget(self.btn_drop)
        row.addStretch(1)
        right.addLayout(row)
        right.addStretch(0)
        columns.addLayout(right, 1)
        root.addLayout(columns, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_cancel = QPushButton("Cancel")
        btn_cancel.setAutoDefault(False)
        btn_cancel.clicked.connect(self.reject)
        row.addWidget(btn_cancel)
        btn_save = QPushButton("Save")
        btn_save.setProperty("class", "primary")
        btn_save.setDefault(True)
        btn_save.clicked.connect(self.accept)
        row.addWidget(btn_save)
        root.addLayout(row)
        ensure_accessible_metadata(self, "Keep rules")
        self._fill(0)

    @staticmethod
    def _text(rule):
        kind, value = rule["kind"], rule["value"]
        if kind in CHOICES:
            return f"{_NAMES[kind]}: {value}"
        if kind in FOLDER_KINDS:
            names = ", ".join(os.path.basename(folder.rstrip("\\/")) or folder for folder in value)
            return f"{_NAMES[kind]}: {names or 'none yet'}"
        return _NAMES[kind]

    def _fill(self, current):
        self.lst_rules.blockSignals(True)
        self.lst_rules.clear()
        for rule in self.rules:
            item = QListWidgetItem(self._text(rule))
            item.setToolTip(_HELP[rule["kind"]])
            item.setCheckState(Qt.CheckState.Checked if rule["on"] else Qt.CheckState.Unchecked)
            self.lst_rules.addItem(item)
        self.lst_rules.blockSignals(False)
        self.lst_rules.setCurrentRow(current)
        self._show_rule(current)

    def _show_rule(self, number):
        rule = self.rules[number]
        kind, value = rule["kind"], rule["value"]
        self.lbl_rule.setText(_NAMES[kind])
        self.lbl_help.setText(_HELP[kind])
        self.btn_up.setEnabled(number > 0)
        self.btn_down.setEnabled(number < len(self.rules) - 1)
        self.cmb_choice.setVisible(kind in CHOICES)
        self.txt_formats.setVisible(kind == "format")
        for widget in (self.lst_folders, self.btn_add, self.btn_drop):
            widget.setVisible(kind in FOLDER_KINDS)
        self.cmb_choice.clear()
        for choice in CHOICES.get(kind, ()):
            self.cmb_choice.addItem(choice.capitalize(), choice)
        if kind in CHOICES:
            self.cmb_choice.setCurrentIndex(CHOICES[kind].index(value))
        elif kind == "format":
            self.txt_formats.setText(", ".join(value))
            self.txt_formats.setCursorPosition(0)
        elif kind in FOLDER_KINDS:
            self.lst_folders.clear()
            for folder in value:
                item = QListWidgetItem(folder)
                item.setToolTip(plain(folder))
                item.setSizeHint(QSize(0, 28))  # no wider than the list, so a long path loses its middle
                self.lst_folders.addItem(item)

    def _set(self, value):
        number = self.lst_rules.currentRow()
        self.rules[number]["value"] = value
        self.lst_rules.blockSignals(True)
        self.lst_rules.item(number).setText(self._text(self.rules[number]))
        self.lst_rules.blockSignals(False)

    def _toggle(self, item):
        self.rules[self.lst_rules.row(item)]["on"] = item.checkState() == Qt.CheckState.Checked

    def _move(self, step):
        number = self.lst_rules.currentRow()
        self.rules.insert(number + step, self.rules.pop(number))
        self._fill(number + step)

    def _reset(self):
        self.rules = normalize([])
        self._fill(0)

    def _add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder")
        rule = self.rules[self.lst_rules.currentRow()]
        if folder and os.path.normpath(folder) not in rule["value"]:
            rule["on"] = True
            self._change_folders([*rule["value"], os.path.normpath(folder)])

    def _drop_folder(self):
        value = self.rules[self.lst_rules.currentRow()]["value"]
        dropped = self.lst_folders.currentRow()
        self._change_folders(value[:dropped] + value[dropped + 1:])

    def _change_folders(self, folders):
        number = self.lst_rules.currentRow()
        self.rules[number]["value"] = folders
        self._fill(number)

    def accept(self):
        self.rules = normalize(self.rules)
        super().accept()
