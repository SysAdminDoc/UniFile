"""Moves that never lose a file: no overwrites, exact undo, and recovery after a crash."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from unifile import cache, cli_undo, fileops
from unifile.fileops import NameTaken, StepError
from unifile.journal import Journal, recover
from unifile.models import RenameItem
from unifile.workers import ApplyAepWorker, ApplyFilesWorker

ROOT = Path(__file__).resolve().parents[1]


def write(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def tree(root):
    """Every file under *root* with its text, and every empty folder."""
    found = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_file():
            found[name] = path.read_text(encoding="utf-8")
        elif not any(path.iterdir()):
            found[name + "/"] = None
    return found


def file_item(src, dst):
    return SimpleNamespace(full_src=str(src), full_dst=str(dst), is_folder=False, name=src.name,
                           display_name=src.name, category="Docs", confidence=90, metadata={},
                           rename_template="", rename_source="")


def run_worker(worker):
    lines, finished = [], []
    worker.log.connect(lines.append)
    worker.finished.connect(lambda *result: finished.append(result))
    worker.run()
    return finished[0], lines


def test_files_with_one_name_are_all_kept_and_all_come_back(history, tmp_path):
    home = tmp_path / "in"
    sources = [write(home / folder / "scan.pdf", folder) for folder in ("a", "b", "c")]
    before = tree(home)
    target = tmp_path / "out" / "Docs" / "scan.pdf"

    (ok, err, ops), _ = run_worker(ApplyFilesWorker([(i, file_item(src, target)) for i, src in enumerate(sources)]))

    assert (ok, err, len(ops)) == (3, 0, 3)
    assert sorted(tree(tmp_path / "out").values()) == ["a", "b", "c"]
    assert sorted(tree(tmp_path / "out")) == ["Docs/scan (2).pdf", "Docs/scan (3).pdf", "Docs/scan.pdf"]

    result = cache.replay_operation_log()
    assert (result["restored"], result["problems"]) == (3, [])
    assert tree(home) == before
    assert not (tmp_path / "out").exists(), "the folders the run made are gone again"


def test_a_file_that_turns_up_at_the_target_is_never_replaced(history, tmp_path, monkeypatch):
    src, dst = write(tmp_path / "in" / "a.txt", "mine"), tmp_path / "out" / "a.txt"
    real = fileops._rename_new

    def somebody_was_faster(source, target):
        if not dst.exists():
            write(dst, "theirs")
        real(source, target)

    monkeypatch.setattr(fileops, "_rename_new", somebody_was_faster)
    with Journal("files") as journal:
        placed = journal.move(str(src), str(dst))
    assert Path(placed).name == "a (2).txt"
    assert tree(tmp_path / "out") == {"a.txt": "theirs", "a (2).txt": "mine"}

    with Journal("files") as journal, pytest.raises(NameTaken):
        journal.move(placed, str(dst), exact=True)
    assert tree(tmp_path / "out") == {"a.txt": "theirs", "a (2).txt": "mine"}


def test_merge_keeps_both_versions_and_undo_restores_both_folders(history, tmp_path):
    src, dst = tmp_path / "in" / "Shoot", tmp_path / "out" / "Shoot"
    write(src / "same.txt", "same")
    write(src / "other.txt", "new")
    write(src / "deep" / "only here.txt", "here")
    (src / "empty").mkdir()
    write(dst / "same.txt", "same")
    write(dst / "other.txt", "old")
    before = tree(tmp_path / "in"), tree(tmp_path / "out")

    with Journal("aep") as journal:
        merged = journal.merge(str(src), str(dst))

    assert (merged.moved, merged.renamed, merged.identical) == (3, 1, 1)
    assert not src.exists()
    assert tree(dst) == {"same.txt": "same", "other.txt": "old", "other (2).txt": "new",
                         "deep/only here.txt": "here", "empty/": None}

    assert cache.replay_operation_log()["problems"] == []
    assert (tree(tmp_path / "in"), tree(tmp_path / "out")) == before


def test_merging_a_folder_into_itself_changes_nothing(history, tmp_path):
    folder = tmp_path / "dir"
    write(folder / "a.txt")
    with Journal("aep") as journal:
        assert journal.merge(str(folder), str(folder)).moved == 0
        with pytest.raises(StepError, match="into itself"):
            journal.merge(str(folder), str(folder / "inner"))
    assert tree(folder) == {"a.txt": "x"}
    assert cache.load_operation_batches() == []


def test_two_projects_renamed_to_one_name_end_up_together(history, tmp_path):
    work = []
    for number, name in enumerate(("AE 1", "AE 2")):
        write(tmp_path / "in" / name / "main.aep", name)
        item = RenameItem()
        item.current_name, item.new_name = name, "Logo Reveal"
        item.full_current_path = str(tmp_path / "in" / name)
        item.full_new_path = str(tmp_path / "in" / "Logo Reveal")
        work.append((number, item))
    before = tree(tmp_path / "in")

    (ok, err, _ops), _ = run_worker(ApplyAepWorker(work))

    assert (ok, err) == (2, 0)
    assert tree(tmp_path / "in") == {"Logo Reveal/main.aep": "AE 1", "Logo Reveal/main (2).aep": "AE 2"}
    cache.replay_operation_log()
    assert tree(tmp_path / "in") == before


def test_a_merge_that_fails_halfway_is_put_back_and_says_what_stayed(history, tmp_path, monkeypatch):
    src, dst = tmp_path / "in" / "Shoot", tmp_path / "in" / "Logo"
    for name in ("1.txt", "2.txt", "3.txt"):
        write(src / name, name)
    write(dst / "0.txt", "0")
    before = tree(tmp_path / "in")
    item = RenameItem()
    item.current_name, item.new_name = "Shoot", "Logo"
    item.full_current_path, item.full_new_path = str(src), str(dst)
    real = fileops.move_file

    def no_third(source, target):
        if os.path.basename(source) == "3.txt":
            raise StepError("The disk is full.")
        real(source, target)

    monkeypatch.setattr(fileops, "move_file", no_third)
    (ok, err, ops), lines = run_worker(ApplyAepWorker([(0, item)]))
    assert (ok, err, ops) == (0, 1, [])
    assert any("disk is full" in line for line in lines)
    assert any("Rolled back" in line for line in lines)
    assert tree(tmp_path / "in") == before

    def no_third_and_no_way_back(source, target):
        if Path(source).parent == dst:
            raise StepError("Access was denied.")
        no_third(source, target)

    monkeypatch.setattr(fileops, "move_file", no_third_and_no_way_back)
    (_ok, err, ops), lines = run_worker(ApplyAepWorker([(0, item)]))
    assert err == 1
    assert sum("Rollback failed" in line for line in lines) == 2
    assert len(ops) == 2, "what stayed moved is still in the history"
    monkeypatch.setattr(fileops, "move_file", real)
    cache.replay_operation_log()
    assert tree(tmp_path / "in") == before


CRASH = """
import os, sys
from unifile import cache, cli_undo, fileops
from unifile.journal import Journal

