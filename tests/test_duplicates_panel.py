"""The duplicate finder: what counts as a copy, and what happens to the ticked ones."""
import os
import random
import subprocess
import sys
import time

import pytest
from PyQt6.QtWidgets import QStyle

from unifile import cache, duplicates, fileops, keep_rules, workers
from unifile.dialogs import duplicates as module
from unifile.dialogs.duplicates import DuplicatePanel
from unifile.duplicates import ProgressiveDuplicateDetector, ScanCancelled

RECYCLE, DELETE, LINK, MOVE = range(4)


@pytest.fixture
def home(history, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "is_protected", lambda _path: False)
    monkeypatch.setattr(keep_rules, "_RULES_FILE", str(tmp_path / "keep_rules.json"))
    monkeypatch.setattr(module.QMessageBox, "question",
                        lambda *_args: module.QMessageBox.StandardButton.Yes)
    folder = tmp_path / "home"
    folder.mkdir()
    return folder


@pytest.fixture
def panel(home, qtbot):
    made = DuplicatePanel()
    qtbot.addWidget(made)
    yield made
    made.stop()


def junction(link, target):
    if os.name == "nt":
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def scan(panel, qtbot, home):
    panel.txt_path.setText(str(home))
    panel.spn_min.setCurrentIndex(0)
    panel._start_scan()
    qtbot.waitUntil(panel.btn_scan.isEnabled, timeout=20_000)


def rows(panel):
    return {os.path.basename(path): row for group in panel._visible_groups() for row, path, _ in panel._rows(group)}


def tick(panel, *names):
    for name, row in rows(panel).items():
        row.setCheckState(0, module.Qt.CheckState.Checked if name in names else module.Qt.CheckState.Unchecked)


def ticked(panel):
    return sorted(name for name, row in rows(panel).items() if row.checkState(0) == module.Qt.CheckState.Checked)


def apply(panel, qtbot, action):
    panel.cmb_action.setCurrentIndex(action)
    panel._apply_action()
    qtbot.waitUntil(lambda: panel._action_worker is None, timeout=20_000)


def groups_of(paths):
    found = ProgressiveDuplicateDetector().detect([(str(path), path.stat().st_size) for path in paths])
    return {os.path.basename(path): info for path, info in found.items()}


def test_a_file_reached_through_two_paths_is_one_file(home):
    (home / "real").mkdir()
    (home / "real" / "a.txt").write_text("text")
    junction(home / "again", home / "real")
    assert groups_of([home / "real" / "a.txt", home / "again" / "a.txt"]) == {}


def test_hard_links_are_shown_as_linked_and_not_as_waste(home, panel, qtbot):
    (home / "a.txt").write_text("text" * 100)
    os.link(home / "a.txt", home / "b.txt")
    (home / "c.txt").write_text("text" * 100)
    os.utime(home / "c.txt", (1_700_000_000, 1_700_000_000))  # the newest copy is the one to keep

    found = groups_of([home / "a.txt", home / "b.txt", home / "c.txt"])
    assert {info.group_id for info in found.values()} == {1}
    assert (found["b.txt"].linked_to, found["c.txt"].linked_to) == (str(home / "a.txt"), "")
    assert [name for name, info in found.items() if info.is_original] == ["a.txt"]

    scan(panel, qtbot, home)
    assert rows(panel)["b.txt"].text(4) == "ALREADY LINKED"
    assert "1 duplicate file " in panel.lbl_summary.text() and "1 already linked" in panel.lbl_summary.text()
    panel._auto_select()
    assert ticked(panel) == ["c.txt"]


def test_the_scan_stays_out_of_linked_folders(home, panel, qtbot):
    (home / "real").mkdir()
    (home / "real" / "a.txt").write_text("text")
    junction(home / "again", home / "real")
    scan(panel, qtbot, home)
    assert panel._groups == {}
    assert panel.lbl_status.text().startswith("No duplicates found among 1 file.")
    assert "SHA-256 content hash" in panel.lbl_status.text()


