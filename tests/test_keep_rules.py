"""Which copy of a duplicate stays, and what says so."""
import itertools
import json
import os
import wave

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFileDialog

from tests.test_duplicates_panel import junction
from unifile import duplicates, keep_rules
from unifile.dialogs.keep_rules import KeepRulesDialog
from unifile.duplicates import DupInfo, ProgressiveDuplicateDetector

HOME = os.path.abspath(os.sep)


def at(*parts):
    return os.path.join(HOME, *parts)


def rule(kind, value=None):
    return {"kind": kind, "on": True, "value": value}


def only(*rules):
    """Return a full list of rules with just these on, in this order."""
    named = {given["kind"] for given in rules}
    return keep_rules.normalize([*rules, *({"kind": given["kind"], "on": False}
                                           for given in keep_rules.normalize([]) if given["kind"] not in named)])


def copies(*facts):
    return [(path, DupInfo(stamp=(size, changed), pixels=pixels, bitrate=bitrate))
            for path, size, changed, pixels, bitrate in facts]


def kept(members):
    names = [path for path, info in members if info.is_original]
    assert len(names) == 1
    return names[0]


A = (at("Photos", "one.png"), 500, 10, 4_000, 0)
B = (at("Downloads", "deep", "down", "one.jpg"), 900, 30, 1_000, 320_000)
C = (at("Desktop", "one.webp"), 100, 20, 2_000, 128_000)


@pytest.mark.parametrize(("decides", "expected", "reason"), [
    (rule("folder", [at("Music"), at("Desktop"), at("Photos")]), C, "Desktop folder"),
    (rule("protected", [at("Photos")]), A, "protected folder"),
    (rule("resolution"), A, "highest resolution"),
    (rule("bitrate"), B, "highest bitrate"),
    (rule("format", ["webp", "png"]), C, "WEBP format"),
    (rule("size", "largest"), B, "largest"),
    (rule("size", "smallest"), C, "smallest"),
    (rule("date", "newest"), B, "newest"),
    (rule("date", "oldest"), A, "oldest"),
    (rule("path", "shortest path"), A, "shortest path"),
    (rule("path", "longest path"), B, "longest path"),
])
def test_each_rule_picks_its_copy_and_is_named_as_the_reason(decides, expected, reason):
    members = copies(A, B, C)
    keep_rules.settle(members, only(decides))
    assert kept(members) == expected[0]
    assert {info.reason for _path, info in members} == {reason}


def test_the_next_rule_only_breaks_a_tie():
    first, second = copies(A, B, C), copies(A, B, C)
    newest_photo = (at("Photos", "copy.png"), 500, 40, 4_000, 0)
    folder, date = rule("folder", [at("Photos")]), rule("date", "newest")
    keep_rules.settle(first := first + copies(newest_photo), only(folder, date))
    assert (kept(first), first[0][1].reason) == (newest_photo[0], "Photos folder, then newest")
    keep_rules.settle(second, only(date, folder))
    assert (kept(second), second[0][1].reason) == (B[0], "newest")


def test_a_folder_with_a_longer_name_is_another_folder():
    members = copies((at("Photos2", "a.jpg"), 1, 1, 0, 0), (at("Photos", "a.jpg"), 1, 1, 0, 0))
    keep_rules.settle(members, only(rule("folder", [at("Photos")])))
    assert kept(members) == at("Photos", "a.jpg")
    if os.name == "nt":
        keep_rules.settle(members, only(rule("folder", [at("PHOTOS2").lower()])))
        assert kept(members) == at("Photos2", "a.jpg")


def test_exactly_one_copy_stays_whatever_the_rules_are():
    same = [(at("Photos", name), 5, 5, 5, 5) for name in ("a.jpg", "b.jpg", "c.jpg")]
    for kinds in itertools.permutations([given["kind"] for given in keep_rules.normalize([])], 3):
        rules = only(*({"kind": kind, "on": True, "value": [at("Photos")]} for kind in kinds))
        for facts in (same, [A, B, C]):
            members = copies(*facts)
            keep_rules.settle(members, rules)
            kept(members)
    members = copies(*same)
    keep_rules.settle(members, only())
    assert (kept(members), members[0][1].reason) == (same[0][0], "first in the list")


