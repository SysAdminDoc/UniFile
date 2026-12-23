"""UniFile — Duplicate finder dialogs and panels."""
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from functools import partial

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from unifile import fileops, keep_rules
from unifile.accessibility import ensure_accessible_metadata
from unifile.cloud_storage import is_placeholder_file
from unifile.config import get_active_stylesheet, get_active_theme, is_protected
from unifile.duplicates import DupInfo, mark_folders, outer_folder
from unifile.fileops import StepError
from unifile.folder_compare import contents
from unifile.journal import Journal
from unifile.plain_text import QLabel, QMessageBox, plain
from unifile.thumbnail_cache import load_thumbnail_pixmap
from unifile.walker import Skipped, Walk
from unifile.workers import format_size

_RECYCLE, _DELETE, _LINK, _MOVE = range(4)  # the order of the entries in the Action box
_PARTWAY = "It was stopped partway, so only part of it is done."


def _when(taken: float) -> str:
    return datetime.fromtimestamp(taken).strftime("%b %d, %I:%M %p").replace(" 0", " ")


def _file_size(info) -> int:
    return info.stamp[0] if info.stamp else 0


def _is_spare(info) -> bool:
    """Return whether this copy can go and that frees space. Hard links already share theirs."""
    return not (info.is_original or info.linked_to or info.stays or info.changed)


def _new_duplicate_tree() -> QTreeWidget:
    tree = QTreeWidget()
    tree.setHeaderLabels(["", "File", "Size", "Modified", "Match Type"])
    tree.setTextElideMode(Qt.TextElideMode.ElideMiddle)  # keeps the file name in sight
    tree.setColumnWidth(0, 72)  # wide enough for the tick boxes, which are two levels in
    tree.setColumnWidth(1, 470)
    tree.setColumnWidth(2, 80)
    tree.setColumnWidth(3, 140)
    tree.setColumnWidth(4, 140)
    tree.setAlternatingRowColors(True)
    tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    tree.setRootIsDecorated(True)
    return tree


def _title_group(header: QTreeWidgetItem, members: list) -> None:
    first = members[0][1]
    what = f"{len(members)} files" if first.kind != "Folder" else (
        f"{len(members)} folders with the same {first.files:,} files" if first.files > 1
        else f"{len(members)} folders with the same file")
    header.setText(1, f"Group {header.data(0, Qt.ItemDataRole.UserRole)}: {what}, decided by: {first.reason}")
    header.setToolTip(1, "Keep Rules picked the one to keep.")


def _show_role(row: QTreeWidgetItem, info) -> None:
    """Say what becomes of a file, and take the tick box away from one that always stays."""
    role, color = (("KEEP", "#4ade80") if info.is_original else ("PROTECTED", "#4ade80") if info.protected
                   else ("WITH ITS FOLDER", "#94a3b8") if info.with_folder
                   else ("ALREADY LINKED", "#94a3b8") if info.linked_to
                   else ("CHANGED", "#fbbf24") if info.changed else ("DUPLICATE", "#f87171"))
    row.setText(4, role)
    row.setForeground(4, QColor(color))
    row.setToolTip(4, info.reason if info.is_original
                   else "It's in one of the protected folders under Keep Rules." if info.protected
                   else f"{info.with_folder} is in the list as a whole, so it's decided there." if info.with_folder
                   else f"Shares its space with {info.linked_to}. Deleting it frees nothing." if info.linked_to
                   else "It was changed after the scan, so it's compared again before anything happens to it."
                   if info.changed else "")
    if info.stays:
        row.setData(0, Qt.ItemDataRole.CheckStateRole, None)
    elif row.data(0, Qt.ItemDataRole.CheckStateRole) is None:
        row.setCheckState(0, Qt.CheckState.Unchecked)


def _changed_on(info) -> str:
    """Return when a file was last changed, or a dash when that isn't known or can't be shown."""
    try:
        return datetime.fromtimestamp(info.stamp[1] / 1e9).strftime("%Y-%m-%d %H:%M") if info.stamp else "-"
    except (OSError, OverflowError, ValueError):  # Windows can't show some dates before 1970
        return "-"


def _populate_duplicate_tree(tree: QTreeWidget, groups: dict, ticked=()) -> None:
    tree.clear()
    for number, members in enumerate(sorted(
        groups.values(),
        key=lambda group: sum(_file_size(info) for _path, info in group
                              if _is_spare(info)),
        reverse=True,
    ), start=1):
        members.sort(key=lambda item: (not item[1].is_original, item[0]))
        match_type = members[0][1].kind
        header = QTreeWidgetItem([
            "", "", format_size(sum(_file_size(info) for _path, info in members)), "", match_type,
        ])
        header.setData(0, Qt.ItemDataRole.UserRole, number)
        header.setForeground(1, QColor("#4fc3f7"))
        header.setForeground(4, QColor("#a78bfa") if match_type != "Exact"
                             else QColor("#4ade80"))
        _title_group(header, members)
        tree.addTopLevelItem(header)

        for path, info in members:
            child = QTreeWidgetItem(["", path, format_size(_file_size(info)), _changed_on(info), ""])
            child.setCheckState(0, Qt.CheckState.Checked if path in ticked else Qt.CheckState.Unchecked)
            child.setData(0, Qt.ItemDataRole.UserRole, path)
            child.setData(1, Qt.ItemDataRole.UserRole, info)
            _show_role(child, info)
            header.addChild(child)
        header.setExpanded(True)


