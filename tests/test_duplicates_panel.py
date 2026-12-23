"""The duplicate finder: what counts as a copy, and what happens to the ticked ones."""
import ctypes
import os
import random
import shutil
import stat
import subprocess
import sys
import time

import pytest
from PyQt6.QtWidgets import QStyle

from unifile import cache, duplicate_store, duplicates, fileops, keep_rules, workers
from unifile.dialogs import duplicates as module
from unifile.dialogs.duplicates import DuplicatePanel
from unifile.duplicates import ProgressiveDuplicateDetector, ScanCancelled

RECYCLE, DELETE, LINK, MOVE = range(4)


@pytest.fixture
def home(history, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "is_protected", lambda _path: False)
    monkeypatch.setattr(keep_rules, "_RULES_FILE", str(tmp_path / "keep_rules.json"))
    monkeypatch.setattr(duplicate_store, "_DB_FILE", str(tmp_path / "scans" / "scans.sqlite3"))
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


def scan(panel, qtbot, home, everything=True):
    panel.txt_path.setText(str(home))
    if everything:
        panel.spn_min.setCurrentIndex(0)
    panel._start_scan()
    qtbot.waitUntil(panel.btn_scan.isEnabled, timeout=20_000)


def rows(panel):
    return {os.path.basename(path): row for group in panel._visible_groups() for row, path, _ in panel._rows(group)}


def tick(panel, *names):
    for name, row in rows(panel).items():
        if name in names or row.data(0, module.Qt.ItemDataRole.CheckStateRole) is not None:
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


@pytest.fixture
def reads(monkeypatch):
    """What a scan had to read, by name."""
    seen = []
    for owner, name in ((ProgressiveDuplicateDetector, "_hash_partial"), (ProgressiveDuplicateDetector, "_hash_full"),
                        (duplicates, "_compute_phash")):
        def counted(*args, real=getattr(owner, name), place=int(owner is not duplicates), **kwargs):
            seen.append(os.path.basename(args[place]))
            return real(*args, **kwargs)
        monkeypatch.setattr(owner, name, counted)
    return seen


def saved_menu(panel):
    panel._list_saved()
    return [action for action in panel.btn_saved.menu().actions() if not action.isSeparator()]


def reopened(panel, qtbot, number=0):
    """Close the panel and open a saved scan in a new one, the way a restart does."""
    panel.stop()
    again = DuplicatePanel()
    qtbot.addWidget(again, before_close_func=DuplicatePanel.stop)
    saved_menu(again)[number].trigger()
    qtbot.waitUntil(again.btn_scan.isEnabled, timeout=20_000)
    return again


def test_files_that_did_not_change_are_not_read_again(home, panel, qtbot, reads):
    from PIL import Image
    big = os.urandom(200_000)
    for name in ("a.bin", "b.bin", "c.bin"):
        (home / name).write_bytes(big)
    picture = Image.effect_mandelbrot((200, 200), (-2, -1.2, 1, 1.2), 50)
    picture.save(home / "one.png")
    picture.resize((100, 100)).save(home / "two.png")
    scan(panel, qtbot, home)
    first = {name: row.text(4) for name, row in rows(panel).items()}
    assert sorted(set(reads)) == ["a.bin", "b.bin", "c.bin", "one.png", "two.png"]

    reads.clear()
    scan(panel, qtbot, home)
    assert reads == []
    assert {name: row.text(4) for name, row in rows(panel).items()} == first

    when = (home / "b.bin").stat()
    (home / "b.bin").write_bytes(big[:-1] + bytes([big[-1] ^ 1]))  # the same size, another ending
    (home / "new.bin").write_bytes(big)
    os.replace(home / "new.bin", home / "c.bin")  # the same size and time, but another file
    os.utime(home / "c.bin", ns=((home / "a.bin").stat().st_atime_ns, when.st_mtime_ns))
    scan(panel, qtbot, home)
    assert sorted(set(reads)) == ["b.bin", "c.bin"]
    assert sorted(rows(panel)) == ["a.bin", "c.bin", "one.png", "two.png"]