def test_protected_copies_stay_even_when_another_rule_decides():
    members = copies(A, B, C)
    keep_rules.settle(members, only(rule("date", "newest"), rule("protected", [at("Photos"), at("Desktop")])))
    assert (kept(members), members[0][1].reason) == (B[0], "newest")
    assert [info.protected for _path, info in members] == [True, False, True]
    keep_rules.settle(members, only(rule("date", "newest")))
    assert not any(info.protected for _path, info in members)


def test_other_names_of_a_file_are_listed_under_the_one_that_stays():
    members = copies(A, C, B)
    members[1][1].linked_to = A[0]  # A and C are the same file
    keep_rules.settle(members, only(rule("folder", [at("Desktop")])))
    assert kept(members) == C[0]
    assert [info.linked_to for _path, info in members] == [C[0], "", ""]


def test_the_rules_it_comes_with_do_what_it_always_did(tmp_path):
    for name, when in (("old.txt", 100), ("new.txt", 200)):
        (tmp_path / name).write_text("text")
        os.utime(tmp_path / name, (when, when))
    found = ProgressiveDuplicateDetector(enable_audio=False).detect(
        [(str(tmp_path / name), 4) for name in ("old.txt", "new.txt")])
    assert [os.path.basename(path) for path, info in found.items() if info.is_original] == ["new.txt"]
    assert found[str(tmp_path / "new.txt")].detail == "Group 1: original (newest)"
    assert keep_rules.describe(keep_rules.normalize([])) == "largest, then newest"
    members = copies(A, B, C)
    keep_rules.settle(members, keep_rules.normalize([]))
    assert (kept(members), members[0][1].reason) == (B[0], "largest")


def test_a_scan_knows_resolution_and_bitrate(tmp_path, monkeypatch):
    from PIL import Image
    picture = Image.effect_mandelbrot((640, 480), (-2, -1.2, 1, 1.2), 60)
    picture.resize((320, 240)).save(tmp_path / "small.bmp")  # bigger on the disk, fewer pixels
    picture.save(tmp_path / "big.jpg", quality=20)
    for name, rate, seconds in (("clear.wav", 44_100, 6), ("dull.wav", 8_000, 60)):
        with wave.open(str(tmp_path / name), "wb") as sound:
            sound.setparams((1, 2, rate, 0, "NONE", ""))
            sound.writeframes(b"\1\2" * rate * seconds)
    monkeypatch.setattr(duplicates, "_find_fpcalc", lambda: "fpcalc")
    monkeypatch.setattr(duplicates, "_audio_fingerprint", lambda _path: (60, [1, 2, 3]))
    entries = [(str(path), path.stat().st_size) for path in tmp_path.iterdir()]
    found = ProgressiveDuplicateDetector(rules=only(rule("resolution"), rule("bitrate"))).detect(entries)
    stays = {os.path.basename(path): info.reason for path, info in found.items() if info.is_original}
    assert stays == {"big.jpg": "highest resolution", "clear.wav": "highest bitrate"}
    assert len(found) == 4


def test_rules_are_saved_and_a_damaged_file_gives_the_copy_or_the_usual_ones(tmp_path):
    path = str(tmp_path / "rules.json")
    assert keep_rules.load_rules(path) == keep_rules.normalize([])
    rules = only(rule("path", "longest path"), rule("folder", [at("Photos")]))
    assert keep_rules.save_rules(rules, path)
    assert keep_rules.load_rules(path) == rules
    (tmp_path / "rules.json").write_text(json.dumps({"rules": 7}))
    assert keep_rules.load_rules(path) == keep_rules.normalize([])
    for damaged in ("{not json", "[]"):
        (tmp_path / "rules.json").write_text(damaged)
        assert keep_rules.load_rules(path) == rules  # from the copy the save kept
        (tmp_path / "rules.json").write_text(damaged)
        (tmp_path / "rules.json.bak").rename(tmp_path / "copy")
        assert keep_rules.load_rules(path) == keep_rules.normalize([])
        (tmp_path / "copy").rename(tmp_path / "rules.json.bak")
    odd = [{"kind": "size", "value": "huge"}, {"kind": "size", "value": "smallest"}, {"kind": "magic"}, None,
           {"kind": "folder", "value": [" C:\\x ", 3, ""]}, {"kind": "format", "value": [".JPG", "jpg"]}]
    (tmp_path / "rules.json").write_text(json.dumps({"version": 1, "rules": odd}))
    loaded = {given["kind"]: given["value"] for given in keep_rules.load_rules(path)}
    assert (loaded["size"], loaded["folder"], loaded["format"]) == ("largest", ["C:\\x"], ["jpg"])
    assert len(loaded) == len(keep_rules.normalize([]))


