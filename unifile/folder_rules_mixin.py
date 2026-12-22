"""Folder Rules wiring for the main window: background watching, the tray and the dialog."""
from __future__ import annotations

import os
from typing import Any

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from unifile.folder_rules import FolderRules, FolderWatcher
from unifile.folder_rules.activity import path_key


class FolderRulesController(QObject):
    """Owns the rules, their history and the watcher thread for one app session."""

    event = pyqtSignal(str, object)  # carries watcher events over to the window's thread

    def __init__(self, parent: QObject | None = None, service: FolderRules | None = None, *, dry_run: bool = False):
        super().__init__(parent)
        self._service = service
        self._dry_run = dry_run
        self._watcher: FolderWatcher | None = None
        self._stopping: list[FolderWatcher] = []

    @property
    def service(self) -> FolderRules:
        if self._service is None:
            self._service = FolderRules()
        return self._service

    @property
    def watching(self) -> bool:
        return self._watcher is not None and self._watcher.running

    def statuses(self) -> dict[str, str]:
        return self._watcher.status() if self._watcher else {}

    def read(self) -> dict[str, Any] | None:
        """Return the saved rules, or None after reporting that they can't be read."""
        try:
            return self.service.document()
        except OSError as exc:
            self.event.emit("status", ("", f"The rules file can't be read right now: {exc}"))
            return None

    def find(self, set_id: str) -> dict[str, Any] | None:
        document = self.read() if set_id else None
        return next((item for item in document["sets"] if item["id"] == set_id), None) if document else None

    def watched_folders(self) -> list[str]:
        document = self.read() if self.watching else None
        return [] if document is None or document["paused"] else [
            item["folder"] for item in document["sets"] if item["enabled"] and item["watch"]]

    def sync(self) -> bool:
        """Start or stop the watcher to fit the saved rules. Returns whether it runs."""
        if self._dry_run:
            return False  # a window that was opened to look must not sort anything by itself
        document = self.read()
        if document is None:
            return self.watching
        wanted = any(item["enabled"] and item["watch"] for item in document["sets"])
        if wanted and self.watching:
            self._watcher.poke()
        elif wanted:
            self._watcher = FolderWatcher(self.service, self.event.emit)
            self._watcher.start()
        elif self._watcher is not None:
            # It may be copying a big file. Let it finish without freezing the window. A
            # watcher started in the meantime waits for this one to give up the lock.
            self._watcher.stop(timeout=0)
            self._stopping = [item for item in [*self._stopping, self._watcher] if item.running]
            self._watcher = None
        return self.watching

    def shutdown(self) -> None:
        for watcher in [*self._stopping, *([self._watcher] if self._watcher else [])]:
            watcher.stop(timeout=30)


class FolderRulesMixin:
    """Mixin that adds Folder Rules to the main window.

    Watching starts from ``start_folder_rules``, which only the real app startup
    calls. Creating the window on its own never touches anybody's files.
    """

    _folder_rules: FolderRulesController | None = None
    _folder_rules_dialog: Any = None

    def _folder_rules_controller(self) -> FolderRulesController:
        if self._folder_rules is None:
            self._folder_rules = FolderRulesController(self, dry_run=bool(getattr(self, "_cli_dry_run", False)))
            self._folder_rules.event.connect(self._on_folder_rules_event)
            QApplication.instance().aboutToQuit.connect(self._folder_rules.shutdown)
        return self._folder_rules

    def start_folder_rules(self) -> None:
        """Begin watching if any saved folder asks for it."""
        if self._folder_rules_controller().sync():
            self._log(f"Folder Rules: watching {len(self._folder_rules.watched_folders())} folder(s)")
        self._update_tray_visibility()

    def _folder_rules_watching(self) -> bool:
        return self._folder_rules is not None and self._folder_rules.watching

    def _folder_rules_covers(self, folder: str) -> bool:
        """Tell Watch Mode which folders already have their own watched rules."""
        return self._folder_rules is not None and path_key(folder) in {
            path_key(item) for item in self._folder_rules.watched_folders()}

    def _open_folder_rules(self) -> None:
        if self._folder_rules_dialog is None:
            from unifile import shell_integration
            from unifile.dialogs.folder_rules import FolderRulesDialog
            controller = self._folder_rules_controller()
            if controller.read() is None:
                return
            self._folder_rules_dialog = FolderRulesDialog(
                controller.service, self, statuses=controller.statuses,
                startup=shell_integration if os.name == "nt" else None)
            self._folder_rules_dialog.saved.connect(self._on_folder_rules_saved)
            QApplication.instance().aboutToQuit.connect(self._close_folder_rules)
        self._folder_rules_dialog.show()
        self._folder_rules_dialog.raise_()
        self._folder_rules_dialog.activateWindow()

    def _close_folder_rules(self) -> None:
        if self._folder_rules_dialog is not None:
            self._folder_rules_dialog.keep_draft()
            self._folder_rules_dialog.wait()

    def _on_folder_rules_saved(self) -> None:
        self._folder_rules.sync()
        self._update_tray_visibility()

    def _toggle_folder_rules_pause(self) -> None:
        """Pause or resume every watched folder from the tray."""
        controller = self._folder_rules_controller()
        document = controller.read()
        if document is None:
            return
        document["paused"] = not document["paused"]
        if self._folder_rules_dialog is not None:
            self._folder_rules_dialog.chk_pause.setChecked(document["paused"])  # saves it too
        elif controller.service.store.save(document):
            controller.sync()
        self._log("Folder Rules paused" if document["paused"] else "Folder Rules resumed")

    def _on_folder_rules_event(self, kind: str, payload: Any) -> None:
        if kind == "run":
            self._log(f"Folder Rules: {payload.summary()}")
            for path, message in payload.failed:
                self._log(f"  {os.path.basename(path)}: {message}")
            ruleset = self._folder_rules.find(payload.set_id)
            texts = list(payload.notices)
            if ruleset and ruleset["notify"]:
                texts.append(payload.summary())
            if texts and self._tray and self._tray.isVisible():
                self._tray.showMessage("UniFile", "\n".join(texts[:4]), QSystemTrayIcon.MessageIcon.Information, 4000)
        elif payload[1]:
            ruleset = self._folder_rules.find(payload[0])
            text = f"{ruleset['name'] + ': ' if ruleset else ''}{payload[1]}"
            self._log(f"Folder Rules: {text}")
            if kind == "held" and self._tray and self._tray.isVisible():
                self._tray.showMessage("UniFile", text, QSystemTrayIcon.MessageIcon.Information, 8000)
        if self._folder_rules_dialog is not None:
            self._folder_rules_dialog.on_watch_event(kind, payload)
