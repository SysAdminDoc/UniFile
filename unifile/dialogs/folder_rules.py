"""Folder Rules window: folders, their rules, a preview, the activity log and custom tags."""
from __future__ import annotations

import copy
import os
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from unifile.accessibility import ensure_accessible_metadata
from unifile.cli_folder_rules import count, describe_step
from unifile.config import get_active_stylesheet, get_active_theme, load_json_safe, save_json_safe
from unifile.dialogs.common import build_dialog_header
from unifile.dialogs.folder_rule_editor import RuleEditor, choose, combo, small_button
from unifile.folder_rules import FolderRules, export_sets, import_sets, new_rule, new_set
from unifile.folder_rules.conditions import explain
from unifile.folder_rules.facts import FileFacts
from unifile.folder_rules.model import (
    INTERVALS,
    UNMATCHED_MODES,
    folder_problem,
    normalize_document,
    rule_problems,
    set_problems,
    tag_problems,
    validate_tag,
    with_new_ids,
)
from unifile.folder_rules.packs import PACKS, pack_rules
from unifile.folder_rules.tokens import Expander

TEST_LIMIT = 300
_PATH = Qt.ItemDataRole.UserRole
_STATUS = {"ready": "Ready", "handled": "Already handled", "nothing": "No change", "ignored": "Left alone",
           "blocked": "Needs a look", "busy": "In use"}
_ACTION_NAMES = {"move": "Move", "copy": "Copy", "recycle": "Recycle", "shortcut": "Shortcut", "open": "Open",
                 "print": "Print", "run": "Run", "notify": "Notify"}
_TAG_FIELDS = ("name", "source", "find", "replace")


class _Task(QThread):
    """Run one function away from the window."""

    finished_with = pyqtSignal(object, object, str)

    def __init__(self, name: str, number: int, work: Callable[[Callable[[], bool]], Any],
                 done: Callable[[Any], None], parent: QWidget):
        super().__init__(parent)
        self.name, self.number, self.done = name, number, done
        self._work = work

    def run(self) -> None:
        try:
            self.finished_with.emit(self, self._work(self.isInterruptionRequested), "")
        except Exception as exc:  # shown in the window's status line
            self.finished_with.emit(self, None, str(exc) or type(exc).__name__)


def _table(columns: list[str], stretch: tuple[int, ...]) -> QTableWidget:
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.verticalHeader().hide()
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    for index in range(len(columns)):
        table.horizontalHeader().setSectionResizeMode(
            index, QHeaderView.ResizeMode.Stretch if index in stretch else QHeaderView.ResizeMode.ResizeToContents)
    return table


