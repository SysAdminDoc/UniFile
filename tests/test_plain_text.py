"""Text from files, tags and the web is shown as it is, never as HTML that loads a picture."""
import pytest
from PyQt6 import QtWidgets
from PyQt6.QtCore import QModelIndex, Qt, QTimer
from PyQt6.QtGui import QColor, QImage, QTextDocument

from tests.test_ui_matrix import main_window  # noqa: F401  (a fixture)
from unifile.models import FileItem
from unifile.plain_text import QInputDialog, QLabel, QMessageBox, plain

PINK = QColor(255, 0, 255)


@pytest.fixture
def tag(tmp_path):
    """HTML for a pink picture. Any pink on screen means that Qt opened the file."""
    image = QImage(60, 60, QImage.Format.Format_RGB32)
    image.fill(PINK)
    assert image.save(str(tmp_path / "pink.png"))
    return f'a <img src="{(tmp_path / "pink.png").as_uri()}"> b'


def shows_the_picture(widget):
    image = widget.grab().toImage()
    return any(image.pixelColor(x, y) == PINK for x in range(0, image.width(), 4) for y in range(0, image.height(), 4))


def shown_by_a_tooltip(text):
    """Tooltips and message boxes are plain Qt labels, which guess."""
    label = QtWidgets.QLabel(text)
    label.resize(400, 200)
    return label


def test_a_plain_qt_label_would_load_the_picture(qapp, tag):
    assert shows_the_picture(shown_by_a_tooltip(tag))


@pytest.mark.parametrize("make", [
    lambda tag: QLabel(tag), lambda tag: QLabel(tag, None), lambda tag: QLabel(text=tag),
    lambda tag: QLabel(), lambda tag: QLabel(None)])
def test_labels_show_the_characters(qapp, tag, make):
    label = make(tag)
    label.setText(tag)
    label.resize(400, 200)
    assert label.text() == tag
    assert not shows_the_picture(label)


def test_a_label_keeps_its_parent_and_options(qapp):
    parent = QtWidgets.QWidget()
    assert QLabel("a", parent).parent() is parent
    assert QLabel(parent).parent() is parent
    label = QLabel("a", parent, objectName="hint")
    assert (label.objectName(), label.text()) == ("hint", "a")
    parent.setStyleSheet("QLabel { color: #ff00ff; }")
    label.ensurePolished()
    assert label.palette().color(label.foregroundRole()) == PINK


@pytest.mark.parametrize("text", [
    "{tag}", "line one\n  line two {tag}", "&lt;b&gt;", "<b>bold</b> & more", "a < b"])
def test_tooltips_show_the_characters(qapp, tag, text):
    text = text.format(tag=tag)
    label = shown_by_a_tooltip(plain(text))
    assert not shows_the_picture(label)
    document = QTextDocument()
    document.setHtml(plain(text))
    assert document.toPlainText() == text


def test_ordinary_tooltips_stay_as_they_are():
    assert plain("C:/Music/R&D > drafts\nline two") == "C:/Music/R&D > drafts\nline two"


@pytest.mark.parametrize("name", ["critical", "information", "question", "warning"])
def test_message_boxes_show_the_characters(qapp, qtbot, tag, name):
    seen = []

    def look():
        box = qapp.activeModalWidget()
        seen.append((shows_the_picture(box), box.text()))
        box.accept()
    QTimer.singleShot(50, look)
    getattr(QMessageBox, name)(None, "Title", tag)
    assert seen == [(False, tag)]


def test_a_message_box_copies_its_text_and_returns_the_answer(qapp, qtbot):
    buttons = QMessageBox.StandardButton
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    text = "Move a <b>new</b> file?\n  It has <3 & more"
    copied = []

    def answer(key):
        def press():
            box = qapp.activeModalWidget()
            qtbot.keyClick(box, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            copied.append(qapp.clipboard().text())
            qtbot.keyClick(box, key)
        QTimer.singleShot(50, press)
    answer(Qt.Key.Key_Escape)
    assert QMessageBox.question(parent, "Title", text) == buttons.No
    answer(Qt.Key.Key_Return)
    assert QMessageBox.question(parent, "Title", text, buttons.Yes | buttons.Cancel, buttons.Yes) == buttons.Yes
    answer(Qt.Key.Key_Return)
    assert QMessageBox.warning(parent, "Title", text) == buttons.Ok
    assert all(text in each and "<div" not in each for each in copied)
    qtbot.waitUntil(lambda: not parent.findChildren(QtWidgets.QMessageBox))


def test_the_rename_window_shows_names_as_they_are(qtbot, tmp_path):
    from unifile.dialogs.editors import _FileBrowserDialog

    folder = tmp_path / "Salt &amp; Vinegar"
    folder.mkdir()
    (folder / "Fish &amp; &lt;b&gt;Chips.txt").write_text("x", encoding="utf-8")
    dialog = _FileBrowserDialog(str(folder), folder.name)
    qtbot.addWidget(dialog)
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0))
    document = QTextDocument()
    document.setHtml(dialog.lbl_summary.text())
    assert "Selected Fish &amp; &lt;b&gt;Chips.txt." in document.toPlainText()