@pytest.mark.parametrize("action", [RECYCLE, DELETE, LINK, MOVE])
def test_no_action_runs_when_every_copy_is_ticked(home, panel, qtbot, action):
    for name in ("a.txt", "b.txt"):
        (home / name).write_text("text")
    scan(panel, qtbot, home)
    tick(panel, "a.txt", "b.txt")
    apply(panel, qtbot, action)
    assert "Every copy is ticked" in panel.lbl_status.text()
    assert sorted(path.name for path in home.iterdir()) == ["a.txt", "b.txt"]


def test_linking_can_be_undone_and_the_list_shows_it(home, panel, qtbot):
    for name in ("a.txt", "b.txt", "c.txt"):
        (home / name).write_text("text")
    scan(panel, qtbot, home)
    panel._auto_select()
    with qtbot.waitSignal(panel.undo_available):
        apply(panel, qtbot, LINK)
    assert (home / "a.txt").stat().st_nlink == 3
    assert "2 linked" in panel.lbl_status.text()
    assert [row.text(4) for row in rows(panel).values()].count("ALREADY LINKED") == 2
    assert "0 duplicate files" in panel.lbl_summary.text()
    assert cache.replay_operation_log()["restored"] == 2
    assert (home / "a.txt").stat().st_nlink == 1


@pytest.mark.skipif(os.name != "nt", reason="needs the Windows Recycle Bin")
def test_recycling_can_be_undone(home, panel, qtbot):
    for name in ("a.txt", "b.txt"):
        (home / name).write_text("text")
    scan(panel, qtbot, home)
    panel._auto_select()
    with qtbot.waitSignal(panel.undo_available):
        apply(panel, qtbot, RECYCLE)
    assert len(list(home.iterdir())) == 1
    result = cache.replay_operation_log()
    assert (result["restored"], result["problems"]) == (1, [])
    assert [path.read_text() for path in home.iterdir()] == ["text", "text"]


def test_moving_goes_into_the_undo_history(home, panel, qtbot, tmp_path, monkeypatch):
    for name in ("a.txt", "b.txt"):
        (home / name).write_text("text")
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *_args: str(tmp_path / "out"))
    scan(panel, qtbot, home)
    panel._auto_select()
    apply(panel, qtbot, MOVE)
    assert len(list((tmp_path / "out").iterdir())) == 1
    assert panel._groups == {}, "one file on its own is no longer a duplicate"
    assert cache.replay_operation_log()["restored"] == 1
    assert sorted(path.name for path in home.iterdir()) == ["a.txt", "b.txt"]


def test_a_copy_is_only_removed_while_another_one_really_exists(home, panel, qtbot):
    for name in ("a.txt", "b.txt", "x.txt", "y.txt"):
        (home / name).write_text("text" if name in "a.txt b.txt" else "other")
    scan(panel, qtbot, home)
    panel._auto_select()
    going = ticked(panel)
    keeper = next(name for name in ("a.txt", "b.txt") if name not in going)
    copy = next(name for name in ("a.txt", "b.txt") if name in going)
    (home / keeper).write_text("rewritten after the scan")
    apply(panel, qtbot, DELETE)
    assert (home / copy).read_text() == "text"
    assert "gone or has changed" in rows(panel)[copy].text(4)
    assert sum((home / name).exists() for name in ("x.txt", "y.txt")) == 1
    assert panel.lbl_status.text() == "1 deleted, 1 left alone (the reasons are in the list)."


def test_a_look_alike_is_never_replaced_by_a_link(home, panel, qtbot):
    for name in ("a.txt", "b.txt"):
        (home / name).write_text("text")
    scan(panel, qtbot, home)
    for info in panel._dup_map.values():
        info.is_perceptual = True
    panel._auto_select()
    [copy] = ticked(panel)
    apply(panel, qtbot, LINK)
    assert (home / copy).stat().st_nlink == 1
    assert "only similar" in rows(panel)[copy].text(4)


