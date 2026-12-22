"""Pointer-free offscreen UI matrix for themes, fonts, RTL, and accessibility."""

from __future__ import annotations

import os
import tempfile

import pytest
from PyQt6.QtCore import QPoint, Qt, qInstallMessageHandler
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QWidget,
)

from unifile.config import THEMES, _build_theme_qss

_KNOWN_OFFSCREEN_MESSAGES = (
    "QFontDatabase: Cannot find font directory",
    "This plugin does not support propagateSizeHints()",
)


def _folder_rules_window():
    """Return the Folder Rules window with one filled-in rule, away from the real rules."""
    from unifile.dialogs.folder_rules import FolderRulesDialog
    from unifile.folder_rules import Activity, FolderRules, RuleStore, new_set
    from unifile.folder_rules.packs import pack_rules

    home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    service = FolderRules(RuleStore(os.path.join(home.name, "rules.json")),
                          Activity(os.path.join(home.name, "rules.sqlite")))
    ruleset = new_set(home.name, "Downloads")
    ruleset["rules"] = pack_rules("Tidy Downloads")
    service.store.save({"sets": [ruleset], "tags": []})
    window = FolderRulesDialog(service)
    window.home = home
    return window


def _panel_factories():
    from unifile.dialogs.archive_indexer_dialog import ArchiveIndexerDialog
    from unifile.dialogs.cleanup import CleanupPanel
    from unifile.dialogs.cloud_remotes import CloudRemotesDialog
    from unifile.dialogs.duplicates import DuplicatePanel
    from unifile.dialogs.media_lookup import MediaLookupPanel
    from unifile.dialogs.saved_searches_dialog import SavedSearchesDialog
    from unifile.dialogs.tag_library import TagLibraryPanel
    from unifile.dialogs.theme import ThemePickerDialog
    from unifile.dialogs.tools import PluginManagerDialog
    from unifile.dialogs.virtual_library_panel import VirtualLibraryPanel
    from unifile.stats_panel import StatsPanel

    return (
        ("tag-library", TagLibraryPanel),
        ("cleanup", CleanupPanel),
        ("duplicates", DuplicatePanel),
        ("media", MediaLookupPanel),
        ("plugins", PluginManagerDialog),
        ("theme", ThemePickerDialog),
        ("saved-searches", SavedSearchesDialog),
        ("archive", ArchiveIndexerDialog),
        ("cloud", CloudRemotesDialog),
        ("virtual-library", VirtualLibraryPanel),
        ("stats", StatsPanel),
        ("folder-rules", _folder_rules_window),
    )


def _interactive_children(widget: QWidget):
    control_types = (
        QAbstractButton,
        QAbstractItemView,
        QAbstractSlider,
        QAbstractSpinBox,
        QComboBox,
        QLineEdit,
        QPlainTextEdit,
        QTextEdit,
    )
    return [child for child in widget.findChildren(QWidget)
            if isinstance(child, control_types)]