class DuplicateCompareDialog(QDialog):
    """Side-by-side panel for duplicate groups with thumbnails, dates, 'keep best'."""

    def __init__(self, file_items, group_id=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Duplicate Comparison")
        self.setMinimumSize(700, 450)
        self.setStyleSheet(get_active_stylesheet())
        self.file_items = file_items
        self._groups = self._build_groups()
        self._current_idx = 0
        if group_id is not None:
            for i, (gid, _) in enumerate(self._groups):
                if gid == group_id:
                    self._current_idx = i
                    break

        lay = QVBoxLayout(self)

        # Navigation
        nav = QHBoxLayout()
        self.btn_prev = QPushButton("< Prev Group")
        self.btn_prev.clicked.connect(self._prev_group)
        nav.addWidget(self.btn_prev)
        self.lbl_group = QLabel("")
        _t = get_active_theme()
        self.lbl_group.setStyleSheet(f"color: {_t['fg_bright']}; font-size: 13px; font-weight: bold;")
        self.lbl_group.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav.addWidget(self.lbl_group, 1)
        self.btn_next = QPushButton("Next Group >")
        self.btn_next.clicked.connect(self._next_group)
        nav.addWidget(self.btn_next)
        lay.addLayout(nav)

        # Scrollable comparison area
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet(f"QScrollArea {{ background: {_t['header_bg']}; border: none; }}")
        self.scroll_content = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_content)
        self.scroll.setWidget(self.scroll_content)
        lay.addWidget(self.scroll, 1)

        # Action buttons
        btn_row = QHBoxLayout()
        btn_auto = QPushButton("Auto-Select Best")
        btn_auto.setProperty("class", "success")
        btn_auto.clicked.connect(self._auto_select)
        btn_row.addWidget(btn_auto)
        btn_row.addStretch()
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        self._show_group()

    def _build_groups(self):
        groups = {}
        for it in self.file_items:
            if it.dup_group > 0:
                groups.setdefault(it.dup_group, []).append(it)
        return sorted(groups.items())

    def _show_group(self):
        # Clear
        while self.scroll_layout.count():
            child = self.scroll_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        if not self._groups:
            self.lbl_group.setText("No duplicate groups found")
            return
        gid, items = self._groups[self._current_idx]
        self.lbl_group.setText(f"Group #{gid} -- {len(items)} files  ({self._current_idx + 1}/{len(self._groups)})")
        self.btn_prev.setEnabled(self._current_idx > 0)
        self.btn_next.setEnabled(self._current_idx < len(self._groups) - 1)
        best = self._pick_best(items)
        _t = get_active_theme()
        for it in items:
            row_w = QWidget()
            _border = _t['green'] if it is best else _t['btn_bg']
            row_w.setStyleSheet(
                f"QWidget {{ background: {_t['bg']}; border: 1px solid {_border}; "
                "border-radius: 6px; padding: 6px; margin: 2px; }}")
            row_lay = QHBoxLayout(row_w)
            row_lay.setContentsMargins(8, 6, 8, 6)
            # Thumbnail
            lbl_thumb = QLabel()
            lbl_thumb.setFixedSize(60, 60)
            ext = os.path.splitext(it.name)[1].lower()
            if ext in {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp'}:
                pix = load_thumbnail_pixmap(it.full_src, 58)
                if pix is not None and not pix.isNull():
                    lbl_thumb.setPixmap(pix.scaled(58, 58, Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
            row_lay.addWidget(lbl_thumb)
            # Info
            info_lay = QVBoxLayout()
            lbl_name = QLabel(it.name)
            lbl_name.setStyleSheet(f"color: {_t['fg_bright']}; font-weight: bold; font-size: 12px;")
            info_lay.addWidget(lbl_name)
            sz_str = f"{it.size:,} bytes" if it.size else "Unknown size"
            try:
                mt = datetime.fromtimestamp(os.path.getmtime(it.full_src)).strftime('%Y-%m-%d %H:%M')
            except Exception:
                mt = "?"
            lbl_detail = QLabel(f"{sz_str}  |  {mt}  |  {it.dup_detail}")
            lbl_detail.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
            info_lay.addWidget(lbl_detail)
            row_lay.addLayout(info_lay, 1)
            # Keep badge
            if it is best:
                badge = QLabel("KEEP")
                badge.setStyleSheet(f"color: {_t['green']}; font-weight: bold; font-size: 11px; background: {_t['green_pressed']}; padding: 2px 8px; border-radius: 3px;")
                row_lay.addWidget(badge)
            elif it.is_duplicate:
                badge = QLabel("DUP")
                badge.setStyleSheet("color: #f59e0b; font-weight: bold; font-size: 11px; background: #3e2e1a; padding: 2px 8px; border-radius: 3px;")  # semantic: warning
                row_lay.addWidget(badge)
            self.scroll_layout.addWidget(row_w)
        self.scroll_layout.addStretch()

    @staticmethod
    def _pick_best(items):
        """Pick the best file from a duplicate group: largest + newest."""
        if not items:
            return None
        scored = []
        for it in items:
            score = 0
            score += it.size if it.size else 0
            try:
                score += os.path.getmtime(it.full_src)
            except Exception:
                pass
            scored.append((score, it))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[0][1]

    def _auto_select(self):
        if not self._groups:
            return
        _, items = self._groups[self._current_idx]
        best = self._pick_best(items)
        for it in items:
            it.is_duplicate = (it is not best)
            it.dup_is_original = (it is best)
            it.selected = (it is best)
        self._show_group()

    def _prev_group(self):
        if self._current_idx > 0:
            self._current_idx -= 1
            self._show_group()

    def _next_group(self):
        if self._current_idx < len(self._groups) - 1:
            self._current_idx += 1
            self._show_group()


class _DupScanWorker(QThread):
    """Background worker for duplicate scanning."""
    progress = pyqtSignal(str)
    stage = pyqtSignal(int, int)  # current_file, total
    finished = pyqtSignal(dict)   # dup_map from ProgressiveDuplicateDetector

    def __init__(self, root, opts):
        super().__init__()
        self.root = root
        self.opts = opts
        self._cancelled = False
        self.total_scanned = 0
        self.too_small = 0
        self.unreadable = 0
        self.more_videos = ""
        self.skipped = Skipped()
        self.stopped = ""  # why the scan didn't get to the end
        self.saved = 0     # the number to open the results again with

    def cancel(self):
        self._cancelled = True

    def run(self):
        from unifile.duplicate_store import DuplicateStore
        from unifile.duplicates import ProgressiveDuplicateDetector, ScanCancelled
        result = {}
        try:
            self.progress.emit("Collecting files...")
            min_size = self.opts.get('min_size', 1)
            walk = Walk(self.root, depth=self.opts.get('depth', 99), hidden=True, protected=is_protected,
                        cancel=lambda: self._cancelled, skipped=self.skipped)
            entries, small = [], {}
            for found in walk:
                if found.info.st_size >= min_size:
                    entries.append((found.path, found.info.st_size))
                else:
                    small[found.path] = found.info.st_size
            self.too_small = len(small)
            if self._cancelled:
                raise ScanCancelled

            self.total_scanned = len(entries)
            self.progress.emit(f"Scanning {len(entries)} files for duplicates...")
            with DuplicateStore() as store:
                det = ProgressiveDuplicateDetector(
                    enable_perceptual=self.opts.get('perceptual', True),
                    enable_audio=self.opts.get('audio', True),
                    enable_video=self.opts.get('video', False),
                    enable_semantic=self.opts.get('semantic', False),
                    semantic_threshold=self.opts.get('semantic_threshold', 0.92),
                    semantic_model_dir=self.opts.get('semantic_model_dir'),
                    semantic_provider=self.opts.get('semantic_provider', 'auto'),
                    semantic_batch_size=self.opts.get('semantic_batch_size', 32),
                    rules=self.opts.get('rules'),
                    store=store,
                )

                def _prog(cur, total):
                    self.stage.emit(cur, total)

                result = det.dup_map  # still there when the scan is stopped
                try:
                    det.detect(entries, log_cb=self.progress.emit,
                               progress_cb=_prog, cancel=lambda: self._cancelled, root=walk.root, small=small)
                except ScanCancelled:
                    self.stopped = "The scan was stopped."
                self.unreadable = len(det.unreadable)
                self.more_videos = det.more_videos
                self.saved = store.save_scan(self.root, result, finished=not self.stopped)
        except ScanCancelled:
            self.stopped = "The scan was stopped."
        except Exception as e:
            self.stopped = f"The scan failed: {e}"
            result = {}
        self.finished.emit(result)


@dataclass
class _Job:
    """One ticked file or folder, and the copies of it that stay."""
    path: str
    info: object
    kept: list


class _DupActionWorker(QThread):
    """Carry out one action on the ticked files. All but permanent deletion can be undone."""
    handled = pyqtSignal(str)
    refused = pyqtSignal(str, str)  # path, reason
    step = pyqtSignal(int, int)

    def __init__(self, action, jobs, root, destination="", parent=None):
        super().__init__(parent)
        self.action, self.jobs, self.root, self.destination = action, jobs, root, destination
        self.undoable = False

    def run(self):
        with Journal("duplicates", self.root) as journal:
            for number, job in enumerate(self.jobs, start=1):
                if self.isInterruptionRequested():
                    break
                try:
                    self._carry_out(journal, job)
                except StepError as exc:
                    self.refused.emit(job.path, str(exc))
                except OSError as exc:
                    self.refused.emit(job.path, exc.strerror or str(exc))
                else:
                    self.handled.emit(job.path)
                self.step.emit(number, len(self.jobs))
            self.undoable = bool(journal.ops)

    def _carry_out(self, journal, job):
        if is_protected(job.path):
            raise StepError("It's in a protected folder.")
        if job.info.protected:
            raise StepError("It's in one of the protected folders under Keep Rules.")
        if job.info.kind == "Folder":
            self._carry_out_folder(journal, job)
        else:
            self._carry_out_file(journal, job)

    def _carry_out_folder(self, journal, job):
        """Go through a folder file by file. One without the same file in a folder that stays is left alone."""
        now = contents(job.path, self._keep_going)
        files = [_Job(os.path.join(job.path, name), DupInfo(),
                      [(os.path.join(folder, name), DupInfo()) for folder, _info in job.kept]) for name in now.files]
        if self.action == _MOVE:
            self._move_folder(journal, job, now, files)
            return
        left = []
        for name, file in zip(now.files, files, strict=True):
            try:
                self._keep_going()
                if is_protected(file.path):
                    raise StepError("It's in a protected folder.")
                self._carry_out_file(journal, file)
            except (StepError, OSError) as exc:
                if self.isInterruptionRequested():
                    raise StepError(_PARTWAY) from exc
                left.append(f"{name}: {exc}")
        if self.action != _LINK:
            for folder in reversed([job.path, *(os.path.join(job.path, name) for name in now.folders)]):
                if self.action == _RECYCLE:
                    journal._remove_empty(folder)
                    continue
                try:
                    if not os.listdir(folder):
                        with fileops.unlocked(folder):
                            os.rmdir(folder)
                except OSError:
                    pass  # it's reported below when the folder is still there
        if left:
            raise StepError(f"{len(left)} of its {len(now.files)} files stayed. {left[0]}")
        if not now.whole:
            raise StepError("There's a link in it, so the folder itself stayed.")
        if self.action != _LINK and os.path.lexists(job.path):
            raise StepError("Its files are gone, but the folder itself couldn't be removed.")

    def _move_folder(self, journal, job, now, files):
        if now.identity()[:2] != job.info.stamp:
            raise StepError("It has changed since the scan.")
        for file in files:
            self._keep_going()
            self._copy_that_stays(file)
        journal.keep_going = self._keep_going  # to another drive it goes file by file
        try:
            journal.move(job.path, os.path.join(self.destination, os.path.basename(job.path)))
        except StepError as exc:
            if self.isInterruptionRequested():
                raise StepError(_PARTWAY) from exc
            raise

    def _carry_out_file(self, journal, job):
        kept = self._copy_that_stays(job)
        if self.action == _MOVE:
            journal.move(job.path, os.path.join(self.destination, os.path.basename(job.path)))
        elif self.action == _LINK:
            if job.info.is_perceptual:
                raise StepError("It's only similar, and a link would replace it with the other file.")
            if job.info.stamp or not os.path.samefile(kept, job.path):  # part of a folder can be linked already
                journal.hard_link(kept, job.path)
        elif self.action == _RECYCLE:
            journal.recycle(job.path)
        else:
            fileops.delete_file(job.path)

    def _keep_going(self):
        if self.isInterruptionRequested():
            raise StepError("It was stopped before this one.")

    @staticmethod
    def _unchanged(path, info):
        now = os.stat(path)
        return info.stamp in (None, (now.st_size, now.st_mtime_ns))  # files in a folder have no stamp of their own

    def _copy_that_stays(self, job):
        """Return a copy that will still be there afterwards, checked against the disk.

        Identical files are compared again now, however long ago the scan was. A link compares them itself.
        """
        if is_placeholder_file(job.path):
            raise StepError("It's only in the cloud, so it can't be compared.")
        own_name = os.path.normcase(os.path.realpath(job.path))
        for path, info in job.kept:
            if fileops.is_link(path) or not os.path.isfile(path) or is_placeholder_file(path):
                continue
            if os.path.normcase(os.path.realpath(path)) == own_name:
                continue  # another way to reach the same file
            if job.info.is_perceptual or self.action == _LINK:
                if self._unchanged(path, info) and self._unchanged(job.path, job.info):
                    return path
            if not job.info.is_perceptual and fileops.same_content(path, job.path, self._keep_going):
                return path
        raise StepError("The copy to keep is gone or has changed since the scan.")


class DuplicatePanel(QWidget):
    """The duplicate finder inside the main window."""

    undo_available = pyqtSignal()
    _store_answered = pyqtSignal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._dup_map = {}
        self._groups = {}
        self._worker = None
        self._action_worker = None
        self._rules = keep_rules.load_rules()
        self._scan_id = 0  # the saved scan that's in the list
        self._new_marks = {}
        self._opening = False
        self._store_thread = None
        self._comparing = None
        self._marks_timer = QTimer(self, singleShot=True, interval=1_000)
        self._marks_timer.timeout.connect(self._save_marks)
        self._build_ui()
        self._store_answered.connect(lambda then, result: then(result))
        ensure_accessible_metadata(self, "Duplicate Finder")

    def _build_ui(self):
        _t = get_active_theme()
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.setContentsMargins(0, 0, 0, 0)

        header = QWidget()
        header.setStyleSheet(f"background: {_t['bg_alt']}; border-bottom: 1px solid {_t['btn_bg']};")
        header_lay = QVBoxLayout(header)
        header_lay.setContentsMargins(16, 14, 16, 14)
        header_lay.setSpacing(2)
        lbl_title = QLabel("Duplicate Finder")
        lbl_title.setStyleSheet(f"color: {_t['fg_bright']}; font-size: 16px; font-weight: 700;")
        header_lay.addWidget(lbl_title)
        hdr = QLabel("Review exact and likely duplicates using content hashes, perceptual image matching, optional semantic image embeddings, audio fingerprinting, and frames from similar videos.")
        hdr.setWordWrap(True)
        hdr.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        header_lay.addWidget(hdr)
        lay.addWidget(header)

        # ── Folder selector ───────────────────────────────────────────────
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Scan folder:"))
        self.txt_path = QLineEdit()
        self.txt_path.setPlaceholderText("Select a folder to scan for duplicates…")
        row1.addWidget(self.txt_path, 1)
        btn_browse = QPushButton("Browse")
        btn_browse.setFixedWidth(75)
        btn_browse.clicked.connect(self._browse)
        row1.addWidget(btn_browse)
        self.btn_compare = QPushButton("Compare with Library...")
        self.btn_compare.setToolTip("See which files in this folder are missing from your library")
        self.btn_compare.clicked.connect(self._compare_with_library)
        row1.addWidget(self.btn_compare)
        lay.addLayout(row1)

        # ── What to look for ──────────────────────────────────────────────
        opts = QGridLayout()
        opts.setHorizontalSpacing(24)
        opts.setVerticalSpacing(6)
        opts.setColumnStretch(2, 1)
        self.chk_perceptual = QCheckBox("Similar images (perceptual hash)")
        self.chk_perceptual.setChecked(True)
        self.chk_perceptual.setToolTip("Find images that look the same even if resized, "
                                        "compressed, or watermarked")
        opts.addWidget(self.chk_perceptual, 0, 0)

        from unifile.duplicates import _find_fpcalc as _find_fpcalc_panel
        _fpcalc_panel = _find_fpcalc_panel()
        self.chk_audio = QCheckBox(
            "Similar audio (acoustic fingerprint)"
            if _fpcalc_panel else
            "Similar audio  —  requires Chromaprint  (install fpcalc)"
        )
        self.chk_audio.setChecked(bool(_fpcalc_panel))
        self.chk_audio.setEnabled(bool(_fpcalc_panel))
        _tip = ("Find songs/audio that sound the same even in different "
                "formats or bitrates.")
        if _fpcalc_panel:
            _tip += f"\nChromaprint detected: {_fpcalc_panel}"
        else:
            _tip += ("\n\nChromaprint (`fpcalc`) is not on PATH. Install it "
                     "from https://acoustid.org/chromaprint and restart UniFile.")
        self.chk_audio.setToolTip(_tip)
        opts.addWidget(self.chk_audio, 0, 1)

        self.chk_semantic = QCheckBox("Semantic duplicates (CLIP/SigLIP)")
        self.chk_semantic.setChecked(False)
        self.chk_semantic.setToolTip(
            "Optional local ONNX image embeddings. Select an exported CLIP/SigLIP "
            "model below; no model is downloaded automatically."
        )
        opts.addWidget(self.chk_semantic, 1, 0)

        from unifile.similar_videos import find_ffmpeg
        ffmpeg = find_ffmpeg()
        self.chk_video = QCheckBox("Similar videos" if ffmpeg else "Similar videos (needs FFmpeg)")
        self.chk_video.setEnabled(bool(ffmpeg))
        self.chk_video.setToolTip(
            "Find videos that show the same thing in another size or format, also when one was trimmed.\n"
            "The first time takes a few seconds for each video, and longer for films. Videos in which hardly anything "
            "changes are left out, because they'd all look alike." if ffmpeg else
            "This needs FFmpeg, and it isn't on this PC. Install FFmpeg with FFprobe from https://ffmpeg.org "
            "so both are on PATH, then restart UniFile.")
        self.chk_video.setAccessibleDescription(self.chk_video.toolTip())
        opts.addWidget(self.chk_video, 1, 1)

        opts.addWidget(QLabel("Min size:"), 0, 3)
        self.spn_min = QComboBox()
        self.spn_min.addItems(["No minimum", "1 KB", "64 KB", "1 MB", "10 MB", "100 MB"])
        self.spn_min.setCurrentIndex(1)
        self.spn_min.setMinimumWidth(140)
        self.spn_min.setAccessibleName("Smallest file to compare")
        opts.addWidget(self.spn_min, 0, 4, 2, 1, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(opts)

        self.semantic_options = QWidget()  # only there while it's needed, so the list has more room
        self.semantic_options.setVisible(False)
        self.chk_semantic.toggled.connect(self.semantic_options.setVisible)
        option_values = QHBoxLayout(self.semantic_options)
        option_values.setContentsMargins(0, 0, 0, 0)
        option_values.addWidget(QLabel("Threshold:"))
        from unifile.clip_duplicates import load_clip_settings
        clip_settings = load_clip_settings()
        self.spn_semantic_threshold = QDoubleSpinBox()
        self.spn_semantic_threshold.setRange(0.80, 0.99)
        self.spn_semantic_threshold.setSingleStep(0.01)
        self.spn_semantic_threshold.setDecimals(2)
        self.spn_semantic_threshold.setValue(clip_settings["threshold"])
        self.spn_semantic_threshold.setFixedWidth(70)
        self.spn_semantic_threshold.setToolTip(
            "Cosine similarity required for a semantic duplicate; higher values are stricter."
        )
        option_values.addWidget(self.spn_semantic_threshold)

        option_values.addWidget(QLabel("Local image model:"))
        self.txt_semantic_model = QLineEdit(clip_settings["model_dir"])
        self.txt_semantic_model.setPlaceholderText(
            "Folder containing model.onnx or vision_model.onnx"
        )
        option_values.addWidget(self.txt_semantic_model, 1)
        btn_semantic_browse = QPushButton("Browse")
        btn_semantic_browse.setFixedWidth(75)
        btn_semantic_browse.clicked.connect(self._browse_semantic_model)
        option_values.addWidget(btn_semantic_browse)
        lay.addWidget(self.semantic_options)

        # ── Scan button + progress ────────────────────────────────────────
        scan_row = QHBoxLayout()
        self.btn_scan = QPushButton("Scan for Duplicates")
        self.btn_scan.setFixedHeight(34)
        self.btn_scan.setProperty("class", "success")
        self.btn_scan.clicked.connect(self._start_scan)
        scan_row.addWidget(self.btn_scan)

        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setFixedHeight(34)
        self.btn_stop.setToolTip("Stop, and keep what's done so far")
        self.btn_stop.setVisible(False)
        self.btn_stop.clicked.connect(self._stop_scan)
        scan_row.addWidget(self.btn_stop)

        self.btn_saved = QPushButton("Saved Scans")
        self.btn_saved.setFixedHeight(34)
        self.btn_saved.setToolTip("Open the results of an earlier scan with the files you had ticked")
        self.btn_saved.setMenu(QMenu(self.btn_saved))
        self.btn_saved.menu().aboutToShow.connect(self._list_saved)
        scan_row.addWidget(self.btn_saved)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(18)
        self.progress.setVisible(False)
        self.progress.setStyleSheet(
            f"QProgressBar {{ background: {_t['bg_alt']}; border: 1px solid {_t['border']}; border-radius: 4px;"
            f"text-align: center; color: {_t['sidebar_btn_active_fg']}; font-size: 10px; }}"
            f"QProgressBar::chunk {{ background: {_t['green']}; border-radius: 3px; }}")
        scan_row.addWidget(self.progress, 1)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        self.lbl_status.setWordWrap(True)
        scan_row.addWidget(self.lbl_status, 1)
        lay.addLayout(scan_row)

        # ── Results tabs (hash/audio vs semantic image matches) ───────────
        self.result_tabs = QTabWidget()
        hash_page = QWidget()
        hash_layout = QVBoxLayout(hash_page)
        hash_layout.setContentsMargins(0, 8, 0, 0)
        self.tree = _new_duplicate_tree()
        hash_layout.addWidget(self.tree)
        self.result_tabs.addTab(hash_page, "Hash, Audio && Video")

        semantic_page = QWidget()
        semantic_layout = QVBoxLayout(semantic_page)
        semantic_layout.setContentsMargins(0, 8, 0, 0)
        semantic_hint = QLabel(
            "Semantic Duplicates uses the selected local CLIP/SigLIP ONNX model and "
            "cosine threshold. All other matches remain in the first tab."
        )
        semantic_hint.setWordWrap(True)
        semantic_hint.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        semantic_layout.addWidget(semantic_hint)
        self.semantic_tree = _new_duplicate_tree()
        for tree in self._result_trees():
            tree.itemChanged.connect(self._note_mark)
        semantic_layout.addWidget(self.semantic_tree)
        self.result_tabs.addTab(semantic_page, "Semantic Duplicates")
        lay.addWidget(self.result_tabs, 1)

        # ── Summary + Actions ─────────────────────────────────────────────
        summary_row = QHBoxLayout()
        self.lbl_summary = QLabel("")
        self.lbl_summary.setStyleSheet(f"color: {_t['sidebar_btn_active_fg']}; font-size: 12px; font-weight: 600;")
        summary_row.addWidget(self.lbl_summary, 1)
        self.btn_frames = QPushButton("Compare Frames...")
        self.btn_frames.setProperty("class", "toolbar")
        self.btn_frames.setToolTip("See the same moments of similar videos next to each other")
        self.btn_frames.setVisible(False)
        self.btn_frames.clicked.connect(self._compare_frames)
        summary_row.addWidget(self.btn_frames)
        summary_row.addWidget(QLabel("Show:"))
        self.cmb_type_filter = QComboBox()
        for text, kind in (("All match types", ""), ("Exact matches only", "Exact"),
                           ("Visual (image) matches only", "Visual"), ("Audio matches only", "Audio"),
                           ("Whole folders only", "Folder"), ("Similar videos only", "Video")):
            self.cmb_type_filter.addItem(text, kind)
        self.cmb_type_filter.setFixedWidth(200)
        self.cmb_type_filter.setAccessibleName("Match types to show")
        self.cmb_type_filter.currentIndexChanged.connect(self._apply_type_filter)
        summary_row.addWidget(self.cmb_type_filter)
        lay.addLayout(summary_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)

        self.btn_select_dupes = QPushButton("Auto-Select Duplicates")
        self.btn_select_dupes.setToolTip("Tick every copy except the one Keep Rules picks. Similar videos are left to you")
        self.btn_select_dupes.setEnabled(False)
        self.btn_select_dupes.setProperty("class", "toolbar")
        self.btn_select_dupes.clicked.connect(self._auto_select)
        action_row.addWidget(self.btn_select_dupes)

        self.btn_select_none = QPushButton("Deselect All")
        self.btn_select_none.setEnabled(False)
        self.btn_select_none.setProperty("class", "toolbar")
        self.btn_select_none.clicked.connect(self._deselect_all)
        action_row.addWidget(self.btn_select_none)

        self.btn_rules = QPushButton("Keep Rules...")
        self.btn_rules.setProperty("class", "toolbar")
        self.btn_rules.setToolTip("Choose what decides which copy stays")
        self.btn_rules.clicked.connect(self._edit_rules)
        action_row.addWidget(self.btn_rules)
        self.lbl_rules = QLabel("")
        self.lbl_rules.setWordWrap(True)
        self.lbl_rules.setStyleSheet(f"color: {_t['muted']}; font-size: 11px;")
        self._show_rules()
        action_row.addWidget(self.lbl_rules, 1)

        action_row.addWidget(QLabel("Action:"))
        self.cmb_action = QComboBox()
        self.cmb_action.addItems([
            "Delete (send to Trash)",
            "Delete permanently",
            "Replace with hard links",
            "Move to folder...",
        ])
        self.cmb_action.setFixedWidth(200)
        action_row.addWidget(self.cmb_action)

        self.btn_apply = QPushButton("Apply to Selected")
        self.btn_apply.setEnabled(False)
        self.btn_apply.setProperty("class", "danger")
        self.btn_apply.clicked.connect(self._apply_action)
        action_row.addWidget(self.btn_apply)
        lay.addLayout(action_row)

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Folder to Scan")
        if folder:
            self.txt_path.setText(folder)

    def _compare_with_library(self):
        from unifile.dialogs.folder_compare import FolderCompareDialog
        if self._comparing is None:
            self._comparing = FolderCompareDialog(self.txt_path.text().strip(), self)
        elif self.txt_path.text().strip() and not self._comparing.isVisible():
            self._comparing.txt_folder.setText(self.txt_path.text().strip())
        self._comparing.show()
        self._comparing.raise_()

    def _video_groups(self):
        return [group for group in self._visible_groups() if group.text(4) == "Video"]

    def _compare_frames(self):
        """Show the frames of the group that's selected, or of the first one with videos."""
        from unifile.dialogs.video_frames import VideoFramesDialog
        groups, chosen = self._video_groups(), self.tree.currentItem()
        chosen = chosen and (chosen.parent() or chosen)
        VideoFramesDialog([(group.data(0, Qt.ItemDataRole.UserRole), self._rows(group)) for group in groups],
                          groups.index(chosen) if chosen in groups else 0, self).exec()

    def _browse_semantic_model(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Local CLIP/SigLIP Model Folder")
        if folder:
            self.txt_semantic_model.setText(folder)

    def _show_rules(self):
        self.lbl_rules.setText(f"Keeps: {keep_rules.describe(self._rules)}")

    def _edit_rules(self):
        from unifile.dialogs.keep_rules import KeepRulesDialog
        dialog = KeepRulesDialog(self._rules, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._use_rules(dialog.rules)

    def _use_rules(self, rules):
        """Save the rules and go through the list again with them, without another scan."""
        self._rules = rules
        self._show_rules()
        saved = keep_rules.save_rules(rules)
        changed = 0
        for group in self._all_groups():
            rows = self._rows(group)
            before = [info.is_original for _row, _path, info in rows]
            keep_rules.settle([(path, info) for _row, path, info in rows], rules)
            other = before != [info.is_original for _row, _path, info in rows]
            changed += other
            _title_group(group, [(path, info) for _row, path, info in rows])
            for row, _path, info in rows:
                _show_role(row, info)
                if other:
                    self._note_mark(row, 0)
                    if not info.stays:
                        row.setCheckState(0, Qt.CheckState.Unchecked)  # it was ticked to keep another copy
        self._update_summary()
        text = "" if saved else "The rules couldn't be saved, so they only count until you close UniFile. "
        if changed:
            text += (f"{changed} group{'' if changed == 1 else 's'} now keep{'s' if changed == 1 else ''} another "
                     "copy and lost the old ticks.")
        self.lbl_status.setText(text or "Rules saved.")

    def _get_min_size(self) -> int:
        idx = self.spn_min.currentIndex()
        return [0, 1024, 65536, 1048576, 10485760, 104857600][idx]

    def _start_scan(self):
        path = self.txt_path.text().strip()
        if not path or not os.path.isdir(path):
            self.lbl_status.setText("Choose a valid folder to scan.")
            return
        self._save_marks()
        self._set_busy(True)
        self.btn_scan.setText("Scanning…")
        self._show_groups({})
        opts = {
            'depth': 99,
            'min_size': self._get_min_size(),
            'perceptual': self.chk_perceptual.isChecked(),
            'audio': self.chk_audio.isChecked(),
            'video': self.chk_video.isChecked(),
            'semantic': self.chk_semantic.isChecked(),
            'semantic_threshold': self.spn_semantic_threshold.value(),
            'semantic_model_dir': self.txt_semantic_model.text().strip(),
            'rules': self._rules,
        }
        from unifile.clip_duplicates import save_clip_settings
        save_clip_settings({
            'model_dir': opts['semantic_model_dir'],
            'threshold': opts['semantic_threshold'],
        })
        self._worker = _DupScanWorker(path, opts)
        self._worker.progress.connect(lambda msg: self.lbl_status.setText(msg))
        self._worker.stage.connect(self._on_stage_progress)
        self._worker.finished.connect(self._on_scan_done)
        self._worker.start()

    def _stop_scan(self):
        self.btn_stop.setEnabled(False)
        self._opening = False
        if self._worker is not None:
            self._worker.cancel()
        if self._action_worker is not None:
            self._action_worker.requestInterruption()

    def _on_stage_progress(self, cur, total):
        if total > 0:
            self.progress.setMaximum(total)
            self.progress.setValue(cur)

    def _on_scan_done(self, dup_map):
        self._dup_map = dup_map
        self._set_busy(False)
        self.btn_scan.setText("Scan for Duplicates")
        self._scan_id = self._worker.saved
        self._show_groups(dup_map)
        if not dup_map:
            self.lbl_status.setText(self._worker.stopped or self._nothing_found_text())
            return
        text = f"{self._worker.stopped} This is what it had found." if self._worker.stopped else "Scan complete."
        if not self._scan_id:
            text += " It couldn't be saved, so it's gone when you close UniFile."
        if self._worker.more_videos:
            text += f" {self._worker.more_videos}"
        self.lbl_status.setText(f"{text}{self._left_alone_text()}")

    def _show_groups(self, dup_map, ticked=()):
        self._groups = {}
        for path, info in dup_map.items():
            self._groups.setdefault(info.group_id, []).append((path, info))
        for tree, semantic in ((self.tree, False), (self.semantic_tree, True)):
            _populate_duplicate_tree(tree, {
                gid: members for gid, members in self._groups.items()
                if (members[0][1].kind == "Semantic") == semantic}, ticked)
        self._update_summary()
        self._set_actions_enabled(bool(dup_map))
        self.cmb_type_filter.blockSignals(True)
        self.cmb_type_filter.setCurrentIndex(0)
        self.cmb_type_filter.blockSignals(False)
        self._apply_type_filter()

    # Saved scans

    def _use_store(self, work, then):
        """Do *work* with the saved scans in the background, one after the other, and hand the result to *then*."""
        from unifile.duplicate_store import DuplicateStore

        def run():
            with DuplicateStore() as store:
                result = work(store)
            self._store_answered.emit(then, result)

        if self._store_thread is None:
            self._store_thread = ThreadPoolExecutor(1)
        self._store_thread.submit(run)

    def _note_mark(self, row, column):
        """Remember a tick that was set or taken away, to save it in a moment."""
        if column == 0 and row.parent() is not None:
            info = row.data(1, Qt.ItemDataRole.UserRole)
            self._new_marks[row.data(0, Qt.ItemDataRole.UserRole)] = (
                row.checkState(0) == Qt.CheckState.Checked, info.is_original)
            self._marks_timer.start()

    def _save_marks(self):
        marks, self._new_marks, scan = self._new_marks, {}, self._scan_id
        self._marks_timer.stop()
        if marks and scan:
            self._use_store(lambda store: store.save_marks(scan, marks), lambda _done: None)

    def _list_saved(self):
        from unifile.duplicate_store import DuplicateStore
        menu = self.btn_saved.menu()
        menu.clear()
        with DuplicateStore() as store:
            scans = store.scans()
        for number, root, taken, finished, groups in scans:
            root = menu.fontMetrics().elidedText(root, Qt.TextElideMode.ElideMiddle, 420).replace("&", "&&")
            menu.addAction(f"{root}   {_when(taken)}, {groups:,} group{'' if groups == 1 else 's'}"
                           + ("" if finished else ", stopped early")).triggered.connect(
                partial(self._open_saved, number))
        if scans:
            menu.addSeparator()
            menu.addAction("Forget saved scans").triggered.connect(self._forget_saved)
        else:
            menu.addAction("No saved scans yet").setEnabled(False)

    def _open_saved(self, number):
        self._save_marks()
        self._set_busy(True)
        self._show_groups({})
        self.lbl_status.setText("Opening the saved scan…")
        self._opening = True
        self._use_store(lambda store: store.open_scan(number, self._rules, lambda: not self._opening),
                        self._show_saved)

    def _show_saved(self, saved):
        self._set_busy(False)
        self._opening = False
        if saved is None:
            self.lbl_status.setText("The saved scan wasn't opened.")
            return
        if not saved.reachable:
            self.lbl_status.setText(f"{saved.root} isn't there right now. Connect its drive and open the scan again.")
            return
        self.txt_path.setText(saved.root)
        self._scan_id = saved.number
        self._show_groups(saved.found, saved.ticked)
        text = f"This is the scan from {_when(saved.taken)}."
        if not saved.finished:
            text += " It was stopped early."
        if saved.gone:
            text += f" {saved.gone:,} file{' is' if saved.gone == 1 else 's are'} gone."
        if saved.changed:
            text += (f" {saved.changed:,} {'was' if saved.changed == 1 else 'were'} changed since and "
                     f"{'is' if saved.changed == 1 else 'are'} compared again before anything happens.")
        self.lbl_status.setText(text)

    def _forget_saved(self):
        self._new_marks, self._scan_id = {}, 0
        self._use_store(lambda store: store.forget(), lambda done: self.lbl_status.setText(
            "Saved scans are gone. The next scan reads every file again." if done
            else "The saved scans couldn't be deleted. Try again in a moment."))

    def _nothing_found_text(self) -> str:
        """Say how many files were looked at and how, so an empty result can be trusted."""
        scanned = self._worker.total_scanned - self._worker.unreadable
        criteria = ["SHA-256 content hash"]
        if self.chk_perceptual.isChecked():
            criteria.append("perceptual image hash")
        if self.chk_semantic.isChecked():
            criteria.append("semantic CLIP/SigLIP embeddings")
        if self.chk_audio.isChecked() and self.chk_audio.isEnabled():
            criteria.append("audio fingerprint")
        if self.chk_video.isChecked():
            criteria.append("frames of videos")
        text = f"No duplicates found among {scanned} file{'' if scanned == 1 else 's'}."
        return f"{text}{self._left_alone_text()} Criteria used: {', '.join(criteria)}."

    def _left_alone_text(self) -> str:
        parts = [self._worker.skipped.summary()] if self._worker.skipped.counts else []
        if self._worker.too_small:
            parts.append(f"{self._worker.too_small:,} below the minimum size")
        text = f" Left alone: {', '.join(parts)}." if parts else ""
        if unreadable := self._worker.unreadable:
            text = (f" {unreadable:,} file{'' if unreadable == 1 else 's'} couldn't be read, maybe because another "
                    f"program has {'it' if unreadable == 1 else 'them'} open.{text}")
        return text

    def _update_summary(self):
        members = [member for group in self._groups.values() for member in group]
        spare = [info for _path, info in members if _is_spare(info)]
        copies = sum(info.files or 1 for info in spare)
        linked = sum(1 for _, info in members if info.linked_to)
        self.lbl_summary.setText("" if not members else
            f"{len(self._groups)} duplicate group{'' if len(self._groups) == 1 else 's'}  •  "
            f"{copies:,} duplicate file{'' if copies == 1 else 's'}  •  "
            f"{format_size(sum(_file_size(info) for info in spare))} recoverable space"
            + (f"  •  {linked} already linked" if linked else ""))

    def _set_busy(self, busy: bool):
        """Nothing else can start while a scan or an action runs."""
        for button in (self.btn_scan, self.btn_rules, self.btn_saved):
            button.setEnabled(not busy)
        self.btn_stop.setEnabled(True)
        self.btn_stop.setVisible(busy)
        self.progress.setVisible(busy)
        self.progress.setValue(0)

    def _set_actions_enabled(self, enabled: bool):
        for button in (self.btn_select_dupes, self.btn_select_none, self.btn_apply):
            button.setEnabled(enabled)
        self.btn_frames.setEnabled(enabled)
        self.btn_frames.setVisible(bool(self._video_groups()))

    def _apply_type_filter(self):
        """Hide top-level groups whose match type doesn't match the selection."""
        if self.tree.topLevelItemCount() == 0:
            return
        wanted = self.cmb_type_filter.currentData()
        shown = 0
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            visible = not wanted or group.text(4) == wanted
            group.setHidden(not visible)
            if visible:
                shown += 1
        self.btn_frames.setVisible(bool(self._video_groups()))
        if wanted:
            total = self.tree.topLevelItemCount()
            self.lbl_status.setText(
                f"Showing {shown} of {total} group{'s' if total != 1 else ''} "
                f"(filter: {self.cmb_type_filter.currentText()})."
            )

    def _all_groups(self):
        return [tree.topLevelItem(i) for tree in self._result_trees() for i in range(tree.topLevelItemCount())]

    def _visible_groups(self):
        """Return the groups on screen. What a filter hides is never selected or changed."""
        return [group for group in self._all_groups() if not group.isHidden()]

    @staticmethod
    def _rows(group):
        """Return (row, path, info) for every file of a group."""
        rows = [group.child(j) for j in range(group.childCount())]
        return [(row, row.data(0, Qt.ItemDataRole.UserRole), row.data(1, Qt.ItemDataRole.UserRole))
                for row in rows]

    def _auto_select(self):
        """Tick every spare copy. Similar videos can be parts of each other, so those are ticked one by one."""
        groups, videos = self._visible_groups(), self._video_groups()
        if videos:
            self.lbl_status.setText("Similar videos weren't ticked. Compare their frames first, then tick what can go.")
        for group in groups:
            if group in videos:
                continue
            rows = self._rows(group)
            stays = {path for _, path, info in rows if info.is_original or info.stays}
            for row, path, info in rows:
                if not info.stays:
                    spare = path not in stays and info.linked_to not in stays and not info.changed
                    row.setCheckState(0, Qt.CheckState.Checked if spare else Qt.CheckState.Unchecked)

    def _deselect_all(self):
        for group in self._all_groups():
            for row, _path, info in self._rows(group):
                if not info.stays:
                    row.setCheckState(0, Qt.CheckState.Unchecked)

    def _result_trees(self):
        return (self.tree, self.semantic_tree)

    def _ticked_jobs(self):
        """Return a job for every ticked file, and the groups that would lose every copy."""
        jobs, emptied = [], []
        for group in self._visible_groups():
            ticked, kept = [], []
            for row, path, info in self._rows(group):
                (ticked if row.checkState(0) == Qt.CheckState.Checked else kept).append((path, info))
            kept.sort(key=lambda member: not member[1].is_original)
            if ticked and not kept:
                emptied.append(group)
            jobs += [_Job(path, info, kept) for path, info in ticked]
        return jobs, emptied

    def _mark_groups(self, emptied):
        for group in self._visible_groups():
            for column in range(group.columnCount()):
                group.setBackground(column, QColor("#5c2e2e") if group in emptied else QBrush())
        if emptied:
            emptied[0].treeWidget().scrollToItem(emptied[0])

    def _apply_action(self):
        if self._action_worker is not None:
            return
        jobs, emptied = self._ticked_jobs()
        self._mark_groups(emptied)
        if emptied:
            count = len(emptied)
            self.lbl_status.setText(
                f"Every copy is ticked in {count} group{'' if count == 1 else 's'}. "
                "Untick the one to keep, then apply again.")
            return
        if not jobs:
            self.lbl_status.setText("Select at least one duplicate first.")
            return
        action = self.cmb_action.currentIndex()
        confirm = QMessageBox.question(
            self, "Confirm Action",
            f"Apply action to {sum(job.info.files or 1 for job in jobs):,} files ({format_size(sum(_file_size(job.info) for job in jobs))})?\n\n"
            f"Action: {self.cmb_action.currentText()}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if confirm != QMessageBox.StandardButton.Yes:
            return
        destination = ""
        if action == _MOVE:
            destination = QFileDialog.getExistingDirectory(self, "Select Destination Folder")
            if not destination:
                return
        self._handled, self._refused = [], {}
        self._set_busy(True)
        self._set_actions_enabled(False)
        self.lbl_status.setText("Working…")
        self._action_worker = _DupActionWorker(action, jobs, self.txt_path.text().strip(), destination, self)
        self._action_worker.step.connect(self._on_stage_progress)
        self._action_worker.handled.connect(self._handled.append)
        self._action_worker.refused.connect(self._refused.__setitem__)
        self._action_worker.finished.connect(self._on_action_done)
        self._action_worker.start()

    def _on_action_done(self):
        """Take the handled files out of the list and leave the rest there with the reason."""
        worker, self._action_worker = self._action_worker, None
        handled, linked = set(self._handled), worker.action == _LINK
        keepers = {job.path: job.kept[0][0] for job in worker.jobs}
        for group in self._all_groups():  # the filter can change while the action runs
            for row, path, info in self._rows(group):
                if path in handled and linked:
                    info.linked_to = keepers[path]
                    row.setCheckState(0, Qt.CheckState.Unchecked)
                elif path in handled or not linked and outer_folder(path, handled):
                    group.removeChild(row)
            if group.childCount() < 2:
                tree = group.treeWidget()
                tree.takeTopLevelItem(tree.indexOfTopLevelItem(group))
        found = {path: info for group in self._all_groups() for _row, path, info in self._rows(group)}
        with_folder = {path: info.with_folder for path, info in found.items()}
        mark_folders(found)
        for group in self._all_groups():
            rows = self._rows(group)
            if not any(info.is_original for _row, _path, info in rows) or any(  # the one to keep was ticked by hand
                    info.with_folder != with_folder[path] for _row, path, info in rows):
                keep_rules.settle([(path, info) for _row, path, info in rows], self._rules)
                for row, _path, _info in rows:
                    self._note_mark(row, 0)
            _title_group(group, [(path, info) for _row, path, info in rows])
            for row, path, info in rows:
                _show_role(row, info)
                if path in self._refused:
                    row.setText(4, f"Left alone: {self._refused[path]}")
                    row.setToolTip(4, plain(self._refused[path]))
                    row.setForeground(4, QColor("#fbbf24"))
        if not linked:
            self._groups = {
                gid: left for gid, members in self._groups.items()
                if len(left := [member for member in members if member[0] in found]) > 1}
        self._update_summary()
        self._set_busy(False)
        self._set_actions_enabled(bool(self._groups))
        done = {_RECYCLE: "sent to the Recycle Bin", _DELETE: "deleted", _LINK: "linked", _MOVE: "moved"}[worker.action]
        text = f"{len(handled)} {done}"
        if self._refused:
            text += f", {len(self._refused)} left alone (the reasons are in the list)"
        if waiting := len(worker.jobs) - len(handled) - len(self._refused):
            text += f", {waiting} not reached before you stopped it"
        self.lbl_status.setText(text + ".")
        if worker.undoable:
            self.undo_available.emit()
        worker.deleteLater()

    def stop(self):
        """End a running scan or action before the window goes away."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(5_000)
        if self._action_worker is not None and self._action_worker.isRunning():
            self._action_worker.requestInterruption()
            self._action_worker.wait(30_000)
        if self._comparing is not None:
            self._comparing.stop()
        self._opening = False
        self._save_marks()
        if self._store_thread is not None:
            self._store_thread.shutdown()
            self._store_thread = None
