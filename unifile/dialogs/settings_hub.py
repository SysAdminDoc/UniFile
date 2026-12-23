"""UniFile — Unified Settings Hub.

A single tabbed dialog that hosts all the existing settings dialogs as tabs
instead of forcing users to navigate a nested Tools > AI & Intelligence menu.

Each tab embeds a *launcher* button plus a short description rather than
reimplementing every settings pane. This keeps the code change surgical
while giving users a single discoverable entry point for configuration.
"""
from __future__ import annotations

import os

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from unifile.config import _PC_SCAN_CACHE_DB, get_active_stylesheet, get_active_theme
from unifile.dialogs.common import build_dialog_header
from unifile.i18n import switch_language, translate
from unifile.plain_text import QInputDialog, QLabel, QMessageBox
from unifile.sqlite_policy import connect_sqlite


def _section(title: str, description: str, actions: list[tuple[str, str, callable]],
             theme: dict) -> QWidget:
    """Build one settings panel: heading, description, and a list of launcher
    buttons. `actions` is a list of (button_label, hint_below_button, on_click)."""
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(12)

    lbl_title = QLabel(translate(title))
    lbl_title.setProperty('_unifile_translation_source', title)
    lbl_title.setStyleSheet(
        f"color: {theme['fg_bright']}; font-size: 15px; font-weight: 700;"
    )
    lay.addWidget(lbl_title)

    lbl_desc = QLabel(description)
    lbl_desc.setWordWrap(True)
    lbl_desc.setStyleSheet(f"color: {theme['muted']}; font-size: 12px;")
    lay.addWidget(lbl_desc)

    # Divider line for visual separation
    divider = QFrame()
    divider.setFrameShape(QFrame.Shape.HLine)
    divider.setStyleSheet(f"color: {theme['btn_bg']};")
    lay.addWidget(divider)

    for label, hint, handler in actions:
        row = QHBoxLayout()
        row.setSpacing(12)
        btn = QPushButton(translate(label))
        btn.setProperty('_unifile_translation_source', label)
        btn.setProperty("class", "primary")
        btn.setMinimumWidth(220)
        btn.clicked.connect(handler)
        row.addWidget(btn)
        lbl_hint = QLabel(hint)
        lbl_hint.setWordWrap(True)
        lbl_hint.setStyleSheet(f"color: {theme['muted']}; font-size: 11px;")
        row.addWidget(lbl_hint, 1)
        lay.addLayout(row)

    lay.addStretch()
    return w