def test_protected_files_and_refusing_drives_stay_in_the_list(home, panel, qtbot, monkeypatch):
    for folder in ("a", "protected"):
        (home / folder).mkdir()
        (home / folder / f"{folder}.txt").write_text("text")
    scan(panel, qtbot, home)
    monkeypatch.setattr(module, "is_protected", lambda path: path.endswith("protected.txt"))
    tick(panel, "protected.txt")
    apply(panel, qtbot, DELETE)
    assert "protected folder" in rows(panel)["protected.txt"].text(4)

    def no_bin(_path):
        raise fileops.StepError("This drive has no Recycle Bin, so the file was left in place.")

    monkeypatch.setattr(fileops, "recycle", no_bin)
    tick(panel, "a.txt")
    apply(panel, qtbot, RECYCLE)
    assert "no Recycle Bin" in rows(panel)["a.txt"].text(4)
    assert (home / "a" / "a.txt").exists() and (home / "protected" / "protected.txt").exists()


def test_groups_hidden_by_the_filter_are_left_alone(home, panel, qtbot):
    for name in ("a.txt", "b.txt"):
        (home / name).write_text("text")
    scan(panel, qtbot, home)
    panel._auto_select()
    panel.cmb_type_filter.setCurrentText("Visual (image) matches only")
    apply(panel, qtbot, DELETE)
    assert panel.lbl_status.text() == "Select at least one duplicate first."
    assert sorted(path.name for path in home.iterdir()) == ["a.txt", "b.txt"]


def test_changing_the_filter_during_an_action_leaves_no_ghost_rows(home, panel, qtbot):
    for name in ("a.bin", "b.bin"):
        (home / name).write_bytes(b"same" * 100)
    scan(panel, qtbot, home)
    panel._auto_select()
    panel.cmb_action.setCurrentIndex(DELETE)
    panel._apply_action()
    panel.cmb_type_filter.setCurrentIndex(2)  # looks alike only, which hides the group
    qtbot.waitUntil(lambda: panel._action_worker is None, timeout=20_000)
    panel.cmb_type_filter.setCurrentIndex(0)
    assert len(os.listdir(home)) == 1
    assert rows(panel) == {}


def test_a_file_that_grew_since_the_folder_was_read_is_not_a_copy(home):
    log, backup = home / "app.log", home / "backup.log"
    for path in (log, backup):
        path.write_text("line\n" * 20)
    listed = [(str(path), path.stat().st_size) for path in (log, backup)]
    with log.open("a") as file:
        file.write("one more line\n")
    assert ProgressiveDuplicateDetector(enable_perceptual=False, enable_audio=False).detect(listed) == {}


def test_closing_ends_a_scan_in_the_middle_of_a_big_file(home):
    for name in ("a.bin", "b.bin"):
        (home / name).write_bytes(b"x" * 1_000_000)
    checks = []

    def closed():
        checks.append(1)
        return len(checks) > 10  # two files: listed twice, first and last part each, then blocks of the first one

    with pytest.raises(ScanCancelled):
        ProgressiveDuplicateDetector().detect([(str(home / name), 1_000_000) for name in ("a.bin", "b.bin")],
                                              cancel=closed)
    assert len(checks) == 11


def test_a_scan_that_fails_says_so_instead_of_no_duplicates(qtbot, home, monkeypatch):
    def broken(self, *args, **kwargs):
        raise RuntimeError("the drive went away")

    monkeypatch.setattr("unifile.duplicates.ProgressiveDuplicateDetector.detect", broken)
    (home / "a.bin").write_bytes(b"a" * 100)
    panel = DuplicatePanel()
    qtbot.addWidget(panel)
    panel.txt_path.setText(str(home))
    panel._start_scan()
    qtbot.waitUntil(panel.btn_scan.isEnabled, timeout=5000)
    assert panel.lbl_status.text() == "The scan failed: the drive went away"


def test_stop_ends_a_big_picture_comparison_at_once_and_keeps_what_it_found(home, panel, qtbot, monkeypatch):
    for name in ("a.txt", "b.txt"):
        (home / name).write_text("the same text")
    for number in range(2_000):
        (home / f"{number}.jpg").write_bytes(b"%08d" % number)
    dice, compared, query = random.Random(1), [], duplicates._BKTree.query
    monkeypatch.setattr(duplicates, "_compute_phash", lambda _path: f"{dice.getrandbits(64):064b}")
    monkeypatch.setattr(duplicates._BKTree, "query",
                        lambda tree, *args: compared.append(1) or query(tree, *args))
    panel.txt_path.setText(str(home))
    panel.spn_min.setCurrentIndex(0)
    assert panel.btn_stop.isHidden()
    panel._start_scan()
    assert not panel.btn_stop.isHidden()
    qtbot.waitUntil(lambda: bool(compared), timeout=60_000)
    before = time.process_time()
    panel.btn_stop.click()
    qtbot.waitUntil(panel.btn_scan.isEnabled, timeout=60_000)
    assert time.process_time() - before < 1
    assert len(compared) < 2_000
    assert panel.lbl_status.text() == "The scan was stopped. This is what it had found."
    assert sorted(rows(panel)) == ["a.txt", "b.txt"]
    assert panel.btn_stop.isHidden()