def test_a_finished_scan_opens_again_with_its_groups_and_ticks(home, panel, qtbot, reads):
    three_copies(home)
    scan(panel, qtbot, home)
    tick(panel, "Photos.txt")
    before = {name: row.text(4) for name, row in rows(panel).items()}
    header = panel._visible_groups()[0].text(1)
    reads.clear()
    again = reopened(panel, qtbot)
    assert {name: row.text(4) for name, row in rows(again).items()} == before
    assert (ticked(again), again._visible_groups()[0].text(1)) == (["Photos.txt"], header)
    assert (again.txt_path.text(), reads) == (str(home), [])
    assert again.lbl_status.text().startswith("This is the scan from ")
    again._deselect_all()
    assert ticked(reopened(again, qtbot)) == []


def test_a_stopped_scan_opens_again_and_says_so(home, panel, qtbot, monkeypatch):
    three_copies(home)
    for number in range(3):
        (home / f"{number}.jpg").write_bytes(b"%d" % number)
    monkeypatch.setattr(duplicates, "_compute_phash", lambda _path: panel._worker.cancel() or "01" * 32)
    scan(panel, qtbot, home)
    assert panel.lbl_status.text() == "The scan was stopped. This is what it had found."
    tick(panel, "Desktop.txt")
    assert saved_menu(panel)[0].text().endswith(", 1 group, stopped early")
    again = reopened(panel, qtbot)
    assert ticked(again) == ["Desktop.txt"]
    assert again.lbl_status.text().endswith("It was stopped early.")


def test_what_changed_since_a_saved_scan_is_shown_and_checked_again(home, panel, qtbot, monkeypatch):
    three_copies(home)
    for name in ("x.txt", "y.txt", "z.txt"):
        (home / name).write_text("three more")
        os.utime(home / name, (100, 100))
    scan(panel, qtbot, home)
    panel._auto_select()
    assert ticked(panel) == ["Desktop.txt", "Photos.txt", "y.txt", "z.txt"]
    panel.stop()
    (home / "Photos" / "Photos.txt").unlink()
    (home / "Desktop" / "Desktop.txt").write_text("THE SAME TEXT")
    (home / "z.txt").write_text("THREE MORE")
    os.utime(home / "z.txt", (100, 100))  # its size and time still look the same

    again = reopened(panel, qtbot)
    assert "1 file is gone. 1 was changed since and is compared again" in again.lbl_status.text()
    assert rows(again)["Desktop.txt"].text(4) == "CHANGED"
    assert ticked(again) == ["y.txt", "z.txt"]
    tick(again, "Desktop.txt", "y.txt", "z.txt")
    apply(again, qtbot, DELETE)
    assert sorted(path.name for path in home.rglob("*.txt")) == ["Desktop.txt", "Downloads.txt", "x.txt", "z.txt"]
    assert "1 deleted, 2 left alone" in again.lbl_status.text()

    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *_args: str(home / "Copies"))
    tick(again, "Desktop.txt")
    apply(again, qtbot, MOVE)
    assert "0 moved, 1 left alone" in again.lbl_status.text() and not (home / "Copies").exists()


def test_a_saved_scan_knows_the_links_made_since_and_the_ones_undone(home, panel, qtbot):
    three_copies(home)
    scan(panel, qtbot, home)
    panel._auto_select()
    apply(panel, qtbot, LINK)
    again = reopened(panel, qtbot)
    assert sorted(row.text(4) for row in rows(again).values()) == ["ALREADY LINKED", "ALREADY LINKED", "KEEP"]
    assert "changed" not in again.lbl_status.text()
    cache.replay_operation_log()
    assert "ALREADY LINKED" not in {row.text(4) for row in rows(reopened(again, qtbot)).values()}


def test_ticks_made_to_keep_another_copy_are_dropped(home, panel, qtbot):
    three_copies(home)
    scan(panel, qtbot, home)
    panel._auto_select()
    panel.stop()
    keep_rules.save_rules(keep_rules.normalize([{"kind": "folder", "on": True, "value": [str(home / "Photos")]}]))
    again = reopened(panel, qtbot)
    assert (rows(again)["Photos.txt"].text(4), ticked(again)) == ("KEEP", [])
    again._auto_select()
    assert ticked(reopened(again, qtbot)) == ["Desktop.txt", "Downloads.txt"]