cache._UNDO_STACK_FILE, home = sys.argv[1], sys.argv[2]
real = fileops.move_file

def crash(source, target):
    if source.endswith("3.txt"):
        if sys.argv[3] == "after":
            real(source, target)
        os._exit(7)
    real(source, target)

fileops.move_file = crash
journal = Journal("files", home)
for number in range(1, 5):
    journal.move(os.path.join(home, f"{number}.txt"), os.path.join(home, "out", f"{number}.txt"))
"""


@pytest.mark.parametrize("moment, moved", [("before", 2), ("after", 3)])
def test_a_run_that_was_killed_can_be_undone(history, tmp_path, moment, moved):
    home = tmp_path / "in"
    for number in range(1, 5):
        write(home / f"{number}.txt", str(number))
    before = tree(home)
    script = write(tmp_path / "crash.py", CRASH)
    ended = subprocess.run([sys.executable, str(script), cache._UNDO_STACK_FILE, str(home), moment],
                           cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True)
    assert ended.returncode == 7, ended.stderr
    assert len(tree(home / "out")) == moved

    [found] = recover()
    assert (found["count"], found["source_dir"]) == (moved, str(home))
    assert recover() == [], "it's only reported once"
    result = cache.replay_operation_log()
    assert (result["restored"], result["problems"]) == (moved, [])
    assert tree(home) == before


def test_a_run_that_is_still_going_is_left_alone(history, tmp_path):
    src = write(tmp_path / "in" / "a.txt")
    with Journal("files") as journal:
        journal.move(str(src), str(tmp_path / "out" / "a.txt"))
        assert recover() == []
        assert cache.operation_log_count() == 0, "undo doesn't offer it yet"
    assert cache.operation_log_count() == 1


def test_undo_leaves_a_changed_file_and_takes_the_rest_back(history, tmp_path):
    home, out = tmp_path / "in", tmp_path / "out"
    for name in ("a.txt", "b.txt", "c.txt"):
        write(home / name, name)
    with Journal("files", str(home)) as journal:
        for name in ("a.txt", "b.txt", "c.txt"):
            journal.move(str(home / name), str(out / name))
    write(out / "a.txt", "edited since then")
    write(home / "b.txt", "a new b")

    result = cache.replay_operation_log()

    assert result["restored"] == 1
    assert [problem.split(":")[0] for problem in result["problems"]] == ["b.txt", "a.txt"]
    assert tree(home) == {"b.txt": "a new b", "c.txt": "c.txt"}
    assert tree(out) == {"a.txt": "edited since then", "b.txt": "b.txt"}
    assert cache.load_operation_batches()[-1]["status"] == "partial"
    (home / "b.txt").unlink()
    assert cache.replay_operation_log()["restored"] == 1, "the rest can still be undone later"


def test_two_files_that_traded_names_trade_back(history, tmp_path):
    one, two = write(tmp_path / "1.txt", "one"), write(tmp_path / "2.txt", "two")
    with Journal("files") as journal:
        parked = journal.move(str(one), str(tmp_path / "parked.txt"))
        journal.move(str(two), str(one))
        journal.move_again(parked, str(two))
    assert (one.read_text(), two.read_text()) == ("two", "one")
    assert cache.replay_operation_log()["problems"] == []
    assert (one.read_text(), two.read_text()) == ("one", "two")


def test_history_from_before_this_version_still_undoes(history, tmp_path):
    now = write(tmp_path / "out" / "a.txt")
    Path(cache._UNDO_STACK_FILE).write_text(json.dumps([{
        "timestamp": "2026-01-02T10:00:00", "count": 1, "status": "applied",
        "ops": [{"type": "move", "src": str(now), "dst": str(tmp_path / "in" / "a.txt"),
                 "timestamp": "2026-01-02T10:00:00", "category": "Docs", "confidence": "90", "status": "Done"}],
    }]), encoding="utf-8")
    [batch] = cache.load_operation_batches()
    result = cache.replay_operation_log(batch_ids=[batch["operation_batch_id"]])
    assert (result["restored"], result["problems"]) == (1, [])
    assert (tmp_path / "in" / "a.txt").exists()


def test_last_n_counts_files_and_not_the_folders_made_for_them(history, tmp_path):
    with Journal("files") as journal:
        for name in ("a", "b", "c"):
            journal.move(str(write(tmp_path / "in" / f"{name}.txt")), str(tmp_path / "out" / name / f"{name}.txt"))
    assert cache.replay_operation_log(limit=2)["restored"] == 2
    assert sorted(tree(tmp_path / "in")) == ["b.txt", "c.txt"]
    assert sorted(tree(tmp_path / "out")) == ["a/a.txt"]


# Hard links ------------------------------------------------------------------------

def test_a_hard_link_frees_the_copy_and_undo_makes_it_a_file_again(history, tmp_path):
    kept, copy = write(tmp_path / "kept.txt", "same"), write(tmp_path / "sub" / "copy.txt", "same")
    os.utime(copy, (1_600_000_000, 1_600_000_000))
    with Journal("duplicates") as journal:
        journal.hard_link(str(kept), str(copy))
        assert os.path.samefile(kept, copy)
        with pytest.raises(StepError, match="already linked"):
            journal.hard_link(str(kept), str(copy))
    assert cache.replay_operation_log()["restored"] == 1
    assert not os.path.samefile(kept, copy)
    assert copy.read_text() == "same"
    assert copy.stat().st_mtime == 1_600_000_000


def test_a_refused_hard_link_leaves_the_file_and_no_trace(history, tmp_path, monkeypatch):
    kept, copy, different = (write(tmp_path / "f" / name, text) for name, text in
                             (("kept.txt", "same"), ("copy.txt", "same"), ("different.txt", "Same")))
    before = tree(tmp_path / "f")

    def link_that_fails(winerror):
        def link(*_args, **_kwargs):
            raise OSError(22, "failed", str(kept), winerror)
        return link

    with Journal("duplicates") as journal:
        with pytest.raises(StepError, match="isn't identical"):
            journal.hard_link(str(kept), str(different))
        with pytest.raises(StepError, match="already linked"):
            journal.hard_link(str(kept), str(kept))
        with pytest.raises(StepError, match="ordinary file"):
            journal.hard_link(str(tmp_path / "gone.txt"), str(copy))
        if os.name == "nt":
            monkeypatch.setattr(os, "link", link_that_fails(1142))
            with pytest.raises(StepError, match="as many links"):
                journal.hard_link(str(kept), str(copy))
            monkeypatch.setattr(os, "link", link_that_fails(1))
            with pytest.raises(StepError, match="doesn't support hard links"):
                journal.hard_link(str(kept), str(copy))
    assert tree(tmp_path / "f") == before
    assert cache.load_operation_batches() == []


@pytest.fixture
def place(history, tmp_path):
    """A folder to work in, away from the undo history that's kept in the same test folder."""
    folder = tmp_path / "files"
    folder.mkdir()
    return folder