def test_a_scan_stopped_before_it_finds_anything_says_so(home, panel, qtbot):
    (home / "a.txt").write_text("text")
    panel.txt_path.setText(str(home))
    panel._start_scan()
    panel.btn_stop.click()
    qtbot.waitUntil(panel.btn_scan.isEnabled, timeout=20_000)
    assert panel.lbl_status.text() == "The scan was stopped."


@pytest.mark.parametrize("kind", ["picture", "sound", "meaning"])
def test_each_comparison_checks_for_a_stop(home, monkeypatch, kind):
    paths = [home / f"{number}.{'mp3' if kind == 'sound' else 'jpg'}" for number in range(4)]
    for number, path in enumerate(paths):
        path.write_bytes(b"x" * (number + 1))
    prepared = []  # once all four are ready, only comparing them is left
    monkeypatch.setattr(duplicates, "_compute_phash", lambda path: prepared.append(path) or "01" * 32)
    monkeypatch.setattr(duplicates, "_find_fpcalc", lambda: "fpcalc")
    monkeypatch.setattr(duplicates, "_audio_fingerprint", lambda path: prepared.append(path) or (100, [1, 2, 3]))

    class Embedder:
        def embed_paths(self, batch):
            prepared.extend(batch)
            return {path: [1.0, 0.0] for path in batch}

    detector = ProgressiveDuplicateDetector(
        enable_perceptual=kind == "picture", enable_audio=kind == "sound",
        enable_semantic=kind == "meaning", semantic_embedder=Embedder())
    with pytest.raises(ScanCancelled):
        detector.detect([(str(path), path.stat().st_size) for path in paths], cancel=lambda: len(prepared) == 4)
    assert detector.dup_map == {}


def test_cancelling_the_main_scan_ends_its_search_for_duplicates(home, monkeypatch):
    for name in ("a.txt", "b.txt"):
        (home / name).write_text("text")
    worker = workers.ScanFilesWorker(str(home), "", [], check_hashes=True, include_folders=False)
    results, log, hashed = [], [], []
    worker.result_ready.connect(results.append)
    worker.log.connect(log.append)
    hash_partial = ProgressiveDuplicateDetector._hash_partial

    def cancel_at_the_first(self, *args, **kwargs):
        hashed.append(1)
        worker.cancel()
        return hash_partial(self, *args, **kwargs)

    monkeypatch.setattr(ProgressiveDuplicateDetector, "_hash_partial", cancel_at_the_first)
    worker.run()
    assert (len(hashed), results) == (1, [])
    assert "  Scan cancelled at 0/2" in log


