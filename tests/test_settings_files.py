"""Settings survive a damaged file and a save that's cut short, and the user hears what happened."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from unifile import (
    cache,
    categories,
    config,
    csv_rules,
    engine,
    files,
    inbox,
    learning,
    photos,
    plugins,
    profiles,
    query_history,
    saved_searches,
    settings_file,
    watch_jobs,
    widgets,
)
from unifile.collaboration import CollaborationStore
from unifile.folder_rules.model import RuleStore, export_sets, read_export

DAMAGE = {
    "empty": lambda raw: b"",
    "zeros": lambda raw: b"\0" * len(raw),
    "half": lambda raw: raw[:len(raw) // 2],
    "junk": lambda raw: b"\xff\xfe\x00garbage",
}


@pytest.fixture
def news():
    heard = []
    stop = settings_file.listen(heard.append)
    heard.clear()
    yield heard
    stop()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "app data" / "inbox.json"


def learned():
    return learning.PatternLearner().get_stats()["total_corrections"]


def add_user(store, name):
    store.create_user(name, role="editor")


# Each entry: the module with the path, the path's name, how to save, how to load. Saving twice changes the file.
SETTINGS = {
    "own categories": (categories, "_CUSTOM_CATS_FILE", lambda n: categories.save_custom_categories([(f"Cat {n}", ["a"])]),
                       lambda: categories.load_custom_categories()),
    "PC categories": (files, "_PC_CATEGORIES_DB", lambda n: files._save_pc_categories([{"name": f"C{n}", "extensions": ["x"]}]),
                      lambda: files._load_pc_categories()),
    "rules": (engine, "_RULES_FILE", lambda n: engine.RuleEngine.save_rules([{"name": f"r{n}"}]),
              lambda: engine.RuleEngine.load_rules()),
    "sort rules": (csv_rules, "_RULES_FILE", lambda n: csv_rules.save_rules([("Fonts", f"font{n}")]),
                   lambda: csv_rules.get_rules_for_editor()),
    "scan profile": (profiles, "_PROFILES_FILE", lambda n: profiles.set_archive_mode(["keep", "index", "extract"][n]),
                     lambda: profiles.get_archive_mode()),
    "learning": (learning, "_LEARNING_DB", lambda n: learning.PatternLearner().record_correction(f"a{n}.pdf", f"a{n}.pdf", "Docs"),
                 learned),
    "photos": (photos, "_PHOTO_SETTINGS_FILE", lambda n: photos.save_photo_settings({"folder_preset": f"p{n}"}),
               lambda: photos.load_photo_settings()["folder_preset"]),
    "corrections": (cache, "_CORRECTIONS_FILE", lambda n: cache.save_correction(f"folder {n}", "Fonts"),
                    lambda: cache.load_corrections()),
    "inbox": (inbox, "_INBOX_FILE", lambda n: inbox.save_inbox_config(f"C:/in{n}"), lambda: inbox.load_inbox_config()),
    "query history": (query_history, "_HISTORY_FILE", lambda n: query_history.add_to_history(f"query {n}"),
                      lambda: query_history.load_history()),
    "saved searches": (saved_searches, "_SEARCHES_FILE",
                       lambda n: saved_searches._write([saved_searches.SavedSearch(f"s{n}", created_at=1.0)]),
                       lambda: saved_searches.load_saved_searches()),
    "watch jobs": (watch_jobs, "_JOBS_FILE", lambda n: watch_jobs.save_jobs([{"id": n}]), lambda: watch_jobs.load_jobs()),
    "watched folders": (widgets, "_WATCH_SETTINGS_FILE", lambda n: widgets._save_watch_settings({"folders": [f"C:/w{n}"]}),
                        lambda: widgets._load_watch_settings()),
    "plugin trust": (plugins, "_PLUGIN_TRUST_PATH", lambda n: plugins.save_json_safe(plugins._PLUGIN_TRUST_PATH, {f"p{n}": {}}),
                     lambda: plugins.PluginManager._trust_store()),
    "people": (photos, "_FACE_DB_FILE", lambda n: photos.save_json_safe(
        photos._FACE_DB_FILE, {"model": photos._FACE_MODEL, "faces": {f"Ann {n}": {"encodings": [[0.1]]}}}),
        lambda: photos.load_face_db()),
}


@pytest.mark.parametrize("damage", DAMAGE)
@pytest.mark.parametrize("name", SETTINGS)
def test_every_setting_comes_back_after_damage(tmp_path, monkeypatch, news, name, damage):
    if (name, damage) == ("sort rules", "half"):
        pytest.skip("half a CSV file is a CSV file too")
    module, attribute, save, load = SETTINGS[name]
    path = tmp_path / "settings.json"
    monkeypatch.setattr(module, attribute, str(path))
    save(0)
    save(1)
    wanted, good = load(), path.read_bytes()
    broken = DAMAGE[damage](good)
    path.write_bytes(broken)

    assert load() == wanted
    assert path.read_bytes() == good
    assert (tmp_path / "settings.json.bad").read_bytes() == broken
    assert len(news) == 1 and "last good copy" in news[0] and str(path) + ".bad" in news[0]
    save(2)
    assert load() != wanted and len(news) == 1


@pytest.mark.parametrize("manager, folder", [(plugins.ProfileManager, "_PROFILES_DIR"),
                                             (plugins.CategoryPresetManager, "_PRESETS_DIR")])
def test_named_profiles_come_back_and_go_away_completely(tmp_path, monkeypatch, news, manager, folder):
    monkeypatch.setattr(plugins, folder, str(tmp_path))
    data = {"src": "C:/a"} if manager is plugins.ProfileManager else [{"name": "Docs"}]
    assert manager.save("Work", data)
    path = tmp_path / "Work.json"
    path.write_bytes(b"\0" * 9)
    assert manager.load("Work") == data and len(news) == 1
    listed = manager.list_profiles() if manager is plugins.ProfileManager else manager.list_presets()
    assert listed == ["Work"]
    manager.delete("Work")
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(FileNotFoundError):
        manager.load("Work")


def test_a_removed_server_user_stays_removed(tmp_path, news):
    store = CollaborationStore(tmp_path)
    kept, removed = (store.create_user(name, role="admin")["token"] for name in ("kim", "lee"))
    state = store._load()
    state["users"] = [user for user in state["users"] if user["user_id"] != "lee"]
    store._save(state)
    store.state_path.write_bytes(b"\0" * 50)

    assert store.authenticate("kim", kept)
    assert not store.authenticate("lee", removed)
    assert len(news) == 1 and "users and access rules" in news[0]


def test_folder_rules_come_back(tmp_path, news):
    store = RuleStore(str(tmp_path / "folder_rules.json"))
    assert store.save({"sets": [{"name": "Bills", "folder": "C:/in"}], "tags": []})
    wanted = store.load()
    Path(store.path).write_bytes(b"\0" * 80)
    assert store.load() == wanted and wanted["sets"]
    assert [kept.read_bytes() for kept in tmp_path.glob("*.unreadable-*")] == [b"\0" * 80]
    assert len(news) == 1 and "Your Folder Rules" in news[0]


def test_protected_folders_come_back(tmp_path, monkeypatch, news):
    path = tmp_path / "protected_paths.json"
    monkeypatch.setattr(config, "_PROTECTED_PATHS_FILE", str(path))
    monkeypatch.setattr(config, "_cached_protected_paths", None)
    assert config.save_protected_paths(["Private"])
    for damaged in (b"\0" * 40, b'{"custom": "Private"}'):
        path.write_bytes(damaged)
        monkeypatch.setattr(config, "_cached_protected_paths", None)
        assert config.load_protected_paths()["custom"] == ["Private"] and not config.protection_is_damaged()
        assert path.with_name(path.name + ".bad").read_bytes() == damaged
    assert len(news) == 2


@pytest.mark.parametrize("damage", DAMAGE)
def test_without_a_copy_the_damaged_file_is_kept(path, news, damage):
    path.parent.mkdir()
    broken = DAMAGE[damage](b'{"path": "C:/in", "enabled": true}')
    path.write_bytes(broken)
    assert settings_file.load_json_safe(str(path), {"fresh": True}, expected_type=dict) == {"fresh": True}
    assert [entry.name for entry in path.parent.iterdir()] == ["inbox.json.bad"]
    assert path.with_name("inbox.json.bad").read_bytes() == broken
    assert len(news) == 1 and "no good copy" in news[0]


def test_a_damaged_file_nobody_read_first_is_not_overwritten(path, news):
    path.parent.mkdir()
    path.write_bytes(b"{ half")
    assert settings_file.save_json_safe(str(path), {"path": "new"})
    assert path.with_name("inbox.json.bad").read_bytes() == b"{ half"
    assert json.loads(path.read_bytes()) == {"path": "new"} and len(news) == 1


def test_a_file_of_the_wrong_kind_is_kept_when_something_is_saved(path, news):
    path.parent.mkdir()
    path.write_bytes(b"[1, 2]")
    assert settings_file.load_json_safe(str(path), {}, expected_type=dict) == {}
    assert path.read_bytes() == b"[1, 2]" and not news
    assert settings_file.save_json_safe(str(path), {"path": "new"})
    assert path.with_name("inbox.json.bad").read_bytes() == b"[1, 2]"


def test_a_file_changed_by_hand_or_by_another_copy_of_unifile_counts(path, news):
    settings_file.save_json_safe(str(path), {"path": "one"})
    path.write_bytes(b'\xef\xbb\xbf{"path": "by hand"}')
    assert settings_file.load_json_safe(str(path), {}) == {"path": "by hand"}
    assert settings_file.save_json_safe(str(path), {"path": "two"})
    assert not news and not path.with_name("inbox.json.bad").exists()


def test_the_copy_is_the_newest_save_and_holds_nothing_older(path):
    settings_file.save_json_safe(str(path), {"api_key": "secret"})
    settings_file.save_json_safe(str(path), {"api_key": ""})
    assert path.with_name("inbox.json.bak").read_bytes() == path.read_bytes()


def test_cleared_history_is_gone_for_good(tmp_path, monkeypatch):
    monkeypatch.setattr(query_history, "_HISTORY_FILE", str(tmp_path / "query_history.json"))
    query_history.clear_history()
    query_history.add_to_history("a private thing")
    (tmp_path / "query_history.json").write_bytes(b"[")
    assert query_history.load_history() == ["a private thing"]
    query_history.clear_history()
    assert list(tmp_path.iterdir()) == [] and query_history.load_history() == []


STEPS = ["os.fsync", "os.replace"]
CUT_SHORT = """
import json, os, sys
from unifile import settings_file as s
path, step, turn = sys.argv[1], sys.argv[2], int(sys.argv[3])
assert s.save_json_safe(path, {"n": 1, "text": "a" * 5000})
name = step.split(".")[1]
real, seen = getattr(os, name), []
def stop(*args):
    seen.append(1)
    if len(seen) == turn:
        os._exit(7)
    return real(*args)
