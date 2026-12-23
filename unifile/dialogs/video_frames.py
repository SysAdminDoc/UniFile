"""Compare Frames: the same moments of similar videos under each other, to see which one can go."""
from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from unifile.accessibility import ensure_accessible_metadata
from unifile.cloud_storage import is_placeholder_file
from unifile.config import get_active_stylesheet, get_active_theme
from unifile.duplicate_store import DuplicateStore
from unifile.duplicates import ScanCancelled
from unifile.plain_text import QLabel, plain
from unifile.similar_videos import RATE, Finder, grab, video_of
from unifile.workers import format_size

_MOMENTS = 6
_WIDTH, _HEIGHT = 144, 104  # the space for one picture


def _clock(seconds: float) -> str:
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes // 60}:{minutes % 60:02}:{seconds:02}" if minutes >= 60 else f"{minutes}:{seconds:02}"


class _FramesWorker(QThread):
    about = pyqtSignal(int, str)             # which video, and what there is to say about it
    frame = pyqtSignal(int, int, str, QImage)  # which video, which moment, when that is in it, and the picture

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.paths = paths

    def _keep_going(self):
        if self.isInterruptionRequested():
            raise ScanCancelled

    def run(self):
        try:
            self._show()
        except ScanCancelled:
            pass

    def _show(self):
        finder = Finder()
        with DuplicateStore() as store:
            for number, path in enumerate(self.paths):
                video = None if is_placeholder_file(path) else video_of(path, store.fact, self._keep_going)
                if video:
                    finder.add(path, video, self._keep_going)
                else:
                    self.about.emit(number, "It can't be read right now.")
        if not finder.videos:
            return
        longest = max(finder.videos, key=lambda path: (len(finder.matches[path]), finder.videos[path].seconds))
        starts = {path: shift / RATE for path, (_alike, shift) in finder.matches[longest].items()} | {longest: 0.0}
        ends = {path: start + finder.videos[path].seconds for path, start in starts.items()}
        first, last = max(starts.values()), min(ends.values())
        if last - first < 1:  # they don't all share a part, so go through the whole of the longest
            first, last = 0.0, ends[longest]
        for number, path in enumerate(self.paths):
            if path in finder.videos:
                self.about.emit(number, self._describe(finder.videos[path], starts.get(path), ends[longest]))
        for moment in range(_MOMENTS):
            when = first + (moment + 0.5) * (last - first) / _MOMENTS
            for number, path in enumerate(self.paths):
                if path not in starts:
                    continue
                own = when - starts[path]
                inside = 0 <= own <= finder.videos[path].seconds
                self.frame.emit(number, moment, _clock(own) if inside else "",
                                self._picture(path, own) if inside else QImage())

    def _picture(self, path, when):
        picture = QImage()
        try:
            picture.loadFromData(grab(path, when, [
                "-frames:v", "1", "-vf", f"scale={2 * _WIDTH}:{2 * _HEIGHT}:force_original_aspect_ratio=decrease",
                "-f", "image2pipe", "-c:v", "bmp"], self._keep_going, 60))
        except TimeoutError:
            pass  # it says that there's no picture
        return picture

    @staticmethod
    def _describe(video, start, end):
        rate = f"{video.bitrate / 1000:.1f} Mbps" if video.bitrate >= 1000 else f"{video.bitrate} kbps"
        parts = [_clock(video.seconds), f"{video.width} x {video.height}", rate]
        if start is None:
            parts.append("doesn't match the longest one any more")
        elif start > 1 or end - start - video.seconds > 1:
            parts.append(f"{_clock(max(start, 0))} to {_clock(min(start + video.seconds, end))} of the longest one")
        return ", ".join(parts)