def test_the_dialog_orders_and_changes_the_rules(qtbot, tmp_path, monkeypatch):
    given = keep_rules.normalize([])
    dialog = KeepRulesDialog(given)
    qtbot.addWidget(dialog)
    kinds = [one["kind"] for one in given]
    assert dialog.lst_rules.count() == len(given)

    dialog.lst_rules.setCurrentRow(kinds.index("date"))
    dialog.btn_up.click()
    dialog.cmb_choice.setCurrentIndex(1)
    dialog.cmb_choice.activated.emit(1)
    dialog.lst_rules.setCurrentRow(kinds.index("size") + 1)
    dialog.lst_rules.currentItem().setCheckState(Qt.CheckState.Unchecked)
    dialog.lst_rules.setCurrentRow(kinds.index("format"))
    dialog.txt_formats.textEdited.emit(" .PNG, jpg ,")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(tmp_path))
    dialog.lst_rules.setCurrentRow(kinds.index("folder"))
    dialog.btn_add.click()
    dialog.btn_add.click()  # the same one again changes nothing
    assert dialog.lst_folders.count() == 1
    dialog.lst_rules.setCurrentRow(kinds.index("protected"))
    dialog.btn_add.click()
    dialog.lst_folders.setCurrentRow(0)
    dialog.btn_drop.click()
    dialog.accept()

    after = {one["kind"]: one for one in dialog.rules}
    assert [one["kind"] for one in dialog.rules].index("date") == kinds.index("date") - 1
    assert (after["date"]["value"], after["size"]["on"]) == ("oldest", False)
    assert (after["format"]["value"], after["folder"]["value"]) == (["png", "jpg"], [str(tmp_path)])
    assert after["protected"]["value"] == []
    assert given == keep_rules.normalize([])  # nothing changes until it's saved
    for name in ("lst_rules", "lst_folders", "cmb_choice", "txt_formats", "btn_up", "btn_down", "btn_add", "btn_drop"):
        assert getattr(dialog, name).accessibleName()


def test_a_folder_listed_as_a_whole_only_breaks_a_tie_between_exact_copies():
    members = copies(A, B, C)
    members[2][1].with_folder = at("Desktop")
    for decides, stays in ((rule("resolution"), A), (rule("folder", [at("Downloads")]), B)):
        keep_rules.settle(members, only(decides))
        assert kept(members) == stays[0] and "whole folder" not in members[0][1].reason
    keep_rules.settle(members, only())
    assert (kept(members), members[0][1].reason) == (C[0], "whole folder")
    for _path, info in members:
        info.is_perceptual = True
    keep_rules.settle(members, only())
    assert (kept(members), members[0][1].reason) == (A[0], "first in the list")


def test_folders_of_the_rules_are_known_by_every_path_that_leads_there(tmp_path):
    for folder in ("Photos/2024", "Other"):
        (tmp_path / folder).mkdir(parents=True)
    junction(tmp_path / "Link", tmp_path / "Photos")
    through_link, direct, other = (str(tmp_path / name) for name in ("Link/2024/a.jpg", "Photos/2024/a.jpg", "Other/a.jpg"))
    for copy, folder in ((through_link, "Photos"), (direct, "Link"), (direct, "Link/2024")):
        for kind, reason in (("protected", "protected folder"), ("folder", f"{os.path.basename(folder)} folder")):
            members = copies((other, 900, 30, 0, 0), (copy, 500, 10, 0, 0))
            keep_rules.settle(members, only(rule(kind, [os.path.normpath(tmp_path / folder)])))
            assert (kept(members), members[0][1].reason) == (copy, reason)
            assert [info.protected for _path, info in members] == [False, kind == "protected"]