def _button(text: str, slot: Callable[[], Any], kind: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setAutoDefault(False)  # Enter in a text field must not press it
    if kind:
        button.setProperty("class", kind)
    button.clicked.connect(lambda _checked=False: slot())
    return button


class FolderRulesDialog(QDialog):
    """Edit folder rules on a draft. Nothing is watched or saved until Save is pressed."""

    saved = pyqtSignal()

    def __init__(self, service: FolderRules, parent: QWidget | None = None, *,
                 statuses: Callable[[], dict[str, str]] | None = None, startup: Any = None):
        super().__init__(parent)
        self.service = service
        self._statuses = statuses or (lambda: {})
        self._startup = startup
        self._tasks: set[_Task] = set()
        self._latest: dict[str, int] = {}
        self._loading = False
        self._plan: Any = None
        self._draft_file = f"{service.store.path}.draft"
        self.setWindowTitle("Folder Rules")
        self.setMinimumSize(980, 640)
        self.resize(1180, 760)
        self.setStyleSheet(get_active_stylesheet())
        self._theme = get_active_theme()

        self._base = service.document()
        kept = load_json_safe(self._draft_file, None, expected_type=dict)
        self.draft = normalize_document(kept) if kept else copy.deepcopy(self._base)

        self._test_timer = self._timer(500, self._run_test)
        self._search_timer = self._timer(300, self.refresh_activity)
        self._build()
        ensure_accessible_metadata(self, "Folder Rules")
        self._fill_folders()
        self._changed()
        if kept:
            self.say("Your unsaved changes from last time are back. Save or discard them.")

    # Layout -----------------------------------------------------------------
    def _timer(self, delay: int, slot: Callable[[], None]) -> QTimer:
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(delay)
        timer.timeout.connect(slot)
        return timer

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 14)
        root.setSpacing(12)
        root.addWidget(build_dialog_header(
            self._theme, "Automation", "Folder Rules",
            "Give a folder its own rules and UniFile keeps it sorted. The first rule that matches a file wins. "
            "Every run can be previewed first and undone afterwards."))
        body = QSplitter(Qt.Orientation.Horizontal)
        body.addWidget(self._build_folders())
        self.tabs = QTabWidget()
        for title, page in (("Rules", self._build_rules()), ("Preview", self._build_preview()),
                            ("Activity", self._build_activity()), ("Folder", self._build_settings()),
                            ("Your tags", self._build_tags())):
            self.tabs.addTab(page, title)
        self.tabs.currentChanged.connect(self._tab_changed)
        body.addWidget(self.tabs)
        body.setStretchFactor(1, 1)
        body.setSizes([240, 900])
        root.addWidget(body, 1)

        bottom = QHBoxLayout()
        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"color: {self._theme['muted']};")
        bottom.addWidget(self.lbl_status, 1)
        self.chk_pause = QCheckBox("Pause watching")
        self.chk_pause.setChecked(self._base["paused"])
        self.chk_pause.toggled.connect(self.set_paused)
        bottom.addWidget(self.chk_pause)
        self.btn_discard = _button("Discard changes", self.discard)
        self.btn_save = _button("Save", self.save, "primary")
        bottom.addWidget(self.btn_discard)
        bottom.addWidget(self.btn_save)
        root.addLayout(bottom)

    def _build_folders(self) -> QWidget:
        panel = QWidget()
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 6, 0)
        self.lst_sets = QListWidget()
        self.lst_sets.setAccessibleName("Folders with rules")
        self.lst_sets.setMinimumWidth(210)
        self.lst_sets.currentRowChanged.connect(self._set_selected)
        self.lst_sets.itemChanged.connect(self._set_toggled)
        column.addWidget(self.lst_sets, 1)
        column.addWidget(_button("Add folder...", self.add_folder, "primary"))
        row = QHBoxLayout()
        self.btn_copy_set = small_button("Duplicate", "Duplicate this folder's rules", self.duplicate_folder)
        self.btn_drop_set = small_button("Remove", "Remove this folder's rules. The files stay.", self.remove_folder)
        row.addWidget(self.btn_copy_set)
        row.addWidget(self.btn_drop_set)
        column.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(small_button("Import...", "Add rules from a file", self.import_file))
        row.addWidget(small_button("Export...", "Save all rules to a file", self.export_file))
        column.addLayout(row)
        return panel

    def _build_rules(self) -> QWidget:
        page = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        column = QVBoxLayout(left)
        self.lst_rules = QListWidget()
        self.lst_rules.setAccessibleName("Rules, checked from top to bottom")
        self.lst_rules.currentRowChanged.connect(self._rule_selected)
        self.lst_rules.itemChanged.connect(self._rule_toggled)
        column.addWidget(self.lst_rules, 1)
        for buttons in (
            (("Add rule", "Add a rule", self.add_rule), ("Duplicate", "Duplicate this rule", self.duplicate_rule)),
            (("Up", "Check this rule earlier", lambda: self.move_rule(-1)),
             ("Down", "Check this rule later", lambda: self.move_rule(1)),
             ("Remove", "Remove this rule", self.remove_rule)),
        ):
            row = QHBoxLayout()
            for text, tip, slot in buttons:
                row.addWidget(small_button(text, tip, lambda _checked=False, call=slot: call()))
            column.addLayout(row)
        self.btn_packs = small_button("Starter rules", "Add ready-made rules you can change", lambda: None)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        for name, (text, _rules) in PACKS.items():
            action = menu.addAction(name)
            action.setToolTip(text)
            action.triggered.connect(lambda _checked, pack=name: self.add_pack(pack))
        self.btn_packs.setMenu(menu)
        column.addWidget(self.btn_packs)
        page.addWidget(left)

        right = QSplitter(Qt.Orientation.Vertical)
        self.editor = RuleEditor()
        self.editor.changed.connect(self._rule_edited)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self.editor)
        right.addWidget(area)
        test = QWidget()
        column = QVBoxLayout(test)
        column.setContentsMargins(0, 6, 0, 0)
        self.lbl_test = QLabel("")
        self.lbl_test.setStyleSheet(f"color: {self._theme['fg_bright']}; font-weight: 700;")
        column.addWidget(self.lbl_test)
        self.lst_test = QListWidget()
        self.lst_test.setAccessibleName("Files this rule would match")
        self.lst_test.setAlternatingRowColors(True)
        column.addWidget(self.lst_test, 1)
        right.addWidget(test)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        page.addWidget(right)
        page.setStretchFactor(1, 1)
        page.setSizes([210, 690])
        return page

    def _build_preview(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        row = QHBoxLayout()
        self.lbl_preview = QLabel("")
        self.lbl_preview.setWordWrap(True)
        row.addWidget(self.lbl_preview, 1)
        self.chk_redo = QCheckBox("Include files already handled")
        self.chk_redo.toggled.connect(self.refresh_preview)
        self.chk_all = QCheckBox("Show files without changes")
        self.chk_all.toggled.connect(self._show_plan)
        row.addWidget(self.chk_redo)
        row.addWidget(self.chk_all)
        column.addLayout(row)
        self.tbl_preview = _table(["", "File", "What happens", "Rule", "Status"], (1, 2))
        self.tbl_preview.setAccessibleName("Preview")
        column.addWidget(self.tbl_preview, 1)
        row = QHBoxLayout()
        row.addWidget(small_button("Select all", "Select every file", lambda: self._check_all(True)))
        row.addWidget(small_button("Select none", "Clear the selection", lambda: self._check_all(False)))
        row.addStretch(1)
        row.addWidget(small_button("Refresh", "Look at the folder again", self.refresh_preview))
        self.btn_apply = _button("Organize now", self.apply_preview, "success")
        row.addWidget(self.btn_apply)
        column.addLayout(row)
        return page

    def _build_activity(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText("Search files, rules and results")
        self.txt_search.setAccessibleName("Search the activity log")
        self.txt_search.setClearButtonEnabled(True)
        self.txt_search.textChanged.connect(lambda _text: self._search_timer.start())
        column.addWidget(self.txt_search)
        self.tbl_activity = _table(["Time", "Action", "From", "To", "Rule", "Result"], (2, 3))
        self.tbl_activity.setAccessibleName("Activity log")
        column.addWidget(self.tbl_activity, 1)
        row = QHBoxLayout()
        row.addWidget(small_button("Export CSV...", "Save this list as a spreadsheet", self.export_activity))
        row.addWidget(small_button("Clear log", "Empty the list. Older runs can't be undone after this.",
                                   self.clear_activity))
        row.addStretch(1)
        row.addWidget(small_button("Undo selected", "Put the selected files back", self.undo_selected))
        row.addWidget(small_button("Undo last run", "Put back everything from the last run", self.undo_last))
        column.addLayout(row)
        return page

    def _build_settings(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        self.txt_name, self.txt_folder = QLineEdit(), QLineEdit()
        self.txt_name.setAccessibleName("Name of these rules")
        self.txt_folder.setAccessibleName("Folder to organize")
        row = QHBoxLayout()
        row.addWidget(self.txt_folder, 1)
        row.addWidget(small_button("Browse...", "Choose a folder", self._browse_folder))
        form.addRow("Name", self.txt_name)
        form.addRow("Folder", row)
        self.chk_watch = QCheckBox("Watch this folder and organize new files by itself")
        self.chk_new = QCheckBox("Leave files alone that are already there when watching starts")
        self.chk_subfolders = QCheckBox("Include subfolders")
        self.chk_notify = QCheckBox("Show a notification after an automatic run")
        for box in (self.chk_watch, self.chk_new, self.chk_subfolders, self.chk_notify):
            form.addRow("", box)
        self.cmb_interval = combo(INTERVALS, "Also check")
        self.cmb_interval.setToolTip("Rules about age, such as \"older than 30 days\", need a regular check.")
        form.addRow("Also check", self.cmb_interval)
        self.cmb_unmatched = combo(UNMATCHED_MODES, "Files that no rule matches")
        form.addRow("Files no rule matches", self.cmb_unmatched)
        self.txt_skip = QPlainTextEdit()
        self.txt_skip.setAccessibleName("Files to skip")
        self.txt_skip.setPlaceholderText("One pattern per line, for example:\n*.log\nProjects/")
        self.txt_skip.setMaximumHeight(90)
        self.txt_skip.setStyleSheet(
            f"QPlainTextEdit {{ background: {self._theme['header_bg']}; border: 1px solid {self._theme['border']}; "
            "border-radius: 12px; padding: 6px 10px; }")
        form.addRow("Never touch", self.txt_skip)
        column.addLayout(form)
        for signal in (self.txt_name.textChanged, self.txt_folder.textChanged, self.chk_watch.toggled,
                       self.chk_new.toggled, self.chk_subfolders.toggled, self.chk_notify.toggled,
                       self.cmb_interval.currentIndexChanged, self.cmb_unmatched.currentIndexChanged,
                       self.txt_skip.textChanged):
            signal.connect(self._settings_edited)

        row = QHBoxLayout()
        self.lbl_layout = QLabel("")
        self.lbl_layout.setWordWrap(True)
        row.addWidget(self.lbl_layout, 1)
        row.addWidget(small_button("Save layout", "Remember where every file is now", self.save_layout))
        self.btn_restore = small_button("Put files back", "Move files back to the saved layout", self.restore_layout)
        row.addWidget(self.btn_restore)
        column.addLayout(row)
        column.addStretch(1)
        self.chk_startup = QCheckBox("Start UniFile in the tray when I sign in to Windows")
        self.chk_startup.setVisible(self._startup is not None)
        if self._startup is not None:
            self.chk_startup.setChecked(self._startup.is_startup_installed())
            self.chk_startup.toggled.connect(self.set_startup)
        column.addWidget(self.chk_startup)
        return page

    def _build_tags(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        text = QLabel("Make a tag from part of a file name. Find is a regular expression, and \\1 is whatever its first "
                      "group matched. For example, find ^(.*?) Season to turn \"Cosmos Season 1\" into Cosmos. "
                      "Your tags work in every folder.")
        text.setWordWrap(True)
        text.setStyleSheet(f"color: {self._theme['muted']};")
        column.addWidget(text)
        self.tbl_tags = _table(["Tag", "Look in", "Find", "Result", "Example"], (1, 2, 3, 4))
        self.tbl_tags.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
        self.tbl_tags.setAccessibleName("Your tags")
        self.tbl_tags.itemChanged.connect(self._tag_edited)
        column.addWidget(self.tbl_tags, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Try it on"))
        self.txt_sample = QLineEdit("Cosmos Season 01 Episode 03.mkv")
        self.txt_sample.setAccessibleName("Example file name")
        self.txt_sample.textChanged.connect(self._show_tag_examples)
        row.addWidget(self.txt_sample, 1)
        row.addWidget(small_button("Add tag", "Add a tag", self.add_tag))
        row.addWidget(small_button("Remove", "Remove the selected tag", self.remove_tag))
        column.addLayout(row)
        self.lbl_tags = QLabel("")
        self.lbl_tags.setWordWrap(True)
        self.lbl_tags.setStyleSheet(f"color: {self._theme['danger_fg']};")
        column.addWidget(self.lbl_tags)
        return page

    # Shared helpers -----------------------------------------------------------
    def say(self, text: str) -> None:
        self.lbl_status.setText(text)

    def _start(self, name: str, work: Callable[[Callable[[], bool]], Any], done: Callable[[Any], None]) -> None:
        """Run *work* in the background. A newer request with the same name replaces an older one."""
        number = self._latest[name] = self._latest.get(name, 0) + 1
        task = _Task(name, number, work, done, self)
        # Bound methods, so Qt drops a late answer once this window is gone.
        task.finished_with.connect(self._task_answered)
        task.finished.connect(self._drop_finished_tasks)
        for older in self._tasks:
            if older.name == name:
                older.requestInterruption()
        self._tasks.add(task)
        task.start()

    def _task_answered(self, task: _Task, result: Any, error: str) -> None:
        if self._latest.get(task.name) != task.number:
            return
        if error:
            self.say(f"That didn't work: {error}")
        else:
            task.done(result)

    def _drop_finished_tasks(self) -> None:
        for task in [task for task in self._tasks if task.isFinished()]:
            self._tasks.discard(task)
            task.deleteLater()

    def wait(self) -> None:
        for task in list(self._tasks):
            task.requestInterruption()
            task.wait(30_000)

    @property
    def current(self) -> dict[str, Any] | None:
        row = self.lst_sets.currentRow()
        return self.draft["sets"][row] if 0 <= row < len(self.draft["sets"]) else None

    @property
    def current_rule(self) -> dict[str, Any] | None:
        ruleset, row = self.current, self.lst_rules.currentRow()
        return ruleset["rules"][row] if ruleset and 0 <= row < len(ruleset["rules"]) else None

    @property
    def dirty(self) -> bool:
        return normalize_document(self.draft) != normalize_document(self._base)

    def _changed(self) -> None:
        """Update everything that depends on the draft."""
        self.btn_save.setEnabled(self.dirty)
        self.btn_discard.setEnabled(self.dirty)
        self.setWindowTitle("Folder Rules (not saved)" if self.dirty else "Folder Rules")
        self._plan = None
        self.btn_apply.setEnabled(False)
        ruleset = self.current
        for index in (0, 1, 3):
            self.tabs.setTabEnabled(index, ruleset is not None)
        for button in (self.btn_copy_set, self.btn_drop_set):
            button.setEnabled(ruleset is not None)
        self.editor.setVisible(self.current_rule is not None)
        if ruleset is None:
            self.say("Add a folder to get started. Nothing moves until you say so.")
        self._show_statuses()
        if self.tabs.currentIndex() == 1:
            self.refresh_preview()
        self._test_timer.start()

    def _show_statuses(self) -> None:
        statuses = self._statuses()
        self._loading = True
        for row, ruleset in enumerate(self.draft["sets"]):
            item = self.lst_sets.item(row)
            if item is None:
                continue
            active = {**ruleset, "rules": [rule for rule in ruleset["rules"] if rule["enabled"]]}
            problems = set_problems(active, self.draft["tags"])
            state = "Needs a look" if problems else statuses.get(ruleset["id"], "") or (
                "Watching once saved" if ruleset["watch"] else "Runs when you ask")
            if not ruleset["enabled"]:
                state = "Off"
            elif ruleset["watch"] and self.draft["paused"]:
                state = "Paused"
            item.setText(f"{ruleset['name']}\n{state}")
            item.setToolTip(ruleset["folder"] + ("\n" + problems[0].message if problems else ""))
            item.setCheckState(Qt.CheckState.Checked if ruleset["enabled"] else Qt.CheckState.Unchecked)
        self._loading = False

    @staticmethod
    def _fill(widget: QListWidget, count: int, row: int) -> None:
        widget.blockSignals(True)
        widget.clear()
        for _ in range(count):
            item = QListWidgetItem()
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            widget.addItem(item)
        widget.setCurrentRow(min(row, count - 1))
        widget.blockSignals(False)

    # Folders ------------------------------------------------------------------
    def _fill_folders(self, row: int = 0) -> None:
        self._fill(self.lst_sets, len(self.draft["sets"]), row)
        self._show_statuses()
        self._show_tags()
        self._set_selected()

    def _set_selected(self, _row: int = 0) -> None:
        ruleset = self.current
        self._fill_rules()
        self._loading = True
        if ruleset:
            self.txt_name.setText(ruleset["name"])
            self.txt_folder.setText(ruleset["folder"])
            self.chk_watch.setChecked(ruleset["watch"])
            self.chk_new.setChecked(ruleset["new_only"])
            self.chk_subfolders.setChecked(ruleset["subfolders"])
            self.chk_notify.setChecked(ruleset["notify"])
            choose(self.cmb_interval, ruleset["interval"])
            choose(self.cmb_unmatched, ruleset["unmatched"])
            self.txt_skip.setPlainText("\n".join(ruleset["skip"]))
        self._loading = False
        self._show_layout()
        self._changed()

    def _set_toggled(self, item: QListWidgetItem) -> None:
        if not self._loading:
            self.draft["sets"][self.lst_sets.row(item)]["enabled"] = item.checkState() == Qt.CheckState.Checked
            self._changed()

    def add_folder(self, folder: str = "") -> None:
        folder = folder or QFileDialog.getExistingDirectory(self, "Choose a folder to organize")
        if not folder:
            return
        problem = folder_problem(os.path.normpath(folder))
        if problem:
            self.say(problem)
            return
        self.draft["sets"].append(new_set(folder))
        self._fill_folders(len(self.draft["sets"]) - 1)
        self.tabs.setCurrentIndex(0)
        self.say("Add a rule, or pick some starter rules to begin with.")

    def duplicate_folder(self) -> None:
        clone = with_new_ids(self.current)
        clone.update(name=f"{clone['name']} copy", watch=False)
        self.draft["sets"].append(clone)
        self._fill_folders(len(self.draft["sets"]) - 1)

    def remove_folder(self) -> None:
        row = self.lst_sets.currentRow()
        removed = self.draft["sets"].pop(row)
        self._fill_folders(max(0, row - 1))
        self.say(f"The rules for {removed['name']} are gone once you save. Its files stay where they are.")

    def import_file(self, path: str = "") -> None:
        path = path or QFileDialog.getOpenFileName(self, "Import folder rules", "", "Folder rules (*.json)")[0]
        if not path:
            return
        try:
            sets, tags, notes = import_sets(path)
        except ValueError as exc:
            self.say(str(exc))
            return
        known = {tag["name"] for tag in self.draft["tags"]}
        self.draft["sets"] += sets
        self.draft["tags"] += [tag for tag in tags if tag["name"] not in known]
        self._fill_folders(len(self.draft["sets"]) - 1)
        self.say(" ".join([f"{count(len(sets), 'folder')} imported with watching switched off.", *notes]))

    def export_file(self, path: str = "") -> None:
        path = path or QFileDialog.getSaveFileName(self, "Export folder rules", "folder-rules.json",
                                                   "Folder rules (*.json)")[0]
        if path:
            done = export_sets(path, self.draft["sets"], self.draft["tags"])
            self.say(f"Saved to {path}" if done else "The file couldn't be written.")

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder to organize", self.txt_folder.text())
        if folder:
            self.txt_folder.setText(os.path.normpath(folder))

    def _settings_edited(self) -> None:
        ruleset = self.current
        if self._loading or ruleset is None:
            return
        folder = self.txt_folder.text().strip()
        ruleset.update(
            name=self.txt_name.text(), folder=os.path.normpath(folder) if folder else "",
            watch=self.chk_watch.isChecked(), new_only=self.chk_new.isChecked(),
            subfolders=self.chk_subfolders.isChecked(), notify=self.chk_notify.isChecked(),
            interval=self.cmb_interval.currentData(), unmatched=self.cmb_unmatched.currentData(),
            skip=[line.strip() for line in self.txt_skip.toPlainText().splitlines() if line.strip()])
        self._changed()
        problem = folder_problem(ruleset["folder"])
        self.say(problem or ("Watching starts when you save." if ruleset["watch"] else ""))

    # Rules --------------------------------------------------------------------
    def _fill_rules(self, row: int = 0) -> None:
        rules = self.current["rules"] if self.current else []
        self._fill(self.lst_rules, len(rules), row)
        self._show_rules()
        self._rule_selected()

    def _show_rules(self) -> None:
        self._loading = True
        for row, rule in enumerate(self.current["rules"] if self.current else []):
            item = self.lst_rules.item(row)
            bad = rule["enabled"] and rule_problems(rule, self.draft["tags"])
            item.setText(f"{row + 1}. {rule['name'] or 'Unnamed rule'}" + ("  (needs a look)" if bad else ""))
            item.setToolTip("\n".join(problem.message for problem in bad) if bad else "")
            item.setCheckState(Qt.CheckState.Checked if rule["enabled"] else Qt.CheckState.Unchecked)
        self._loading = False

    def _rule_selected(self, _row: int = 0) -> None:
        rule = self.current_rule
        self.editor.setVisible(rule is not None)
        if rule:
            self.editor.load(rule, [tag["name"] for tag in self.draft["tags"]])
            self.editor.show_problems([p.message for p in rule_problems(rule, self.draft["tags"])])
        self._test_timer.start()

    def _rule_toggled(self, item: QListWidgetItem) -> None:
        if not self._loading:
            self.current["rules"][self.lst_rules.row(item)]["enabled"] = item.checkState() == Qt.CheckState.Checked
            self._show_rules()
            self._changed()

    def _rule_edited(self) -> None:
        rule = self.current_rule
        if rule is None:
            return
        rule.update(self.editor.data())
        self.editor.show_problems([p.message for p in rule_problems(rule, self.draft["tags"])])
        self._show_rules()
        self._changed()

    def _insert_rules(self, rules: list[dict[str, Any]], row: int) -> None:
        self.current["rules"][row:row] = rules
        self._fill_rules(row)
        self._changed()

    def add_rule(self) -> None:
        self._insert_rules([new_rule()], len(self.current["rules"]))
        self.editor.name.setFocus()
        self.editor.name.selectAll()

    def add_pack(self, name: str) -> None:
        self._insert_rules(pack_rules(name), len(self.current["rules"]))
        self.say(f"{name} added. {PACKS[name][0]}")

    def duplicate_rule(self) -> None:
        if self.current_rule:
            clone = with_new_ids(self.current_rule)
            clone["name"] += " copy"
            self._insert_rules([clone], self.lst_rules.currentRow() + 1)

    def move_rule(self, step: int) -> None:
        rules, row = self.current["rules"], self.lst_rules.currentRow()
        if self.current_rule and 0 <= row + step < len(rules):
            rules.insert(row + step, rules.pop(row))
            self._fill_rules(row + step)
            self._changed()

    def remove_rule(self) -> None:
        if self.current_rule:
            row = self.lst_rules.currentRow()
            removed = self.current["rules"].pop(row)
            self._fill_rules(max(0, row - 1))
            self._changed()
            self.say(f"{removed['name']} removed. Discard changes brings it back.")

    def _run_test(self) -> None:
        """List the files the selected rule would match right now."""
        ruleset, rule = self.current, self.current_rule
        self._latest["test"] = self._latest.get("test", 0) + 1  # drop an answer about another rule
        self.lst_test.clear()
        if rule is None:
            self.lbl_test.setText("Add a rule to see which files it matches." if ruleset else "")
            return
        if rule_problems(rule, self.draft["tags"]) or tag_problems(self.draft["tags"]):
            self.lbl_test.setText("Finish the rule to see which files it matches.")
            return
        if folder_problem(ruleset["folder"]):
            self.lbl_test.setText(folder_problem(ruleset["folder"]))
            return
        alone = copy.deepcopy({**ruleset, "unmatched": "leave", "rules": [{**rule, "enabled": True}]})
        document = copy.deepcopy(self.draft)
        self.lbl_test.setText("Checking the folder...")

        def work(cancelled: Callable[[], bool]) -> tuple[int, list[tuple[str, bool, str]]]:
            plan = self.service.preview(alone, document, redo=True, cancel=cancelled)
            hits = [item for item in plan.files if item.rules or item.status in ("blocked", "busy")]
            misses = [item for item in plan.files if not (item.rules or item.status in ("blocked", "busy"))]
            rows = []
            for item in (hits + misses)[:TEST_LIMIT]:
                if cancelled():
                    break
                name = os.path.relpath(item.path, ruleset["folder"])
                result = "; ".join(describe_step(step, ruleset["folder"]) for step in item.steps) or item.message
                try:
                    answers = explain(alone["rules"][0], FileFacts(item.path, ruleset["folder"]), datetime.now())
                except OSError:
                    answers = []
                rows.append((f"{name}\n    {result}" if item in hits else name, item in hits,
                             "\n".join(f"{'Yes' if answer else 'No'}: {text}" for text, answer in answers)))
            return len(hits), len(plan.files), rows

        self._start("test", work, self._show_test)

    def _show_test(self, result: tuple[int, int, list[tuple[str, bool, str]]]) -> None:
        hits, total, rows = result
        self.lbl_test.setText(f"Matches {hits} of {total} files in the folder" if total else "The folder has no files.")
        self.lst_test.clear()
        for text, hit, tip in rows:
            item = QListWidgetItem(("✓ " if hit else "    ") + text)
            item.setToolTip(tip)
            if not hit:
                item.setForeground(self.palette().placeholderText())
            self.lst_test.addItem(item)

    # Preview ------------------------------------------------------------------
    def _tab_changed(self, index: int) -> None:
        if index == 1:
            self.refresh_preview()
        elif index == 2:
            self.refresh_activity()
        elif index == 3:
            self._show_layout()

    def refresh_preview(self) -> None:
        ruleset = self.current
        self._plan = None
        self.btn_apply.setEnabled(False)
        self.tbl_preview.setRowCount(0)
        if ruleset is None:
            return
        self.lbl_preview.setText("Checking the folder...")
        chosen, document, redo = copy.deepcopy(ruleset), copy.deepcopy(self.draft), self.chk_redo.isChecked()
        self._start("preview", lambda cancelled: self.service.preview(chosen, document, redo=redo, cancel=cancelled),
                    self._plan_ready)

    def _plan_ready(self, plan: Any) -> None:
        self._plan = plan
        self._show_plan()

    def _show_plan(self) -> None:
        plan = self._plan
        if plan is None:
            return
        self.tbl_preview.setRowCount(0)
        shown = [item for item in plan.files
                 if self.chk_all.isChecked() or item.status in ("ready", "blocked", "busy")]
        self.tbl_preview.setRowCount(len(shown))
        root = plan.ruleset["folder"]
        for row, item in enumerate(shown):
            check = QTableWidgetItem()
            check.setData(_PATH, item.path)
            check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            if item.status == "ready":
                check.setFlags(check.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                check.setCheckState(Qt.CheckState.Checked)
            self.tbl_preview.setItem(row, 0, check)
            text = "\n".join(describe_step(step, root) for step in item.steps) or item.message
            full = "\n".join(describe_step(step) for step in item.steps) or item.message
            for column, (value, tip) in enumerate((
                    (os.path.relpath(item.path, root), item.path), (text, full), (", ".join(item.rules),) * 2,
                    (_STATUS[item.status],) * 2), 1):
                cell = QTableWidgetItem(value)
                cell.setToolTip(tip)
                self.tbl_preview.setItem(row, column, cell)
        self.tbl_preview.resizeRowsToContents()
        ready = len(plan.ready)
        self.btn_apply.setEnabled(ready > 0)
        if plan.problems:
            self.lbl_preview.setText("This folder won't run yet. " + plan.problems[0].message)
        else:
            waiting = sum(item.status in ("blocked", "busy") for item in plan.files)
            self.lbl_preview.setText(f"{ready} of {len(plan.files)} files would change."
                                     + (f" {waiting} can't be handled as the rule asks." if waiting else ""))

    def _check_all(self, on: bool) -> None:
        for row in range(self.tbl_preview.rowCount()):
            item = self.tbl_preview.item(row, 0)
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def apply_preview(self) -> None:
        """Do exactly what the preview shows for the ticked files."""
        plan = self._plan
        if plan is None:
            return
        chosen = {self.tbl_preview.item(row, 0).data(_PATH) for row in range(self.tbl_preview.rowCount())
                  if self.tbl_preview.item(row, 0).checkState() == Qt.CheckState.Checked}
        if not chosen:
            self.say("Tick at least one file first.")
            return
        self._plan = None
        self.btn_apply.setEnabled(False)
        self.lbl_preview.setText("Organizing...")
        self._start("apply", lambda _cancelled: self.service.apply(plan, only=chosen), self._applied)

    def _applied(self, result: Any) -> None:
        text = result.summary()
        if result.failed:
            text += f" {os.path.basename(result.failed[0][0])}: {result.failed[0][1]}"
        if result.done:
            text += " You can undo this under Activity."
        self.say(text + (f" Messages: {'; '.join(result.notices[:3])}" if result.notices else ""))
        self.refresh_preview()
        self._test_timer.start()

    # Activity -----------------------------------------------------------------
    def refresh_activity(self) -> None:
        search = self.txt_search.text()
        self._start("activity", lambda _cancelled: self.service.activity.steps(search=search), self._show_activity)

    def _show_activity(self, rows: list[dict[str, Any]]) -> None:
        self.tbl_activity.setRowCount(len(rows))
        for index, row in enumerate(rows):
            result = {"done": "Done", "undone": "Undone", "started": "Interrupted"}.get(row["status"], "Failed")
            values = (time.strftime("%b %d, %I:%M %p", time.localtime(row["at"])),
                      _ACTION_NAMES.get(row["op"], row["op"]), row["src"], row["dst"], row["rule"],
                      f"{result}. {row['message']}" if row["message"] else result)
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                self.tbl_activity.setItem(index, column, cell)
            self.tbl_activity.item(index, 0).setData(_PATH, (row["run_id"], row["origin"]))

    def _undo(self, work: Callable[[], list[Any]]) -> None:
        def done(results: list[Any]) -> None:
            restored = sum(result.restored for result in results)
            problems = [text for result in results for text in result.problems]
            self.say("There's nothing to undo." if not restored and not problems else " ".join(
                [f"{count(restored, 'change')} undone.", *problems[:2]]))
            self.refresh_activity()
            self._test_timer.start()
        self._start("undo", lambda _cancelled: work(), done)

    def undo_last(self) -> None:
        self._undo(lambda: [self.service.undo()])

    def undo_selected(self) -> None:
        runs: dict[int, set[str]] = {}
        for index in self.tbl_activity.selectionModel().selectedRows():
            run_id, origin = self.tbl_activity.item(index.row(), 0).data(_PATH)
            runs.setdefault(run_id, set()).add(origin)
        if runs:
            self._undo(lambda: [self.service.undo(run_id, runs[run_id]) for run_id in sorted(runs, reverse=True)])
        else:
            self.say("Select one or more lines first.")

    def export_activity(self, path: str = "") -> None:
        path = path or QFileDialog.getSaveFileName(self, "Export activity", "folder-rules-activity.csv", "CSV (*.csv)")[0]
        if path:
            search = self.txt_search.text()
            self._start("export", lambda _cancelled: self.service.activity.export_csv(path, search),
                        lambda lines: self.say(f"{count(lines, 'line')} saved to {path}"))

    def clear_activity(self) -> None:
        self.service.activity.clear()
        self.refresh_activity()
        self.say("The log is empty. Files that were already sorted won't be sorted again.")

    # Layouts, startup and tags ------------------------------------------------
    def _show_layout(self) -> None:
        layouts = self.service.activity.layouts(self.current["id"]) if self.current else []
        self.btn_restore.setEnabled(bool(layouts))
        self.lbl_layout.setText(
            f"Layout saved {time.strftime('%B %d, %I:%M %p', time.localtime(layouts[0]['at']))} "
            f"with {count(len(layouts[0]['files']), 'file')}." if layouts
            else "Save the folder's layout before a big change, and you can put every file back later.")

    def save_layout(self) -> None:
        ruleset = copy.deepcopy(self.current)

        def done(files: int) -> None:
            self._show_layout()
            self.say(f"Layout saved with {count(files, 'file')}.")
        self._start("layout", lambda _cancelled: self.service.save_layout(ruleset), done)

    def restore_layout(self) -> None:
        ruleset = copy.deepcopy(self.current)
        layout = self.service.activity.layouts(ruleset["id"])[0]

        def done(result: Any) -> None:
            self.say(" ".join([f"{count(result.restored, 'file')} put back.", *result.problems[:2]]))
            self._test_timer.start()
        self._start("layout", lambda _cancelled: self.service.restore_layout(ruleset, layout), done)

    def set_startup(self, on: bool) -> None:
        """Add or remove the shortcut in the Startup folder. Windows takes a second to make one."""
        change = self._startup.install_startup if on else self._startup.uninstall_startup

        def done(worked: bool) -> None:
            self.say("Windows didn't accept that change." if not worked else
                     "UniFile will start in the tray when you sign in." if on else
                     "UniFile won't start by itself any more.")
            self.chk_startup.blockSignals(True)
            self.chk_startup.setChecked(self._startup.is_startup_installed())
            self.chk_startup.blockSignals(False)
        self._start("startup", lambda _cancelled: change(), done)

    def _show_tags(self) -> None:
        self._loading = True
        self.tbl_tags.setRowCount(len(self.draft["tags"]))
        for row, tag in enumerate(self.draft["tags"]):
            for column, key in enumerate(_TAG_FIELDS):
                self.tbl_tags.setItem(row, column, QTableWidgetItem(tag.get(key, "")))
        self._loading = False
        self._show_tag_examples()

    def _show_tag_examples(self) -> None:
        self._loading = True
        names = [tag["name"] for tag in self.draft["tags"]]
        facts = FileFacts(self.txt_sample.text() or "example.txt", "", os.stat_result([0] * 10))
        problems = []
        for row, tag in enumerate(self.draft["tags"]):
            problem = validate_tag(tag, names)
            problems += [problem] if problem else []
            value = "" if problem else Expander([tag], lambda _facts: "")._custom(tag, facts)
            cell = QTableWidgetItem("Needs a look" if problem else value or "(nothing found)")
            cell.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.tbl_tags.setItem(row, len(_TAG_FIELDS), cell)
        self.lbl_tags.setText("\n".join(problems))
        self._loading = False

    def _tag_edited(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() >= len(_TAG_FIELDS):
            return
        self.draft["tags"][item.row()][_TAG_FIELDS[item.column()]] = item.text().strip() if item.column() < 2 \
            else item.text()
        self._show_tag_examples()
        self._show_rules()
        self._changed()

    def add_tag(self) -> None:
        used = {tag["name"] for tag in self.draft["tags"]}
        name = next(f"tag{number}" for number in range(1, 1000) if f"tag{number}" not in used)
        self.draft["tags"].append({"name": name, "source": "{name}", "find": r"^(\S+)", "replace": r"\1"})
        self._show_tags()
        self._changed()

    def remove_tag(self) -> None:
        row = self.tbl_tags.currentRow()
        if 0 <= row < len(self.draft["tags"]):
            self.draft["tags"].pop(row)
            self._show_tags()
            self._show_rules()
            self._changed()

    # Saving -------------------------------------------------------------------
    def _stored(self) -> dict[str, Any] | None:
        """Return the rules on disk, or None after saying that they can't be read."""
        try:
            return self.service.document()
        except OSError as exc:
            self.say(f"The rules file can't be read right now: {exc}")
            return None

    def save(self) -> bool:
        stored = self._stored()
        if stored is None:
            return False
        ours = {item["id"] for item in self._base["sets"]} | {item["id"] for item in self.draft["sets"]}
        added = [item for item in stored["sets"] if item["id"] not in ours]
        self.draft["sets"] += added  # something else, such as the command line, added these meanwhile
        if not self.service.store.save(self.draft):
            self.say("The rules couldn't be saved. Check that the disk isn't full or read-only.")
            return False
        self._base = normalize_document(self.draft)
        self.draft = copy.deepcopy(self._base)
        self._forget_draft()
        row, rule_row = self.lst_sets.currentRow(), self.lst_rules.currentRow()
        self._fill_folders(max(0, row))
        if rule_row >= 0:
            self.lst_rules.setCurrentRow(rule_row)
        broken = [item["name"] for item in self.draft["sets"] if item["enabled"] and set_problems(
            {**item, "rules": [rule for rule in item["rules"] if rule["enabled"]]}, self.draft["tags"])]
        self.say(f"Saved, but {broken[0]} won't run until its problems are fixed." if broken else "Saved.")
        self.saved.emit()
        return True

    def discard(self) -> None:
        self._base = self._stored() or self._base
        self.draft = copy.deepcopy(self._base)
        self._forget_draft()
        self._fill_folders(max(0, self.lst_sets.currentRow()))
        self.say("Changes discarded.")

    def _forget_draft(self) -> None:
        try:
            os.remove(self._draft_file)
        except FileNotFoundError:
            pass
        except OSError as exc:
            self.say(f"The old draft couldn't be removed: {exc}")

    def set_paused(self, paused: bool) -> None:
        """Pause or resume watching straight away, without saving the other edits."""
        document = self._stored()
        if document is None:
            return
        document["paused"] = paused
        if self.service.store.save(document):
            self._base["paused"] = self.draft["paused"] = paused
            self._changed()
            self.say("Watching is paused for every folder." if paused else "Watching is on again.")
            self.saved.emit()

    def keep_draft(self) -> None:
        """Store unsaved edits so that closing the window never loses them."""
        if self.dirty:
            save_json_safe(self._draft_file, self.draft)
        else:
            self._forget_draft()

    def on_watch_event(self, kind: str, _payload: Any) -> None:
        self._show_statuses()
        if kind == "run":
            if self.tabs.currentIndex() == 2:
                self.refresh_activity()
            self._test_timer.start()

    def showEvent(self, event) -> None:
        if not self.dirty and self._stored() not in (None, self._base):
            self.discard()
            self.say("")
        super().showEvent(event)

    def done(self, code: int) -> None:
        self.keep_draft()
        super().done(code)

    def closeEvent(self, event) -> None:
        self.keep_draft()
        super().closeEvent(event)
