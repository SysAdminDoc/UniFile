"""Quick Capture inbox synchronization coverage."""

from pathlib import Path

from unifile import inbox
from unifile.tagging.library import TagLibrary


def test_sync_inbox_adds_tag_without_moving_files(tmp_path, monkeypatch):
    inbox_dir = tmp_path / "capture"
    inbox_dir.mkdir()
    source = inbox_dir / "invoice.pdf"
    source.write_bytes(b"pdf")
    config_file = tmp_path / "inbox.json"
    monkeypatch.setattr(inbox, "_INBOX_FILE", str(config_file))
    monkeypatch.setattr(inbox, "_APP_DATA_DIR", str(tmp_path / "app"))
    inbox.save_inbox_config(str(inbox_dir))

    library = TagLibrary(str(tmp_path / "library"))
    assert library.open()
    assert inbox.sync_inbox_library(library) == 1
    entry = library.get_entry_by_path(str(source))
    assert entry is not None
    assert "inbox" in entry.tag_names
    assert source.exists()
    assert inbox.sync_inbox_library(library) == 0
    library.close()


def test_inbox_count_matches_recursive_sync_scope(tmp_path, monkeypatch):
    inbox_dir = tmp_path / "capture"
    nested = inbox_dir / "nested"
    nested.mkdir(parents=True)
    (inbox_dir / "visible.txt").write_text("visible")
    (nested / "nested.txt").write_text("nested")
    (inbox_dir / ".hidden.txt").write_text("hidden")
    config_file = tmp_path / "inbox.json"
    monkeypatch.setattr(inbox, "_INBOX_FILE", str(config_file))
    monkeypatch.setattr(inbox, "_APP_DATA_DIR", str(tmp_path / "app"))
    inbox.save_inbox_config(str(inbox_dir), enabled=False)
    assert inbox.get_inbox_count() == 0
    inbox.save_inbox_config(str(inbox_dir), enabled=True)
    assert inbox.get_inbox_count() == 2


def test_an_inbox_on_a_drive_that_is_away_is_not_called_empty(tmp_path, monkeypatch, qtbot):
    from unifile.dialogs.inbox_dialog import InboxDialog

    monkeypatch.setattr(inbox, "_INBOX_FILE", str(tmp_path / "inbox.json"))
    monkeypatch.setattr(inbox, "_APP_DATA_DIR", str(tmp_path / "app"))
    folder = tmp_path / "capture"
    inbox.save_inbox_config(str(folder))
    dialog = InboxDialog()
    qtbot.addWidget(dialog)
    assert dialog.lbl_count.text() == "The inbox folder can't be read right now."
    folder.mkdir()
    dialog._refresh_count()
    assert dialog.lbl_count.text() == "Inbox is empty."


def test_the_main_window_does_not_call_an_inbox_it_cannot_read_empty(tmp_path, monkeypatch, qtbot):
    from unifile.main_window import UniFile

    monkeypatch.setattr(inbox, "_INBOX_FILE", str(tmp_path / "inbox.json"))
    folder = tmp_path / "capture"
    inbox.save_inbox_config(str(folder))
    window = UniFile()
    qtbot.addWidget(window)
    assert window._inbox_nav_button.text().strip() == "Inbox / Archive (?)"
    assert window.btn_dash_inbox.text() == "Inbox: ?" and window.btn_inbox_count.text() == "Inbox can't be read"
    folder.mkdir()
    window._refresh_inbox_badge()
    assert window._inbox_nav_button.text().strip() == "Inbox / Archive (0)"


def test_moving_inbox_files_takes_companions_along_and_undo_brings_all_back(tmp_path, monkeypatch, qtbot, history):
    from unifile import cache, config, main_window

    monkeypatch.setattr(config, "_cached_protected_paths",
                        {"system": [], "custom": [], "enabled": True, "allowed_projects": []})
    monkeypatch.setattr(inbox, "_INBOX_FILE", str(tmp_path / "inbox.json"))
    capture, shelf = tmp_path / "capture", tmp_path / "shelf"
    names = ["Movie.en.srt", "Movie.mkv", "Page.html", "Page_files/logo.png", "notes.txt"]
    for name in names:
        (capture / name).parent.mkdir(parents=True, exist_ok=True)
        (capture / name).write_text(name, encoding="utf-8")
    inbox.save_inbox_config(str(capture))
    library = TagLibrary(str(tmp_path / "library"))
    assert library.open()
    inbox.sync_inbox_library(library)
    window = main_window.UniFile()
    qtbot.addWidget(window)
    monkeypatch.setattr(window._tag_panel, "_lib", library)
    monkeypatch.setattr(main_window.QFileDialog, "getExistingDirectory", lambda *_args: str(shelf))
    window._refresh_inbox_panel()
    table = window.tbl_inbox
    rows = {table.item(row, 0).text(): row for row in range(table.rowCount())}
    table.setSelectionMode(table.SelectionMode.MultiSelection)
    for name in ("Movie.en.srt", "Movie.mkv", "Page.html"):  # the subtitles were picked too, and go once
        table.selectRow(rows[name])
    window._inbox_move_to_library()

    def there(root):
        # The library keeps the tags of each file in an XMP file next to it, and that goes along too.
        found = sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())
        assert {name for name in found if name.endswith(".xmp")} == {name + ".xmp" for name in found if name in names}
        return [name for name in found if name in names]

    def waiting():
        return sorted(Path(entry.path).relative_to(capture).as_posix() for entry in library.get_inbox_entries())

    assert there(shelf) == names[:4] and there(capture) == waiting() == ["notes.txt"]
    assert all(library.get_entry_by_path(str(shelf / name)) for name in names[:4])
    undone = cache.replay_operation_log()
    assert undone["problems"] == []
    window._restore_inbox_entries(undone["operations"])
    assert there(capture) == waiting() == names
    library.close()