class SettingsHubDialog(QDialog):
    """Single discoverable entry point for every UniFile configuration dialog.

    The existing individual dialogs keep working standalone; this hub just
    aggregates them behind a single tabbed UI so users don't have to hunt
    through the menubar to find a setting.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(translate("UniFile Settings"))
        self.setMinimumSize(700, 520)
        self.setStyleSheet(get_active_stylesheet())
        self._parent = parent
        self._build_ui()

    def _build_ui(self):
        _t = get_active_theme()
        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        lay.setContentsMargins(18, 18, 18, 18)

        lay.addWidget(build_dialog_header(
            _t,
            "Configuration",
            translate("UniFile Settings"),
            "One entry point for every configurable surface in UniFile. "
            "Choose a category on the left, then launch the detailed dialog."
        ))

        self.tabs = QTabWidget()
        self.tabs.setTabPosition(QTabWidget.TabPosition.West)
        self.tabs.setDocumentMode(True)
        lay.addWidget(self.tabs, 1)

        self._tab_labels = (
            "AI", "Cloud Remotes", "Photo & Media", "Rules & Learning", "System", "Tools",
        )
        self.tabs.addTab(self._tab_ai(_t), translate(self._tab_labels[0]))
        self.tabs.addTab(self._tab_cloud(_t), translate(self._tab_labels[1]))
        self.tabs.addTab(self._tab_photo(_t), translate(self._tab_labels[2]))
        self.tabs.addTab(self._tab_rules(_t), translate(self._tab_labels[3]))
        self.tabs.addTab(self._tab_system(_t), translate(self._tab_labels[4]))
        self.tabs.addTab(self._tab_tools(_t), translate(self._tab_labels[5]))

        footer = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        footer.rejected.connect(self.reject)
        # Re-label for clarity
        done_button = footer.button(QDialogButtonBox.StandardButton.Close)
        done_button.setText(translate("Done"))
        done_button.setProperty('_unifile_translation_source', 'Done')
        lay.addWidget(footer)

    def changeEvent(self, event: QEvent):
        """Keep existing launcher controls in sync with a runtime locale switch."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()

    def _retranslate_ui(self):
        """Refresh controls carrying an explicit source-string property."""
        if not hasattr(self, 'tabs'):
            return
        for widget in self.findChildren((QLabel, QPushButton)):
            source = widget.property('_unifile_translation_source')
            if source:
                widget.setText(translate(str(source)))
        for index, source in enumerate(getattr(self, '_tab_labels', ())):
            self.tabs.setTabText(index, translate(source))
        self.setWindowTitle(translate("UniFile Settings"))

    # ── Tab builders ─────────────────────────────────────────────────────────

    def _tab_ai(self, theme: dict) -> QWidget:
        return _section(
            "AI & Intelligence",
            "Configure local LLM backends, cloud providers, vision models, "
            "semantic search, and adaptive learning.",
            [
                ("Ollama Settings…",
                 "Server URL, default model, timeout, vision + content extraction.",
                 self._open_ollama),
                ("AI Providers…",
                 "Add OpenAI-compatible / Groq / LM Studio endpoints with priority fallback.",
                 self._open_providers),
                ("Provider Health…",
                 "Review local latency, error rate, token usage, estimated cost, and recent trends.",
                 self._open_provider_health),
                ("Semantic Search…",
                 "Natural-language query panel powered by embeddings.",
                 self._open_semantic_search),
                ("Semantic Search Settings…",
                 "Embedding model + similarity threshold for the search index.",
                 self._open_semantic_settings),
                ("Whisper Audio Transcription…",
                 "Pick a Whisper model size for audio → text extraction.",
                 self._open_whisper),
                ("Adaptive Learning Stats…",
                 "View patterns learned from your corrections and clear the learner.",
                 self._open_learning),
                ("Confidence Tiers…",
                 "Set auto-apply and review thresholds separately for each scan profile.",
                 self._open_confidence_tiers),
            ],
            theme,
        )

    def _tab_photo(self, theme: dict) -> QWidget:
        return _section(
            "Photo & Media",
            "Face recognition, EXIF geocoding, blur detection, and media "
            "metadata lookup providers.",
            [
                ("Photo Library Settings…",
                 "Enable face DB, EXIF-based folder structure, scene tagging, "
                 "and open the Face Manager from within this panel.",
                 self._open_photo),
                ("XMP Sidecars…",
                 "Save categories and tags in a small file next to each one, for other apps to read.",
                 self._open_sidecars),
            ],
            theme,
        )

    def _tab_cloud(self, theme: dict) -> QWidget:
        return _section(
            "Cloud Storage",
            "Use a user-installed rclone configuration for read-only remote listings, "
            "filtered local downloads, and explicit XMP sidecar sync-back. Local OneDrive, "
            "Dropbox, Google Drive, and iCloud folders are also checked for placeholders.",
            [
                ("Configure Cloud Remotes…",
                 "No credentials are stored by UniFile. Listing is read-only until you choose a download action.",
                 self._open_cloud_remotes),
            ],
            theme,
        )

    def _tab_rules(self, theme: dict) -> QWidget:
        return _section(
            "Rules, Learning & Automation",
            "User-defined classification rules, CSV sort rules, and watched "
            "folders that auto-organize new files.",
            [
                ("Folder Rules…",
                 "Give a folder its own rules and keep it sorted, by hand or by itself.",
                 self._open_folder_rules),
                ("Custom Categories…",
                 "Add or edit the category keywords used by the classifier.",
                 self._open_categories),
                ("Rules Editor…",
                 "Define if/then classification rules with visual condition builder.",
                 self._open_rules),
                ("Natural Language Rules…",
                 "Describe one local routing rule, review the action DAG, and approve moves explicitly.",
                 self._open_natural_rules),
                ("CSV Sort Rules…",
                 "Bulk import/export extension → category mappings via spreadsheet.",
                 self._open_csv_rules),
                ("Scheduler…",
                 "Create recurring scheduled scans via Windows Task Scheduler.",
                 self._open_schedule),
                ("Watch Mode History…",
                 "Review events from folders being watched for new files.",
                 self._open_watch),
            ],
            theme,
        )

    def _tab_system(self, theme: dict) -> QWidget:
        return _section(
            "System & Safety",
            "Color theme, font size, language, protected system paths, plugin manager, and "
            "category presets (preset packs for different user profiles).",
            [
                ("Color Theme…",
                 "Switch between Steam Dark, Catppuccin, OLED Black, High Contrast, and more.",
                 self._open_theme),
                ("Accessibility…",
                 "Adjust the base UI font size (8–20 px) with a live preview.",
                 self._open_accessibility),
                ("Keyboard Shortcuts…",
                 "Review every binding and reassign shortcuts without Windows conflicts.",
                 self._open_shortcuts),
                ("Language…",
                 "Choose the UI language. Place .qm translation files in the translations folder.",
                 self._open_language),
                ("Layout Direction…",
                 "Use automatic language direction, left-to-right, or right-to-left BiDi layout.",
                 self._open_layout_direction),
                ("Protected Paths…",
                 "Folders and filenames that UniFile will never move or delete.",
                 self._open_protected),
                ("Disk Space Protection…",
                 "Block bulk applies below a configurable free-space floor (default 500 MB).",
                 self._open_disk_space),
                ("Background Scan Throttle…",
                 "Pace filesystem scans and pause them on battery power by default.",
                 self._open_scan_throttle),
                ("Thumbnail Cache…",
                 "Set the shared mmap-backed thumbnail cache cap or clear cached previews.",
                 self._open_thumbnail_cache),
                ("Plugin Manager…",
                 "Review installed plugins; enable or disable individually.",
                 self._open_plugins),
                ("Shell Integration…",
                 "Install 'Organize with UniFile' on folder right-click in Explorer.",
                 self._open_shell),
            ],
            theme,
        )

    def _tab_tools(self, theme: dict) -> QWidget:
        return _section(
            "Power Tools",
            "Utilities for advanced file management and search.",
            [
                ("Archive Content Indexer…",
                 "Index files inside .zip / .7z / .rar / .tar archives for search.",
                 self._open_archive_indexer),
                ("Saved Searches…",
                 "Save named Smart Views — replaying a query in one click.",
                 self._open_saved_searches),
                ("Inbox / Quick Capture…",
                 "Designate a folder as Inbox; files placed there appear as a badge.",
                 self._open_inbox),
                ("Backup Tag Library…",
                 "Export tag database, config, and checksums to a timestamped ZIP.",
                 self._backup_library),
                ("Restore Tag Library…",
                 "Import a previous backup; a pre-restore snapshot is created first.",
                 self._restore_library),
                ("Clear File Scan Cache…",
                 "Delete cached classification results so the next scan re-evaluates "
                 "all files from scratch.  Useful after changing profiles or rules.",
                 self._clear_scan_cache),
                ("Export Diagnostics…",
                 "Create a redacted ZIP with version, platform, provider status, and recent logs.",
                 self._export_diagnostics),
            ],
            theme,
        )

    # ── Launchers — call through to the existing parent window slots so
    # every dialog stays backed by the same settings files. ──────────────────

    def _parent_or_self(self):
        return self._parent if self._parent is not None else self

    def _call(self, method_name: str):
        """Delegate to the main window slot, falling back to a friendly
        in-hub message if the parent doesn't expose it (e.g. standalone
        dialog usage in a test)."""
        target = self._parent
        fn = getattr(target, method_name, None)
        if callable(fn):
            fn()
        else:
            _t = get_active_theme()
            # Non-blocking feedback — just highlight the missing hook
            # visually by flashing the window title briefly.
            self.setWindowTitle("UniFile Settings  —  (slot not available)")

    # AI tab
    def _open_ollama(self):           self._call('_open_ollama_settings')
    def _open_providers(self):        self._call('_open_ai_providers')
    def _open_provider_health(self):  self._call('_open_provider_health')
    def _open_semantic_search(self):  self._call('_open_semantic_search')
    def _open_semantic_settings(self):self._call('_open_semantic_settings')
    def _open_whisper(self):          self._call('_open_whisper_settings')
    def _open_learning(self):         self._call('_open_learning_stats')
    def _open_confidence_tiers(self):  self._call('_open_confidence_tiers')

    # Photo tab
    def _open_cloud_remotes(self):
        from unifile.dialogs.cloud_remotes import CloudRemotesDialog
        CloudRemotesDialog(self).exec()

    def _open_photo(self):            self._call('_open_photo_settings')
    def _open_sidecars(self):         self._call('_open_sidecar_settings')

    # Rules tab
    def _open_folder_rules(self):     self._call('_open_folder_rules')
    def _open_categories(self):       self._call('_open_custom_cats')
    def _open_rules(self):            self._call('_open_rule_editor')
    def _open_natural_rules(self):    self._call('_open_natural_language_rules')
    def _open_csv_rules(self):        self._call('_open_sort_rules')
    def _open_schedule(self):         self._call('_open_schedule_dialog')
    def _open_watch(self):            self._call('_open_watch_history')

    # System tab
    def _open_theme(self):            self._call('_open_theme_picker')
    def _open_accessibility(self):    self._call('_open_accessibility')
    def _open_shortcuts(self):        self._call('_open_shortcuts_dialog')
    def _open_protected(self):        self._call('_open_protected_paths')
    def _open_disk_space(self):       self._call('_open_disk_space_settings')
    def _open_scan_throttle(self):     self._call('_open_scan_throttle_settings')
    def _open_thumbnail_cache(self):   self._call('_open_thumbnail_cache_settings')
    def _open_plugins(self):          self._call('_open_plugin_manager')
    def _open_shell(self):            self._call('_open_shell_integration')

    def _open_language(self):
        from unifile.i18n import get_available_languages, get_current_language
        langs = get_available_languages()
        current = get_current_language()
        chosen, ok = QInputDialog.getItem(
            self, translate("Language"), translate("Select UI language"),
            langs, langs.index(current) if current in langs else 0, False)
        if ok and chosen != current:
            app = QApplication.instance()
            if app is None or not switch_language(app, chosen):
                QMessageBox.warning(
                    self,
                    translate("Language Changed"),
                    f"Could not load the '{chosen}' translation catalog.",
                )
                return
            self._retranslate_ui()
            message = translate(
                "Language set to '%1'. New dialogs use the selected locale; restart UniFile to refresh all open views."
            ).replace('%1', chosen)
            QMessageBox.information(self, translate("Language Changed"), message)

    def _open_layout_direction(self):
        from unifile.i18n import (
            apply_layout_direction,
            get_layout_direction_preference,
            set_layout_direction_preference,
        )

        labels = {
            'auto': "Automatic (follow language)",
            'ltr': "Left to right",
            'rtl': "Right to left",
        }
        values = list(labels)
        current = get_layout_direction_preference()
        chosen, ok = QInputDialog.getItem(
            self,
            translate("Layout Direction"),
            translate("Choose how UniFile lays out text and controls:"),
            [labels[value] for value in values],
            values.index(current),
            False,
        )
        if not ok:
            return
        preference = values[[labels[value] for value in values].index(chosen)]
        set_layout_direction_preference(preference)
        app = QApplication.instance()
        if app is not None:
            apply_layout_direction(app)

    # Tools tab
    def _open_archive_indexer(self):  self._call('_open_archive_indexer')
    def _open_saved_searches(self):   self._call('_open_saved_searches')
    def _open_inbox(self):            self._call('_open_inbox')

    def _export_diagnostics(self):
        from unifile.diagnostics import default_diagnostics_path, export_diagnostics_zip

        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Diagnostics",
            default_diagnostics_path(),
            "ZIP Files (*.zip)",
        )
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        try:
            written = export_diagnostics_zip(path)
            QMessageBox.information(
                self,
                "Diagnostics Exported",
                f"Saved redacted diagnostics bundle:\n{written}",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Diagnostics Export Failed", str(exc))

    def _backup_library(self):
        from pathlib import Path as _Path

        from unifile.config import _APP_DATA_DIR
        from unifile.tagging.db import export_library_backup, make_engine

        dest = QFileDialog.getExistingDirectory(self, "Select Backup Destination")
        if not dest:
            return
        lib_root = getattr(self._parent, '_tag_lib_root', None) if self._parent else None
        if not lib_root:
            QMessageBox.warning(self, "Backup", "No tag library is currently loaded.")
            return
        db_path = _Path(lib_root) / '.unifile' / 'unifile_tags.sqlite'
        if not db_path.is_file():
            QMessageBox.warning(self, "Backup", "Tag library database not found.")
            return
        try:
            engine = make_engine(str(db_path))
            zip_path = export_library_backup(engine, _Path(dest),
                                             config_dir=_Path(_APP_DATA_DIR))
            engine.dispose()
            QMessageBox.information(self, "Backup Complete",
                                   f"Tag library backed up to:\n{zip_path}")
        except Exception as exc:
            QMessageBox.warning(self, "Backup Failed", str(exc))

    def _restore_library(self):
        from pathlib import Path as _Path

        from unifile.config import _APP_DATA_DIR
        from unifile.tagging.db import make_engine, restore_library_backup, verify_library_backup

        path, _ = QFileDialog.getOpenFileName(
            self, "Select Backup ZIP", "", "ZIP Files (*.zip)")
        if not path:
            return
        ok, msg = verify_library_backup(_Path(path))
        if not ok:
            QMessageBox.warning(self, "Invalid Backup", msg)
            return
        answer = QMessageBox.question(
            self, "Restore Tag Library",
            "This will replace your current tag library with the backup contents.\n"
            "A pre-restore snapshot will be created first.\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        lib_root = getattr(self._parent, '_tag_lib_root', None) if self._parent else None
        if not lib_root:
            QMessageBox.warning(self, "Restore", "No tag library is currently loaded.")
            return
        db_path = _Path(lib_root) / '.unifile' / 'unifile_tags.sqlite'
        try:
            engine = make_engine(str(db_path))
            restore_library_backup(engine, _Path(path),
                                   config_dir=_Path(_APP_DATA_DIR))
            QMessageBox.information(self, "Restore Complete",
                                   "Tag library restored. Restart UniFile to load the restored data.")
        except Exception as exc:
            QMessageBox.warning(self, "Restore Failed", str(exc))

    def _clear_scan_cache(self):
        """Count entries then ask for confirmation before wiping the scan cache."""
        count = 0
        if os.path.isfile(_PC_SCAN_CACHE_DB):
            try:
                con = connect_sqlite(_PC_SCAN_CACHE_DB, check_same_thread=True)
                row = con.execute("SELECT COUNT(*) FROM scan_cache").fetchone()
                count = row[0] if row else 0
                con.close()
            except Exception:
                pass

        if count == 0:
            QMessageBox.information(self, "Scan Cache", "The scan cache is already empty.")
            return

        answer = QMessageBox.question(
            self, "Clear File Scan Cache",
            f"Delete {count:,} cached classification result(s)?\n\n"
            "The next scan will re-classify every file from scratch.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        try:
            con = connect_sqlite(_PC_SCAN_CACHE_DB, check_same_thread=True)
            con.execute("DELETE FROM scan_cache")
            con.commit()
            con.close()
            QMessageBox.information(
                self, "Scan Cache Cleared",
                f"Removed {count:,} cached result(s)."
            )
        except Exception as exc:
            QMessageBox.warning(self, "Error", f"Could not clear cache:\n{exc}")
