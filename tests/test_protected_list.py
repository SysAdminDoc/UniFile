"""The user's list of protected folders survives a restart, and a damaged one protects everything."""
import json
from types import SimpleNamespace

import pytest

from unifile import config, inbox, photos
from unifile.walker import Walk

NAMES = ["Zo\u00eb", "\u5199\u771f", "\u0141\u00f3d\u017a", "\u0410\u0440\u0445\u0438\u0432", "\U0001f4f7 photos", "plain"]


@pytest.fixture
def saved_list(tmp_path, monkeypatch):
    path = tmp_path / "settings" / "protected_paths.json"
    path.parent.mkdir()
    monkeypatch.setattr(config, "_PROTECTED_PATHS_FILE", str(path))
    monkeypatch.setattr(config, "_default_protected_paths", lambda: [])
    monkeypatch.setattr(config, "_cached_protected_paths", None)
    return path


def restart(monkeypatch):
    monkeypatch.setattr(config, "_cached_protected_paths", None)


@pytest.mark.parametrize("name", NAMES)
def test_a_protected_folder_stays_protected_after_a_restart(saved_list, tmp_path, monkeypatch, name):
    folder = tmp_path / "files" / name
    folder.mkdir(parents=True)
    assert config.save_protected_paths([str(folder), name], allowed_projects=[str(folder)])
    restart(monkeypatch)
    assert config.load_protected_paths()["custom"] == [str(folder), name]
    assert config.load_allowed_projects() == [str(folder)]
    assert config.is_protected(str(folder / "a.txt"))
    assert not config.is_protected(str(tmp_path / "files" / "other.txt"))
    assert not config.protection_is_damaged()


def test_a_list_from_an_older_version_still_loads(saved_list):
    saved_list.write_text(json.dumps({"custom": NAMES, "enabled": False}), encoding="ascii")
    assert config.load_protected_paths()["custom"] == NAMES
    assert not config.load_protected_paths()["enabled"]
    assert not config.protection_is_damaged()


@pytest.mark.parametrize("damaged", [
    b"", b"\0" * 200, b'{"custom": ["C:/priv', '{"custom": ["Zo\u00eb"]}'.encode("cp1252"), b"[]", b"null",
    b'{"custom": "C:/private"}', b'{"custom": [1]}', b'{"enabled": "no"}', b'{"allowed_projects": null}'])
def test_nothing_moves_until_a_damaged_list_is_saved_again(saved_list, tmp_path, monkeypatch, damaged):
    file = tmp_path / "files" / "a.txt"
    file.parent.mkdir()
    file.write_text("a", encoding="utf-8")
    saved_list.write_bytes(damaged)

    walk = Walk(file.parent)
    assert list(walk) == []
    assert walk.skipped.lines() == ["Left alone: 1 protected (your list of protected folders can't be read)"]
    assert config.is_protected(str(file)) and config.is_protected_itself(str(file))
    assert config.holds_protected(str(file.parent))
    assert saved_list.read_bytes() == damaged

    assert config.save_protected_paths(["Private"])
    assert saved_list.with_name("protected_paths.json.bad").read_bytes() == damaged
    for _ in range(2):
        assert [found.path for found in Walk(file.parent)] == [str(file)]
        assert config.load_protected_paths()["custom"] == ["Private"]
        restart(monkeypatch)


def test_a_list_that_was_only_locked_counts_again_later(saved_list, monkeypatch):
    config.save_protected_paths(["Private"])
    restart(monkeypatch)
    with monkeypatch.context() as patch:
        def locked(*_args, **_options):
            raise PermissionError(13, "in use")
        patch.setattr("builtins.open", locked)
        assert config.is_protected("C:/files/a.txt")
    assert not config.is_protected("C:/files/a.txt")
    assert config.is_protected("C:/Private/a.txt")


def test_the_window_says_that_the_list_is_damaged(saved_list, qtbot, monkeypatch):
    from unifile.dialogs.theme import ProtectedPathsDialog
    from unifile.dialogs_mixin import DialogsMixin

    log, toasts = [], []
    window = SimpleNamespace(_log=log.append, _show_scan_toast=lambda text, **_options: toasts.append(text))
    DialogsMixin.check_protected_paths(window)
    assert log == toasts == []

    saved_list.write_bytes(b"{")
    restart(monkeypatch)
    DialogsMixin.check_protected_paths(window)
    assert log == toasts and "won't move anything" in toasts[0]
    dialog = ProtectedPathsDialog()
    qtbot.addWidget(dialog)
    assert "is damaged" in dialog.lbl_summary.text()
    dialog._add_custom_item("Private")
    dialog._save()
    assert dialog.result() == dialog.DialogCode.Accepted
    assert config.load_protected_paths()["custom"] == ["Private"]
    assert not config.protection_is_damaged()


def test_a_list_that_cannot_be_saved_keeps_the_window_open(saved_list, qtbot, monkeypatch):
    from unifile.dialogs.theme import ProtectedPathsDialog

    dialog = ProtectedPathsDialog()
    qtbot.addWidget(dialog)
    monkeypatch.setattr(config, "save_json_safe", lambda *_args: False)
    dialog._add_custom_item("Private")
    dialog._save()
    assert dialog.result() != dialog.DialogCode.Accepted
    assert "couldn't be saved" in dialog.lbl_summary.text()


@pytest.mark.parametrize("name", NAMES)
def test_other_settings_keep_letters_from_every_alphabet(tmp_path, monkeypatch, name):
    monkeypatch.setattr(inbox, "_INBOX_FILE", str(tmp_path / "inbox.json"))
    monkeypatch.setattr(photos, "_PHOTO_SETTINGS_FILE", str(tmp_path / "photos.json"))
    for save in (json.dumps, lambda data: json.dumps(data, ensure_ascii=False)):
        (tmp_path / "inbox.json").write_text(save({"path": name, "enabled": True}), encoding="utf-8")
        (tmp_path / "photos.json").write_text(save({"folder": name}), encoding="utf-8")
        assert inbox.load_inbox_config() == {"path": name, "enabled": True}
        assert photos.load_photo_settings()["folder"] == name