def test_undoing_a_hard_link_leaves_a_file_that_was_edited_since(place):
    kept, copy = write(place / "f" / "kept.txt", "same"), write(place / "f" / "copy.txt", "same")
    os.utime(copy, (1_600_000_000, 1_600_000_000))
    with Journal("link") as journal:
        journal.hard_link(str(kept), str(copy))
    kept.write_text("edited")
    result = cache.replay_operation_log()
    assert result["restored"] == 0
    assert "changed after the two were linked" in result["problems"][0]
    assert os.path.samefile(kept, copy)


# Files that change while they're compared ---------------------------------------------

@pytest.mark.parametrize("which", ["kept", "copy"])
@pytest.mark.parametrize("action", ["merge", "hard link"])
def test_an_edit_right_after_the_comparison_is_never_lost(place, monkeypatch, action, which):
    files = {"kept": write(place / "to" / "a.txt", "same"), "copy": write(place / "from" / "a.txt", "same")}
    real = fileops.same_content

    def edited_meanwhile(first, second):
        same = real(first, second)
        files[which].write_text("new words")
        return same

    monkeypatch.setattr(fileops, "same_content", edited_meanwhile)
    with Journal("test") as journal, pytest.raises(StepError, match="changed while"):
        if action == "merge":
            journal.merge(str(place / "from"), str(place / "to"))
        else:
            journal.hard_link(str(files["kept"]), str(files["copy"]))
    assert sorted(path.read_text() for path in files.values()) == ["new words", "same"]
    assert not os.path.samefile(*files.values())
    assert cache.load_operation_batches() == []


