"""System-tray wiring — extracted from `main_window.py` in v9.3.10.

The tray mixin owns the `self._tray` attribute (a `QSystemTrayIcon` or `None`)
and the four methods that manipulate it. WatchMixin (separate file) reads
`self._tray` but never mutates it — the tray is the source of truth for
"am I running in reduce-to-tray mode?".

Kept out of WatchMixin because the tray lives even when watch mode is off:
you can still get there via "Show UniFile" / "Exit" menu entries.
"""
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from unifile.config import get_active_stylesheet


class TrayMixin:
    """Mixin providing system-tray setup and lifecycle.

    Expected attributes on the composed class:
      - `self._watch_manager` (TrayMixin reads it only in `_tray_exit`)
      - `self._save_settings()` method
      - `self._watch_pause()` method (wired from the tray menu; provided
        by `WatchMixin`)
    """

    _in_tray = False
    _exiting = False

    def _setup_tray(self):
        """Set up the system tray icon for watch mode."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self._tray = QSystemTrayIcon(self)
        self._tray.setToolTip("UniFile")
        # Use app icon if available
        icon = self.windowIcon()
        if not icon.isNull():
            self._tray.setIcon(icon)
        else:
            self._tray.setIcon(self.style().standardIcon(
                self.style().StandardPixmap.SP_ComputerIcon))
        # Tray menu
        tray_menu = QMenu()
        tray_menu.setStyleSheet(get_active_stylesheet())
        act_show = tray_menu.addAction("Show UniFile")
        act_show.triggered.connect(self._tray_show)
        act_pause = tray_menu.addAction("Pause Watch")
        act_pause.triggered.connect(self._watch_pause)
        tray_menu.addSeparator()
        tray_menu.addAction("Folder Rules...").triggered.connect(lambda: self._open_folder_rules())
        tray_menu.addAction("Pause or resume Folder Rules").triggered.connect(
            lambda: self._toggle_folder_rules_pause())
        tray_menu.addSeparator()
        act_exit = tray_menu.addAction("Exit")
        act_exit.triggered.connect(self._tray_exit)
        self._tray.setContextMenu(tray_menu)
        self._tray.activated.connect(self._on_tray_activated)

    def _works_in_background(self) -> bool:
        """Return whether closing the window should leave UniFile in the tray."""
        if self._exiting:  # quitting closes the window first, and that mustn't stop it
            return False
        watching = getattr(self, "_folder_rules_watching", None)
        return bool(self._watch_manager and self._watch_manager.is_active) or bool(watching and watching())

    def _update_tray_visibility(self):
        """Show the tray icon while UniFile works in the background or hides there."""
        if self._tray:
            self._tray.setVisible(self._in_tray or self._works_in_background())

    def _stay_in_tray(self) -> bool:
        """Keep running without a window. Returns False when there is no tray."""
        if not self._tray:
            return False
        # Otherwise closing a dialog opened from the tray would end the program.
        QApplication.instance().setQuitOnLastWindowClosed(False)
        self._in_tray = True
        self.hide()
        self._tray.show()
        return True

    def _on_tray_activated(self, reason):
        """Show window on tray icon double-click."""
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._tray_show()

    def _tray_show(self):
        """Restore window from system tray."""
        self._in_tray = False
        QApplication.instance().setQuitOnLastWindowClosed(True)
        self._update_tray_visibility()
        self.showNormal()
        self.activateWindow()

    def _tray_exit(self):
        """Exit the application from tray."""
        self._exiting = True
        if self._watch_manager and self._watch_manager.is_active:
            self._watch_manager.stop()
        self._save_settings()
        QApplication.instance().quit()
