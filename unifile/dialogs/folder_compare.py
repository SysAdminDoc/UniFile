"""Compare with My Library: what a folder has that the library doesn't, going by what's in the files."""
from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from unifile.accessibility import ensure_accessible_metadata
from unifile.config import get_active_stylesheet, get_active_theme
from unifile.dialogs.folder_rule_editor import small_button
from unifile.duplicate_store import DuplicateStore
from unifile.duplicates import ScanCancelled
from unifile.folder_compare import DIFFERENT, IDENTICAL, MISSING, UNCHECKED, compare
from unifile.library_context import get_active_library_root
from unifile.plain_text import QLabel, plain
from unifile.workers import format_size

# How each part of the list is called, what its last column says before the library's file, and its color.
_PARTS = {MISSING: ("Missing from the library", "Same name only: ", "#f87171"),
          DIFFERENT: ("In the library, but different", "Different: ", "#fbbf24"),
          UNCHECKED: ("Couldn't be compared", "", "#94a3b8"),
          IDENTICAL: ("Already in the library", "", "#4ade80")}


class _CompareWorker(QThread):
    progress = pyqtSignal(str)
    stage = pyqtSignal(int, int)
    done = pyqtSignal(object, str)  # the comparison, or None and why there isn't one

    def __init__(self, folder, library, parent=None):
        super().__init__(parent)
        self.folder, self.library = folder, library

    def run(self):
        try:
            with DuplicateStore() as store:
                result = compare(self.folder, self.library, store=store, cancel=self.isInterruptionRequested,
                                 log_cb=self.progress.emit, progress_cb=self.stage.emit)
        except ScanCancelled:
            self.done.emit(None, "The comparison was stopped.")
        except (OSError, ValueError) as exc:
            self.done.emit(None, getattr(exc, "strerror", None) or str(exc))
        else:
            self.done.emit(result, "")


class FolderCompareDialog(QDialog):
    def __init__(self, folder="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Compare with My Library")
        self.setMinimumSize(860, 540)
        self.setStyleSheet(get_active_stylesheet())
        self.result_shown = None
        self._worker = None
        theme = get_active_theme()
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        title = QLabel("What's missing from my library?")
        title.setStyleSheet(f"color: {theme['fg_bright']}; font-size: 16px; font-weight: 700;")
        root.addWidget(title)
        hint = QLabel("Every file in the folder is looked up in the library by what's in it, so another name or place "
                      "doesn't matter. Nothing is changed.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme['muted']};")
        root.addWidget(hint)

        places = QGridLayout()
        self.txt_folder = self._place(places, 0, "Folder:", folder, "The folder to look through")
        self.txt_library = self._place(places, 1, "Library:", get_active_library_root() or "", "Where your files belong")
        root.addLayout(places)

        row = QHBoxLayout()
        self.btn_compare = QPushButton("Compare")
        self.btn_compare.setProperty("class", "success")
        self.btn_compare.setDefault(True)
        self.btn_compare.clicked.connect(self._start)
        row.addWidget(self.btn_compare)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setAutoDefault(False)
        self.btn_stop.setVisible(False)
        self.btn_stop.clicked.connect(self._stop)
        row.addWidget(self.btn_stop)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(18)
        self.progress.setVisible(False)
        row.addWidget(self.progress, 1)
        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet(f"color: {theme['muted']}; font-size: 11px;")
        row.addWidget(self.lbl_status, 2)
        root.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["In the folder", "Size", "In the library"])
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(False)
        for column, mode in enumerate((QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.Fixed,
                                       QHeaderView.ResizeMode.Stretch)):
            self.tree.header().setSectionResizeMode(column, mode)
        self.tree.setColumnWidth(1, 90)
        root.addWidget(self.tree, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.setAutoDefault(False)
        btn_close.clicked.connect(self.reject)
        row.addWidget(btn_close)
        root.addLayout(row)
        ensure_accessible_metadata(self, "Compare with my library")

    def _place(self, grid, row, text, value, name):
        field = QLineEdit(value)
        field.setAccessibleName(name)
        field.setPlaceholderText(f"{name}...")
        grid.addWidget(QLabel(text), row, 0)
        grid.addWidget(field, row, 1)
        grid.addWidget(small_button("Browse", f"{name}. Choose it from a list", lambda: self._browse(field)), row, 2)
        return field

    def _browse(self, field):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder", field.text())
        if folder:
            field.setText(os.path.normpath(folder))

    def _start(self):
        folder, library = self.txt_folder.text().strip(), self.txt_library.text().strip()
        for path, what in ((folder, "the folder"), (library, "the library")):
            if not os.path.isdir(path):
                self.lbl_status.setText(f"Choose {what} first." if not path else f"{path} isn't there.")
                return
        self.tree.clear()
        self.result_shown = None
        self._set_busy(True)
        self.lbl_status.setText("Listing files...")
        self._worker = _CompareWorker(folder, library, self)
        self._worker.progress.connect(self.lbl_status.setText)
        self._worker.stage.connect(self._show_stage)
        self._worker.done.connect(self._show)
        self._worker.start()

    def _set_busy(self, busy):
        self.btn_compare.setEnabled(not busy)
        self.btn_stop.setEnabled(True)
        self.btn_stop.setVisible(busy)
        self.progress.setVisible(busy)
        self.progress.setRange(0, 0)

    def _show_stage(self, number, total):
        self.progress.setRange(0, total)
        self.progress.setValue(number)

    def _stop(self):
        self.btn_stop.setEnabled(False)
        self._worker.requestInterruption()

    def _show(self, result, problem):
        self._set_busy(False)
        if result is None:
            self.lbl_status.setText(problem)
            return
        self.result_shown = result
        counts = {}
        for status, (label, before, color) in _PARTS.items():
            files = [entry for entry in result.files if entry.status == status]
            if not files:
                continue
            counts[status] = f"{len(files):,} {status}"
            part = QTreeWidgetItem([f"{label}: {len(files):,}", format_size(sum(entry.size for entry in files)), ""])
            part.setForeground(0, QColor(color))
            for entry in sorted(files, key=lambda entry: entry.path.casefold()):
                other = os.path.relpath(entry.other, result.library) if entry.other else ""
                text = f"{entry.why} {other}".strip() if entry.why else f"{before}{other}" if other else ""
                row = QTreeWidgetItem([os.path.relpath(entry.path, result.folder), format_size(entry.size), text])
                row.setToolTip(0, plain(entry.path))
                row.setToolTip(2, plain(" ".join(filter(None, (entry.why, entry.other)))))
                part.addChild(row)
            self.tree.addTopLevelItem(part)
            part.setExpanded(status != IDENTICAL)
        left = [f"{skipped.summary()} in the {where}" for skipped, where in (
            (result.skipped, "folder"), (result.library_skipped, "library")) if skipped.summary()]
        text = ("There are no files in the folder." if not counts
                else "Everything in the folder is already in the library." if counts.keys() == {IDENTICAL} and not left
                else f"{', '.join(counts.values())}.")
        self.lbl_status.setText(text + (f" Left alone: {', '.join(left)}." if left else ""))

    def stop(self):
        """End a running comparison before the window goes away."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.requestInterruption()
            self._worker.wait(5_000)

    def done(self, result):
        self.stop()
        super().done(result)