# Read-only files and other drives -------------------------------------------------------

@pytest.fixture
def two_drives(monkeypatch):
    """Make a rename between the folders "c" and "d" fail the way it does between drives."""
    real = fileops._rename_new

    def rename(src, dst):
        if (os.sep + "c" + os.sep in src) != (os.sep + "c" + os.sep in dst):
            raise OSError(18, "not the same drive")
        real(src, dst)

    monkeypatch.setattr(fileops, "_rename_new", rename)


def lock(path):
    os.chmod(path, stat.S_IREAD)
    return path


def is_locked(path):
    return not os.access(path, os.W_OK)


def test_read_only_files_move_between_drives_and_back(place, two_drives):
    write(place / "c" / "Job" / "one.txt", "1")
    lock(write(place / "c" / "Job" / "two.txt", "2"))
    (place / "d").mkdir()
    before = tree(place)
    with Journal("test") as journal:
        journal.place_folder(str(place / "c" / "Job"), str(place / "d" / "Job"))
    assert tree(place) == {"c/": None, "d/Job/one.txt": "1", "d/Job/two.txt": "2"}
    assert is_locked(place / "d" / "Job" / "two.txt")
    assert cache.replay_operation_log()["problems"] == []
    assert tree(place) == before
    assert is_locked(place / "c" / "Job" / "two.txt")
    os.chmod(place / "c" / "Job" / "two.txt", stat.S_IWRITE)


