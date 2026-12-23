"""What a folder has that the library doesn't, by content and not by name."""
import ctypes
import os
import sys
import time

import pytest

from unifile import config, duplicate_store, folder_compare
from unifile.dialogs.folder_compare import FolderCompareDialog
from unifile.duplicates import ProgressiveDuplicateDetector, ScanCancelled
from unifile.folder_compare import compare


@pytest.fixture(autouse=True)
def quiet(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_cached_protected_paths", {
        "system": [], "custom": [], "enabled": True, "allowed_projects": []})
    monkeypatch.setattr(duplicate_store, "_DB_FILE", str(tmp_path / "scans.sqlite3"))


def fill(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    return folder


def told(result):
    """Return what was found out about each file, with paths as they are in the folder and in the library."""
    def short(path, root):
        return os.path.relpath(path, root).replace(os.sep, "/") if path else ""

    return {short(entry.path, result.folder): (entry.status, short(entry.other, result.library))
            for entry in result.files}


def test_files_are_found_in_the_library_by_their_content(tmp_path):
    card = fill(tmp_path / "Card", {
        "DCIM/one.jpg": "picture one", "DCIM/two.jpg": "picture two", "DCIM/edited.jpg": "same length A",
        "DCIM/IMG_1.jpg": "a new picture", "notes.txt": "changed notes", "empty.txt": "", "twin 1.txt": "only here",
        "twin 2.txt": "only here"})
    library = fill(tmp_path / "Library", {
        "2024/Beach/first.jpg": "picture one", "2024/Beach/two.jpg": "picture two", "copy of two.jpg": "picture two",
        "2024/Beach/edited.jpg": "same length B", "notes.txt": "notes", "nothing.txt": "",
        "2019/IMG_1.jpg": "an old one, and the camera started over"})
    assert told(compare(str(card), str(library))) == {
        "DCIM/one.jpg": ("identical", "2024/Beach/first.jpg"),
        "DCIM/two.jpg": ("identical", "2024/Beach/two.jpg"),
        "DCIM/edited.jpg": ("different", "2024/Beach/edited.jpg"),  # next to the others from the same folder
        "DCIM/IMG_1.jpg": ("missing", "2019/IMG_1.jpg"),  # another picture that happens to have this name
        "notes.txt": ("different", "notes.txt"),
        "empty.txt": ("identical", "nothing.txt"),
        "twin 1.txt": ("missing", ""), "twin 2.txt": ("missing", "")}


def test_a_folder_inside_the_library_is_not_compared_with_itself(tmp_path):
    library = fill(tmp_path / "Library", {"Inbox/a.txt": "text a", "Inbox/b.txt": "text b", "Kept/a.txt": "text a"})
    assert told(compare(str(library / "Inbox"), str(library))) == {
        "a.txt": ("identical", "Kept/a.txt"), "b.txt": ("missing", "")}
    assert told(compare(str(library), str(library / "Inbox"))) == {"Kept/a.txt": ("identical", "a.txt")}
    with pytest.raises(ValueError, match="same folder"):
        compare(str(library), os.path.join(str(library), "Inbox", ".."))


@pytest.mark.skipif(os.name != "nt", reason="only Windows locks files and marks them as online only")
@pytest.mark.parametrize("side", ["folder", "library"])
@pytest.mark.parametrize("how", ["locked", "cloud"])
def test_a_file_that_cannot_be_read_is_never_called_missing(tmp_path, side, how):
    folder = fill(tmp_path / "Folder", {"a.txt": "text a", "other.txt": "another length"})
    library = fill(tmp_path / "Library", {"b.txt": "text a"})
    closed = str(folder / "a.txt" if side == "folder" else library / "b.txt")
    handle = None
    if how == "locked":
        handle = ctypes.windll.kernel32.CreateFileW(closed, 0x80000000, 0, None, 3, 0, None)
    else:
        ctypes.windll.kernel32.SetFileAttributesW(closed, 0x1000)
    try:
        result = compare(str(folder), str(library))
    finally:
        if handle:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
    assert {name: status for name, (status, _other) in told(result).items()} == {
        "a.txt": "unchecked", "other.txt": "missing"}


def test_only_files_with_a_size_on_both_sides_are_read_and_only_once(tmp_path, monkeypatch):
    folder = fill(tmp_path / "Folder", {"a.txt": "text a", "long.txt": "nothing in the library has this length"})
    library = fill(tmp_path / "Library", {"b.txt": "text a", "c.txt": "text c", "huge.txt": "x" * 1000})
    read = []
    real = ProgressiveDuplicateDetector._hash_partial
    monkeypatch.setattr(ProgressiveDuplicateDetector, "_hash_partial",
                        lambda self, path, *args, **kwargs: read.append(os.path.basename(path)) or real(
                            self, path, *args, **kwargs))
    for _again in range(2):
        with duplicate_store.DuplicateStore() as store:
            assert told(compare(str(folder), str(library), store=store))["a.txt"] == ("identical", "b.txt")
    assert sorted(read) == ["a.txt", "b.txt", "c.txt"]


@pytest.fixture
def dialog(qtbot, tmp_path):
    fill(tmp_path / "Folder", {"a.txt": "text a", "sub/new.txt": "new one", "same.txt": "one way"})
    fill(tmp_path / "Library", {"b.txt": "text a", "same.txt": "another way"})
    made = FolderCompareDialog(str(tmp_path / "Folder"))
    qtbot.addWidget(made)
    made.txt_library.setText(str(tmp_path / "Library"))
    return made


def test_the_window_lists_what_is_missing_different_and_there(dialog, qtbot):
    dialog.btn_compare.click()
    qtbot.waitUntil(dialog.btn_compare.isEnabled, timeout=20_000)
    parts = [dialog.tree.topLevelItem(number) for number in range(dialog.tree.topLevelItemCount())]
    assert {part.text(0): [(row.text(0), row.text(2)) for row in map(part.child, range(part.childCount()))]
            for part in parts} == {
        "Missing from the library: 1": [(os.path.join("sub", "new.txt"), "")],
        "In the library, but different: 1": [("same.txt", "Different: same.txt")],
        "Already in the library: 1": [("a.txt", "b.txt")]}
    assert dialog.lbl_status.text() == "1 missing, 1 different, 1 identical."

    os.remove(os.path.join(dialog.txt_folder.text(), "same.txt"))
    os.remove(os.path.join(dialog.txt_folder.text(), "sub", "new.txt"))
    dialog.btn_compare.click()
    qtbot.waitUntil(dialog.btn_compare.isEnabled, timeout=20_000)
    assert dialog.lbl_status.text() == "Everything in the folder is already in the library."


def test_the_comparison_can_be_stopped_and_says_what_is_wrong_with_a_folder(dialog, qtbot, monkeypatch):
    def busy(_folder, _library, *, cancel, **_rest):
        while not cancel():
            time.sleep(0.01)
        raise ScanCancelled
    monkeypatch.setattr(sys.modules["unifile.dialogs.folder_compare"], "compare", busy)
    dialog.btn_compare.click()
    assert dialog.btn_stop.isVisibleTo(dialog) and not dialog.btn_compare.isEnabled()
    dialog.btn_stop.click()
    qtbot.waitUntil(dialog.btn_compare.isEnabled, timeout=5_000)
    assert dialog.lbl_status.text() == "The comparison was stopped."

    monkeypatch.setattr(sys.modules["unifile.dialogs.folder_compare"], "compare", folder_compare.compare)
    dialog.txt_library.setText(dialog.txt_folder.text())
    dialog.btn_compare.click()
    qtbot.waitUntil(dialog.btn_compare.isEnabled, timeout=20_000)
    assert dialog.lbl_status.text() == "Those two are the same folder."
    dialog.txt_library.clear()
    dialog.btn_compare.click()
    assert dialog.lbl_status.text() == "Choose the library first."


def test_what_a_library_was_left_alone_with_is_not_called_missing(tmp_path):
    folder = fill(tmp_path / "Folder", {"drawing.png": "the logo", "readme.txt": "mine", "new.txt": "nothing has this length"})
    library = fill(tmp_path / "Library", {"Site/.git/config": "x", "Site/art/logo.png": "the logo",
                                          "Site/readme.txt": "how to build it"})
    result = compare(str(folder), str(library))
    assert told(result) == {"drawing.png": ("unchecked", "Site/art/logo.png"),
                            "readme.txt": ("unchecked", "Site/readme.txt"), "new.txt": ("missing", "")}
    assert {entry.why for entry in result.files} == {"", "A library file with the same name or size was left alone."}

    inbox = fill(library / "Site" / "Inbox", {"own.txt": "only here, and in a project that was left alone"})
    assert told(compare(str(inbox), str(library))) == {"own.txt": ("missing", "")}


def test_everything_is_only_there_when_nothing_was_left_alone(dialog, qtbot, tmp_path):
    for name in ("same.txt", "sub/new.txt"):
        (tmp_path / "Folder" / name).unlink()
    fill(tmp_path / "Folder" / "Site", {".git/config": "x", "logo.png": "the logo"})
    dialog.btn_compare.click()
    qtbot.waitUntil(dialog.btn_compare.isEnabled, timeout=20_000)
    assert dialog.lbl_status.text() == "1 identical. Left alone: 1 project or app in the folder."