def test_saved_scans_can_be_forgotten_and_a_missing_drive_is_named(home, panel, qtbot, tmp_path, reads):
    assert [action.text() for action in saved_menu(panel)] == ["No saved scans yet"]
    three_copies(home)
    scan(panel, qtbot, home)
    panel.stop()
    home.rename(tmp_path / "unplugged")
    again = reopened(panel, qtbot)
    assert again.lbl_status.text() == f"{home} isn't there right now. Connect its drive and open the scan again."
    (tmp_path / "unplugged").rename(home)
    again = reopened(again, qtbot)
    assert len(rows(again)) == 3

    saved_menu(again)[-1].trigger()
    qtbot.waitUntil(lambda: "Saved scans are gone" in again.lbl_status.text(), timeout=20_000)
    assert [action.text() for action in saved_menu(again)] == ["No saved scans yet"]
    again.stop()
    assert b"Photos.txt" not in (tmp_path / "scans" / "scans.sqlite3").read_bytes()
    reads.clear()
    scan(again, qtbot, home)
    assert len(reads) == 3


def test_stop_ends_an_action_between_two_files_and_in_the_middle_of_a_big_one(home, panel, qtbot, monkeypatch):
    three_copies(home)
    scan(panel, qtbot, home)
    panel._auto_select()
    real = fileops.same_content

    def stopped_half_way(first, second, keep_going):
        panel._action_worker.requestInterruption()
        return real(first, second, keep_going)

    monkeypatch.setattr(fileops, "same_content", stopped_half_way)
    apply(panel, qtbot, DELETE)
    assert len(list(home.rglob("*.txt"))) == 3
    assert panel.lbl_status.text() == (
        "0 deleted, 1 left alone (the reasons are in the list), 1 not reached before you stopped it.")