class VideoFramesDialog(QDialog):
    """Goes through *groups*. Each has a number and its rows in the list, and a tick here is a tick there."""

    def __init__(self, groups, current=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Compare Frames")
        self.setMinimumSize(1000, 520)
        self.resize(1000, min(650, self.screen().availableGeometry().height() - 60))
        self.setStyleSheet(get_active_stylesheet())
        self.groups, self.current = groups, current
        self._worker = None
        self._theme = get_active_theme()
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)
        row = QHBoxLayout()
        self.lbl_title = QLabel("")
        self.lbl_title.setStyleSheet(f"color: {self._theme['fg_bright']}; font-size: 16px; font-weight: 700;")
        row.addWidget(self.lbl_title, 1)
        self.btn_previous = QPushButton("Previous Group")
        self.btn_previous.setAutoDefault(False)
        self.btn_previous.clicked.connect(lambda: self._show_group(self.current - 1))
        row.addWidget(self.btn_previous)
        self.btn_next = QPushButton("Next Group")
        self.btn_next.setAutoDefault(False)
        self.btn_next.clicked.connect(lambda: self._show_group(self.current + 1))
        row.addWidget(self.btn_next)
        root.addLayout(row)
        hint = QLabel("Each column is the same moment in every copy. A tick here is the same as a tick in the list, "
                      "where you apply the action.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {self._theme['muted']};")
        root.addWidget(hint)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        root.addWidget(self.scroll, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.reject)
        row.addWidget(btn_close)
        root.addLayout(row)
        ensure_accessible_metadata(self, "Compare frames")
        self._show_group(current)

    def _show_group(self, index):
        self._end_worker()
        self.current = index
        number, rows = self.groups[index]
        self.lbl_title.setText(f"Group {number}: {len(rows)} videos")
        self.btn_previous.setEnabled(index > 0)
        self.btn_next.setEnabled(index < len(self.groups) - 1)
        page = QWidget()
        grid = QGridLayout(page)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        grid.setRowStretch(3 * len(rows), 1)
        grid.setColumnStretch(_MOMENTS, 1)
        self._about, self._frames, self.boxes = [], {}, []
        for place, (row, path, info) in enumerate(rows):
            grid.addWidget(self._name(row, path, info), 3 * place, 0, 1, _MOMENTS + 1)
            about = QLabel("Looking at it...")
            about.setStyleSheet(f"color: {self._theme['muted']}; padding-left: 26px;")
            grid.addWidget(about, 3 * place + 1, 0, 1, _MOMENTS + 1)
            self._about.append((about, f", {format_size(info.stamp[0])}" if info.stamp else ""))
            for moment in range(_MOMENTS):
                frame = QLabel()
                frame.setFixedSize(_WIDTH, _HEIGHT)
                frame.setAlignment(Qt.AlignmentFlag.AlignCenter)
                frame.setWordWrap(True)
                frame.setStyleSheet(f"color: {self._theme['muted']}; background: {self._theme['bg_alt']};")
                grid.addWidget(frame, 3 * place + 2, moment)
                self._frames[place, moment] = frame
        self.scroll.setWidget(page)
        ensure_accessible_metadata(page, "Compare frames")
        self._worker = _FramesWorker([path for _row, path, _info in rows], self)
        self._worker.about.connect(self._show_about)
        self._worker.frame.connect(self._show_frame)
        self._worker.start()

    def _name(self, row, path, info):
        """Return the tick box of a video, or only its name when it always stays."""
        role = "" if not info.is_original else "   (Keep Rules picked this one to keep)"
        name = QLabel(f"{os.path.basename(path)}{role}") if info.stays else QCheckBox(
            f"{os.path.basename(path)}{role}".replace("&", "&&"))
        name.setToolTip(plain(path))
        name.setStyleSheet(f"color: {self._theme['fg_bright']}; font-weight: 600;")
        if not info.stays:
            name.setChecked(row.checkState(0) == Qt.CheckState.Checked)
            name.toggled.connect(lambda on: row.setCheckState(
                0, Qt.CheckState.Checked if on else Qt.CheckState.Unchecked))
            self.boxes.append(name)
        return name

    def _show_about(self, place, text):
        if self.sender() is self._worker:
            label, size = self._about[place]
            label.setText(text + size)

    def _show_frame(self, place, moment, when, picture):
        if self.sender() is not self._worker:
            return
        label = self._frames[place, moment]
        if picture.isNull():
            label.setText("No picture" if when else "Not in this one")
            return
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap.fromImage(picture.scaled(
            round(_WIDTH * ratio), round(_HEIGHT * ratio), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        pixmap.setDevicePixelRatio(ratio)
        label.setPixmap(pixmap)
        label.setToolTip(when)
        label.setAccessibleName(f"Picture at {when}")

    def _end_worker(self):
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.requestInterruption()
            worker.finished.connect(worker.deleteLater)

    def done(self, result):
        self._end_worker()
        for worker in self.findChildren(QThread):
            worker.wait(10_000)
        super().done(result)
