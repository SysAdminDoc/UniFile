"""Every way UniFile moves a file respects the protected list, and none moves anything while it's damaged."""
import json

import pytest

from tests.folder_rules_kit import ANY, make_box, move, rule
from unifile import cache, config, inbox
from unifile.journal import Journal
from unifile.tagging.library import TagLibrary


@pytest.fixture
def saved_list(tmp_path, monkeypatch, history):
    path = tmp_path / "settings" / "protected_paths.json"
    path.parent.mkdir()
    monkeypatch.setattr(config, "_PROTECTED_PATHS_FILE", str(path))
    monkeypatch.setattr(config, "_default_protected_paths", lambda: [])
    monkeypatch.setattr(config, "_cached_protected_paths", None)
    monkeypatch.setattr("unifile.workers.is_protected", config.is_protected)
    return path


@pytest.fixture(params=["damaged", "listed"])
def protect(request, saved_list, monkeypatch):
    """Protect a folder, or damage the list so that nobody knows what's on it."""
    def spoil(folder):
        saved_list.write_text("{" if request.param == "damaged" else json.dumps({"custom": [str(folder)]}),
                              encoding="utf-8")
        monkeypatch.setattr(config, "_cached_protected_paths", None)
    return spoil


def file(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_plugin_moves_nothing_protected(tmp_path, protect):
    from unifile.plugins import apply_workflow_commands

    source = file(tmp_path / "files" / "a.txt")
    protect(source.parent)
    applied, skipped = apply_workflow_commands(
        [{"op": "file_move", "source": str(source), "destination": str(tmp_path / "files" / "sub" / "b.txt")}],
        allow_file_ops=True, allowed_roots=[str(tmp_path / "files")])
    assert source.exists() and applied == [] and "protected" in skipped[0]["reason"]


def test_a_saved_plan_moves_nothing_protected(tmp_path, protect):
    from unifile.action_plan import apply_action_plan, build_action_plan

    source = file(tmp_path / "files" / "private" / "a.txt")
    plan = build_action_plan(source_root=tmp_path / "files", actions=[
        {"id": "1", "source": str(source), "destination": str(tmp_path / "files" / "Out" / "a.txt")}])
    protect(source.parent)
    result = apply_action_plan(plan, approved=True)
    assert source.exists() and result["applied"] == 0 and "protected" in result["errors"][0]["error"]


def test_the_inbox_moves_nothing_protected(tmp_path, monkeypatch, qtbot, protect):
    from unifile import main_window

    monkeypatch.setattr(inbox, "_INBOX_FILE", str(tmp_path / "inbox.json"))
    capture, shelf = tmp_path / "capture", tmp_path / "shelf"
    source = file(capture / "notes.txt")
    inbox.save_inbox_config(str(capture))
    library = TagLibrary(str(tmp_path / "library"))
    assert library.open()
    inbox.sync_inbox_library(library)
    window = main_window.UniFile()
    qtbot.addWidget(window)
    monkeypatch.setattr(window._tag_panel, "_lib", library)
    monkeypatch.setattr(main_window.QFileDialog, "getExistingDirectory", lambda *_args: str(shelf))
    window._refresh_inbox_panel()
    window.tbl_inbox.selectRow(0)
    protect(capture)
    window._inbox_move_to_library()
    library.close()
    assert source.exists() and not (shelf / "notes.txt").exists()
    assert "protected" in window.txt_log.toPlainText()


def damage(saved_list, monkeypatch):
    for path in (saved_list, saved_list.with_name(saved_list.name + ".bak")):  # or the spare copy would be used
        path.write_text("{", encoding="utf-8")
    monkeypatch.setattr(config, "_cached_protected_paths", None)


def test_undo_moves_nothing_while_the_list_is_damaged(tmp_path, saved_list, monkeypatch):
    source, moved = file(tmp_path / "files" / "a.txt"), tmp_path / "files" / "Out" / "a.txt"
    with Journal("files", str(tmp_path)) as journal:
        journal.move(str(source), str(moved))
    damage(saved_list, monkeypatch)
    result = cache.replay_operation_log()
    assert moved.exists() and not source.exists()
    assert result["restored"] == 0 and "protected folders" in result["problems"][0]
    config.save_protected_paths([])
    assert cache.replay_operation_log()["restored"] == 1 and source.exists()


def test_folder_rules_put_nothing_back_while_the_list_is_damaged(tmp_path, saved_list, monkeypatch):
    box = make_box(tmp_path, monkeypatch)
    box.file("a.txt")
    ruleset = box.rules(rule(ANY, move("Out")), subfolders=True)
    box.service.save_layout(ruleset)
    box.service.organize(ruleset)
    assert box.tree() == ["Out/a.txt"]
    damage(saved_list, monkeypatch)
    results = [box.service.restore_layout(ruleset, box.service.activity.layouts("set1")[0]), box.service.undo()]
    assert box.tree() == ["Out/a.txt"]
    assert [(result.restored, "protected folders" in result.problems[0]) for result in results] == [(0, True)] * 2
    config.save_protected_paths([])
    assert box.service.undo().restored == 1
    assert box.tree() == ["a.txt"]


@pytest.mark.parametrize("deep", [False, True])
def test_a_held_run_moves_nothing_protected_since(tmp_path, saved_list, monkeypatch, deep):
    """The rules hold a run back for an answer, which can come long after the plan was made."""
    from unifile.folder_rules import planner, runner

    box = make_box(tmp_path, monkeypatch)
    for module in (planner, runner):
        monkeypatch.setattr(module, "is_protected", config.is_protected)
    for name in "abc":
        box.file(f"{name}.txt")
    ruleset = box.rules(rule(ANY, move("Out")), limit=2)
    box.service.organize(ruleset, trigger="watching")
    held = box.service.held_runs()[0]
    config.save_protected_paths([str(box.inbox / "a.txt")])
    if deep:
        damage(saved_list, monkeypatch)
    box.service.answer_held(held, True)
    assert box.tree() == (["a.txt", "b.txt", "c.txt"] if deep else ["Out/b.txt", "Out/c.txt", "a.txt"])


def test_a_folder_isnt_moved_with_something_protected_in_it(tmp_path, saved_list, monkeypatch):
    """The scan looks inside, but the list can change before Apply."""
    from types import SimpleNamespace

    from unifile import workers

    inner = file(tmp_path / "files" / "Project" / "private" / "a.txt")
    config.save_protected_paths([str(inner.parent)])
    item = SimpleNamespace(full_source_path=str(tmp_path / "files" / "Project"), folder_name="Project",
                           full_dest_path=str(tmp_path / "files" / "Sorted" / "Project"), category="Sorted",
                           confidence=90.0, cleaned_name="Project", method="rule", detail="", topic="")
    monkeypatch.setattr(workers, "cache_store", lambda *_args: None)
    workers.ApplyCatWorker([(0, item)]).run()
    assert inner.exists()