def fill(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
        os.utime(folder / name, (1_000_000, 1_000_000))
    return folder


TRIP = {"a.jpg": "one" * 900, "b.txt": "two" * 900, "deep/er/c.txt": "three" * 900}


def folder_groups(panel):
    return [[os.path.basename(path) for _row, path, _info in panel._rows(group)]
            for group in panel._all_groups() if group.text(4) == "Folder"]


def test_folders_that_are_the_same_through_every_level_are_one_group(home, panel, qtbot):
    for name in ("Old", "New"):
        fill(home / name / "Trip", TRIP)
        (home / name / "Trip" / "empty").mkdir()
    fill(home, {"loose.txt": TRIP["b.txt"]})
    fill(home / "Other", {**TRIP, "a.jpg": "ONE" * 900})
    scan(panel, qtbot, home)
    # Old and New are the outermost ones, and deep in Other is another copy of their deep folder.
    assert sorted(folder_groups(panel)) == [["New", "Old"], ["deep", "deep", "deep"]]
    assert "2 folders with the same 3 files, decided by: first in the list" in panel._all_groups()[0].text(1)
    text = next(group for group in panel._all_groups() if group.text(4) == "Exact")
    assert text.text(1).endswith("4 files, decided by: whole folder, then first in the list")
    marks = {path: (row.text(4), row.data(0, module.Qt.ItemDataRole.CheckStateRole) is not None)
             for row, path, _info in panel._rows(text)}
    assert marks == {str(home / "New" / "Trip" / "b.txt"): ("KEEP", False),
                     str(home / "Old" / "Trip" / "b.txt"): ("WITH ITS FOLDER", False),
                     str(home / "Other" / "b.txt"): ("DUPLICATE", True), str(home / "loose.txt"): ("DUPLICATE", True)}
    panel._auto_select()
    sizes = {name: len(text) for name, text in TRIP.items()}
    assert panel.lbl_summary.text().startswith("3 duplicate groups  •  6 duplicate files  •  " + module.format_size(
        sum(sizes.values()) + sizes["deep/er/c.txt"] + 2 * sizes["b.txt"]))


@pytest.mark.parametrize("change", ["content", "small content", "name", "extra file", "empty folder", "link", "project",
                                    "ignored", "cloud"])
def test_folders_that_differ_anywhere_are_not_one_group(home, panel, qtbot, change):
    fill(home / "Old", {**TRIP, "deep/tiny.txt": "tiny"})
    new = fill(home / "New", {**TRIP, "deep/tiny.txt": "tiny"})
    if change == "content":
        fill(new, {"deep/er/c.txt": "THREE" * 900})
    elif change == "small content":
        fill(new, {"deep/tiny.txt": "TINY"})
    elif change == "name":
        (new / "deep" / "er" / "c.txt").rename(new / "deep" / "er" / "d.txt")
    elif change == "extra file":
        fill(new, {"deep/er/d.txt": ""})
    elif change == "empty folder":
        (new / "deep" / "more").mkdir()
    elif change == "link":
        junction(new / "deep" / "elsewhere", home / "Old" / "deep")
    elif change == "project":
        fill(new, {"deep/code/.git/config": "x" * 2000})
    elif change == "ignored":
        fill(home, {".unifile_ignore": "secret.txt\n"})
        fill(new, {"deep/secret.txt": "x" * 2000})
    elif os.name == "nt":
        ctypes.windll.kernel32.SetFileAttributesW(str(fill(new, {"deep/far.txt": "far"}) / "deep" / "far.txt"), 0x1000)
    else:
        pytest.skip("only Windows marks files as online only")
    panel.spn_min.setCurrentIndex(1)  # 1 KB, so the tiny files aren't compared by themselves
    scan(panel, qtbot, home, everything=False)
    assert folder_groups(panel) == ([["er", "er"]] if change not in ("content", "name", "extra file") else [])


def test_small_files_count_in_a_folder_but_never_make_a_group(home, panel, qtbot):
    for name in ("Old", "New"):
        fill(home / name, {"big.txt": "big" * 900, "tiny.txt": "tiny"})
        fill(home / f"{name} notes", {"tiny.txt": "tiny"})
    panel.spn_min.setCurrentIndex(1)
    scan(panel, qtbot, home, everything=False)
    assert folder_groups(panel) == [["New", "Old"]] and len(panel._groups) == 1


@pytest.mark.parametrize("action", [pytest.param(RECYCLE, marks=pytest.mark.skipif(os.name != "nt", reason="Windows")),
                                    DELETE])
def test_removing_a_folder_takes_only_what_the_other_one_has(home, panel, qtbot, action):
    for name in ("Keep", "Spare"):
        fill(home / name, TRIP)
        (home / name / "empty").mkdir()
    fill(home, {"loose.txt": TRIP["b.txt"]})
    scan(panel, qtbot, home)
    fill(home / "Spare", {"deep/new.txt": "made after the scan", "a.jpg": "changed after it"})
    tick(panel, "Spare", "loose.txt")
    apply(panel, qtbot, action)
    left = sorted(path.relative_to(home).as_posix() for path in home.rglob("*") if path.is_file())
    assert left == ["Keep/a.jpg", "Keep/b.txt", "Keep/deep/er/c.txt", "Spare/a.jpg", "Spare/deep/new.txt"]
    assert "Left alone: 2 of its 4 files stayed." in rows(panel)["Spare"].text(4)
    assert not (home / "Spare" / "deep" / "er").exists()

    (home / "Spare" / "deep" / "new.txt").unlink()
    fill(home / "Spare", TRIP)
    tick(panel, "Spare")
    with qtbot.waitSignal(panel.undo_available, raising=action == RECYCLE, timeout=3_000):
        apply(panel, qtbot, action)
    assert not (home / "Spare").exists() and panel._groups == {}
    if action == RECYCLE:
        done = cache.replay_operation_log(batch_ids=[max(batch["operation_batch_id"] for batch in cache.load_operation_batches())])
        assert (done["restored"], done["problems"]) == (3, [])
        assert (home / "Spare" / "deep" / "er" / "c.txt").read_text() == TRIP["deep/er/c.txt"]


def test_a_copy_outside_can_go_once_the_folders_are_settled(home, panel, qtbot):
    for name in ("Keep", "Spare"):
        fill(home / name, TRIP)
    fill(home, {"loose.txt": TRIP["b.txt"]})
    scan(panel, qtbot, home)
    tick(panel, "Spare")
    apply(panel, qtbot, DELETE)
    assert {path: row.text(4) for path, row in rows(panel).items()} == {"b.txt": "KEEP", "loose.txt": "DUPLICATE"}
    assert rows(panel)["b.txt"].data(0, module.Qt.ItemDataRole.CheckStateRole) is not None
    assert panel._all_groups()[0].text(1).endswith("2 files, decided by: first in the list")


def test_linking_and_moving_a_folder(home, panel, qtbot, tmp_path, monkeypatch):
    for name in ("Keep", "Spare"):
        fill(home / name, TRIP)
    scan(panel, qtbot, home)
    os.remove(home / "Spare" / "a.jpg")
    os.link(home / "Keep" / "a.jpg", home / "Spare" / "a.jpg")  # part of it is linked already
    tick(panel, "Spare")
    apply(panel, qtbot, LINK)
    assert all(os.path.samefile(home / "Keep" / name, home / "Spare" / name) for name in TRIP)
    assert rows(panel)["Spare"].text(4) == "ALREADY LINKED"
    for again in (panel, reopened(panel, qtbot)):
        assert rows(again)["Spare"].text(4) == "ALREADY LINKED"
    scan(panel, qtbot, home)
    assert folder_groups(panel) == [["Keep", "Spare"]] and rows(panel)["Spare"].text(4) == "ALREADY LINKED"

    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *_args: str(tmp_path / "Moved"))
    fill(home / "Spare", {"new.txt": "made after the scan"})
    tick(panel, "Spare")
    apply(panel, qtbot, MOVE)
    assert "It has changed since the scan" in rows(panel)["Spare"].text(4) and not (tmp_path / "Moved").exists()
    (home / "Spare" / "new.txt").unlink()
    tick(panel, "Spare")
    apply(panel, qtbot, MOVE)
    assert not (home / "Spare").exists()
    assert sorted(path.name for path in (tmp_path / "Moved" / "Spare").rglob("*.*")) == ["a.jpg", "b.txt", "c.txt"]


