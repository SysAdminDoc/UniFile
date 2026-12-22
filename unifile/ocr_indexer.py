"""UniFile — OCR indexer: reads the text in a library's pictures and PDFs, so a search can find it."""
from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import QLocale, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from unifile import ocr
from unifile.accessibility import ensure_accessible_metadata
from unifile.cloud_storage import is_placeholder_file
from unifile.config import get_active_stylesheet, get_active_theme
from unifile.dialogs.common import build_dialog_header
from unifile.tagging.library import TagLibrary
from unifile.tagging.models import Entry, TextField

FIELD = "file_text"  # AI Summary has a field of its own, so neither replaces the other
_PROBLEMS_SHOWN = 200


@dataclass
class OcrResult:
    stored: int = 0
    empty: int = 0
    in_cloud: int = 0
    problems: list[str] = field(default_factory=list)
    ended: str = ""  # "stopped", "enough", or a message that says why nothing can be read


class OcrWorker(QThread):
    """Reads the pictures and PDFs of a library and stores their text in it."""

    progress = pyqtSignal(int, int, str)  # files done, all files, the file that's next
    ended = pyqtSignal(object)  # OcrResult

    def __init__(self, library: TagLibrary, most: int = 500, engine: str = "auto", language: str = "", parent=None):
        super().__init__(parent)
        self._db_engine = library.engine  # not its session, which belongs to the window
        self._most, self._engine, self._language = most, engine, language

    def run(self) -> None:
        result = OcrResult()
        try:
            ocr.choose(self._engine, self._language)
            with Session(self._db_engine) as session:
                self._read_all(session, result)
        except ocr.OcrStopped:
            result.ended = "stopped"
        except ocr.OcrMissing as exc:
            result.ended = str(exc)
        except Exception as exc:  # the library is on a drive that's gone, or it's locked
            result.ended = f"UniFile had to stop: {exc}"
        self.ended.emit(result)

    def _read_all(self, session: Session, result: OcrResult) -> None:
        files = [(number, path) for number, path in session.execute(
            select(Entry.id, Entry.path).order_by(Entry.filename, Entry.id)) if path.suffix.lower() in ocr.SCAN_EXTS]
        read = 0
        for done, (number, path) in enumerate(files):
            if read >= self._most:
                result.ended = "enough"
                return
            self.progress.emit(done, len(files), path.name)
            if is_placeholder_file(path):
                result.in_cloud += 1
                continue
            try:
                found = ocr.file_text(str(path), engine=self._engine, language=self._language,
                                      cancel=self.isInterruptionRequested)
            except ocr.OcrMissing:
                raise
            except ocr.OcrError as exc:
                result.problems.append(f"{path.name}: {exc}")
                continue
            new = self._store(session, number, found.text)
            # What's known from last time is quick, and counting it would keep a second run from getting any further.
            read += new or found.fresh
            result.stored += new and bool(found.text)
            result.empty += not found.text
            if self.isInterruptionRequested():
                raise ocr.OcrStopped

    @staticmethod
    def _store(session: Session, entry: int, text: str) -> bool:
        """Store the text of a file. Returns whether that changed anything."""
        text = text.strip()
        before = session.scalars(select(TextField.value).where(
            TextField.entry_id == entry, TextField.type_key == FIELD)).first() or ""
        return text != before and TagLibrary.set_entry_field_with_session(session, entry, FIELD, text)


class _LanguageWorker(QThread):
    """Asks a text recognition which languages it has. Starting it can take a moment."""

    answered = pyqtSignal(str, list, str)  # the engine, its languages, why it can't be used

    def __init__(self, engine: str, parent=None):
        super().__init__(parent)
        self._engine = engine

    def run(self) -> None:
        try:
            self.answered.emit(self._engine, ocr.choose(self._engine)[0].languages(), "")
        except ocr.OcrError as exc:
            self.answered.emit(self._engine, [], str(exc))


def _language_name(tag: str) -> str:
    if tag == "all":
        return "Every language it knows"
    locale = QLocale(tag)
    if "-" not in tag or locale.language() == QLocale.Language.C:
        return tag
    return f"{QLocale.languageToString(locale.language())}, {QLocale.territoryToString(locale.territory())} ({tag})"


def _count(number: int, one: str, many: str) -> str:
    return f"{number:,} {one if number == 1 else many}"


