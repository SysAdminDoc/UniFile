"""Convert Photos to JPG: pick a folder, untick what should stay, convert the rest."""
from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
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
from unifile.convert_photos import convert_photo, find_photos
from unifile.dialogs.common import build_dialog_header
from unifile.fileops import StepError
from unifile.journal import Journal
from unifile.plain_text import QLabel, plain
from unifile.walker import Skipped
from unifile.workers import format_size

_PATH = Qt.ItemDataRole.UserRole


class _FindWorker(QThread):
    found = pyqtSignal(list, str, str)  # (path, size), what was left alone, why the folder can't be read

    def __init__(self, folder, deep, parent=None):
        super().__init__(parent)
        self.folder, self.deep = folder, deep

    def run(self):
        photos = []
        skipped = Skipped()
        try:
            for path in find_photos(self.folder, self.deep, skipped):
                if self.isInterruptionRequested():
                    return
                try:
                    photos.append((path, os.path.getsize(path)))
                except OSError:
                    continue  # gone since the folder was read
        except OSError as exc:
            self.found.emit([], "", exc.strerror or str(exc))
            return
        self.found.emit(photos, skipped.summary(), "")


class _ConvertWorker(QThread):
    converted = pyqtSignal(str, str)  # the photo, its JPG
    refused = pyqtSignal(str, str)  # the photo, the reason

    def __init__(self, folder, paths, parent=None):
        super().__init__(parent)
        self.folder, self.paths = folder, paths

    def run(self):
        with Journal("convert-photos", self.folder) as journal:
            for path in self.paths:
                if self.isInterruptionRequested():
                    break
                try:
                    self.converted.emit(path, convert_photo(journal, path))
                except StepError as exc:
                    self.refused.emit(path, str(exc))