@pytest.mark.skipif(os.name != "nt", reason="only Windows shares the read-only flag between links")
def test_a_read_only_file_can_be_kept_but_not_replaced_by_a_link(place):
    kept, copy = lock(write(place / "kept.txt", "same")), write(place / "copy.txt", "same")
    with Journal("link") as journal:
        journal.hard_link(str(kept), str(copy))
    assert os.path.samefile(kept, copy)
    assert cache.replay_operation_log()["problems"] == []
    assert (is_locked(kept), is_locked(copy), os.path.samefile(kept, copy)) == (True, False, False)
    assert tree(place) == {"copy.txt": "same", "kept.txt": "same"}

    lock(copy)
    with Journal("link") as journal, pytest.raises(StepError, match="read-only"):
        journal.hard_link(str(kept), str(copy))
    assert os.stat(kept).st_nlink == 1
    for path in (kept, copy):
        os.chmod(path, stat.S_IWRITE)


def test_one_folder_that_is_gone_does_not_stop_the_others(place):
    items = []
    for index, name in enumerate(("One", "Gone", "Three")):
        item = RenameItem()
        item.current_name = item.new_name = name
        item.full_current_path, item.full_new_path = str(place / "in" / name), str(place / "out" / name)
        items.append((index, item))
        write(place / ("in" if name != "Gone" else "out") / name / "a.txt", name)
    (ok, err, _ops), lines = run_worker(ApplyAepWorker(items))
    assert (ok, err) == (2, 1)
    assert any("isn't there any more" in line for line in lines)


# What a cut-off run really did -----------------------------------------------------------

def cut_off(place, name="a.txt"):
    """Move a file and die before the history says that it's done."""
    src = write(place / "in" / name, "first")
    journal = Journal("test")
    journal.move(str(src), str(place / "out" / name))
    journal._conn.close()
    journal._lock.release()
    return src


def test_a_finished_move_is_kept_while_its_drive_is_away(place):
    src = cut_off(place)
    os.rename(place / "out", place / "away")
    assert len(recover()) == 1
    os.rename(place / "away", place / "out")
    assert cache.replay_operation_log()["restored"] == 1
    assert src.read_text() == "first"