def _render_and_assert(widget: QWidget, app: QApplication, width: int = 1280, height: int = 900):
    minimum = widget.minimumSizeHint()
    assert minimum.width() <= 1600, f"{type(widget).__name__} minimum width is {minimum.width()}"
    assert minimum.height() <= 1200, f"{type(widget).__name__} minimum height is {minimum.height()}"
    widget.resize(max(width, minimum.width()), max(height, minimum.height()))
    widget.show()
    app.processEvents()

    pixmap = widget.grab()
    assert not pixmap.isNull(), type(widget).__name__
    image = pixmap.toImage()
    samples = []
    x_step = max(1, image.width() // 32)
    y_step = max(1, image.height() // 32)
    for y in range(0, image.height(), y_step):
        for x in range(0, image.width(), x_step):
            color = image.pixelColor(x, y)
            samples.append((color.red(), color.green(), color.blue(), color.alpha()))
    assert len(set(samples)) >= 3, f"{type(widget).__name__} rendered blank or unchanged"

    direct_children = [child for child in widget.findChildren(QWidget)
                       if child.parentWidget() is widget and child.isVisible()]
    for child in direct_children:
        assert widget.rect().contains(child.geometry()), (
            f"{type(widget).__name__} child {type(child).__name__} overflows "
            f"{widget.size()}: {child.geometry()}"
        )
    for child in _interactive_children(widget):
        assert child.accessibleName(), (
            f"{type(widget).__name__} missing accessible name for "
            f"{type(child).__name__} ({child.objectName()})"
        )
        assert child.accessibleDescription(), (
            f"{type(widget).__name__} missing accessible description for "
            f"{child.accessibleName()}"
        )
    widget.hide()


@pytest.mark.parametrize("theme_name", tuple(THEMES), ids=lambda value: value.lower().replace(" ", "-"))
@pytest.mark.parametrize("font_size", (8, 20))
@pytest.mark.parametrize(
    "factory_name,factory",
    _panel_factories(),
    ids=[name for name, _factory in _panel_factories()],
)
def test_major_panels_render_across_themes_and_font_extremes(
    qapp, qtbot, theme_name, font_size, factory_name, factory
):
    app = qapp
    previous_font = app.font()
    previous_direction = app.layoutDirection()
    previous_style = app.styleSheet()
    app.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    font = QFont(previous_font)
    font.setPointSize(font_size)
    app.setFont(font)
    app.setStyleSheet(_build_theme_qss(THEMES[theme_name], font_size))
    messages = []
    previous_handler = qInstallMessageHandler(
        lambda _kind, _context, message: messages.append(message)
    )
    try:
        widget = factory()
        qtbot.addWidget(widget)
        _render_and_assert(widget, app)
        unexpected_messages = [
            message for message in messages
            if not message.startswith(_KNOWN_OFFSCREEN_MESSAGES)
        ]
        assert not unexpected_messages, (
            f"Qt warnings for {factory_name}/{theme_name}/{font_size}: "
            f"{unexpected_messages}"
        )
    finally:
        qInstallMessageHandler(previous_handler)
        app.setStyleSheet(previous_style)
        app.setFont(previous_font)
        app.setLayoutDirection(previous_direction)


@pytest.mark.parametrize(
    "factory_name,factory",
    _panel_factories(),
    ids=[name for name, _factory in _panel_factories()],
)
@pytest.mark.parametrize("font_size", (8, 20))
def test_major_panels_render_in_rtl_layout(
    qapp, qtbot, factory_name, factory, font_size
):
    app = qapp
    previous_font = app.font()
    previous_direction = app.layoutDirection()
    previous_style = app.styleSheet()
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    font = QFont(previous_font)
    font.setPointSize(font_size)
    app.setFont(font)
    app.setStyleSheet(_build_theme_qss(THEMES["High Contrast"], font_size))
    messages = []
    previous_handler = qInstallMessageHandler(
        lambda _kind, _context, message: messages.append(message)
    )
    try:
        widget = factory()
        qtbot.addWidget(widget)
        widget.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        _render_and_assert(widget, app)
        unexpected_messages = [
            message for message in messages
            if not message.startswith(_KNOWN_OFFSCREEN_MESSAGES)
        ]
        assert not unexpected_messages, (
            f"Qt warnings for RTL/{factory_name}/{font_size}: "
            f"{unexpected_messages}"
        )
    finally:
        qInstallMessageHandler(previous_handler)
        app.setStyleSheet(previous_style)
        app.setFont(previous_font)
        app.setLayoutDirection(previous_direction)


@pytest.mark.parametrize("theme_name", tuple(THEMES), ids=lambda value: value.lower().replace(" ", "-"))
@pytest.mark.parametrize("font_size", (8, 20))
def test_main_window_renders_across_themes_and_font_extremes(
    qapp, qtbot, theme_name, font_size
):
    from unifile.main_window import UniFile

    app = qapp
    previous_font = app.font()
    previous_direction = app.layoutDirection()
    previous_style = app.styleSheet()
    app.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    font = QFont(previous_font)
    font.setPointSize(font_size)
    app.setFont(font)
    app.setStyleSheet(_build_theme_qss(THEMES[theme_name], font_size))
    messages = []
    previous_handler = qInstallMessageHandler(
        lambda _kind, _context, message: messages.append(message)
    )
    try:
        window = UniFile()
        qtbot.addWidget(window)
        _render_and_assert(window, app, width=1440, height=900)
        unexpected_messages = [
            message for message in messages
            if not message.startswith(_KNOWN_OFFSCREEN_MESSAGES)
        ]
        assert not unexpected_messages, (
            f"Qt warnings for main window/{theme_name}/{font_size}: "
            f"{unexpected_messages}"
        )
    finally:
        qInstallMessageHandler(previous_handler)
        app.setStyleSheet(previous_style)
        app.setFont(previous_font)
        app.setLayoutDirection(previous_direction)


def _settings_dialogs():
    from unifile.dialogs.settings import (
        ConfidenceTiersDialog,
        ModelManagerDialog,
        OllamaSettingsDialog,
        PhotoSettingsDialog,
    )
    from unifile.dialogs.tools import UndoTimelineDialog

    return (OllamaSettingsDialog, PhotoSettingsDialog, UndoTimelineDialog, ModelManagerDialog, ConfidenceTiersDialog)


def _layout_problems(window: QWidget) -> list[str]:
    """Controls on top of each other, and texts with less room than they need."""
    problems = []
    seen = []
    for child in window.findChildren(QWidget):
        parent = child.parentWidget()
        if (not isinstance(child, (QAbstractButton, QAbstractItemView, QAbstractSlider, QAbstractSpinBox,
                                   QComboBox, QLineEdit, QLabel))
                or not child.isVisible() or isinstance(parent, (QComboBox, QAbstractSpinBox, QAbstractItemView))):
            continue
        name = child.accessibleName() or (child.text() if hasattr(child, "text") else type(child).__name__)
        if isinstance(child, (QAbstractButton, QLabel)) and child.text():
            wraps = isinstance(child, QLabel) and child.wordWrap()
            if not wraps and child.width() < child.sizeHint().width() - 1:
                problems.append(f"{name!r} is cut: {child.width()} of {child.sizeHint().width()} px wide")
            needed = child.heightForWidth(child.width()) if wraps else child.fontMetrics().height()
            if child.height() < needed - 1:
                problems.append(f"{name!r} is cut: {child.height()} of {needed} px high")
        area = child.visibleRegion().boundingRect().translated(child.mapTo(window, QPoint(0, 0)))
        for other, other_name, other_area in seen:
            shared = area.intersected(other_area)
            if shared.width() > 1 and shared.height() > 1 and not (
                    other.isAncestorOf(child) or child.isAncestorOf(other)):
                problems.append(f"{name!r} overlaps {other_name!r}")
        seen.append((child, name, area))
    return problems


@pytest.mark.parametrize("font_size", (8, 13, 20))
@pytest.mark.parametrize("dialog", _settings_dialogs(), ids=lambda kind: kind.__name__)
def test_settings_dialogs_fit_a_720p_screen(qapp, qtbot, monkeypatch, tmp_path, dialog, font_size):
    monkeypatch.setattr("unifile.config._cached_font_size", font_size)
    previous = qapp.styleSheet()
    qapp.setStyleSheet(_build_theme_qss(THEMES["Steam Dark"], font_size))
    try:
        window = dialog()
        qtbot.addWidget(window)
        window.show()
        assert window.minimumSizeHint().height() <= 640 and window.minimumSizeHint().width() <= 1280
        window.resize(min(window.width(), 1280), min(window.height(), 640))  # the taskbar and title bar take the rest
        tabs = window.findChild(QTabWidget)
        for index in range(tabs.count() if tabs else 1):
            if tabs:
                tabs.setCurrentIndex(index)
            qapp.processEvents()
            assert not _layout_problems(window)
        for area in window.findChildren(QScrollArea):
            assert area.widget().height() <= area.viewport().height() or area.verticalScrollBar().maximum() > 0
        for child in _interactive_children(window):
            assert child.accessibleName() and child.accessibleDescription(), child
    finally:
        qapp.setStyleSheet(previous)