def test_keep_rules_know_folders(home, panel, qtbot):
    for name in ("Old", "New"):
        fill(home / name, TRIP)
    prefer = {"kind": "folder", "on": True, "value": [str(home / "Old")]}
    panel._use_rules(keep_rules.normalize([prefer]))
    scan(panel, qtbot, home)
    assert rows(panel)["Old"].text(4) == "KEEP" and "decided by: Old folder" in panel._all_groups()[0].text(1)
    panel._use_rules(keep_rules.normalize([
        prefer, {"kind": "protected", "on": True, "value": [str(home / "New" / "deep")]}]))
    assert rows(panel)["New"].text(4) == "PROTECTED"


def test_a_saved_scan_opens_with_its_folders(home, panel, qtbot):
    for name in ("Keep", "Spare", "Third"):
        fill(home / name, TRIP)
    fill(home, {"loose.txt": TRIP["b.txt"]})
    scan(panel, qtbot, home)
    panel._auto_select()
    before = {name: row.text(4) for name, row in rows(panel).items()}
    again = reopened(panel, qtbot)
    assert {name: row.text(4) for name, row in rows(again).items()} == before
    assert ticked(again) == ["Spare", "Third", "loose.txt"]
    again.stop()
    fill(home / "Spare", {"deep/er/c.txt": "changed since"})
    shutil.rmtree(home / "Third")
    again = reopened(panel, qtbot)
    assert folder_groups(again) == [["Keep", "Spare"]]
    assert rows(again)["Spare"].text(4) == "CHANGED" and ticked(again) == ["loose.txt"]
    assert "2 files are gone. 1 was changed" in again.lbl_status.text()


@pytest.mark.parametrize("what", ["file", "folder"])
@pytest.mark.parametrize("change", ["gone", "other content"])
def test_nothing_is_moved_when_the_copy_that_stays_does_not_match_anymore(
        home, panel, qtbot, tmp_path, monkeypatch, what, change):
    for name in ("Keep", "Spare"):
        fill(home / name, {f"{name}.txt": "text"} if what == "file" else TRIP)
    scan(panel, qtbot, home)
    spare = "Spare.txt" if what == "file" else "Spare"
    tick(panel, spare)
    if change == "gone":
        shutil.rmtree(home / "Keep")
    else:
        fill(home / "Keep", {"Keep.txt": "TEXT"} if what == "file" else {"deep/er/c.txt": "THREE" * 900})
    before = sorted(home.rglob("*"))
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *_args: str(tmp_path / "Moved"))
    apply(panel, qtbot, MOVE)
    assert "The copy to keep is gone or has changed since the scan." in rows(panel)[spare].text(4)
    assert sorted(home.rglob("*")) == before and not (tmp_path / "Moved").exists()