def test_a_finished_move_is_kept_when_a_new_file_took_the_old_name(place):
    src = cut_off(place)
    write(src, "a second download")
    assert len(recover()) == 1
    assert "another file is in its old place" in cache.replay_operation_log()["problems"][0]
    assert sorted(tree(place / "in").values()) == ["a second download"]
    assert sorted(tree(place / "out").values()) == ["first"]


def test_a_copy_left_by_a_half_done_move_between_drives_is_cleared(place):
    src = cut_off(place)
    fileops.copy_file(str(place / "out" / "a.txt"), str(src))
    recover()
    cache.replay_operation_log()
    assert tree(place) == {"in/a.txt": "first"}


def test_ctrl_c_right_after_a_move_still_leaves_it_undoable(place, monkeypatch):
    src = write(place / "in" / "a.txt", "text")
    real = fileops.move_file

    def interrupted(source, target):
        real(source, target)
        raise KeyboardInterrupt

    monkeypatch.setattr(fileops, "move_file", interrupted)
    with pytest.raises(KeyboardInterrupt), Journal("test") as journal:
        journal.move(str(src), str(place / "out" / "a.txt"))
    monkeypatch.setattr(fileops, "move_file", real)
    assert cache.replay_operation_log()["restored"] == 1
    assert tree(place) == {"in/a.txt": "text"}


@pytest.mark.skipif(os.name != "nt", reason="only Windows can keep others from reading a file")
def test_a_file_in_use_puts_off_the_check_and_not_the_start(place):
    src = cut_off(place)
    moved = str(place / "out" / "a.txt")
    fileops.copy_file(moved, str(src))
    handle = fileops._open_shared(moved, 0xC0000000, 0)
    try:
        assert recover() == []
    finally:
        os.close(handle)
    assert src.exists() and os.path.exists(moved)
    recover()
    assert src.exists() and not os.path.exists(moved)


def test_a_finished_move_is_kept_when_its_drive_is_away_and_the_old_name_is_taken(place, monkeypatch):
    src = cut_off(place)
    write(src, "a second download")
    os.rename(place / "out", place / "away")
    with monkeypatch.context() as unplugged:
        unplugged.setattr("unifile.journal._drive_away", lambda path: "Q:" if "out" in path else "")
        assert len(recover()) == 1
    os.rename(place / "away", place / "out")
    src.unlink()
    assert cache.replay_operation_log()["restored"] == 1
    assert src.read_text() == "first"


# Moves to another drive -------------------------------------------------------------------

@pytest.mark.parametrize("how", ["write", "replace"])
def test_a_save_during_a_move_to_another_drive_is_never_lost(place, two_drives, monkeypatch, how):
    src, dst = write(place / "c" / "log.txt", "line 1"), place / "d" / "log.txt"
    dst.parent.mkdir()
    real, told = fileops._rename_new, []

    def save_meanwhile(source, target):
        real(source, target)
        try:  # another program saves right after the copy is complete
            if how == "write":
                src.write_text("line 1, line 2")
            else:
                os.replace(write(place / "c" / "log.tmp", "line 1, line 2"), src)
        except OSError:
            told.append("in use")

    monkeypatch.setattr(fileops, "_rename_new", save_meanwhile)
    try:
        fileops.move_file(str(src), str(dst))
    except StepError as exc:
        assert "changed while it was being moved" in str(exc)
        assert src.read_text() == "line 1, line 2" and not dst.exists()
    else:
        assert told == ["in use"], "the other program was told that it couldn't save"
        assert dst.read_text() == "line 1" and not src.exists()


def test_an_undo_that_was_cut_off_can_be_finished(place, two_drives):
    before = {"c/a.txt": "one", "c/b.txt": "two", "c/c.txt": "three"}
    for path, text in before.items():
        write(place / path, text)
    with Journal("test") as journal:
        for name in ("a.txt", "b.txt", "c.txt"):
            journal.move(str(place / "c" / name), str(place / "d" / name))
    # It stopped after bringing b back, while a was still there twice and c was being copied.
    fileops.copy_file(str(place / "d" / "a.txt"), str(place / "c" / "a.txt"))
    fileops.move_file(str(place / "d" / "b.txt"), str(place / "c" / "b.txt"))
    write(Path(fileops.temp_name(str(place / "c"))), "thr")
    result = cache.replay_operation_log()
    assert (result["restored"], result["problems"]) == (3, [])
    assert tree(place) == before


