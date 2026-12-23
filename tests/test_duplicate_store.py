"""What duplicate scans leave behind for the next one."""
import os
import sqlite3
from array import array

import pytest

from unifile import duplicate_store, keep_rules
from unifile.duplicate_store import DuplicateStore
from unifile.duplicates import DupInfo, ProgressiveDuplicateDetector
from unifile.similar_videos import Video

RULES = keep_rules.normalize([])


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(duplicate_store, "_DB_FILE", str(tmp_path / "app" / "scans.sqlite3"))
    return tmp_path / "app" / "scans.sqlite3"


@pytest.fixture
def files(tmp_path):
    folder = tmp_path / "files"
    folder.mkdir()
    made = [folder / name for name in ("a.txt", "b.txt")]
    for file in made:
        file.write_text("text")
    return [str(file) for file in made]


def found(files):
    return {file: DupInfo(group_id=1, stamp=(os.stat(file).st_size, os.stat(file).st_mtime_ns),
                          is_original=file == files[0]) for file in files}


def ask(store, file, answers=("read again",)):
    return store.fact(file, "all", lambda _path: next(iter(answers)))


def test_a_value_is_kept_only_for_the_file_it_came_from(path, files):
    with DuplicateStore() as store:
        assert ask(store, files[0], ["first"]) == "first"
        assert store.fact(files[1], "all", lambda file: open(file, "a").write("more") and "torn") == "torn"
        assert store.fact(files[0], "end", lambda _path: None) is None  # it couldn't be read
    with DuplicateStore() as store:
        assert ask(store, files[0].upper() if os.name == "nt" else files[0]) == "first"
        assert ask(store, files[1]) == "read again"  # it changed while it was being read
        assert store.fact(files[0], "end", lambda _path: "now") == "now"
    os.utime(files[0], (1, 1))
    with DuplicateStore() as store:
        assert ask(store, files[0]) == "read again"


@pytest.mark.parametrize("damage", ["garbage", "torn", "torn further on", "newer"])
def test_a_damaged_file_is_replaced_and_never_stops_a_scan(path, files, damage):
    with DuplicateStore() as store:
        for number in range(400):
            store.fact(files[0], f"kind {number}", lambda _path: "x" * 200)
        store.save_scan(os.path.dirname(files[0]), found(files), finished=True)
    data = path.read_bytes()
    if damage == "garbage":
        path.write_bytes(b"this isn't a database" * 500)
    elif damage != "newer":
        whole = 4096 * (10 if "further" in damage else 1)
        path.write_bytes(data[:whole] + b"\xff" * (len(data) - whole))
    else:
        with sqlite3.connect(path) as db:
            db.execute("PRAGMA user_version=99")
        db.close()
    with DuplicateStore() as store:
        assert ask(store, files[0], ["fine"]) == "fine"
        number = store.save_scan(os.path.dirname(files[0]), found(files), finished=True)
        assert number
        assert sorted(store.open_scan(number, RULES).found) == files
    with DuplicateStore() as store:
        assert (ask(store, files[0]), len(store.scans())) == ("fine", 1)


def test_a_database_that_cannot_be_opened_never_stops_a_scan(path, files):
    path.mkdir(parents=True)
    with DuplicateStore() as store:
        assert ask(store, files[0], ["fine"]) == "fine"
        assert (store.save_scan(os.path.dirname(files[0]), found(files), finished=True), store.scans()) == (0, [])
        assert store.forget() is False
    assert path.is_dir()


def test_a_scan_takes_the_place_of_the_last_one_of_its_folder(path, files):
    with DuplicateStore() as store:
        first = store.save_scan("C:/One", found(files), finished=True)
        store.save_scan("C:/Two", found(files), finished=False)
        assert store.save_scan("C:/Two", {}, finished=False) == 0  # stopped before it found anything
        stopped = store.save_scan("C:/One", found(files), finished=False)
        assert {scan[0] for scan in store.scans() if scan[1] == "C:/One"} == {first, stopped}
        last = store.save_scan("C:/One", found(files), finished=True)
        assert [scan[0] for scan in store.scans() if scan[1] == "C:/One"] == [last]
        store.save_scan("C:/One", {}, finished=True)  # there's nothing left to find
        assert [scan[1] for scan in store.scans()] == ["C:/Two"]


