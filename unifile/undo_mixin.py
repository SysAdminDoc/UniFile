"""The undo side of the main window: Undo History, and runs that were cut off."""
import os
import threading
from datetime import datetime

from PyQt6.QtCore import QObject, pyqtSignal

from unifile.cache import load_operation_batches
from unifile.companions import each_file
from unifile.dialogs import UndoTimelineDialog
from unifile.inbox import mark_waiting
from unifile.tagging.library import LibraryError


class _Recovery(QObject):
    """Look for runs that never ended. Off the UI thread, because a drive may be slow to answer.

    It may compare big files, and it can be cut off at any point and done again. So it runs in a
    thread that never holds up closing the window.
    """
    found = pyqtSignal(list)

    def start(self):
        threading.Thread(target=self._look, name="unifile-recovery", daemon=True).start()

    def _look(self):
        from unifile.journal import recover
        runs = recover()
        try:
            self.found.emit(runs)
        except RuntimeError:
            pass  # the window closed in the meantime


class UndoMixin:
    """Expected on the composed class: `btn_undo`, `_log`, `_show_scan_toast` and `_tag_panel`."""

    def _show_undo_timeline(self):
        """Show the visual undo timeline dialog."""
        if not load_operation_batches(limit=1):
            self._log("No undo history available")
            return
        dialog = UndoTimelineDialog(self)
        dialog.exec()
        self._restore_inbox_entries(dialog.restored)
        self.btn_undo.setEnabled(bool(load_operation_batches(limit=1)))

    def _restore_inbox_entries(self, operations):
        """Point library entries back at the inbox files that an undo returned."""
        library = self._tag_panel._lib if hasattr(self, '_tag_panel') else None
        returned = [operation for operation in operations if operation.get('inbox')]
        if not returned or library is None or not library.is_open:
            return
        for moved, home in (pair for operation in returned for pair in each_file(operation['src'], operation['dst'])):
            entry = library.get_entry_by_path(moved)
            if entry is None:
                continue
            try:
                library.relink_entry(entry.id, home)
                mark_waiting(library, [entry.id], True)
            except LibraryError as exc:
                self._log(f"  {os.path.basename(home)}: {exc}")
        self._refresh_inbox_panel()
        self._tag_panel._refresh_entries()
        self._refresh_inbox_badge()

    def find_unfinished_runs(self):
        """Check once, after start, whether UniFile stopped in the middle of a run."""
        self._recovery = _Recovery(self)
        self._recovery.found.connect(self._on_unfinished_runs)
        self._recovery.start()

    def _on_unfinished_runs(self, runs):
        if not runs:
            return
        for run in runs:
            started = datetime.fromisoformat(run['timestamp']).strftime('%b %d at %I:%M %p').replace(' 0', ' ')
            place = f" in {run['source_dir']}" if run['source_dir'] else ""
            self._log(f"Found an unfinished run from {started}{place}: {run['count']} change(s) made before it stopped")
        total = sum(run['count'] for run in runs)
        self._show_scan_toast(
            f"UniFile stopped in the middle of {'a run' if len(runs) == 1 else f'{len(runs)} runs'}. "
            f"The {total} change{'' if total == 1 else 's'} it made can be undone in Undo History.",
            duration_ms=15000)
        self.btn_undo.setEnabled(True)