# Somebody else's things -------------------------------------------------------------------

def test_undo_never_moves_another_folder_with_the_same_name(place):
    for name in ("AE 1", "AE 2"):
        write(place / name / "main.aep", name)
    runs = []
    for src, dst in (("AE 1", "Logo"), ("Logo", "Sorted"), ("AE 2", "Logo")):
        with Journal("test") as journal:
            journal.move(str(place / src), str(place / dst))
        runs.append(journal.batch_id)
    after = tree(place)

    result = cache.replay_operation_log(batch_ids=[runs[0]])
    assert (result["restored"], result["skipped"]) == (0, 1)
    assert tree(place) == after

    for run in reversed(runs):
        assert cache.replay_operation_log(batch_ids=[run])["restored"] == 1
    assert tree(place) == {"AE 1/main.aep": "AE 1", "AE 2/main.aep": "AE 2"}


@pytest.mark.parametrize("kind", ["folder", "file"])
def test_undoing_everything_leaves_what_took_a_name_in_the_middle(place, kind):
    inside = "/text.txt" if kind == "folder" else ""
    write(place / f"A{inside}", "real")
    for src, dst in (("A", "B"), ("B", "C")):
        with Journal("test") as journal:
            journal.move(str(place / src), str(place / dst))
    write(place / f"B{inside}", "somebody's own")

    assert cache.replay_operation_log()["restored"] == 0
    assert tree(place) == {f"B{inside}": "somebody's own", f"C{inside}": "real"}

    os.rename(place / "B", place / "mine")
    ids = [batch["operation_batch_id"] for batch in cache.load_operation_batches()]
    assert cache.replay_operation_log(batch_ids=ids)["restored"] == 2
    assert tree(place) == {f"A{inside}": "real", f"mine{inside}": "somebody's own"}


# Trying again ------------------------------------------------------------------------------

def test_undoing_an_older_run_first_can_be_tried_again(place):
    src = write(place / "in" / "a.txt", "text")
    with Journal("first") as first:
        first.move(str(src), str(place / "mid" / "a.txt"))
    with Journal("second") as second:
        second.move(str(place / "mid" / "a.txt"), str(place / "end" / "a.txt"))
    assert cache.replay_operation_log(batch_ids=[first.batch_id])["restored"] == 0
    assert [batch["status"] for batch in cache.load_operation_batches()] == ["partial", "applied"]
    for batch in (second, first):
        assert cache.replay_operation_log(batch_ids=[batch.batch_id])["restored"] == 1
    assert src.read_text() == "text"
    assert [batch["status"] for batch in cache.load_operation_batches()] == ["undone", "undone"]


def test_a_blocked_undo_that_works_later_also_removes_the_new_folders(place):
    src = write(place / "in" / "a.txt", "text")
    with Journal("test") as journal:
        journal.move(str(src), str(place / "new" / "deep" / "a.txt"))
    write(src, "in the way")
    assert cache.replay_operation_log()["restored"] == 0
    src.unlink()
    assert cache.replay_operation_log()["restored"] == 1
    assert tree(place) == {"in/a.txt": "text"}


@pytest.mark.skipif(os.name != "nt", reason="drive letters are a Windows thing")
def test_an_unplugged_drive_is_named(place):
    letter = next(name for name in "QWYZXVU" if not os.path.exists(f"{name}:\\"))
    cache.save_undo_log([{"type": "move", "src": rf"{letter}:\sorted\a.txt", "dst": str(place / "a.txt")}])
    result = cache.replay_operation_log()
    assert f"{letter}: isn't connected" in result["problems"][0]
    assert cache.operation_log_count() == 1, "it can be undone once the drive is back"