def test_ticks_that_are_saved_late_do_not_end_up_on_a_newer_scan(path, files):
    with DuplicateStore() as store:
        first, second = (store.save_scan(os.path.dirname(files[0]), found(files), finished=True) for _scan in range(2))
        store.save_marks(first, {files[1]: (True, False)})
        assert store.open_scan(second, RULES).ticked == set()


def test_the_database_stays_small(path, files, monkeypatch):
    monkeypatch.setattr(duplicate_store, "_KEEP_SCANS", 3)
    monkeypatch.setattr(duplicate_store, "_FACT_BYTES", 200_000)
    monkeypatch.setattr(duplicate_store, "_MAX_BYTES", 400_000)
    monkeypatch.setattr(duplicate_store, "_BATCH", 20)
    for day in range(4):
        monkeypatch.setattr(duplicate_store.time, "time", lambda day=day: 1_000_000 + day * 86_400)
        with DuplicateStore() as store:
            for number in range(500):
                store.fact(files[0], f"{day} {number}", lambda _path: "x" * 200)
            assert store.save_scan(f"C:/{day}", found(files), finished=True)
    with DuplicateStore() as store:
        assert [scan[1] for scan in store.scans()] == ["C:/3", "C:/2", "C:/1"]
        assert store.fact(files[0], "3 5", lambda _path: "again") == "x" * 200  # the last scan's come before older ones
        assert store.fact(files[0], "0 5", lambda _path: "again") == "again"
    assert path.stat().st_size <= 400_000


@pytest.mark.parametrize(("kind", "value", "damaged"), [
    ("video", Video(9.0, 320, 180, 500, {1: (5, 7)}).pack(), b"x\x9cnot a video"),
    ("video", Video(9.0, 320, 180, 500, {1: (5, 7)}).pack(), "text"),
    ("sound", array("I", [9, 1, 2]).tobytes(), b"123"),
    ("picture", "0110" * 16, 5),
    ("all", "a hash", None)], ids=["torn video", "video as text", "sound", "picture", "nothing"])
def test_a_damaged_value_is_worked_out_again(path, files, kind, value, damaged):
    with DuplicateStore() as store:
        assert store.fact(files[0], kind, lambda _path: value) == value
    db = sqlite3.connect(path)
    db.execute("UPDATE facts SET value=?", (damaged,))
    db.commit()
    db.close()
    asked = []
    for _scan in range(2):
        with DuplicateStore() as store:
            assert store.fact(files[0], kind, lambda _path: asked.append(1) or value) == value
    assert len(asked) == 1


def test_a_database_with_unreadable_names_in_it_is_replaced(path, files):
    with DuplicateStore() as store:
        ask(store, files[0])
    data = path.read_bytes()
    assert b"CREATE TABLE facts" in data
    path.write_bytes(data.replace(b"CREATE TABLE facts", b"CREATE TABL\xff\xff\xffacts"))
    with DuplicateStore() as store:
        assert ask(store, files[0], ["fine"]) == "fine"
    with DuplicateStore() as store:
        assert ask(store, files[0]) == "fine"


@pytest.mark.parametrize("size", [1000, 65_536, 200_000])
def test_a_file_that_grows_during_a_scan_is_compared_as_it_is_then(path, tmp_path, size):
    short, grown, copy = (tmp_path / name for name in ("short.bin", "grown.bin", "copy.bin"))
    for file in (short, grown):
        file.write_bytes(b"x" * size)
    copy.write_bytes(b"x" * size + b"and more")

    def grow(line):
        if "Stage 2: Prefix hash" in line:
            grown.write_bytes(copy.read_bytes())

    with DuplicateStore() as store:
        detector = ProgressiveDuplicateDetector(store=store)
        assert detector.detect([(str(file), size) for file in (short, grown)], log_cb=grow) == {}
    with DuplicateStore() as store:
        found = ProgressiveDuplicateDetector(store=store).detect([(str(file), size + 8) for file in (grown, copy)])
        assert sorted(found) == [str(copy), str(grown)]