class OcrDialog(QDialog):
    """Reads the text in the pictures and PDFs of the open tag library."""

    def __init__(self, library: TagLibrary | None = None, parent=None):
        super().__init__(parent)
        self._library = library if library is not None and library.is_open else None
        self._worker: OcrWorker | None = None
        self._askers: set[_LanguageWorker] = set()
        self._ready = False
        self.changed = False  # whether the library has something new to show
        self.setWindowTitle("OCR Indexer")
        self.setMinimumWidth(520)
        self.setStyleSheet(get_active_stylesheet())
        root = QVBoxLayout(self)
        root.setSpacing(12)
        root.setContentsMargins(18, 18, 18, 18)
        root.addWidget(build_dialog_header(
            get_active_theme(), "Tag Library", "OCR Indexer",
            "Reads the text in the pictures and PDFs of the open library, three pages of a document at most. It all "
            f"happens on this computer. Then the library's search finds it: type field:{FIELD}=invoice."))

        form = QFormLayout()
        self.cmb_engine = QComboBox()
        self.cmb_engine.setAccessibleName("Text recognition")
        self.cmb_engine.addItem("Automatic", "auto")
        for engine in ocr.ENGINES.values():
            self.cmb_engine.addItem(engine.label, engine.key)
        form.addRow("Text recognition:", self.cmb_engine)
        self.cmb_language = QComboBox()
        self.cmb_language.setAccessibleName("Language")
        form.addRow("Language:", self.cmb_language)
        self.spn_most = QSpinBox()
        self.spn_most.setAccessibleName("Files to read at most")
        self.spn_most.setRange(1, 100_000)
        self.spn_most.setValue(500)
        self.spn_most.setSuffix(" files")
        self.spn_most.setToolTip("Files that were read before don't count, so the next run goes on from there.")
        form.addRow("Read at most:", self.spn_most)
        root.addLayout(form)

        self.progress = QProgressBar()
        self.progress.hide()
        root.addWidget(self.progress)
        self.lbl_status = QLabel()
        self.lbl_status.setWordWrap(True)
        root.addWidget(self.lbl_status)
        self.txt_problems = QPlainTextEdit()
        self.txt_problems.setAccessibleName("Files that couldn't be read")
        self.txt_problems.setReadOnly(True)
        self.txt_problems.setMaximumHeight(140)
        self.txt_problems.hide()
        root.addWidget(self.txt_problems)

        row = QHBoxLayout()
        row.addStretch()
        self.btn_run = QPushButton("Run OCR on Library")
        self.btn_run.setProperty("class", "primary")
        self.btn_run.clicked.connect(self.start)
        row.addWidget(self.btn_run)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.clicked.connect(self.stop)
        row.addWidget(self.btn_stop)
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.reject)
        row.addWidget(self.btn_close)
        root.addLayout(row)
        ensure_accessible_metadata(self, "OCR indexer")

        self.cmb_engine.currentIndexChanged.connect(self._ask_languages)
        self._ask_languages()

    def _update_controls(self) -> None:
        idle = self._worker is None
        for widget in (self.cmb_engine, self.cmb_language, self.spn_most):
            widget.setEnabled(idle)
        self.btn_run.setEnabled(idle and self._ready and self._library is not None)
        self.btn_stop.setEnabled(not idle)

    # Languages -------------------------------------------------------------------
    def _ask_languages(self) -> None:
        self._ready = False
        self.cmb_language.clear()
        self.lbl_status.setText("Looking for the installed languages...")
        self._update_controls()
        worker = _LanguageWorker(self.cmb_engine.currentData(), self)
        self._askers.add(worker)
        worker.answered.connect(self._show_languages)
        worker.finished.connect(self._drop_askers)
        worker.start()

    def _drop_askers(self) -> None:
        for worker in [worker for worker in self._askers if worker.isFinished()]:
            self._askers.discard(worker)
            worker.deleteLater()

    def _show_languages(self, engine: str, languages: list[str], problem: str) -> None:
        if engine != self.cmb_engine.currentData():
            return  # another one was chosen in the meantime
        self.cmb_language.clear()
        for tag in languages:
            self.cmb_language.addItem(_language_name(tag), tag)
        self._ready = not problem
        self.lbl_status.setText(problem or ("" if self._library else "Open a tag library first."))
        self._update_controls()

    # Reading -----------------------------------------------------------------------
    def start(self) -> None:
        if self._worker is not None or self._library is None:
            return
        self.txt_problems.hide()
        self.lbl_status.setText("Starting...")
        self.progress.setRange(0, 0)
        self.progress.show()
        self._worker = OcrWorker(self._library, self.spn_most.value(), self.cmb_engine.currentData(),
                                 self.cmb_language.currentData() or "", self)
        self._worker.progress.connect(self._show_progress)
        self._worker.ended.connect(self._show_result)
        self._worker.finished.connect(self._finished)
        self._worker.start()
        self._update_controls()

    def stop(self) -> None:
        if self._worker is not None:
            self._worker.requestInterruption()
            self.btn_stop.setEnabled(False)
            self.lbl_status.setText("Stopping after this page...")

    def _show_progress(self, done: int, total: int, name: str) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(done)
        if self._worker is not None and not self._worker.isInterruptionRequested():
            self.lbl_status.setText(f"Reading {name} ({done + 1:,} of {total:,})")

    def _show_result(self, result: OcrResult) -> None:
        self.changed = self.changed or bool(result.stored or result.empty)
        if result.ended not in ("", "stopped", "enough"):
            parts = [result.ended]
        else:
            parts = ["Stopped."] if result.ended == "stopped" else []
            parts.append(f"New text from {_count(result.stored, 'file', 'files')}." if result.stored
                         else "There's no new text.")
            if result.empty:
                parts.append(f"{_count(result.empty, 'file has', 'files have')} no text.")
            if result.ended == "enough":
                parts.append("There are more files. Run it again to go on.")
        if result.in_cloud:
            parts.append(f"{_count(result.in_cloud, 'file is', 'files are')} only in the cloud and "
                         f"{'was' if result.in_cloud == 1 else 'were'} skipped.")
        if result.problems:
            parts.append(f"{_count(len(result.problems), 'file', 'files')} couldn't be read:")
            shown = result.problems[:_PROBLEMS_SHOWN]
            if len(result.problems) > len(shown):
                shown.append(f"and {len(result.problems) - len(shown):,} more")
            self.txt_problems.setPlainText("\n".join(shown))
            self.txt_problems.show()
        self.lbl_status.setText(" ".join(parts))

    def _finished(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.deleteLater()
        self.progress.hide()
        self._update_controls()

    def done(self, code: int) -> None:
        """Finish the page that's being read before closing."""
        for worker in (*self._askers, *([self._worker] if self._worker else [])):
            worker.requestInterruption()
            worker.wait()
        super().done(code)


__all__ = ["FIELD", "OcrDialog", "OcrResult", "OcrWorker"]