setattr(os, name, stop)
s.save_json_safe(path, {"n": 2, "text": "b" * 9000})
"""


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("turn", [1, 2])
def test_stopping_the_app_during_a_save_leaves_a_whole_file(path, news, step, turn):
    script = path.parent.parent / "cut_short.py"
    script.write_text(CUT_SHORT, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(Path(settings_file.__file__).parents[1])}
    done = subprocess.run([sys.executable, str(script), str(path), step, str(turn)], env=env, timeout=120)
    assert done.returncode == 7
    saved = json.loads(path.read_bytes())
    assert saved["n"] == (1 if turn == 1 else 2)
    assert settings_file.load_json_safe(str(path), None) == saved and not news


def test_what_a_cut_short_save_left_is_cleared_away_later(path):
    path.parent.mkdir()
    old, fresh, other = (path.with_name(name) for name in (
        "inbox.json.0a1b2c3d.tmp", "inbox.json.9f8e7d6c.tmp", "notes.tmp"))
    for leftover in (old, fresh, other):
        leftover.write_bytes(b"{")
    for leftover in (old, other):
        os.utime(leftover, (1, 1))
    settings_file._swept.discard(settings_file._key(str(path)))
    settings_file.save_json_safe(str(path), {})
    assert not old.exists() and fresh.exists() and other.exists()


def test_a_save_that_fails_keeps_the_old_file_and_says_so_once(path, news, monkeypatch):
    settings_file.save_json_safe(str(path), {"n": 1})
    before = {entry.name: entry.read_bytes() for entry in path.parent.iterdir()}

    def full(*_args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "fsync", full)
    for _ in range(3):
        assert not settings_file.save_json_safe(str(path), {"n": 2})
    assert {entry.name: entry.read_bytes() for entry in path.parent.iterdir()} == before
    assert len(news) == 1 and "couldn't be saved" in news[0] and "No space left" in news[0]


def test_a_value_that_is_not_json_changes_nothing(path):
    settings_file.save_json_safe(str(path), {"n": 1})
    assert not settings_file.save_json_safe(str(path), {"n": object()})
    assert json.loads(path.read_bytes()) == {"n": 1}


def test_half_an_emoji_in_a_file_name_can_be_saved(path):
    name = "C:/pictures/" + chr(0xD83D) + ".jpg"
    assert settings_file.save_json_safe(str(path), {"path": name})
    assert settings_file.load_json_safe(str(path), {}) == {"path": name}


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to replace an open file")
def test_a_file_another_program_has_open_is_saved_when_it_lets_go(path):
    settings_file.save_json_safe(str(path), {"n": 1})
    handle = open(path, "rb")
    timer = threading.Timer(0.3, handle.close)
    timer.start()
    assert settings_file.save_json_safe(str(path), {"n": 2})
    timer.join()
    assert json.loads(path.read_bytes()) == {"n": 2}


def test_a_file_that_cannot_be_opened_gives_the_copy_and_is_left_alone(path, news, monkeypatch):
    settings_file.save_json_safe(str(path), {"n": 1})
    monkeypatch.setattr(settings_file, "WAIT", 0)
    real = open

    def locked(target, *args, **options):
        if os.fspath(target) == str(path):
            raise PermissionError(13, "in use")
        return real(target, *args, **options)
    with monkeypatch.context() as patch:
        patch.setattr("builtins.open", locked)
        assert settings_file.load_json_safe(str(path), {}) == {"n": 1}
        os.remove(path.with_name("inbox.json.bak"))
        for _ in range(2):
            assert settings_file.load_json_safe(str(path), {"default": 1}) == {"default": 1}
        assert len(news) == 1 and "couldn't be opened" in news[0]
    assert json.loads(path.read_bytes()) == {"n": 1}
    # Someone who got the default may save it now. What was in the file mustn't be lost.
    assert settings_file.save_json_safe(str(path), {"default": 1})
    assert json.loads(path.with_name("inbox.json.bad").read_bytes()) == {"n": 1}


def test_many_threads_never_see_half_a_file(path, news):
    settings_file.save_json_safe(str(path), {"n": 0, "text": "x" * 20000})
    stop, odd = threading.Event(), []

    def read():
        while not stop.is_set():
            if len(settings_file.load_json_safe(str(path), {}).get("text", "")) != 20000:
                odd.append(1)

    def write(start):
        for number in range(15):
            if not settings_file.save_json_safe(str(path), {"n": start + number, "text": "y" * 20000}):
                odd.append(2)
    readers = [threading.Thread(target=read) for _ in range(2)]
    writers = [threading.Thread(target=write, args=(start,)) for start in (100, 200)]
    for thread in readers + writers:
        thread.start()
    for thread in writers:
        thread.join()
    stop.set()
    for thread in readers:
        thread.join()
    assert not odd and not news
    assert sorted(entry.name for entry in path.parent.iterdir()) == ["inbox.json", "inbox.json.bak"]


def test_files_the_user_picks_are_never_renamed_and_get_no_copy(tmp_path, news):
    picked = tmp_path / "from a friend.json"
    picked.write_bytes(b"{ not json")
    with pytest.raises(ValueError):
        read_export(str(picked))
    assert picked.read_bytes() == b"{ not json"
    assert export_sets(str(tmp_path / "rules.json"), [], [])
    assert settings_file.write_json(str(tmp_path / "report.json"), {"files": 3})
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["from a friend.json", "report.json", "rules.json"]
    assert not news


def test_many_corrections_are_saved_once(tmp_path, monkeypatch):
    monkeypatch.setattr(learning, "_LEARNING_DB", str(tmp_path / "learning.json"))
    saves = []
    monkeypatch.setattr(learning, "save_json_safe", lambda *args: saves.append(args) or True)
    learning.PatternLearner().record_batch_corrections(
        [{"filename": f"{n}.pdf", "filepath": f"{n}.pdf", "category": "Docs"} for n in range(50)])
    assert len(saves) == 1 and saves[0][1]["total"] == 50


def test_messages_from_before_the_window_opens_are_not_lost(path):
    path.parent.mkdir()
    path.write_bytes(b"{")
    settings_file.load_json_safe(str(path), {})
    heard = []
    settings_file.listen(heard.append)()
    assert any(str(path) in text for text in heard)
    again = []
    settings_file.listen(again.append)()
    assert again == []


def test_the_window_tells_about_a_damaged_file(path, qtbot, monkeypatch):
    from PyQt6.QtWidgets import QWidget

    from unifile import dialogs_mixin

    class Window(QWidget, dialogs_mixin.DialogsMixin):
        def __init__(self):
            super().__init__()
            self.log, self.toasts = [], []

        def _log(self, text):
            self.log.append((text, threading.current_thread()))

        def _show_scan_toast(self, text, duration_ms=0):
            self.toasts.append(text)

    monkeypatch.setattr(dialogs_mixin, "protection_is_damaged", lambda: False)
    settings_file.listen(lambda _text: None)()
    window = Window()
    qtbot.addWidget(window)
    window.watch_settings_files()
    for name in ("inbox.json", "theme.json"):
        settings_file.save_json_safe(str(path.with_name(name)), {})
        path.with_name(name).write_bytes(b"")
    worker = threading.Thread(target=lambda: [
        settings_file.load_json_safe(str(path.with_name(name)), {}) for name in ("inbox.json", "theme.json")])
    worker.start()
    qtbot.waitUntil(lambda: bool(window.toasts), timeout=20000)
    worker.join()
    assert [thread for _text, thread in window.log] == [threading.main_thread()] * 2
    assert len(window.toasts) == 1
    assert window.toasts[0].startswith("Your inbox folder setting couldn't be read, so UniFile went back")
    assert window.toasts[0].endswith("1 more in the log.")


def test_saving_is_quick(path):
    data = {"faces": {f"p{n}": [0.123456] * 128 for n in range(200)}}
    began = time.process_time()
    for _ in range(5):
        assert settings_file.save_json_safe(str(path), data)
    assert time.process_time() - began < 3
