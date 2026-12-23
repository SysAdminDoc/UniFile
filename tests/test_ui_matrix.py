"""Pointer-free offscreen UI matrix for themes, fonts, RTL, and accessibility."""

from __future__ import annotations

import os
import tempfile

import pytest
from PyQt6.QtCore import QPoint, QPointF, Qt, qInstallMessageHandler
from PyQt6.QtGui import QFont, QWheelEvent
from PyQt6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QWidget,
)

from unifile.config import THEMES, _build_theme_qss
from unifile.models import FileItem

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


@pytest.fixture
def main_window(qapp, qtbot, monkeypatch):
    from unifile.main_window import UniFile

    monkeypatch.setattr("unifile.config._cached_font_size", 13)
    # The real check answers from its own thread, now and then between a change and the layout that follows it.
    monkeypatch.setattr(UniFile, "_check_ai", lambda self: self._on_ai_checked(
        "off", "AI off", "Ollama isn't installed. Get it from ollama.com and start it. Until then, UniFile sorts "
        "by its rules."))
    window = UniFile()
    qtbot.addWidget(window)
    window.resize(1280, 800)
    window.show()
    return window


def _scan_done(window, count=12):
    window.cmb_op.setCurrentIndex(window.OP_FILES)
    window._content_stack.setCurrentIndex(0)
    window._hide_empty_state()
    window.file_items = []
    for number in range(count):
        item = FileItem()
        item.name = item.display_name = f"photo {number}.jpg"
        item.full_src = f"C:/photos/{item.name}"
        item.category = "Images"
        window.file_items.append(item)
    window.virtual_tbl.set_items(window.file_items, source_root="C:/photos", category_colors={})
    window._on_files_scan_done()


@pytest.mark.parametrize("theme_name", tuple(THEMES), ids=lambda value: value.lower().replace(" ", "-"))
def test_nothing_is_cut_in_the_main_window_at_1280_by_800(qapp, main_window, theme_name):
    window = main_window
    window._on_theme_changed(theme_name)

    def check(page):
        for _ in range(3):
            qapp.processEvents()
        assert (window.width(), window.height()) == (1280, 800)
        assert window.minimumSizeHint().width() <= 1280 and window.minimumSizeHint().height() <= 800, page
        assert not _layout_problems(window), page

    for mode in range(window.cmb_op.count()):
        window.cmb_op.setCurrentIndex(mode)
        check(window.cmb_op.itemText(mode))
    for index in range(1, window._content_stack.count()):
        window._content_stack.setCurrentIndex(index)
        check(type(window._content_stack.widget(index)).__name__)

    _scan_done(window)
    for control in (window.btn_map_toggle, window.btn_events, window.cmb_face_filter, window.prog_panel):
        control.show()  # everything a scan can add to the page
    check("after a scan")
    window._toast_timer.stop()
    window.lbl_toast.hide()
    shown = window.grab().toImage()
    for row in range(2):
        spot = QPoint(200, window.virtual_tbl.rowViewportPosition(row) + 4)
        assert shown.pixelColor(window.virtual_tbl.viewport().mapTo(window, spot)).lightness() < 128


def test_ampersands_show_in_buttons_and_menus(main_window):
    main_window.cmb_op.setCurrentIndex(main_window.OP_CAT)
    texts = [button.text() for button in main_window.findChildren(QAbstractButton)]
    texts += [action.text() for menu in main_window.findChildren(QMenu) for action in menu.actions()]
    assert "Scan && Categorize" in texts and "AI && Intelligence" in texts
    assert not [text for text in texts if " & " in text]


@pytest.mark.parametrize("height", [800, 690])
def test_a_short_screen_still_shows_files_after_a_scan(qapp, qtbot, main_window, height):
    window = main_window
    window.resize(1280, height)
    qtbot.wait(200)

    def files_in_view():
        return window.virtual_tbl.viewport().visibleRegion().boundingRect().height() // 40

    _scan_done(window)
    qtbot.wait(200)
    assert files_in_view() >= 4
    for _ in ("open the log", "close it again"):
        window.btn_toggle_log.click()
        qtbot.wait(50)
        assert files_in_view() >= 4
    for page in range(window._content_stack.count()):  # an opened page adds to the least height the window needs
        window._content_stack.setCurrentIndex(page)
        qapp.processEvents()
    assert window.height() == height


def test_results_come_into_view_after_a_scan(qapp, qtbot, main_window):
    bar = main_window._organizer_scroll.verticalScrollBar()
    main_window.cmb_op.setCurrentIndex(main_window.OP_FILES)
    qapp.processEvents()
    assert bar.value() == 0
    _scan_done(main_window)
    qtbot.waitUntil(lambda: bar.value() > 0)
    assert not main_window.btn_grid_toggle.visibleRegion().isEmpty()


def test_file_info_opens_with_the_selected_file(main_window, tmp_path):
    _scan_done(main_window)
    main_window.btn_preview_toggle.click()
    assert main_window.preview_panel.isVisibleTo(main_window)
    main_window.btn_preview_toggle.click()
    chosen = tmp_path / "photo 3.txt"
    chosen.write_text("x", encoding="utf-8")
    main_window.file_items[3].full_src = str(chosen)
    main_window.virtual_tbl.selectRow(3)
    main_window.btn_preview_toggle.click()
    assert main_window.preview_panel.lbl_preview_name.text() == "photo 3.txt"


def test_the_wheel_does_not_change_a_setting_below_the_pointer(qapp, main_window):
    main_window.cmb_op.setCurrentIndex(main_window.OP_FILES)
    qapp.processEvents()
    source = main_window.cmb_pc_src
    chosen = source.currentIndex()
    main_window.txt_pc_src.setFocus()
    middle = QPointF(source.rect().center())
    turn = QWheelEvent(middle, source.mapToGlobal(middle), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                       Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    qapp.sendEvent(source, turn)
    assert source.currentIndex() == chosen
    assert not turn.isAccepted()  # so Qt hands it on to the page


def test_a_message_shows_without_scrolling_on_every_page(qapp, main_window):
    toast = main_window.lbl_toast
    for page in range(main_window._content_stack.count()):
        main_window._content_stack.setCurrentIndex(page)
        qapp.processEvents()
        main_window._show_scan_toast("UniFile stopped in the middle of a run. " * 4)
        qapp.processEvents()
        assert toast.visibleRegion().boundingRect() == toast.rect(), page
        toast.hide()