# Command line ----------------------------------------------------------------------

def unifile(tmp_path, *args):
    env = {**os.environ, "APPDATA": str(tmp_path / "appdata"), "USERPROFILE": str(tmp_path / "profile")}
    return subprocess.run([sys.executable, "-m", "unifile", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8")


def test_undo_from_the_command_line(tmp_path):
    home, out = tmp_path / "in", tmp_path / "out"
    write(home / "report.pdf", "report")
    write(home / "photo.png", "photo")
    write(home / "movie.mkv.crdownload", "half")
    write(home / "~$letter.docx", "lock")
    before = tree(home)

    assert unifile(tmp_path, "undo").stdout.strip() == "Nothing to undo yet."
    assert unifile(tmp_path, "undo", "--last").returncode == 2

    scan = unifile(tmp_path, "scan", str(home), "--apply-rules", "--destination", str(out), "--json")
    assert json.loads(scan.stdout)["moved"] == 2, scan.stderr
    assert sorted(tree(home)) == ["movie.mkv.crdownload", "~$letter.docx"], "unfinished files stay"

    [run] = json.loads(unifile(tmp_path, "undo", "--json").stdout)
    assert (run["files"], run["status"], run["mode"]) == (2, "applied", "scan")
    undone = unifile(tmp_path, "undo", "--last")
    assert undone.returncode == 0, undone.stderr
    assert "2 files put back" in undone.stdout
    assert tree(home) == before
    assert unifile(tmp_path, "undo", "--run", str(run["id"])).returncode == 2


def test_undo_from_the_command_line_says_what_it_left(tmp_path):
    home, out = tmp_path / "in", tmp_path / "out"
    write(home / "report.pdf", "report")
    unifile(tmp_path, "watch", str(home), "--include-existing", "--once", "--settle", "0", "--apply-rules",
            "--destination", str(out))
    [moved] = [path for path in out.rglob("*") if path.is_file()]
    write(moved, "edited since then")

    undone = unifile(tmp_path, "undo", "--last")

    assert undone.returncode == 1
    assert "report.pdf: it was changed after the move" in undone.stderr
    assert moved.read_text() == "edited since then"


def undo_last():
    return cli_undo.run(SimpleNamespace(last=True, run=None, json=False))


@pytest.mark.parametrize("trouble", ["edited", "name taken", "gone"])
def test_a_run_that_cannot_be_undone_does_not_keep_last_from_the_one_before(place, capsys, trouble):
    for name in ("old", "new"):
        write(place / f"{name}.txt", name)
        with Journal("test") as journal:
            journal.move(str(place / f"{name}.txt"), str(place / name / f"{name}.txt"))
    moved = place / "new" / "new.txt"
    if trouble == "gone":
        moved.unlink()
    else:
        write(moved if trouble == "edited" else place / "new.txt", "somebody's own")

    assert undo_last() == 0
    assert (place / "old.txt").read_text() == "old"
    assert undo_last() == 1, "nothing is left that can go back"
    assert "new.txt: " in capsys.readouterr().err


def test_last_comes_back_to_a_run_that_can_be_undone_by_now(place, capsys):
    write(place / "zero.txt", "zero")
    write(place / "a.txt", "text")
    runs = []
    for src, dst in (("zero.txt", "z/zero.txt"), ("a.txt", "mid/a.txt"), ("mid/a.txt", "end/a.txt")):
        with Journal("test") as journal:
            journal.move(str(place / src), str(place / dst))
        runs.append(journal.batch_id)
    assert cli_undo.run(SimpleNamespace(last=False, run=runs[1], json=False)) == 1
    assert undo_last() == 0
    assert (place / "mid" / "a.txt").exists()
    assert undo_last() == 0
    assert (place / "a.txt").exists() and not (place / "zero.txt").exists()