def test_file_tips_show_names_as_they_are(qtbot, tmp_path):
    from types import SimpleNamespace

    from unifile.dialogs.duplicates import _show_role
    from unifile.dialogs.metadata_editor import MetadataInspectorDialog

    song = tmp_path / "&lt;b&gt;.txt"
    song.write_text("x", encoding="utf-8")
    dialog = MetadataInspectorDialog([str(song)])
    qtbot.addWidget(dialog)
    tips = [dialog.cmb_file.itemData(0, Qt.ItemDataRole.ToolTipRole)]
    for field in ("with_folder", "linked_to"):
        row = QtWidgets.QTreeWidgetItem()
        _show_role(row, SimpleNamespace(**{"is_original": False, "protected": False, "with_folder": "",
                                           "linked_to": "", "stays": True, field: str(song)}))
        tips.append(row.toolTip(4))
    document = QTextDocument()
    for tip in tips:
        document.setHtml(tip)
        assert str(song) in document.toPlainText()


def test_input_boxes_show_the_characters(qapp, qtbot, tag):
    seen = []

    def look():
        box = qapp.activeModalWidget()
        seen.append(shows_the_picture(box))
        box.accept()
    QTimer.singleShot(50, look)
    assert QInputDialog.getText(None, "Title", tag, text="typed") == ("typed", True)
    QTimer.singleShot(50, look)
    assert QInputDialog.getItem(None, "Title", tag, ["one", "two"], 1, False) == ("two", True)
    assert seen == [False, False]


def test_the_tag_library_shows_the_characters(qtbot, tmp_path, tag):
    from unifile.dialogs.tag_library import TagLibraryPanel

    folder = tmp_path / "library"
    folder.mkdir()
    (folder / "note.txt").write_text(tag, encoding="utf-8")
    panel = TagLibraryPanel()
    qtbot.addWidget(panel)
    panel.resize(1200, 800)
    panel.show()
    assert panel.open_library(str(folder))
    library = panel._lib
    entry = library.add_entry(str(folder / "note.txt"))
    entry_id = getattr(entry, "id", entry)
    name = library.add_tag(tag)
    library.add_tags_to_entry(entry_id, [name.id])
    library.set_entry_field(entry_id, "notes", tag)
    panel._refresh_entries()
    panel.tbl_entries.selectRow(0)
    qtbot.wait(100)
    chips = [label for label in panel.findChildren(QtWidgets.QLabel) if label.text() == tag]
    assert chips
    assert tag in panel._preview_fields.toPlainText()
    assert not shows_the_picture(panel)
    library.close()


def test_online_results_show_the_characters(qtbot, tag):
    from unifile.dialogs.media_lookup import MediaLookupPanel
    from unifile.media.providers import MovieResult

    panel = MediaLookupPanel()
    qtbot.addWidget(panel)
    panel.resize(1200, 800)
    panel.show()
    panel._on_detail_ready(MovieResult(title=tag, year=tag, synopsis=tag, genres=[tag], id_imdb=tag))
    assert panel.lbl_detail_title.text() == tag
    assert panel.txt_synopsis.toPlainText() == tag
    qtbot.wait(50)
    assert not shows_the_picture(panel)


def test_the_window_shows_the_characters_in_its_log_and_results(main_window, qtbot, tag):  # noqa: F811
    window = main_window
    window.txt_log.setVisible(True)
    window._log(tag)
    window._log("  two spaces")
    assert window.txt_log.toPlainText().splitlines()[-2:] == [tag, "  two spaces"]
    item = FileItem()
    item.name = item.display_name = "a.txt"
    item.full_src, item.category, item.detail = "C:/a.txt", tag, tag
    window.cmb_op.setCurrentIndex(window.OP_FILES)
    window._content_stack.setCurrentIndex(0)
    window._hide_empty_state()
    window.file_items = [item]
    window.virtual_tbl.set_items(window.file_items, source_root="C:/", category_colors={})
    window._on_files_scan_done()
    qtbot.wait(100)
    assert not shows_the_picture(window)
    model = window.virtual_tbl.model()
    tip = model.data(model.index(0, 1, QModelIndex()), Qt.ItemDataRole.ToolTipRole)
    assert tip == plain(f"C:/a.txt\n{tag}")


def test_the_html_report_escapes_names(main_window, tmp_path, monkeypatch):  # noqa: F811
    item = FileItem()
    item.name = item.display_name = "<script>a</script>.txt"
    item.full_src, item.category, item.method = "C:/a.txt", "<b>Tom & Jerry</b>", "llm"
    main_window.cmb_op.setCurrentIndex(main_window.OP_FILES)
    main_window.file_items = [item]
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_args: (str(tmp_path / "report.html"), ""))
    main_window._export_html()
    report = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "<td>&lt;script&gt;a&lt;/script&gt;.txt</td>" in report
    assert "&lt;b&gt;Tom &amp; Jerry&lt;/b&gt;" in report
    assert "<script>" not in report