class ConvertPhotosDialog(QDialog):
    def __init__(self, folder="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Convert Photos to JPG")
        self.setMinimumSize(720, 520)
        self.setStyleSheet(get_active_stylesheet())
        self.changed = False  # whether there's something to undo
        self._worker = None
        self._rows = {}
        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(18, 18, 18, 18)
        root.addWidget(build_dialog_header(
            get_active_theme(), "Photos", "Convert Photos to JPG",
            "Makes a JPG from each HEIC and WebP photo and sends the original to the Recycle Bin. Animated and "
            "transparent pictures stay as they are. You can take it all back in Undo History."))

        row = QHBoxLayout()
        self.txt_folder = QLineEdit(folder)
        self.txt_folder.setPlaceholderText("Folder with photos")
        row.addWidget(self.txt_folder, 1)
        self.btn_browse = QPushButton("Browse")
        self.btn_browse.clicked.connect(self._browse)
        row.addWidget(self.btn_browse)
        self.chk_deep = QCheckBox("Include subfolders")
        self.chk_deep.setChecked(True)
        row.addWidget(self.chk_deep)
        self.btn_find = QPushButton("Find photos")
        self.btn_find.clicked.connect(self._find)
        row.addWidget(self.btn_find)
        root.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Photos to convert")
        self.tree.setHeaderLabels(["Photo", "Size", "Result"])
        self.tree.setRootIsDecorated(False)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tree.itemChanged.connect(lambda *_args: self._update_button())
        root.addWidget(self.tree, 1)

        self.progress = QProgressBar()
        self.progress.hide()
        root.addWidget(self.progress)
        self.lbl_status = QLabel("Choose a folder, then find its photos.")
        self.lbl_status.setWordWrap(True)
        root.addWidget(self.lbl_status)

        row = QHBoxLayout()
        row.addStretch()
        self.btn_convert = QPushButton("Convert")
        self.btn_convert.setProperty("class", "success")
        self.btn_convert.setEnabled(False)
        self.btn_convert.clicked.connect(self._convert)
        row.addWidget(self.btn_convert)
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.reject)
        row.addWidget(self.btn_close)
        root.addLayout(row)
        ensure_accessible_metadata(self, "Convert photos")

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a folder", self.txt_folder.text())
        if folder:
            self.txt_folder.setText(folder)

    def _start(self, worker, ended):
        self._worker = worker
        worker.finished.connect(ended)
        for widget in (self.txt_folder, self.btn_browse, self.chk_deep, self.btn_find):
            widget.setEnabled(False)
        self._update_button()
        self.progress.setRange(0, 0)
        self.progress.show()
        worker.start()

    def _end(self):
        worker, self._worker = self._worker, None
        worker.deleteLater()
        for widget in (self.txt_folder, self.btn_browse, self.chk_deep, self.btn_find):
            widget.setEnabled(True)
        self.progress.hide()
        self._update_button()

    def _find(self):
        folder = self.txt_folder.text().strip()
        if not os.path.isdir(folder):
            self.lbl_status.setText("That folder doesn't exist.")
            return
        self.tree.clear()
        self._rows = {}
        self.lbl_status.setText("Looking for photos...")
        worker = _FindWorker(folder, self.chk_deep.isChecked(), self)
        worker.found.connect(self._show)
        self._start(worker, self._end)

    def _show(self, photos, left_alone, problem):
        folder = self.txt_folder.text().strip()
        self.tree.blockSignals(True)
        for path, size in photos:
            row = QTreeWidgetItem([os.path.relpath(path, folder), format_size(size), ""])
            row.setData(0, _PATH, path)
            row.setToolTip(0, plain(path))
            row.setCheckState(0, Qt.CheckState.Checked)
            self.tree.addTopLevelItem(row)
            self._rows[path] = row
        self.tree.blockSignals(False)
        self.lbl_status.setText(f"{len(photos)} photo{'' if len(photos) == 1 else 's'} found." if photos
                                else "There are no HEIC or WebP photos in this folder.")
        if problem:
            self.lbl_status.setText(f"UniFile can't read this folder: {problem}")
        if left_alone:
            self.lbl_status.setText(f"{self.lbl_status.text()} Left alone: {left_alone}.")

    def _ticked(self):
        return [path for path, row in self._rows.items() if row.checkState(0) == Qt.CheckState.Checked]

    def _update_button(self):
        count = len(self._ticked())
        self.btn_convert.setText(f"Convert {count} photo{'' if count == 1 else 's'}" if count else "Convert")
        self.btn_convert.setEnabled(self._worker is None and count > 0)

    def _convert(self):
        paths = self._ticked()
        self._converted = self._refused = 0
        self.lbl_status.setText("Converting...")
        worker = _ConvertWorker(self.txt_folder.text().strip(), paths, self)
        worker.converted.connect(self._on_converted)
        worker.refused.connect(self._on_refused)
        self._start(worker, self._convert_ended)
        self.progress.setRange(0, len(paths))

    def _finish_row(self, path, text):
        row = self._rows.pop(path)
        row.setText(2, text)
        row.setToolTip(2, plain(text))
        row.setData(0, Qt.ItemDataRole.CheckStateRole, None)  # it's done, so there's nothing to tick
        self.progress.setValue(self._converted + self._refused)

    def _on_converted(self, path, jpg):
        self._converted += 1
        self.changed = True
        self._finish_row(path, os.path.basename(jpg))

    def _on_refused(self, path, reason):
        self._refused += 1
        self._finish_row(path, f"Left as it is: {reason}")

    def _convert_ended(self):
        self._end()
        text = f"{self._converted} photo{'' if self._converted == 1 else 's'} converted"
        if self._refused:
            text += f", {self._refused} left as {'it is' if self._refused == 1 else 'they are'}"
        self.lbl_status.setText(text + ".")

    def done(self, result):
        """Finish the photo that's being converted before closing."""
        if self._worker is not None:
            self._worker.requestInterruption()
            self._worker.wait()
        super().done(result)