def test_a_date_that_cannot_be_shown_does_not_break_the_list(home, panel, qtbot):
    for name in ("a.txt", "b.txt"):
        (home / name).write_text("text")
    os.utime(home / "b.txt", ns=(-10**18, -10**18))  # 1938
    scan(panel, qtbot, home)
    assert sorted(rows(panel)) == ["a.txt", "b.txt"] and panel.btn_apply.isEnabled()
    if os.name == "nt":
        assert rows(panel)["b.txt"].text(3) == "-"


def test_a_name_that_is_not_proper_text_is_compared_but_not_saved(home, panel, qtbot):
    odd = "party \udcff.txt"
    for name in ("a.txt", "b.txt", odd):
        (home / name).write_text("text")
    os.utime(home / "a.txt", (4_000_000_000, 4_000_000_000))  # the newest one is kept
    scan(panel, qtbot, home)
    assert sorted(rows(panel)) == ["a.txt", "b.txt", odd]
    panel._auto_select()
    assert ticked(panel) == ["b.txt", odd]
    again = reopened(panel, qtbot)
    assert (sorted(rows(again)), ticked(again)) == (["a.txt", "b.txt"], ["b.txt"])


@pytest.mark.skipif(os.name != "nt", reason="only Windows keeps a folder because it's marked as read-only")
@pytest.mark.parametrize("action", [RECYCLE, DELETE])
def test_read_only_folders_go_with_what_was_in_them(home, panel, qtbot, monkeypatch, action):
    for name in ("Keep", "Spare"):
        fill(home / name, TRIP)
    for folder in ("Spare", "Spare/deep"):
        os.chmod(home / folder, stat.S_IREAD)
    monkeypatch.setattr(fileops, "recycle", os.remove)
    scan(panel, qtbot, home)
    tick(panel, "Spare")
    apply(panel, qtbot, action)
    assert not (home / "Spare").exists() and panel._groups == {}


@pytest.mark.parametrize("action", [RECYCLE, DELETE])
def test_a_folder_that_stays_behind_empty_is_reported(home, panel, qtbot, monkeypatch, action):
    for name in ("Keep", "Spare"):
        fill(home / name, {**TRIP, "more/d.txt": "four" * 900})
    real = os.rmdir

    def in_use(folder):
        if os.path.basename(folder) == "er":
            raise PermissionError(13, "It's in use")
        real(folder)

    monkeypatch.setattr(fileops, "recycle", os.remove)
    monkeypatch.setattr(os, "rmdir", in_use)
    scan(panel, qtbot, home)
    tick(panel, "Spare")
    apply(panel, qtbot, action)
    assert "Its files are gone, but the folder itself couldn't be removed." in rows(panel)["Spare"].text(4)
    assert [path.name for path in sorted((home / "Spare").rglob("*"))] == ["deep", "er"]


@pytest.mark.parametrize("action", [LINK, MOVE])
def test_stop_ends_the_work_on_a_folder_between_two_files(home, panel, qtbot, tmp_path, monkeypatch, action):
    for name in ("Keep", "Spare"):
        fill(home / name, {f"{number}.txt": f"{number}" * 900 for number in range(5)})
    owner, name = (module.Journal, "hard_link") if action == LINK else (fileops, "move_file")
    real, done = getattr(owner, name), []

    def stopped_after_the_first(*args):
        real(*args)
        done.append(args)
        panel._stop_scan()

    def to_another_drive(_src, _dst):
        raise fileops.OtherDrive("The folder is going to another drive.")

    monkeypatch.setattr(owner, name, stopped_after_the_first)
    monkeypatch.setattr(fileops, "rename_folder", to_another_drive)
    monkeypatch.setattr(module.QFileDialog, "getExistingDirectory", lambda *_args: str(tmp_path / "Moved"))
    scan(panel, qtbot, home)
    tick(panel, "Spare")
    apply(panel, qtbot, action)
    assert len(done) == 1
    assert "It was stopped partway, so only part of it is done." in rows(panel)["Spare"].text(4)
    result = cache.replay_operation_log()
    assert (result["restored"], result["problems"]) == (1, [])
    assert len(list((home / "Spare").iterdir())) == 5
