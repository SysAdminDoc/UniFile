"""The crash log, kept on this PC and never sent anywhere.

Python errors are written as they happen. A crash inside Qt, a codec or an AI library stops Python
too, so faulthandler writes the stack to a trace file that is opened at start. The next start moves
what it finds there into the log.
"""
from __future__ import annotations

import faulthandler
import glob
import os
import re
import sys
import threading
import traceback
from datetime import datetime
from typing import Any, TextIO

from unifile import __version__

MAX_BYTES = 512 * 1024
_MAX_TRACE_BYTES = 64 * 1024
# faulthandler also notes errors that Windows raises and handles itself, such as "not implemented" from
# its picture reader on a damaged photo, or a COM call that is refused. UniFile goes on after those.
_HANDLED = re.compile(r"Windows fatal exception: code 0x(c0000002|800[17][0-9a-f]{4})\b")
_ENTRY = re.compile(r"^(?=Windows fatal exception: |Fatal Python error: |Qt stopped UniFile: )", re.MULTILINE)

_folder = ""
_trace: TextIO | None = None
_error_box: Any = None


def log_path() -> str:
    return os.path.join(_folder, "crash.log")


def record(title: str, text: str, when: datetime | None = None) -> None:
    """Add an entry to the log."""
    path = log_path()
    try:
        if os.path.exists(path) and os.path.getsize(path) > MAX_BYTES:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as log:
            stamp = (when or datetime.now()).isoformat()
            log.write(f"\n{'=' * 60}\n[{stamp}] UniFile {__version__}: {title}\n{text.rstrip()}\n")
    except OSError:
        pass


def start(folder: str) -> datetime | None:
    """Log every crash from here on. Returns when an earlier run crashed, if one did."""
    global _folder, _trace
    _folder = folder
    crashed = _collect_traces()
    sys.excepthook = _on_error
    threading.excepthook = lambda args: _on_error(args.exc_type, args.exc_value, args.exc_traceback)
    try:
        _trace = open(os.path.join(folder, f"crash-{os.getpid()}.trace"), "w", encoding="utf-8")
        _lock(_trace)
        faulthandler.enable(_trace)
    except OSError:
        _trace = None
    return crashed


def watch_qt() -> None:
    """Log the reason when Qt itself gives up, and show Python errors in a message box."""
    global _error_box
    from PyQt6.QtCore import QObject, QtMsgType, pyqtSignal, qFormatLogMessage, qInstallMessageHandler

    from unifile.plain_text import QMessageBox

    class ErrorBox(QObject):
        """Lives in the window's thread, so a worker's error is shown there too."""

        raised = pyqtSignal(str)
        told = pyqtSignal(str)

        def __init__(self):
            super().__init__()
            self._open = False
            self.raised.connect(lambda error: self._show(
                QMessageBox.critical, "UniFile error",
                f"Something went wrong:\n\n{error}\n\nThe details are in\n{log_path()}"))
            self.told.connect(lambda text: self._show(QMessageBox.warning, "UniFile", text))

        def _show(self, box, title, text):
            if self._open:  # an error in a repaint would stack up boxes
                return
            self._open = True
            try:
                box(None, title, text)
            finally:
                self._open = False

    def on_message(kind, context, text):
        if kind == QtMsgType.QtFatalMsg and _trace:
            _trace.write(f"Qt stopped UniFile: {text}\n")
            _trace.flush()
            faulthandler.dump_traceback(_trace)
        elif sys.stderr:
            print(qFormatLogMessage(kind, context, text), file=sys.stderr)

    _error_box = ErrorBox()
    qInstallMessageHandler(on_message)


def tell(window, crashed: datetime) -> None:
    when = crashed.strftime("%b %d at %I:%M %p").replace(" 0", " ")
    window._log(f"UniFile closed unexpectedly on {when}. The details are in {log_path()}")
    window._show_scan_toast(
        f"UniFile closed unexpectedly on {when}. "
        "To report it, choose Export Diagnostics in All Settings. Nothing is sent by itself.",
        duration_ms=15000)


def stop() -> None:
    """UniFile is closing normally, so there is nothing to keep."""
    global _trace, _error_box
    if _error_box is not None:
        from PyQt6.QtCore import qInstallMessageHandler

        qInstallMessageHandler(None)
        _error_box = None
    if _trace:
        faulthandler.disable()
        _trace.close()
        _remove(_trace.name)
        _trace = None


def _on_error(kind, error, tb) -> None:
    if issubclass(kind, (KeyboardInterrupt, SystemExit)):
        sys.__excepthook__(kind, error, tb)
        return
    if getattr(error, "for_user", False) and _error_box is not None:  # a change was refused, nothing broke
        _error_box.told.emit(str(error))
        return
    record(f"Unhandled {kind.__name__}", "".join(traceback.format_exception(kind, error, tb)))
    if _error_box is not None:
        _error_box.raised.emit(f"{kind.__name__}: {error}")
    sys.__excepthook__(kind, error, tb)


def _collect_traces() -> datetime | None:
    """Move what crashed runs left behind into the log."""
    latest = None
    for path in glob.glob(os.path.join(glob.escape(_folder), "crash-*.trace")):
        try:
            when = datetime.fromtimestamp(os.path.getmtime(path))
            with open(path, "rb") as trace:
                _lock(trace)
                size = trace.seek(0, os.SEEK_END)
                trace.seek(max(0, size - _MAX_TRACE_BYTES))
                text = trace.read().decode("utf-8", "replace")
            os.remove(path)
        except OSError:  # another UniFile window is using it
            continue
        parts = _ENTRY.split(text)
        if size > _MAX_TRACE_BYTES and len(parts) > 1:
            del parts[0]  # it lost its first line, so nobody can tell a crash from a handled error
        text = "".join(part for part in parts if not _HANDLED.match(part))
        if text.strip():
            record("Closed by a crash", text, when)
            latest = max(when, latest or when)
    return latest


def _lock(file) -> None:
    """Mark a trace as in use. Windows does that by itself: an open file can't be removed there."""
    if os.name != "nt":
        import fcntl

        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