@pytest.mark.skipif(os.name != "nt", reason="only Windows locks a file that's open elsewhere")
def test_files_another_program_has_locked_are_not_called_compared(home, panel, qtbot):
    paths = [home / name for name in ("a.txt", "b.txt", "locked.png")]
    for path in paths:
        path.write_text("text" * (1 + (path.suffix == ".png")))
    (home / "damaged.png").write_bytes(b"not a picture")
    code = ("import ctypes,sys;k=ctypes.windll.kernel32;k.CreateFileW.restype=ctypes.c_void_p;"
            "print([k.CreateFileW(p,0x80000000,0,None,3,0,None) for p in sys.argv[1:]],flush=True);input()")
    with subprocess.Popen([sys.executable, "-c", code, *map(str, paths)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as other:
        other.stdout.readline()
        scan(panel, qtbot, home)
        other.communicate(b"\n")
    assert panel.lbl_status.text().startswith(
        "No duplicates found among 1 file. 3 files couldn't be read, maybe because another program has them open.")
    scan(panel, qtbot, home)
    assert "couldn't be read" not in panel.lbl_status.text()
    assert sorted(rows(panel)) == ["a.txt", "b.txt"]


def three_copies(home):
    for number, folder in enumerate(("Photos", "Desktop", "Downloads")):
        (home / folder).mkdir()
        (home / folder / f"{folder}.txt").write_text("the same text")
        os.utime(home / folder / f"{folder}.txt", (1_000 + number, 1_000 + number))


def test_new_keep_rules_go_through_the_list_without_another_scan(home, panel, qtbot, monkeypatch):
    three_copies(home)
    for name in ("x.txt", "y.txt"):
        (home / name).write_text("something else")
        os.utime(home / name, (5_000, 5_000 + (name == "y.txt")))
    scan(panel, qtbot, home)
    panel._auto_select()
    assert ticked(panel) == ["Desktop.txt", "Photos.txt", "x.txt"]
    monkeypatch.setattr(ProgressiveDuplicateDetector, "detect", None)

    panel._use_rules(keep_rules.normalize([{"kind": "folder", "on": True, "value": [str(home / "Photos")]}]))
    texts = {name: row.text(4) for name, row in rows(panel).items()}
    assert texts == {"Photos.txt": "KEEP", "Desktop.txt": "DUPLICATE", "Downloads.txt": "DUPLICATE",
                     "x.txt": "DUPLICATE", "y.txt": "KEEP"}
    assert ticked(panel) == ["x.txt"]  # the other group keeps another copy now, so its ticks were for the wrong files
    assert sorted(group.text(1).split("decided by: ")[1] for group in panel._visible_groups()) == [
        "Photos folder", "newest"]
    assert "1 group now keeps another copy" in panel.lbl_status.text()
    assert "Keeps: preferred folder, then largest" in panel.lbl_rules.text()
    panel._auto_select()
    assert ticked(panel) == ["Desktop.txt", "Downloads.txt", "x.txt"]

    again = DuplicatePanel()
    qtbot.addWidget(again)
    assert again._rules == panel._rules


def test_a_protected_copy_has_no_tick_box_and_no_action_takes_it(home, panel, qtbot):
    three_copies(home)
    panel._use_rules(keep_rules.normalize([
        {"kind": "date", "on": True, "value": "newest"},
        {"kind": "protected", "on": True, "value": [str(home / "Photos")]}]))
    scan(panel, qtbot, home)
    assert rows(panel)["Photos.txt"].text(4) == "PROTECTED"
    assert rows(panel)["Photos.txt"].data(0, module.Qt.ItemDataRole.CheckStateRole) is None
    assert "1 duplicate file " in panel.lbl_summary.text()
    panel._auto_select()
    assert ticked(panel) == ["Desktop.txt"]
    panel._deselect_all()
    assert rows(panel)["Photos.txt"].data(0, module.Qt.ItemDataRole.CheckStateRole) is None

    tick(panel, "Photos.txt")  # a tick that shouldn't be there
    apply(panel, qtbot, DELETE)
    assert (home / "Photos" / "Photos.txt").exists()
    assert "protected folders under Keep Rules" in rows(panel)["Photos.txt"].text(4)

    panel._use_rules(keep_rules.normalize([]))
    assert rows(panel)["Photos.txt"].data(0, module.Qt.ItemDataRole.CheckStateRole) is not None


def test_the_tick_boxes_fit_in_their_column(panel):
    for tree in panel._result_trees():
        box = tree.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth)
        assert tree.columnWidth(0) >= 2 * tree.indentation() + box


def test_the_list_picks_another_copy_when_the_one_to_keep_was_deleted_by_hand(home, panel, qtbot):
    three_copies(home)
    scan(panel, qtbot, home)
    assert rows(panel)["Downloads.txt"].text(4) == "KEEP"
    tick(panel, "Downloads.txt")
    apply(panel, qtbot, DELETE)
    assert {name: row.text(4) for name, row in rows(panel).items()} == {"Desktop.txt": "KEEP", "Photos.txt": "DUPLICATE"}
    assert panel._visible_groups()[0].text(1) == "Group 1: 2 files, decided by: newest"
    assert "1 duplicate file " in panel.lbl_summary.text()
