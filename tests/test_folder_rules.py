"""Folder rules: matching, templates, planning, running, undo and watching."""
import json
import os
import sqlite3
import tarfile
import time
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path
from textwrap import dedent

import pytest

from tests.folder_rules_kit import (
    ANY,
    MARK,
    RECYCLE,
    ZIPS,
    UsbDrive,
    compress,
    extract,
    make_pdf,
    mark_of,
    move,
    rename,
    rule,
)
from tests.receipt_samples import SAMPLES
from unifile import archive_indexer
from unifile.folder_rules import fileops, model, packs, planner, runner, service, shared
from unifile.folder_rules.activity import Activity
from unifile.folder_rules.conditions import condition_problem, explain, matches, parse_size
from unifile.folder_rules.facts import FileFacts
from unifile.folder_rules.receipts import read_receipt
from unifile.folder_rules.tokens import Expander, MissingValue, clean_segment, format_date, template_problem

NOW = datetime(2026, 12, 22, 13, 5, 9)


# Conditions ---------------------------------------------------------------

@pytest.mark.parametrize(("row", "expected"), [
    (("name", "is", "ANNUAL report [1]"), True),
    (("name", "contains", "report"), True),
    (("name", "not_contains", "report"), False),
    (("name", "starts", "annual"), True),
    (("filename", "ends", ".PDF"), True),
    (("extension", "one_of", "*.doc, .pdf; txt"), True),
    (("extension", "not_one_of", "doc, txt"), True),
    (("extension", "is", ".pdf"), True),
    (("name", "like", "nothing*; annual*[1]"), True),
    (("name", "like", "annual"), False),
    (("name", "regex", r"rep\w+ \[\d\]$"), True),
    (("kind", "is", "pdf"), True),
    (("kind", "is", "document"), True),
    (("kind", "is_not", "image"), True),
    (("size", "gt", "1 KB"), True),
    (("size", "between", "1 KB", "3 KB"), True),
    (("size", "lt", "2000 b"), False),
    (("modified", "older", "9 days"), True),
    (("modified", "older", "2 weeks"), False),
    (("modified", "within", "11 days"), True),
    (("modified", "before", "2026-12-13"), True),
    (("modified", "on", "12/12/2026"), True),
    (("modified", "between", "2026-12-12", "2026-12-14"), True),
    (("artist", "empty", ""), True),
    (("width", "lt", "5000"), False),
    (("taken", "older", "1 day"), False),
])
def test_condition(tmp_path, row, expected):
    path = tmp_path / "Annual Report [1].pdf"
    path.write_bytes(b"0" * 2048)
    when = (NOW - timedelta(days=10)).timestamp()
    os.utime(path, (when, when))
    condition = dict(zip(("field", "op", "value", "value2"), row, strict=False))
    assert condition_problem(condition) == ""
    assert matches(condition, FileFacts(str(path), str(tmp_path)), NOW) is expected


@pytest.mark.parametrize("row", [
    {"field": "name", "op": "regex", "value": "("},
    {"field": "name", "op": "is", "value": " "},
    {"field": "extension", "op": "one_of", "value": " , ;"},
    {"field": "size", "op": "gt", "value": "big"},
    {"field": "size", "op": "between", "value": "5 MB", "value2": "1 MB"},
    {"field": "modified", "op": "older", "value": "soon"},
    {"field": "modified", "op": "older", "value": "99999999 years"},
    {"field": "modified", "op": "on", "value": "2026-13-40"},
    {"field": "kind", "op": "is", "value": "sandwich"},
    {"field": "size", "op": "contains", "value": "1"},
    {"field": "mood", "op": "is", "value": "good"},
])
def test_bad_condition_is_explained(row):
    assert condition_problem(row)


def test_size_without_unit_means_megabytes():
    assert parse_size("1.5") == 1.5 * 1024**2


# Templates ----------------------------------------------------------------

@pytest.fixture
def expander():
    tags = [{"name": "show", "source": "{name}", "find": r"^(.*?)[ -]+Season", "replace": r"\1"},
            {"name": "record", "source": "{name}", "find": r"Device(\d+)", "replace": ""}]
    return Expander(tags, lambda facts: "Documents", NOW)


def facts_for(tmp_path, name):
    path = tmp_path / name
    path.write_text("x", encoding="utf-8")
    stamp = datetime(2026, 3, 7, 9, 4, 5).timestamp()
    os.utime(path, (stamp, stamp))
    return FileFacts(str(path), str(tmp_path))


@pytest.mark.parametrize(("name", "template", "expected"), [
    ("Invoice-ACME_2026.pdf", "{part2:lower} {part1}", "acme Invoice.pdf"),
    ("a.txt", "{modified:yyyy-MM-dd HH.mm.ss} {name}", "2026-03-07 09.04.05 a.txt"),
    ("a.txt", "{artist|No artist} {name:upper}", "No artist A.txt"),
    ("song.txt", "{name:1:upper}", "S.txt"),
    ("Video name-Season 01 Episode 01.mkv", "{show}", "Video name.mkv"),
    ("Device001-Record999.log", "{record}", "001.log"),
    ("a.JPG", "{name}.{ext}", "a.jpg"),
    ("con.txt", "{name}", "_con.txt"),
    ("a.txt", "x {date:HH:mm}", "x 09_04.txt"),
])
def test_file_name_template(tmp_path, expander, name, template, expected):
    folder = tmp_path / "f"
    folder.mkdir()
    if name == "con.txt":  # Windows won't create it, so only its name is used
        facts = facts_for(folder, "a.txt").moved_to(str(folder / name))
    else:
        facts = facts_for(folder, name)
    assert template_problem(template, kind="name", tags=["show", "record"]) == ""
    assert expander.filename(template, facts) == expected


def test_folder_template_keeps_values_inside_one_folder(tmp_path, expander):
    facts = facts_for(tmp_path, "a.txt")
    expander._tags["evil"] = {"name": "evil", "source": "{name}", "find": "a", "replace": r"..\\..\\Windows"}
    result = Path(expander.folder(r"Sorted\{evil}\{modified:yyyy/MM}", facts))
    assert result.is_relative_to(tmp_path / "Sorted")
    assert result.parts[-2:] == ("2026", "03")
    assert ".." not in result.parts


def test_missing_value_stops_instead_of_guessing(tmp_path, expander):
    with pytest.raises(MissingValue, match="artist"):
        expander.folder(r"Music\{artist}", facts_for(tmp_path, "a.txt"))


@pytest.mark.parametrize(("template", "kind"), [
    ("{nope}", "name"), ("{name", "name"), ("a/b", "name"), ("a?b", "name"), ("{path}", "name"),
    ("{created:yyyy-QQ}", "name"), ("{created:yyyy/MM}", "name"), ("{name:shout}", "name"), ("{counter:0}", "name"),
    (r"..\up", "folder"), ("{counter}", "folder"), ("a|b", "folder"), ("{path}", "folder"),
])
def test_bad_template_is_explained(template, kind):
    assert template_problem(template, kind=kind, tags=[])


def test_date_formats():
    assert format_date(NOW, "dddd d MMMM yyyy h:mm tt") == "Tuesday 22 December 2026 1:05 PM"
    assert format_date(NOW, "YYYY-MM-DD") == "2026-12-22"


def test_segment_cleaning():
    assert clean_segment('a<b>:"c" . ') == "a_b___c_"
    assert clean_segment("...") == ""


# Planning and running -----------------------------------------------------

def test_first_matching_rule_wins(box):
    box.file("a.pdf")
    box.file("b.txt")
    _plan, result = box.run(rule([("extension", "is", "pdf")], move("PDFs")), rule(ANY, move("Rest")))
    assert box.tree() == ["PDFs/a.pdf", "Rest/b.txt"]
    assert (result.done, result.failed) == (2, [])


def test_match_modes_and_exceptions(box):
    for name in ("a.pdf", "b.txt", "keep.pdf", "c.zip"):
        box.file(name)
    box.run(rule([("extension", "is", "pdf"), ("extension", "is", "txt")], move("Any"), match="any",
                 **{"except": [{"field": "name", "op": "is", "value": "keep"}]}),
            rule([("extension", "is", "pdf")], move("None"), match="none"))
    assert box.tree() == ["Any/a.pdf", "Any/b.txt", "None/c.zip", "keep.pdf"]


def test_continue_lets_a_later_rule_see_the_new_name(box):
    box.file("draft.txt")
    box.run(rule(ANY, rename("final"), **{"continue": True}), rule([("name", "is", "final")], move("Done")))
    assert box.tree() == ["Done/final.txt"]


def test_rename_then_move_uses_new_name_and_is_one_step(box):
    box.file("draft.txt")
    plan, _result = box.run(rule(ANY, rename("final"), move(r"By name\{name}")))
    assert box.tree() == ["By name/final/final.txt"]
    assert [step.op for step in plan.files[0].steps] == ["move"]


def test_ignore_protects_a_file_from_later_rules(box):
    box.file("keep.txt")
    plan, _result = box.run(rule([("name", "is", "keep")], {"type": "ignore"}), rule(ANY, {"type": "recycle"}))
    assert box.tree() == ["keep.txt"]
    assert plan.files[0].status == "ignored"


def test_existing_file_is_never_overwritten(box):
    box.file("a.txt", "new")
    box.file("sub/a.txt", "old")
    box.run(rule(ANY, move("sub")))
    assert (box.inbox / "sub/a.txt").read_text() == "old"
    assert (box.inbox / "sub/a (1).txt").read_text() == "new"


def test_clash_skip_and_replace(box):
    box.file("a.txt", "new")
    box.file("sub/a.txt", "old")
    plan, _result = box.run(rule(ANY, move("sub", "skip")))
    assert plan.files[0].status == "blocked"
    assert (box.inbox / "a.txt").exists()
    box.run(rule(ANY, move("sub", "replace")))
    assert (box.inbox / "sub/a.txt").read_text() == "new"
    assert [p.read_text() for p in box.trash.iterdir()] == ["old"]


def test_file_that_appears_after_the_preview_is_kept(box):
    box.file("a.txt", "mine")
    ruleset = box.rules(rule(ANY, move("sub")))
    plan = box.service.preview(ruleset)
    box.file("sub/a.txt", "arrived later")
    result = box.service.apply(plan)
    assert result.failed
    assert (box.inbox / "a.txt").read_text() == "mine"
    assert (box.inbox / "sub/a.txt").read_text() == "arrived later"


def test_file_changed_after_the_preview_is_left_alone(box):
    path = box.file("a.txt")
    ruleset = box.rules(rule(ANY, {"type": "recycle"}))
    plan = box.service.preview(ruleset)
    path.write_text("edited since", encoding="utf-8")
    assert box.service.apply(plan).changed == [str(path)]
    assert path.exists()


def test_counter_takes_the_next_free_number(box):
    for name in ("b.txt", "a.txt"):
        box.file(name, name)
    box.file("Out/Scan 001.txt", "old")
    box.run(rule(ANY, rename("Scan {counter:3}"), move("Out")))
    assert (box.inbox / "Out/Scan 002.txt").read_text() == "a.txt"
    assert (box.inbox / "Out/Scan 003.txt").read_text() == "b.txt"


def test_copy_happens_once_and_not_into_its_own_folder(box):
    box.file("a.txt")
    copy_rule = rule(ANY, {"type": "copy", "folder": "Backup"})
    box.run(copy_rule, subfolders=True)
    box.run(copy_rule, subfolders=True, redo=True)
    assert box.tree() == ["Backup/a.txt", "a.txt"]


def test_copy_after_a_rename_never_lands_beside_the_original(box):
    box.file("a.txt")
    plan, _result = box.run(rule(ANY, rename("b"), {"type": "copy", "folder": "."}))
    assert [step.op for step in plan.files[0].steps] == ["move"]
    assert box.tree() == ["b.txt"]


def test_photos_are_dated_by_when_they_were_taken(box):
    from PIL import Image
    image = Image.new("RGB", (8, 8))
    exif = image.getexif()
    exif[0x0132] = "2026:11:30 08:00:00"  # last edited
    exif.get_ifd(0x8769)[0x9003] = "2024:07:04 21:15:30"  # taken
    image.save(box.inbox / "IMG_1.jpg", exif=exif)
    box.run(*packs.pack_rules("Photos by date taken"))
    assert box.tree() == ["Photos/2024/2024-07/2024-07-04 21.15.30.jpg"]


def test_same_rule_does_not_touch_a_file_twice(box):
    box.file("a.txt")
    prefix = rule(ANY, rename("new {name}"))
    box.run(prefix)
    plan, _result = box.run(prefix)
    assert box.tree() == ["new a.txt"]
    assert plan.files[0].status == "handled"
    box.run(prefix, redo=True)
    assert box.tree() == ["new new a.txt"]


def test_broken_rule_stops_the_folder(box):
    box.file("tax.pdf")
    plan, _result = box.run(rule([("name", "regex", "(")], {"type": "ignore"}), rule(ANY, {"type": "recycle"}))
    assert plan.problems and not plan.files
    assert box.tree() == ["tax.pdf"]
    # Switched off, the broken rule no longer holds the others up.
    box.run(rule([("name", "regex", "(")], {"type": "ignore"}, enabled=False), rule(ANY, move("Rest")))
    assert box.tree() == ["Rest/tax.pdf"]


def test_missing_tag_value_blocks_every_step(box):
    box.file("a.mp3")
    plan, _result = box.run(rule(ANY, {"type": "copy", "folder": "Backup"}, move(r"Music\{artist}")))
    assert plan.files[0].status == "blocked"
    assert "artist" in plan.files[0].message
    assert plan.files[0].steps == []
    assert box.tree() == ["a.mp3"]


def test_unreadable_file_never_counts_as_empty(box, monkeypatch):
    path = box.file("a.txt", "keep me")
    real_open = open

    def locked(target, *args, **kwargs):
        if str(target) == str(path):
            raise PermissionError(13, "locked")
        return real_open(target, *args, **kwargs)

    monkeypatch.setattr("builtins.open", locked)
    plan, _result = box.run(rule([("content", "not_contains", "keep")], {"type": "recycle"}))
    assert plan.files[0].status == "busy"
    assert path.exists()


def test_files_that_are_left_out(box):
    for name in ("movie.mp4.crdownload", "~$report.docx", "fresh.tmp", "desk/.git/config", "desk/main.py",
                 "protected/x.txt", "other/x.txt", "skipme.log", "deep/ok.txt", "ok.txt", ".hidden"):
        box.file(name)
    box.file("old.tmp", days_old=2)
    ruleset = box.rules(rule(ANY, move("Out")), subfolders=True, skip=["*.log"])
    found = {os.path.relpath(path, box.inbox).replace("\\", "/")
             for path, _info in planner.scan_files(ruleset, other_roots=[str(box.inbox), str(box.inbox / "other")])}
    assert found == {"deep/ok.txt", "ok.txt", "old.tmp"}


def test_unmatched_files_sort_by_category_but_subfolders_stay_whole(box):
    box.file("photo.jpg")
    box.file("Trip/map.jpg")
    box.run(unmatched="here", subfolders=True)
    assert box.tree() == ["Images/photo.jpg", "Trip/map.jpg"]


def test_protected_destination_is_refused(box):
    box.file("a.txt")
    plan, _result = box.run(rule(ANY, move("protected")))
    assert plan.files[0].status == "blocked"
    assert box.tree() == ["a.txt"]


@pytest.mark.skipif(os.name != "nt", reason="drive letters")
def test_different_capitals_in_the_folder_do_not_rename_anything(box):
    box.file("Out/a.txt")
    plan, _result = box.run(rule(ANY, move("OUT")), subfolders=True)
    assert plan.files[0].status == "nothing"
    box.run(rule(ANY, rename("{name:upper}")), subfolders=True)
    assert box.tree() == ["Out/A.txt"]


def test_a_failing_step_stops_that_file_only(box, monkeypatch):
    box.file("a.txt")
    box.file("b.txt")

    def run_program(program, arguments):
        if "a.txt" in arguments[0]:
            raise fileops.StepError("ended with error code 1.")

    monkeypatch.setattr(fileops, "run_program", run_program)
    _plan, result = box.run(rule(ANY, {"type": "run", "program": "tool"}, move("Done")))
    assert box.tree() == ["Done/b.txt", "a.txt"]
    assert [os.path.basename(path) for path, _message in result.failed] == ["a.txt"]


def test_program_arguments_stay_separate(box, monkeypatch):
    path = box.file("two words & more.txt")
    seen = []
    monkeypatch.setattr(fileops, "run_program", lambda program, arguments: seen.append((program, arguments)))
    box.run(rule(ANY, {"type": "run", "program": "tool", "args": '--in {path} --title "for {artist|No one}"'}))
    assert seen == [("tool", ["--in", str(path), "--title", "for No one"])]


def test_run_program_reports_errors(tmp_path):
    import sys
    script = tmp_path / "exit.py"
    script.write_text("import sys; sys.exit(int(sys.argv[1]))", encoding="utf-8")
    fileops.run_program(sys.executable, [str(script), "0"])
    with pytest.raises(fileops.StepError, match="error code 3"):
        fileops.run_program(sys.executable, [str(script), "3"])
    with pytest.raises(fileops.StepError, match="wasn't found"):
        fileops.run_program(str(tmp_path / "none.exe"), [])


@pytest.mark.skipif(os.name != "nt", reason="batch files")
def test_batch_file_refuses_unsafe_names(tmp_path):
    script = tmp_path / "tool.cmd"
    script.write_text("@exit /b 0\n", encoding="utf-8")
    fileops.run_program(str(script), ["plain.txt"])
    with pytest.raises(fileops.StepError, match="safe"):
        fileops.run_program(str(script), ["a&calc.txt"])


def test_programs_are_never_opened(tmp_path, monkeypatch):
    launched = []
    monkeypatch.setattr(fileops, "_launch", lambda path, verb: launched.append(path))
    for name in ("setup.exe", "x.bat", "link.lnk", "page.hta", "script.JS"):
        with pytest.raises(fileops.StepError):
            fileops.open_file(str(tmp_path / name))
    fileops.open_file("notes.txt")
    assert launched == ["notes.txt"]


def test_move_between_drives_copies_checks_then_removes(tmp_path, monkeypatch):
    src, folder = tmp_path / "a.txt", tmp_path / "d"
    src.write_text("content", encoding="utf-8")
    folder.mkdir()
    real_stat = os.stat
    stats = {str(src): 1, str(folder): 2}

    def other_drive(path, *args, **kwargs):
        info = real_stat(path, *args, **kwargs)
        if str(path) not in stats:
            return info
        values = list(info)
        values[2] = stats[str(path)]
        return os.stat_result(values)

    monkeypatch.setattr(fileops.os, "stat", other_drive)
    monkeypatch.setattr(fileops.os, "remove", lambda path: (_ for _ in ()).throw(PermissionError(13, "in use"))
                        if str(path) == str(src) else os.unlink(path))
    # Windows won't remove a file somebody holds open, and the patch above says no everywhere else.
    with open(src, encoding="utf-8"), pytest.raises(fileops.StepError):
        fileops.move_file(str(src), str(folder / "a.txt"))
    # The original couldn't be removed, so the copy goes and the original stays.
    assert src.exists() and not list(folder.iterdir())
    monkeypatch.setattr(fileops.os, "remove", os.unlink)
    fileops.move_file(str(src), str(folder / "a.txt"))
    assert not src.exists() and (folder / "a.txt").read_text() == "content"


@pytest.mark.skipif(os.name != "nt", reason="NTFS streams")
def test_copy_keeps_the_downloaded_mark(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("x", encoding="utf-8")
    Path(f"{src}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\nHostUrl=https://www.example.com/a\n")
    (tmp_path / "d").mkdir()
    fileops.copy_file(str(src), str(tmp_path / "d" / "a.txt"))
    assert FileFacts(str(tmp_path / "d" / "a.txt"), str(tmp_path)).site == "example.com"


@pytest.mark.skipif(os.name != "nt", reason="Recycle Bin rules")
def test_recycle_refuses_when_windows_would_delete_for_good(tmp_path, monkeypatch):
    import ctypes
    path = tmp_path / "a.txt"
    path.write_text("x", encoding="utf-8")
    assert fileops._recycle_problem(r"\\server\share\a.txt")
    real = ctypes.WinDLL

    class Removable:
        def __init__(self, name, **kwargs):
            self._dll = real(name, **kwargs)

        def GetDriveTypeW(self, _drive):
            return 2

        def __getattr__(self, name):
            return getattr(self._dll, name)

    monkeypatch.setattr(ctypes, "WinDLL", Removable)
    with pytest.raises(fileops.StepError, match="no Recycle Bin"):
        fileops.recycle(str(path))
    assert path.exists()


# Undo, history and layouts ------------------------------------------------

def test_undo_puts_everything_back(box):
    box.file("a.txt")
    box.file("b.txt")
    before = box.tree()
    box.run(rule(ANY, {"type": "copy", "folder": "Backup"}, rename("{name} done"), move(r"Out\{today:yyyy}")))
    assert len(box.tree()) == 4
    result = box.service.undo()
    assert result.problems == []
    assert box.tree() == before
    assert not (box.inbox / "Out").exists()


def test_undo_keeps_a_copy_that_was_edited(box):
    box.file("a.txt")
    box.run(rule(ANY, {"type": "copy", "folder": "Backup"}))
    (box.inbox / "Backup/a.txt").write_text("my edits", encoding="utf-8")
    assert "kept" in box.service.undo().problems[0]
    assert (box.inbox / "Backup/a.txt").read_text() == "my edits"


def test_undo_never_overwrites_and_can_pick_one_file(box):
    first, second = box.file("a.txt", "a"), box.file("b.txt", "b")
    _plan, result = box.run(rule(ANY, move("Out")))
    assert box.service.undo(result.run_id, {str(first)}).restored == 1
    assert box.tree() == ["Out/b.txt", "a.txt"]
    box.file("b.txt", "someone else's")
    assert "old place" in box.service.undo(result.run_id).problems[0]
    assert second.read_text() == "someone else's"
    assert (box.inbox / "Out/b.txt").read_text() == "b"


def test_undone_file_is_not_sorted_again(box):
    box.file("a.txt")
    box.run(rule(ANY, move("Out")))
    box.service.undo()
    plan, _result = box.run(rule(ANY, move("Out")))
    assert plan.files[0].status == "handled"
    assert box.tree() == ["a.txt"]


def test_history_search_export_and_clear(box, tmp_path):
    box.file("=cmd.txt")
    box.file("100%_real.txt")
    box.run(rule(ANY, move("Out"), name="Sorter"))
    activity = box.service.activity
    assert len(activity.steps()) == 2
    assert [os.path.basename(row["src"]) for row in activity.steps(search="sorter 0%_")] == ["100%_real.txt"]
    target = tmp_path / "log.csv"
    assert activity.export_csv(str(target)) == 2
    assert "Sorter" in target.read_text(encoding="utf-8-sig")
    activity.clear()
    assert activity.steps() == []
    box.file("Out/x.txt")
    plan, _result = box.run(rule(ANY, move("Out")), subfolders=True)
    assert {os.path.basename(item.path): item.status for item in plan.files}["=cmd.txt"] == "handled"


def test_saved_layout_brings_files_back(box):
    box.file("a.txt")
    box.file("b.txt")
    ruleset = box.rules(rule([("name", "is", "a")], move(str(box.root / "elsewhere"))))
    assert box.service.save_layout(ruleset) == 2
    box.service.organize(ruleset)
    (box.inbox / "b.txt").rename(box.inbox / "renamed by hand.txt")
    newer = box.file("new.txt")
    result = box.service.restore_layout(ruleset, box.service.activity.layouts("set1")[0])
    assert (result.restored, result.problems) == (2, [])
    assert box.tree() == ["a.txt", "b.txt", "new.txt"]
    assert newer.exists()


# Storage ------------------------------------------------------------------

def test_unreadable_rules_file_is_kept_aside(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text("{ broken", encoding="utf-8")
    store = model.RuleStore(str(path))
    assert store.load()["sets"] == []
    assert store.save({"sets": [], "tags": []})
    assert [p.read_text() for p in tmp_path.glob("*.unreadable-*")] == ["{ broken"]


def test_odd_values_in_the_file_are_repaired():
    document = model.normalize_document({"paused": 1, "tags": "x", "sets": [5, {
        "name": 7, "interval": "soon", "settle": -4, "watch": "yes", "unmatched": "burn", "skip": [" ", "*.log"],
        "rules": [None, {"match": "some", "conditions": [{"op": "is"}, {"field": "name", "op": "is", "value": 5}]}]}]})
    ruleset = document["sets"][0]
    assert (ruleset["interval"], ruleset["settle"], ruleset["watch"], ruleset["unmatched"]) == (15, 5, False, "leave")
    assert ruleset["skip"] == ["*.log"]
    assert ruleset["rules"][0]["match"] == "all"
    assert ruleset["rules"][0]["conditions"] == [{"field": "name", "op": "is", "value": "5"}]


def test_import_starts_nothing_by_itself(box, tmp_path):
    ruleset = box.rules(rule(ANY, {"type": "run", "program": "tool"}, name="Runs"), rule(ANY, move("Out")), watch=True)
    target = tmp_path / "share.json"
    assert model.export_sets(str(target), [ruleset], [])
    sets, _tags, notes = model.import_sets(str(target))
    assert sets[0]["watch"] is False and sets[0]["id"] != ruleset["id"]
    assert [item["enabled"] for item in sets[0]["rules"]] == [False, True]
    assert "Runs" in notes[0]
    target.write_text(json.dumps({"sets": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        model.import_sets(str(target))


def test_a_rule_file_from_before_loads_unchanged(box):
    """Written by the version before shared lists, the limit and the newer actions."""
    rule_row = {"id": "r1", "name": "Bills", "enabled": True, "match": "any",
                "conditions": [{"field": "extension", "op": "one_of", "value": "pdf, {x}"}],
                "except": [{"field": "name", "op": "contains", "value": "draft"}],
                "actions": [{"type": "move", "folder": r"Bills\{created:yyyy}", "clash": "number"}], "continue": False}
    ruleset = {"id": "s1", "name": "Inbox", "folder": str(box.inbox), "enabled": True, "watch": True, "new_only": False,
               "subfolders": False, "interval": 15, "settle": 5, "unmatched": "leave", "skip": ["*.log"], "notify": True,
               "rules": [rule_row]}
    old = {"version": 1, "paused": False, "sets": [ruleset],
           "tags": [{"name": "show", "source": "{name}", "find": "(x)", "replace": r"\1"}]}
    Path(box.service.store.path).write_text(json.dumps(old), encoding="utf-8")
    document = box.service.document()
    assert document == {**old, "sets": [{**ruleset, "limit": 25, "rules": [{**rule_row, "pages": 3}]}], "lists": [], "folders": []}
    # What was handled is remembered by this value, so it may never change for an old rule.
    assert model.rule_fingerprint(shared.written_out(document["sets"][0], document)["rules"][0]) == "5d3bf8b3e7ba82d9"
    assert model.rule_problems(rule_row, document["tags"], document) == []


# What's printed on a receipt ---------------------------------------------------

def test_there_are_thirty_samples_in_american_and_european_formats():
    assert len(SAMPLES) == 30
    assert sum(name.startswith("us ") for name in SAMPLES) == 15


@pytest.mark.parametrize("name", list(SAMPLES))
def test_receipt_sample(name):
    day, amount, vendor, text = SAMPLES[name]
    found = read_receipt(dedent(text))
    assert found.amount.value == Decimal(amount) and found.vendor.value == vendor
    if day:
        assert found.date.value == date.fromisoformat(day)
    else:
        assert found.date.value is None and "could be" in found.date.problem


SHOP = "Oak Tools Inc\n1 Low St\n"


@pytest.mark.parametrize(("text", "problem"), [
    ("Wattle Cafe\nABN 00 000 000 000\nDate 03/04/2026\nTotal $12.00", "03/04/2026 could be April 3, 2026 or March 4, 2026"),
    ("1 Main St, Austin, TX 78799\n03.04.2026\nTotal $5.00", "03.04.2026 could be"),
    ("26/03/17\nTotal 5.00", "could be March 26, 2017 or March 17, 2026"),
    (SHOP + "March 3, 2026\nMarch 9, 2026", "more than one date: March 3, 2026 and March 9, 2026"),
    (SHOP + "Date: March 3, 2026\nDate: March 9, 2026\nDate: May 1, 2026", "March 3, 2026, March 9, 2026 and May 1, 2026"),
    ("KIOSCO EL SOL\nFecha 03/04/2026\nTotal $ 4500,00", "03/04/2026 could be"),
    ("Harbor Books\nToronto, ON M5V 2T6\nDate: 03/04/2026\nTotal $45.00", "03/04/2026 could be"),
    (SHOP + "Date: 03/04/2026\nTotal $45.00\nVAT not included", "03/04/2026 could be"),
    ("RAMEN YA\n25/11/24 12:10\nTotal ¥1,200", "could be November 25, 2024 or November 24, 2025"),
    (SHOP + "April 28, 2026\nAutoPay date: May 12, 2026", "more than one date"),
    (SHOP + "April 28, 2026\nDUPLICATE\nPrint date: 05/20/2026", "more than one date"),
    (SHOP + "April 28, 2026\nPolicy start date: June 1, 2026", "more than one date"),
    (SHOP + "April 28, 2026\nPayment date May 12, 2026", "more than one date"),
    (SHOP + "Invoice No Date Due Date\n1001 03/04/2026 04/03/2026\nTotal $5.00", "isn't clear which is which"),
    ("KAFFE STUGAN\nDatum 26-03-17\nSumma 45,00 SEK", "could be March 26, 2017 or March 17, 2026"),
    ("KIS BOLT\n26.03.17\nTotal 4500 HUF", "could be March 26, 2017 or March 17, 2026"),
])
def test_uncertain_document_date(text, problem):
    found = read_receipt(text).date
    assert found.value is None and problem in found.problem


@pytest.mark.parametrize("text", ["1 1/05/2026", "1 4 May 2026", "05/14/20 26", "2026-05-1 4"])
def test_a_date_with_a_stray_space_in_it_is_uncertain(text):
    found = read_receipt(SHOP + text + "\nTotal $5.00").date
    assert found.value is None and "may be part of a longer one" in found.problem


@pytest.mark.parametrize(("text", "expected"), [
    ("Date 03/04/2026\nReturn by 25/04/2026", "2026-04-03"),
    ("Due date\n03/14/2026\nInvoice date\n03/01/2026", "2026-03-01"),
    ("$20.00 due March 31, 2026\nInvoice date March 1, 2026", "2026-03-01"),
    ("March 1, 2026 - March 31, 2026\nInvoice date\nApril 1, 2026", "2026-04-01"),
    ("Invoice no    Date    Due\n1001    03/14/2026    04/14/2026", "2026-03-14"),
    ("Lieferdatum entspricht Rechnungsdatum: 12.03.2026", "2026-03-12"),
    ("Order date 03/01/2026\nDate 03/14/2026", "2026-03-14"),
    ("MAPLE CAFE\nDATE/TIME: 25/11/24 14:32:10\nTotal $45.00", "2025-11-24"),
    ("Purchased 28 April 2026\nDate: 12 June 2026 7:30 PM\nVenue: Hall", "2026-04-28"),
    ("Print date: 05/20/2026", "2026-05-20"), ("Date of birth 03/14/1980\nReg 2 Date 03/14/2026", "2026-03-14"),
    ("Reg 2 05/14/2026 12:30\nTotal $5.00", "2026-05-14"), ("#1 14 May 2026 10:15", "2026-05-14"), ("05/14/20 12:30", "2020-05-14"),
    ("Qty 3 May 24\n1 SET 24 pcs\n2 MARS 24 g\n1 SET 24 $45.00", None), ("3 May 24", "2024-05-03"),
    ("Payment due 03/14/2026", None), ("31/02/2026", None), ("Tel. 01.02.26.53.00", None), ("INV-2026-03-04-001", None),
])
def test_document_date_among_other_dates(text, expected):
    found = read_receipt(text).date
    assert found.problem == "" and found.value == (date.fromisoformat(expected) if expected else None)


@pytest.mark.parametrize(("text", "problem"), [
    ("Total $42.10\nTotal $50.10", "more than one total: 42.10 and 50.10"),
    ("Total $42.10\nTip $8.00\nAmount paid $50.10", "more than one total"),
    ("Total $119.00 / €110.00", "more than one amount"),
    ("We spent $20 on paint and $35.50 on brushes.", "no amount that's marked as the total"),
    ("$50.00\n$4.00\n$54.00\nSubtotal\nTax\nTotal", "no amount that's marked as the total"),
    ("Deposit $200.00", "no amount that's marked as the total"),
    ("Total R1 234.56", "more than one amount"), ("Total 1 234.56 CHF", "more than one amount"),
    ("Total 1, 234.56", "more than one amount"), ("Total $45 99", "more than one amount"),
    ("Amount 1,200.00\nA late fee of $25.00 applies after 30 days.", "no amount that's marked"),
    ("Total due today $0.00\nTotal after trial $9.99", "no amount that's marked"),
    ("Total fees $3.00", "no amount that's marked"),
    ("New balance $950.00\nTotal fees $0.00\nAmount due $35.00", "more than one total: 35.00 and 950.00"),
    ("Total $80.00\nAmount due $95.00", "more than one total"), ("Total $80.00\nAmount due $35.00", "more than one total"),
    ("Order total $40.00\nTax $3.20\nTotal $43.20", "more than one total: 40.00 and 43.20"),
    *((f"Total {amount}", "more than one amount") for amount in (
        "$45. 99", "$45 .99", "45 .99", "$1 ,234.56", "$1,\n234.56", "$1O.99", "$5O.OO", "$4S.99", "$45.O9", "$45*99", "$45:99",
        "45€99", "$1 234", "1 23.45", "$12 3.45", "$45.9 9")),
])
def test_uncertain_amount(text, problem):
    found = read_receipt(text).amount
    assert found.value is None and problem in found.problem


@pytest.mark.parametrize(("text", "expected"), [
    ("Total $100.00\nAmount paid $40.00\nBalance due $60.00", "100"),
    ("Total $42.10\nTip ______\nTotal ______", "42.10"),
    ("Total (incl. £19.00 VAT) £119.00", "119"),
    ("Gesamt   100,00   19,00   119,00", "119"),
    ("Total\n$10.00\n$5.00\nSubtotal\n$15.00\nTotal\n$16.20", "16.20"),
    ("Total tax $3.00\nTotal savings $2.00\nTotal $9.00", "9"),
    ("Total $20.00\nAmount due $0.00", "20"), ("Gesamt 1.250 €", "1250"), ("Total CHF 45.-", "45"), ("Total ($12.34)", "-12.34"),
    ("Last bill total $84.12\nTotal payments received $84.12\nCurrent charges $97.40\nAmount due $97.40", "97.40"),
    ("MILK 3.99\nCOLGATE TOTAL 4.99\nFAGE TOTAL 0% 5.99\nBALANCE 14.97", "14.97"),
    ("Amount due by 03/28/2026 $97.40\nTotal with late fee $102.27", "97.40"),
    ("Total miles 45.20\nAmount due $30.28", "30.28"), ("Total des paiements 50,00 €\nSolde dû 70,00 €", "70"),
    ("Total $500.00\nLess advance $200.00\nAmount due $300.00", "500"),
    ("Total $54.00\nAmount paid $60.00\nChange $6.00", "54"), ("Total $45⁹⁹", "45.99"), ("Total $45.00¹", "45"),
    ("03/04/2026 Total 3 items $14.31", "14.31"), ("Gift card balance $25.00\nTotal $10.00", "10"),
    ("Total 1 234,50 kr", "1234.50"), ("Total 5", None), ("Total 19%", None), ("Total weight 12.50 lbs", None),
    ("Total $45 - paid", "45"), ("Total $45.99*", "45.99"), ("Total $45, thank you", "45"), ("Total $45 (3 items)", "45"),
    ("Grand total $43.20\nTotal $40.00", "43.20"),
])
def test_amount_among_other_amounts(text, expected):
    found = read_receipt(text).amount
    assert found.problem == "" and found.value == (Decimal(expected) if expected else None)


@pytest.mark.parametrize(("text", "vendor", "problem"), [
    ("INVOICE\nBill To:\nQuarry Books LLC\n1 Hill Rd\n\nOak Tools Inc\nTotal $5.00", "Oak Tools Inc", ""),
    ("INVOICE\nJane Roe\n12 Oak St\n\nOak Tools Inc\nTotal $5.00", None, "more than one business: Jane Roe and Oak Tools Inc"),
    ("Oak Tools\nTotal $5.00\nOak Tools Inc, all rights reserved\nPowered by Till Systems Inc", "Oak Tools Inc", ""),
    ("Total $5.00\nThank you for shopping at Pine & Co!", "Pine & Co", ""),
    ("Dear Sam, thank you for your letter of March 3, 2026.\nYours, Ann", None, ""),
])
def test_vendor(text, vendor, problem):
    found = read_receipt(text).vendor
    assert found.value == vendor and problem in found.problem and bool(found.problem) == bool(problem)


def test_a_total_after_the_part_that_was_read_is_uncertain(box):
    found = read_receipt("Oak Tools Inc\nMarch 3, 2026\nTotal $5.00", cut_off=True)
    assert found.date.value == date(2026, 3, 3) and "too long" in found.amount.problem
    box.file("long.txt", "Total $5.00\n" + "x" * 9000)
    (box.inbox / "pages.pdf").write_bytes(make_pdf("Total $5.00", "two", "three", "Total $6.00"))
    (box.inbox / "short.pdf").write_bytes(make_pdf("Total $5.00", "two"))
    plan, _result = box.run(rule(ANY, rename("{amount}")))
    assert {Path(item.path).name: item.status for item in plan.files} == {
        "long.txt": "blocked", "pages.pdf": "blocked", "short.pdf": "ready"}


@pytest.mark.parametrize("item", [
    rule([("content", "not_contains", "secret")], move("Out")),
    rule([("content", "contains", "secret")], move("Out"), match="none"),
    rule(ANY, move("Out"), **{"except": [{"field": "content", "op": "contains", "value": "secret"}]}),
    rule(ANY, move("Out"), **{"except": [{"field": "amount", "op": "gt", "value": "1000"}]}),
    rule([("doc_date", "empty")], move("Out")),
])
def test_what_was_not_read_does_not_count_as_missing(box, item):
    filler, end = "The usual words and nothing else.\n", "\nSecret\nMarch 3, 2026\nTotal $5000.00"
    box.file("long.txt", filler * 300 + end)
    (box.inbox / "full pages.pdf").write_bytes(make_pdf(filler * 90, filler * 90, filler * 90 + end))
    (box.inbox / "many pages.pdf").write_bytes(make_pdf("One", "Two", "Three", end))
    box.file("short.txt", filler)
    plan, _result = box.run(item)
    assert box.tree() == ["Out/short.txt", "full pages.pdf", "long.txt", "many pages.pdf"]
    blocked = [found.message for found in plan.files if found.status == "blocked"]
    assert len(blocked) == 3 and all("too long to read to the end" in message for message in blocked)


def test_a_word_that_may_be_further_on_keeps_later_rules_away(box):
    box.file("late.txt", "filler\n" * 1500 + "Secret")
    box.file("early.txt", "Secret\n" + "filler\n" * 1500)
    secret = [("content", "contains", "secret")]
    box.run(rule(secret, move("Secret")), rule(ANY, move("Rest")))
    assert box.tree() == ["Secret/early.txt", "late.txt"]
    box.run(rule(secret, move("Secret"), pages=10), rule(ANY, move("Rest")))
    assert box.tree() == ["Secret/early.txt", "Secret/late.txt"]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be"])
def test_text_files_are_read_in_the_encoding_they_name(box, encoding):
    (box.inbox / "note.txt").write_bytes("\ufeffInvoice für März".encode(encoding))
    box.run(rule([("content", "starts", "invoice für märz")], move("Bills")))
    assert box.tree() == ["Bills/note.txt"]


RECEIPT = "Harbor Lane Bakery\n218 Harbor Lane, Portsville, OH 43999\n03/04/2026\nTOTAL $14.31\n"


def test_receipt_values_in_names_folders_and_conditions(box):
    box.file("scan1.txt", RECEIPT)
    box.file("scan2.txt", RECEIPT.replace("14.31", "1,250.00"))
    box.run(rule([("doc_date", "between", "2026-03-04", "2026-03-31"), ("amount", "gt", "1000")],
                 rename("{doc_date} {vendor} {amount}"), move("Large")),
            rule([("doc_date", "on", "2026-03-04")], rename("{vendor} {amount}"), move(r"{vendor:upper}\{doc_date:yyyy-MM}")))
    assert box.tree() == ["HARBOR LANE BAKERY/2026-03/Harbor Lane Bakery 14.31.txt",
                          "Large/2026-03-04 Harbor Lane Bakery 1250.00.txt"]


def test_an_uncertain_value_leaves_the_file_in_place_and_says_why(box):
    box.file("scan.txt", "Wattle Cafe\nDate 03/04/2026\nTotal 12.00")
    for item in (rule(ANY, rename("x"), move(r"R\{doc_date:yyyy|Undated}")), rule([("doc_date", "after", "2020-01-01")], move("R")),
                 rule([("name", "is", "other")], move("R"), **{"except": [{"field": "doc_date", "op": "empty"}]}, match="none")):
        plan, result = box.run(item)
        assert plan.files[0].status == "blocked" and "could be April 3, 2026 or March 4, 2026" in plan.files[0].message
        assert plan.files[0].rules == ["Rule"] and not plan.files[0].steps and not result.done
    assert box.tree() == ["scan.txt"]


@pytest.mark.parametrize(("match", "other", "exception", "matched"), [
    ("all", "is", None, False), ("any", "is_not", None, True), ("none", "is_not", None, False), ("all", "is_not", "scan", False),
])
def test_an_uncertain_value_does_not_matter_when_the_rest_settles_it(box, match, other, exception, matched):
    box.file("scan.txt", "Date 03/04/2026\nTotal 12.00")
    excepted = [{"field": "name", "op": "is", "value": exception}] if exception else []
    first = rule([("doc_date", "after", "2020-01-01"), ("name", other, "other")], move("First"), match=match, **{"except": excepted})
    box.run(first, rule(ANY, move("Second")))
    assert box.tree() == ["First/scan.txt" if matched else "Second/scan.txt"]


def test_a_file_without_a_date_on_it_is_missing_one_not_uncertain(box):
    box.file("notes.txt", "Buy oats")
    box.file("clip.mp4")
    plan, _result = box.run(rule([("doc_date", "after", "2020-01-01")], move("Dated")), rule(ANY, move(r"{doc_date:yyyy}\{vendor}")))
    assert [item.status for item in plan.files] == ["blocked", "blocked"] and "no value for {doc_date}" in plan.files[0].message
    box.run(rule([("amount", "gt", "0")], move("Paid")), rule([("doc_date", "empty")], move("{doc_date:yyyy|Undated}")))
    assert box.tree() == ["Undated/clip.mp4", "Undated/notes.txt"]


def test_receipts_pack_uses_the_date_on_the_document(box):
    (box.inbox / "scan.pdf").write_bytes(make_pdf("Harbor Lane Bakery\nReceipt (copy)\nMarch 4, 2024\nTotal $14.31"))
    (box.inbox / "unclear.pdf").write_bytes(make_pdf("Invoice\n03/04/2024\nTotal 14.31"))
    box.run(*packs.pack_rules("Receipts by month"))
    assert box.tree() == ["Receipts/2024/03 March/scan.pdf", "unclear.pdf"]


def test_your_own_tag_beats_a_new_one_with_the_same_name(box):
    tags = [{"name": name, "source": "{name}", "find": r"(\w+)$", "replace": r"\1"} for name in ("amount", "doc_date", "vendor")]
    assert model.tag_problems(tags) == []
    box.file("Bill Acme.txt", RECEIPT)
    ruleset = box.rules(rule(ANY, move("{vendor} {amount:upper} {doc_date:2:lower}")), tags=tags)
    assert model.rule_problems(ruleset["rules"][0], tags) == []
    box.service.organize(ruleset)
    assert box.tree() == ["Acme ACME ac/Bill Acme.txt"]


def test_your_own_tag_can_read_a_receipt_but_not_guess(box):
    tags = [{"name": "dollars", "source": "{amount}", "find": r"^(\d+)", "replace": r"\1"}]
    box.file("a.txt", RECEIPT)
    box.file("b.txt", "Total $5.00\nTotal $6.00")
    ruleset = box.rules(rule(ANY, move("{dollars|None}")), tags=tags)
    box.service.organize(ruleset)
    assert box.tree() == ["14/a.txt", "b.txt"]


def test_the_rule_tester_says_what_it_cannot_tell(tmp_path):
    path = tmp_path / "scan.txt"
    path.write_text("Date 03/04/2026", encoding="utf-8")
    item = model.normalize_rule(rule([("doc_date", "after", "2020-01-01"), ("name", "is", "scan")], move("R"),
                                     **{"except": [{"field": "amount", "op": "gt", "value": "5"}]}))
    answers = explain(item, FileFacts(str(path), str(tmp_path)), NOW)
    assert [answer for _text, answer in answers] == [None, True, False]
    assert "could be" in answers[0][0]


# Shared lists and folders -----------------------------------------------------

SHARED = {"lists": [{"name": "images", "items": "jpg, png"}], "tags": []}


def shared_box(box, *rules, folders=None, **options):
    ruleset = box.rules(*rules, **options)
    document = {**SHARED, "sets": [ruleset], "folders": [{"name": name, "path": str(path)}
                                                         for name, path in (folders or {}).items()]}
    box.service.store.save(document)
    return box.service.document()


def test_one_edit_reaches_every_rule_that_uses_a_shared_list_or_folder(box, tmp_path):
    for name in ("a.jpg", "b.gif", "c.txt", "d.bmp"):
        box.file(name)
    document = shared_box(
        box, rule([("extension", "one_of", "{list:images}, gif")], move("{archive}\\{ext}".replace("\\", os.sep))),
        rule([("extension", "not_one_of", "{list:Images}")], move("{ Archive }")), folders={"archive": tmp_path / "one"})
    plan, _result = box.service.organize(document["sets"][0], document)
    assert box.tree(tmp_path / "one") == ["c.txt", "d.bmp", "gif/b.gif", "jpg/a.jpg"]
    assert plan.ruleset["rules"][0]["conditions"][0]["value"] == "jpg, png, gif"
    box.service.undo()

    document["lists"][0]["items"] += ", bmp"
    document["folders"][0]["path"] = str(tmp_path / "two")
    box.service.organize(document["sets"][0], document)  # files that were handled before are new to an edited rule
    assert box.tree(tmp_path / "two") == ["bmp/d.bmp", "c.txt", "gif/b.gif", "jpg/a.jpg"]


def test_shared_folders_in_programs_and_arguments():
    ruleset = model.normalize_set({"rules": [rule(ANY, {
        "type": "run", "program": r"{tools}\x.exe", "args": r'{path} --out {tools}\new "{tools}\old files" {name}'},
        {"type": "notify", "message": "Now in {tools}"})]})
    document = {"folders": [{"name": "tools", "path": r"C:\My Tools" if os.name == "nt" else "/My Tools"}]}
    folder = document["folders"][0]["path"]
    run, notify = shared.written_out(ruleset, document)["rules"][0]["actions"]
    assert run["program"] == rf"{folder}\x.exe" and notify["message"] == f"Now in {folder}"
    assert fileops.split_arguments(run["args"]) == [
        "{path}", "--out", rf"{folder}\new", rf"{folder}\old files", "{name}"]


FULL = os.path.abspath(os.sep)


@pytest.mark.parametrize(("row", "message"), [
    (rule([("name", "one_of", "{list:nope}")], move("A")), 'no shared list called "nope"'),
    (rule([("name", "one_of", "{list:empty}")], move("A")), "at least one item"),
    (rule(ANY, move("Sorted{archive}")), "has to come first"),
    (rule(ANY, rename("{archive}")), "doesn't work in a file name"),
    (rule(ANY, move("{near}")), "full path"),
    (rule(ANY, move("{twice}")), "taken already"),
    (rule(ANY, move("{tagged}")), None),
    (rule(ANY, move("{unknown}")), "isn't a tag UniFile knows"),
    (rule(ANY, move("{archive}")), None),
    (rule([("name", "is", "{list:nope}")], move("{archive}")), None),
    (rule([("name", "is", "{list:full}")], move("A")), "only works with"),
    (rule([("name", "contains", "x {Full}")], move("A")), "only works with"),
    (rule([("name", "one_of", "x, {full}")], move("A")), "{list:name}"),
    (rule([("name", "one_of", "{list:full")], move("A")), "{list:name}"),
    (rule([("name", "one_of", "{lists: full}")], move("A")), "{list:name}"),
    (rule([("name", "one_of", "{list:full}, {5A1C}, {listing}")], move("A")), None),
])
def test_wrong_use_of_shared_names_is_explained(row, message):
    document = {"lists": [{"name": "empty", "items": " , "}, {"name": "full", "items": "x"}], "tags": [{"name": "tagged", "find": "x"}],
                "folders": [{"name": name, "path": path} for name, path in (
                    ("archive", FULL + "Archive"), ("near", "Archive"), ("twice", FULL), ("twice", FULL), ("tagged", FULL),
                    ("name", FULL))]}
    problems = [item.message for item in model.rule_problems(model.normalize_rule(row), document["tags"], document)]
    assert len(problems) == (message is not None), problems
    assert message is None or message in problems[0]


def test_a_tag_cannot_quietly_take_the_name_of_a_shared_folder(box, tmp_path):
    box.file("a.txt")
    document = shared_box(box, rule(ANY, move("{archive}")), folders={"archive": tmp_path / "one"})
    document["tags"].append({"name": "archive", "source": "{name}", "find": "(.)", "replace": r"\1"})
    plan, _result = box.service.organize(document["sets"][0], document)
    assert [problem.message for problem in plan.problems] == [
        '"archive" is a tag and a shared folder. Rename one of them.']
    assert box.tree() == ["a.txt"]


def test_a_rule_with_a_broken_shared_name_stops_the_folder(box):
    box.file("a.jpg")
    document = shared_box(box, rule([("extension", "one_of", "{list:gone}")], move("A")), rule(ANY, {"type": "recycle"}))
    plan, _result = box.service.organize(document["sets"][0], document)
    assert plan.problems and box.tree() == ["a.jpg"]


def test_renaming_a_shared_name_follows_into_the_rules():
    sets = [model.normalize_set({"rules": [rule([("name", "one_of", "{list:a}, {list:ab}"), ("name", "is", "{list:a}")],
                                                move("{a}/{ab}/{a:upper}"))]})]
    shared.rename(sets, "lists", "a", "new")
    shared.rename(sets, "folders", "a", "b")
    assert [row["value"] for row in sets[0]["rules"][0]["conditions"]] == ["{list:new}, {list:ab}", "{list:a}"]
    assert sets[0]["rules"][0]["actions"][0]["folder"] == "{b}/{ab}/{b:upper}"


def test_editing_an_unrelated_shared_list_keeps_a_held_run(box, watch):
    ruleset = held_box(box)
    watch()
    at = box.service.held_runs()[0].at
    box.service.store.save({"sets": [ruleset], **SHARED})
    watch(6)
    assert box.service.held_runs()[0].at == at


OLD = r"D:\Old" if os.name == "nt" else "/mnt/Old"
NEW = r"E:\New Place" if os.name == "nt" else "/mnt/New Place"


@pytest.mark.parametrize(("param", "before", "after"), [
    ("folder", r"{old}", "{new}"), ("folder", r"{old}\{{created:yyyy}}", r"{new}\{{created:yyyy}}"),
    ("folder", "{old}/In", "{new}/In"), ("folder", r"{old}er\In", None), ("folder", r"{old} files", None),
    ("folder", r"Sub\{old}", None), ("program", r"{old}\x.exe", r"{new}\x.exe"),
    ("args", r'--out={old}\a "{old}\b c" {old}', r'--out={new}\a "{new}\b c" {new}'),
    ("args", '"{old} files" {old}', '"{old} files" {new}'), ("args", "x{old}", None),
])
def test_replacing_a_folder_only_touches_that_folder(param, before, after):
    fill = {"old": OLD, "new": NEW}
    document = {"sets": [{"id": "s", "name": "S", "folder": FULL + "elsewhere", "rules": [
        {"id": "r", "name": "R", "conditions": [], "except": [], "actions": [{param: before.format(**fill)}]}]}]}
    assert [use.after for use in shared.folder_uses(document, OLD + os.sep, NEW)] == (
        [after.format(**fill)] if after else [])


@pytest.mark.skipif(os.name != "nt", reason="Other systems tell capitals apart")
def test_replacing_a_folder_ignores_capitals_and_slashes():
    document = {"sets": [], "folders": [{"name": "a", "path": "d:/OLD/x"}, {"name": "b", "path": "D:\\"}]}
    assert [use.after for use in shared.folder_uses(document, OLD, "E:\\")] == ["E:/x"]
    assert [use.after for use in shared.folder_uses(document, "D:", "E:\\")] == ["E:/OLD/x", "E:\\"]


def test_replacing_a_folder_in_all_rules_can_be_taken_back():
    document = model.normalize_document({
        "folders": [{"name": "archive", "path": OLD + os.sep + "Archive"}],
        "sets": [{"id": "s1", "name": "Inbox", "folder": OLD, "rules": [
            {"id": "r1", **rule([("path", "starts", OLD + os.sep), ("path", "one_of", f"x, {OLD}"), ("name", "is", OLD)],
                                move(OLD), {"type": "copy", "folder": NEW, "clash": "number"}, name="One")}]},
            {"id": "s2", "name": "Scans", "folder": FULL + "Scans", "rules": [{"id": "r2", **rule(ANY, move("{archive}"))}]}]})
    before = json.loads(json.dumps(document))
    uses = shared.folder_uses(document, OLD, NEW)
    assert [use.label for use in uses] == [
        "Shared folder archive", "Inbox, the folder itself", "Inbox, One", "Inbox, One", "Inbox, One"]
    assert document == before  # looking changes nothing
    assert shared.put(document, uses) == 5
    actions = document["sets"][0]["rules"][0]["actions"]
    assert document["sets"][0]["folder"] == NEW and [action["folder"] for action in actions] == [NEW, NEW]
    assert document["folders"][0]["path"] == NEW + os.sep + "Archive"
    actions[0]["folder"] = "Edited since"
    assert shared.put(document, uses, back=True) == 4
    assert [action["folder"] for action in actions] == ["Edited since", NEW]  # the second was there all along
    actions[0]["folder"] = OLD
    assert document == before


def test_a_folder_can_be_replaced_by_a_shared_one():
    document = {"folders": [{"name": "archive", "path": OLD}], "sets": [model.normalize_set(
        {"id": "s", "folder": OLD, "rules": [{"id": "r", **rule(ANY, move(OLD + os.sep + "In"))}]})]}
    assert [use.after for use in shared.folder_uses(document, OLD, "{archive}")] == ["{archive}" + os.sep + "In"]


def test_export_and_import_carry_shared_lists_and_folders(tmp_path):
    target = str(tmp_path / "rules.json")
    first = model.normalize_document({
        "lists": [{"name": "images", "items": "jpg, png"}, {"name": "same", "items": "b; A"}],
        "folders": [{"name": "archive", "path": OLD}, {"name": "show", "path": OLD}],
        "sets": [{"name": "Inbox", "folder": FULL + "Inbox", "rules": [rule(
            [("extension", "one_of", "{list:images}, {list:same}")], move("{archive}"), move("{show}"))]}]})
    assert model.export_sets(target, first["sets"], [], first)

    empty = model.normalize_document({})
    assert shared.add_import(empty, target) == (1, [])
    assert (empty["lists"], empty["folders"]) == (first["lists"], first["folders"])
    assert empty["sets"][0]["rules"][0]["actions"] == first["sets"][0]["rules"][0]["actions"]

    mine = model.normalize_document({
        "lists": [{"name": "images", "items": "gif"}, {"name": "same", "items": "a,b"}],
        "folders": [{"name": "archive", "path": NEW}], "tags": [{"name": "show", "find": "x"}],
        "sets": [{"name": "Mine", "folder": FULL + "Mine", "rules": [rule(ANY, move("{archive}"))]}]})
    added, notes = shared.add_import(mine, target)
    assert added == 1 and len(notes) == 3 and '"images_2"' in notes[0]
    assert [(entry["name"], entry["items"]) for entry in mine["lists"]] == [
        ("images", "gif"), ("same", "a,b"), ("images_2", "jpg, png")]
    assert [(entry["name"], entry["path"]) for entry in mine["folders"]] == [
        ("archive", NEW), ("archive_2", OLD), ("show_2", OLD)]
    assert mine["sets"][0]["rules"][0]["actions"][0]["folder"] == "{archive}"
    imported = mine["sets"][1]["rules"][0]
    assert imported["conditions"][0]["value"] == "{list:images_2}, {list:same}"
    assert [action["folder"] for action in imported["actions"]] == ["{archive_2}", "{show_2}"]
    assert all(model.rule_problems(item, mine["tags"], mine) == [] for ruleset in mine["sets"] for item in ruleset["rules"])


def test_an_imported_tag_that_means_something_else_gets_its_own_name(tmp_path):
    def document(find, *more):
        return model.normalize_document({
            "tags": [{"name": "client", "source": "{name}", "find": find, "replace": r"\1"}, *more],
            "sets": [{"name": find, "folder": FULL + "In", "rules": [rule(ANY, move("{client:upper}/{same}"))]}]})

    same = {"name": "same", "source": "", "find": "(x)", "replace": ""}
    theirs, target = document("^(A)", same), str(tmp_path / "rules.json")
    model.export_sets(target, theirs["sets"], theirs["tags"], theirs)
    mine = document("^(B)", {**same, "source": "{name}", "replace": r"\1"})
    _added, notes = shared.add_import(mine, target)
    assert notes == ['You already have "client", so the imported one is called "client_2".']
    assert [(tag["name"], tag["find"]) for tag in mine["tags"]] == [
        ("client", "^(B)"), ("same", "(x)"), ("client_2", "^(A)")]
    assert [item["rules"][0]["actions"][0]["folder"] for item in mine["sets"]] == [
        "{client:upper}/{same}", "{client_2:upper}/{same}"]


@pytest.mark.parametrize("name", list(packs.PACKS))
def test_starter_packs_are_valid(name):
    for item in packs.pack_rules(name):
        assert model.rule_problems(item, []) == []


@pytest.mark.parametrize("folder", ["", "relative", os.path.expanduser("~"), os.path.abspath(os.sep)])
def test_folders_that_cannot_be_organized(folder):
    assert model.folder_problem(folder)


@pytest.mark.parametrize("tag", [
    {"name": "Bad Name", "find": "x"}, {"name": "artist", "find": "x"}, {"name": "part3", "find": "x"},
    {"name": "ok", "find": "("}, {"name": "ok", "find": ""}, {"name": "ok", "find": "x", "replace": r"\2"},
    {"name": "ok", "find": "(x)", "source": "{nope}"},
])
def test_bad_custom_tag_is_explained(tag):
    assert model.validate_tag(tag, [tag["name"]])


@pytest.mark.parametrize("texts", [("version 1", "version two"), ("version 1", "version 2")])
def test_undo_brings_back_the_version_that_run_recycled(box, texts):
    ruleset = box.rules(rule(ANY, {"type": "recycle"}))
    runs = []
    for text, days_old in zip(texts, (3, 1), strict=True):  # the same size twice leaves only the date
        box.file("setup.exe", text, days_old=days_old)
        runs.append(box.service.organize(ruleset)[1].run_id)
    assert box.tree() == []
    assert box.service.undo(runs[0]).restored == 1
    assert (box.inbox / "setup.exe").read_text(encoding="utf-8") == texts[0]
    (box.inbox / "setup.exe").unlink()
    assert box.service.undo(runs[1]).restored == 1
    assert (box.inbox / "setup.exe").read_text(encoding="utf-8") == texts[1]


def test_undo_brings_back_the_version_that_was_replaced(box):
    ruleset = box.rules(rule(ANY, move("Out", "replace")))
    out = box.file("a.txt", "version 0", days_old=9, folder=box.inbox / "Out")
    runs = []
    for text, days_old in (("version 1", 6), ("version 2", 3)):
        box.file("a.txt", text, days_old=days_old)
        runs.append(box.service.organize(ruleset)[1].run_id)
    assert out.read_text(encoding="utf-8") == "version 2" and len(os.listdir(box.trash)) == 2
    out.unlink()  # out of the way, so only the older run is left to undo
    result = box.service.undo(runs[0])
    assert out.read_text(encoding="utf-8") == "version 0"
    assert result.restored == 1 and "isn't where the rule put it" in result.problems[0]


def test_undo_after_a_replace_puts_both_files_back(box):
    out = box.file("a.txt", "old", days_old=9, folder=box.inbox / "Out")
    box.file("a.txt", "newer")
    box.run(rule(ANY, move("Out", "replace")))
    assert out.read_text(encoding="utf-8") == "newer"
    assert box.service.undo().problems == []
    assert out.read_text(encoding="utf-8") == "old"
    assert (box.inbox / "a.txt").read_text(encoding="utf-8") == "newer"


@pytest.mark.parametrize(("name", "action"), [
    ("copy_file", {"type": "copy", "folder": "Out"}), ("compress", {"type": "compress", "folder": "Out"}),
    ("move_file", move("Out"))])
def test_a_file_written_to_after_it_was_copied_is_not_recycled(box, monkeypatch, name, action):
    path, real = box.file("a.txt", "one"), getattr(fileops, name)

    def and_then_it_grows(src, dst):
        real(src, dst)
        with open(dst if name == "move_file" else src, "a", encoding="utf-8") as handle:
            handle.write(" two")

    monkeypatch.setattr(fileops, name, and_then_it_grows)
    _plan, result = box.run(rule(ANY, action, RECYCLE))
    assert (result.changed, result.failed, result.done) == ([str(path)], [], 0)
    assert list(box.trash.iterdir()) == []
    assert "one two" in [item.read_text(encoding="utf-8") for item in box.inbox.rglob("*.txt")]
    assert "recycle" not in [step["op"] for step in box.service.activity.steps()]


def test_a_file_is_recycled_after_a_program_worked_on_it(box, monkeypatch):
    path = box.file("a.txt", "one")
    monkeypatch.setattr(fileops, "run_program", lambda _program, _arguments: path.write_text("smaller"))
    _plan, result = box.run(rule(ANY, {"type": "run", "program": "optimize"}, RECYCLE))
    assert (result.done, result.changed) == (1, []) and box.tree() == []


@pytest.mark.parametrize("action", [move("Out", "replace"), {"type": "copy", "folder": "Out", "clash": "replace"}])
def test_a_file_that_changed_since_the_preview_is_not_replaced(box, action):
    path = box.file("a.txt", "new")
    out = box.file("Out/a.txt", "old", days_old=9)
    ruleset = box.rules(rule(ANY, action))
    plan = box.service.preview(ruleset)
    assert plan.ready[0].steps[0].replace
    out.write_text("edited since", encoding="utf-8")
    result = box.service.apply(plan)
    assert result.changed == [str(path)] and result.summary() == "Inbox: 0 files organized, 1 changed since the preview."
    assert out.read_text(encoding="utf-8") == "edited since" and path.read_text(encoding="utf-8") == "new"
    assert box.service.activity.steps() == [] and list(box.trash.iterdir()) == []
    assert box.service.organize(ruleset)[1].done == 1  # the next preview shows the new one
    assert out.read_text(encoding="utf-8") == "new"


# Compress and extract ---------------------------------------------------------

on_windows = pytest.mark.skipif(os.name != "nt", reason="NTFS streams and Windows paths")


def names_in(path):
    with zipfile.ZipFile(path) as archive:
        return {info.filename: archive.read(info).decode() for info in archive.infolist()}


def test_compress_keeps_the_original_and_what_was_there(box):
    box.file("report.txt", "new")
    old = box.zip("report.zip", {"old.txt": "old"}, folder=box.root)
    (box.inbox / "Zipped").mkdir()
    os.rename(old, box.inbox / "Zipped/report.zip")
    ruleset = box.rules(rule([("extension", "is", "txt")], compress()))
    _plan, result = box.service.organize(ruleset)
    assert (result.done, result.failed) == (1, [])
    assert box.tree() == ["Zipped/report (1).zip", "Zipped/report.zip", "report.txt"]
    assert names_in(box.inbox / "Zipped/report (1).zip") == {"report.txt": "new"}
    assert names_in(box.inbox / "Zipped/report.zip") == {"old.txt": "old"}
    assert box.service.organize(ruleset)[1].done == 0

    assert box.service.undo().summary() == "1 change undone."
    assert box.tree() == ["Zipped/report.zip", "report.txt"] and list((box.root / "temp").iterdir()) == []


def test_the_same_file_is_not_packed_again(box):
    path = box.file("report.txt", "new")
    box.zip("Zipped/report.zip", {"report.txt": "old"})  # another version, so it stays and doesn't count
    ruleset = box.rules(rule([("extension", "is", "txt")], compress(), {"type": "run", "program": "not there"}))
    for _ in range(3):
        _plan, result = box.service.organize(ruleset, redo=True)
        assert len(result.failed) == 1
    assert box.tree() == ["Zipped/report (1).zip", "Zipped/report.zip", "report.txt"]

    path.write_text("newer", encoding="utf-8")
    box.service.organize(ruleset, redo=True)
    assert names_in(box.inbox / "Zipped/report (2).zip") == {"report.txt": "newer"}


def test_a_damaged_zip_does_not_count_as_the_packed_file(box):
    box.file("a.txt", "text" * 100)
    made = box.zip("Out/a.zip", {"a.txt": "text" * 100})
    data = bytearray(made.read_bytes())
    data[40] ^= 0xFF  # inside the packed text
    made.write_bytes(data)
    _plan, result = box.run(rule(ANY, compress("Out"), RECYCLE))
    assert result.done == 1 and names_in(box.inbox / "Out/a (1).zip") == {"a.txt": "text" * 100}


def test_undo_keeps_a_zip_that_was_changed(box):
    box.file("a.txt")
    box.run(rule(ANY, compress()))
    with zipfile.ZipFile(box.inbox / "Zipped/a.zip", "a") as archive:
        archive.writestr("mine.txt", "mine")
    result = box.service.undo()
    assert result.restored == 0 and "changed" in result.problems[0]
    assert box.tree() == ["Zipped/a.zip", "a.txt"]


def test_the_original_is_recycled_only_when_the_rule_says_so(box):
    box.file("a.txt", "text")
    box.zip("b.zip", {"b.txt": "text"})
    before = box.tree()
    _plan, result = box.run(rule(ZIPS, extract("Out"), RECYCLE), rule(ANY, compress("Out"), RECYCLE))
    assert (result.done, result.failed) == (2, [])
    assert box.tree() == ["Out/a.zip", "Out/b.txt"]
    undone = box.service.undo()
    assert (undone.restored, undone.problems) == (4, [])
    assert box.tree() == before and not (box.inbox / "Out").exists()


def test_undo_keeps_the_only_version_that_is_left(box):
    box.file("a.txt")
    box.file("c.txt")
    box.zip("b.zip", {"b.txt": "text"})
    box.run(rule(ZIPS, extract("Out"), RECYCLE), rule([("name", "is", "a")], compress("Out"), RECYCLE),
            rule(ANY, {"type": "copy", "folder": "Out"}, RECYCLE))
    for path in box.trash.iterdir():
        path.unlink()
    result = box.service.undo()
    assert result.restored == 0 and len(result.problems) == 6
    assert "what was made from it was kept" in " ".join(result.problems)
    assert box.tree() == ["Out/a.zip", "Out/b.txt", "Out/c.txt"]


def test_compress_refuses_what_it_cannot_do_and_leaves_the_file(box, monkeypatch):
    box.zip("a.zip", {"a.txt": "a"})
    box.file("big.txt", "12345")
    monkeypatch.setattr(planner, "_DEFAULT_MAX_TOTAL_SIZE", 4)
    plan, result = box.run(rule(ANY, compress(), RECYCLE))
    assert result.done == 0 and box.tree() == ["a.zip", "big.txt"]
    assert [item.message for item in plan.files][0] == "It's a ZIP already."
    assert "most UniFile puts in an archive" in plan.files[1].message


def test_extract_makes_folders_and_never_replaces_a_file(box):
    box.zip("pack.zip", {"read me.txt": "new", "docs/a.txt": "a", "docs/same.txt": "same", "empty/": ""})
    box.file("pack/read me.txt", "mine")
    box.file("pack/docs/same.txt", "same")
    ruleset = box.rules(rule(ZIPS, extract()))
    _plan, result = box.service.organize(ruleset)
    assert (result.done, result.actions, result.failed) == (1, 1, [])
    assert box.tree() == ["pack.zip", "pack/docs/a.txt", "pack/docs/same.txt", "pack/read me (2).txt",
                          "pack/read me.txt"]
    assert (box.inbox / "pack/read me.txt").read_text() == "mine"
    assert (box.inbox / "pack/read me (2).txt").read_text() == "new" and (box.inbox / "pack/empty").is_dir()
    [row] = box.service.activity.steps()
    assert (row["op"], row["dst"]) == ("extract", str(box.inbox / "pack"))
    assert row["message"] == "2 files extracted. 1 was there already."
    assert box.service.organize(ruleset)[1].done == 0

    assert box.service.undo().summary() == "1 change undone."
    assert box.tree() == ["pack.zip", "pack/docs/same.txt", "pack/read me.txt"]
    assert not (box.inbox / "pack/empty").exists() and list((box.root / "temp").iterdir()) == []


def test_undo_keeps_an_extracted_file_that_was_edited(box):
    box.zip("a.zip", {"one.txt": "1", "two.txt": "2"})
    box.run(rule(ZIPS, extract("Out")))
    (box.inbox / "Out/one.txt").write_text("my edits", encoding="utf-8")
    result = box.service.undo()
    assert result.restored == 1 and result.problems == ["one.txt: the copy was changed, so it was kept."]
    assert box.tree() == ["Out/one.txt", "a.zip"]


def test_undo_says_when_nothing_extracted_could_go(box, monkeypatch):
    def no_bin(_path):
        raise fileops.StepError("This drive has no Recycle Bin, so the file was left in place.")

    box.zip("a.zip", {"one.txt": "1", "two.txt": "2"})
    box.run(rule(ZIPS, extract("Out")))
    recycle = fileops.recycle
    monkeypatch.setattr(fileops, "recycle", no_bin)
    result = box.service.undo()
    assert result.restored == 0 and len(result.problems) == 2
    monkeypatch.setattr(fileops, "recycle", recycle)
    assert box.service.undo().restored == 1 and box.tree() == ["a.zip"]


@pytest.mark.parametrize("fault", ["damaged", "password", "unsafe", "many", "large"])
def test_an_archive_that_cannot_be_extracted_changes_nothing(box, monkeypatch, fault):
    path = box.zip("a.zip", {"one.txt": "1" * 50, "../two.txt" if fault == "unsafe" else "two.txt": "2"})
    data = path.read_bytes()
    if fault == "damaged":
        path.write_bytes(data[:40] + b"\xff\xff\xff" + data[43:])
    elif fault == "password":  # bit 0 of the flags in both of the file's headers
        path.write_bytes(data[:6] + b"\x01" + data[7:].replace(b"PK\x01\x02\x14\x00\x14\x00\x00",
                                                            b"PK\x01\x02\x14\x00\x14\x00\x01"))
    limits = {"many": {"max_files": 1}, "large": {"max_total_size": 50}}.get(fault, {})
    monkeypatch.setattr(archive_indexer, "extracted_archive", partial(archive_indexer.extracted_archive, **limits))
    _plan, result = box.run(rule(ZIPS, extract("Out"), RECYCLE))
    [(_path, message)] = result.failed
    assert {"damaged": "may be damaged", "password": "password required", "unsafe": "traversal", "many": "1-file",
            "large": "50-byte"}[fault] in message
    assert box.tree() == ["a.zip"] and not (box.inbox / "Out").exists() and not (box.root / "two.txt").exists()
    assert list((box.root / "temp").iterdir()) == [] and list(box.trash.iterdir()) == []


def test_an_archive_that_is_cut_off_is_never_recycled(box):
    path = box.inbox / "a.tar"
    with tarfile.open(path, "w") as archive:
        for number in range(3):
            archive.add(box.file("inside.txt", "x", folder=box.root), f"{number}.txt")
    path.write_bytes(path.read_bytes()[:2 * 1024 + 100])  # in the header of the last file
    _plan, result = box.run(rule(ANY, extract("Out"), RECYCLE))
    assert result.failed == [(str(path), "The archive is damaged or part of it is missing.")]
    assert box.tree() == ["a.tar"] and not (box.inbox / "Out").exists() and list(box.trash.iterdir()) == []


def test_an_extraction_that_breaks_off_is_taken_back(box, monkeypatch):
    box.zip("a.zip", {"docs/one.txt": "1", "docs/three.txt": "3", "docs/two.txt": "2"})
    real = fileops.move_file

    def fill_up(src, dst):
        if os.path.basename(dst) == "two.txt" and not os.path.exists(dst):
            raise fileops.StepError("The drive is full.")
        real(src, dst)

    monkeypatch.setattr(fileops, "move_file", fill_up)
    _plan, result = box.run(rule(ZIPS, extract("Out"), RECYCLE))
    assert result.failed == [(str(box.inbox / "a.zip"), "The drive is full.")]
    assert box.tree() == ["a.zip"] and not (box.inbox / "Out").exists()
    assert [step["op"] for step in box.service.activity.steps(run_id=result.run_id)] == ["extract"]


def test_an_extraction_is_taken_back_when_the_history_cannot_be_written(box, monkeypatch):
    box.zip("a.zip", {"docs/one.txt": "1", "docs/two.txt": "2"})
    real, asked = box.service.activity.add_step, []

    def full(run_id, **values):
        asked.append(values["op"])
        if asked.count("unpack") == 2:
            raise sqlite3.OperationalError("database or disk is full")
        return real(run_id, **values)

    monkeypatch.setattr(box.service.activity, "add_step", full)
    with pytest.raises(sqlite3.OperationalError):
        box.run(rule(ZIPS, extract("Out")))
    assert box.tree() == ["a.zip"] and not (box.inbox / "Out").exists()


def test_what_is_not_an_archive_is_never_recycled_after_extract(box):
    box.file("a.txt")
    plan, _result = box.run(rule(ANY, extract("Out"), RECYCLE))
    assert plan.files[0].message == "It isn't an archive UniFile can extract."
    assert box.tree() == ["a.txt"]


@pytest.mark.parametrize("module", [planner, fileops], ids=["before planning", "before running"])
@pytest.mark.parametrize("action", [extract("Out"), compress("Out")], ids=["extract", "compress"])
def test_a_file_that_went_online_only_is_not_opened(box, monkeypatch, module, action):
    kept = box.zip("a.zip", {"a.txt": "a"}) if action["type"] == "extract" else box.file("a.txt")
    monkeypatch.setattr(module, "is_placeholder_file", lambda path: path == str(kept))
    for name in ("extracted_archive", "compressed_file"):
        monkeypatch.setattr(archive_indexer, name, lambda *_a, **_k: pytest.fail("it was opened"))
    plan, result = box.run(rule(ANY, action, RECYCLE))
    said = plan.files[0].message if module is planner else result.failed[0][1]
    assert said == "It's only in the cloud, and opening it would download it."
    assert box.tree() == [kept.name]


def test_extract_does_not_compare_with_an_online_only_file(box, monkeypatch):
    box.zip("a.zip", {"a.txt": "a"})
    there = box.file("Out/a.txt", "a")
    monkeypatch.setattr(fileops, "is_placeholder_file", lambda path: path == str(there))
    monkeypatch.setattr(fileops, "same_content", lambda *_a: pytest.fail("it was opened"))
    box.run(rule(ZIPS, extract("Out")))
    assert box.tree() == ["Out/a (2).txt", "Out/a.txt", "a.zip"]


def test_extract_stays_out_of_protected_folders(box):
    box.zip("a.zip", {"protected/a.txt": "a", "b.txt": "b"})
    box.file("Out/protected/mine.txt")
    _plan, result = box.run(rule(ZIPS, extract("Out")))
    assert "protected location" in result.failed[0][1]
    assert box.tree() == ["Out/protected/mine.txt", "a.zip"]


@on_windows
def test_downloads_stay_marked_through_extract_and_compress(box):
    deep = "/".join(["a long folder name for this test"] * 3) + "/setup.exe"
    box.zip("a.zip", {deep: "MZ", "read me.txt": "x"}, mark=MARK)
    box.run(rule(ZIPS, extract("Out")), rule(ANY, compress("Again")), subfolders=True)
    assert mark_of(box.inbox / "Out" / deep) == mark_of(box.inbox / "Out/read me.txt") == MARK
    box.run(rule([("name", "is", "read me")], compress("Again")), subfolders=True)
    assert mark_of(box.inbox / "Again/read me.zip") == MARK


@on_windows
def test_extract_refuses_a_path_windows_would_not_take(box):
    # Longer than Windows allows once it's in its folder, but not while it's extracted out of sight.
    box.zip("a.zip", {"/".join(["x" * 60] * 4) + "/a.txt": "a", "b.txt": "b"})
    _plan, result = box.run(rule(ZIPS, extract("Out"), RECYCLE))
    assert len(result.failed) == 1 and box.tree() == ["a.zip"] and not (box.inbox / "Out").exists()


def test_extract_reads_tar_archives(box):
    with tarfile.open(box.inbox / "a.tar.gz", "w:gz") as archive:
        archive.add(box.file("inside.txt", "hello", folder=box.root), "docs/inside.txt")
    box.run(rule(ANY, extract("Out")))
    assert (box.inbox / "Out/docs/inside.txt").read_text() == "hello"


def test_watched_archives_are_extracted_once_with_what_is_inside(box, watch):
    inner = box.zip("inner.zip", {"deep.txt": "deep"}, folder=box.root)
    with zipfile.ZipFile(box.inbox / "outer.zip", "w") as archive:
        archive.write(inner, "inner.zip")
    box.rules(rule(ZIPS, extract("Out")), watch=True, settle=0, subfolders=True)
    for _ in range(4):
        watch(1000)
    assert box.tree() == ["Out/inner.zip", "outer.zip"]


def test_extract_and_compress_wait_for_their_drive(box, usb):
    box.zip("a.zip", {"one.txt": "1"})
    box.file("b.txt")
    ruleset = box.rules(rule(ZIPS, extract(usb.path("Out"))), rule(ANY, compress(usb.path("Zipped"))))
    plan, _result = box.service.organize(ruleset)
    assert [item.status for item in plan.files] == ["waiting", "waiting"]
    usb.plug()
    _plan, result = box.service.organize(ruleset)
    assert (result.done, result.failed) == (2, [])
    assert box.tree(usb.store) == ["Out/one.txt", "Zipped/b.zip"] and box.tree() == ["a.zip", "b.txt"]


@pytest.mark.skipif(os.name != "nt", reason="only Windows locks open files")
def test_a_file_that_is_being_written_is_compressed_later(box):
    path = box.file("a.txt")
    ruleset = box.rules(rule(ANY, compress(), RECYCLE))
    with open(path, "ab") as writer:
        writer.write(b"half")
        _plan, result = box.service.organize(ruleset)
        assert result.busy == [str(path)] and box.tree() == ["a.txt"]
        assert box.service.activity.steps() == []
    assert box.service.organize(ruleset)[1].done == 1
    assert names_in(box.inbox / "Zipped/a.zip") == {"a.txt": "xhalf"}


# Watching -----------------------------------------------------------------

@pytest.fixture
def watch(box):
    clock = [1000.0]
    events = []
    watcher = service.FolderWatcher(box.service, lambda kind, payload: events.append((kind, payload)),
                                    clock=lambda: clock[0])

    def tick(seconds=0.0):
        clock[0] += seconds
        return watcher.tick()

    tick.events, tick.watcher = events, watcher
    return tick


def test_watcher_waits_until_a_file_settles(box, watch):
    box.rules(rule(ANY, move("Out")), watch=True)
    watch()
    path = box.file("a.txt", "part")
    watch(3)
    path.write_text("part one and two", encoding="utf-8")
    watch(4)
    assert box.tree() == ["a.txt"]
    watch(6)
    assert box.tree() == ["Out/a.txt"]
    assert [payload.done for kind, payload in watch.events if kind == "run"] == [1]


def test_watcher_can_leave_older_files_alone(box, watch):
    box.file("old.txt")
    box.rules(rule(ANY, move("Out")), watch=True, new_only=True)
    watch()
    box.file("new.txt")
    watch(3)
    watch(6)
    watch(3600)
    assert box.tree() == ["Out/new.txt", "old.txt"]


@pytest.mark.parametrize(("interval", "expected"), [(15, ["Old/a.txt"]), (0, ["a.txt"])])
def test_age_rules_run_on_the_interval_without_a_file_change(box, watch, monkeypatch, interval, expected):
    box.file("a.txt", days_old=1)
    box.rules(rule([("modified", "older", "3 days")], move("Old")), watch=True, interval=interval)
    watch()
    watch(6)

    class ThreeDaysOn(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=3)

    monkeypatch.setattr(planner, "datetime", ThreeDaysOn)
    watch(60)
    assert box.tree() == ["a.txt"]
    watch(15 * 60)
    assert box.tree() == expected


def test_watcher_retries_a_busy_file_with_a_pause(box, watch, monkeypatch):
    box.file("a.txt")
    box.rules(rule(ANY, move("Out")), watch=True)
    tries = []
    real = fileops.move_file

    def busy(src, dst):
        tries.append(src)
        if len(tries) < 3:
            raise fileops.FileBusy("open elsewhere")
        real(src, dst)

    monkeypatch.setattr(fileops, "move_file", busy)
    watch()
    watch(6)
    watch(3)
    assert len(tries) == 1
    watch(30)
    watch(30)
    assert len(tries) == 2
    watch(40)
    assert box.tree() == ["Out/a.txt"]
    assert [row["status"] for row in box.service.activity.steps()] == ["done"]


def test_watcher_does_not_repeat_a_failure_all_day(box, watch, monkeypatch):
    box.file("a.txt")
    box.rules(rule(ANY, {"type": "print"}), watch=True)
    monkeypatch.setattr(fileops, "print_file", lambda path: (_ for _ in ()).throw(fileops.StepError("no printer")))
    watch()
    for _ in range(10):
        watch(900)
    assert len(box.service.activity.steps()) == 1


def test_a_file_taken_back_out_of_the_bin_is_left_alone(box, watch):
    box.file("a.txt")
    box.rules(rule(ANY, {"type": "recycle"}), watch=True, settle=0)
    watch()
    assert box.tree() == []
    assert box.service.undo(1).restored == 1
    watch(6)
    watch(1000)
    assert box.tree() == ["a.txt"]


def test_two_folders_cannot_pass_a_file_around_forever(box, watch):
    other = box.root / "other"
    other.mkdir()
    box.file("a.txt")
    sets = [model.normalize_set({"id": "a", "name": "A", "folder": str(box.inbox), "watch": True,
                                 "rules": [rule(ANY, move(str(other)), rename("{name}a"))]}),
            model.normalize_set({"id": "b", "name": "B", "folder": str(other), "watch": True,
                                 "rules": [rule(ANY, move(str(box.inbox)), rename("{name}b"))]})]
    box.service.store.save({"sets": sets, "tags": []})
    for _ in range(60):
        watch(10)
    steps = box.service.activity.steps()
    assert len([row for row in steps if row["status"] == "done"]) == runner.MAX_HOPS
    assert "circle" in steps[0]["message"]


def test_paused_and_missing_folders_do_nothing(box, watch):
    box.file("a.txt")
    ruleset = box.rules(rule(ANY, move("Out")), watch=True)
    box.service.store.save({"paused": True, "sets": [ruleset], "tags": []})
    watch()
    watch(10)
    assert box.tree() == ["a.txt"]
    ruleset["folder"] = str(box.root / "unplugged")
    box.service.store.save({"sets": [ruleset], "tags": []})
    watch(10)
    assert ("status", ("set1", "The folder isn't available right now.")) in watch.events


@pytest.mark.parametrize("why", ["project", "app", "skipped folder", "skipped file"])
def test_only_new_knows_the_files_it_left_alone_at_first(box, watch, why):
    folder = "" if why == "skipped file" else "work/"
    reason = {"project": "work/package.json", "app": "work/unins000.exe"}.get(why)
    if reason:
        box.file(reason)
        box.file("work/helper.dll")
    box.file(folder + "tax 2019.pdf")
    options = {"watch": True, "new_only": True, "subfolders": bool(folder), "settle": 0}
    pdfs = rule([("extension", "is", "pdf")], RECYCLE)
    box.rules(pdfs, skip=[] if reason else [folder or "tax*"], **options)
    watch()
    watch(10)
    if reason:
        os.remove(box.inbox / reason)
    else:
        box.rules(pdfs, skip=[], **options)
    box.file(folder + "tax 2019.pdf", "edited since")
    box.file(folder + "new.pdf")
    watch(2000)
    watch(2000)
    assert [path for path in box.tree() if path.endswith(".pdf")] == [folder + "tax 2019.pdf"]


# Drives that are away --------------------------------------------------------

@pytest.fixture
def usb(tmp_path, monkeypatch):
    drive = UsbDrive(tmp_path / "stick", monkeypatch)
    yield drive
    drive.unplug()


def test_only_new_starts_over_when_the_drive_leaves_during_the_first_look(box, watch, usb, monkeypatch):
    real = planner.every_file

    def pulled_out(root):
        usb.unplug()
        return real(root)

    (usb.store / "Scans").mkdir()
    old = box.file("old.pdf", folder=usb.store / "Scans")
    usb.plug()
    box.rules(rule(ANY, RECYCLE), folder=usb.path("Scans"), watch=True, new_only=True, subfolders=True, settle=0)
    monkeypatch.setattr(planner, "every_file", pulled_out)
    watch()
    monkeypatch.setattr(planner, "every_file", real)
    usb.plug()
    for _ in range(3):
        watch(2000)
    assert old.exists()


def test_files_stay_put_while_their_drive_is_away(box, usb):
    box.file("a.txt")
    box.file("b.txt")
    plan, result = box.run(rule([("name", "is", "a")], move("Sorted"), {"type": "copy", "folder": usb.path("Backup")}),
                           rule(ANY, move(usb.path("Files", "{ext}"))))
    assert [(item.status, item.message, item.drive) for item in plan.files] == [
        ("waiting", f"Waiting for {usb.name}", usb.name)] * 2
    assert result.run_id is None and box.tree() == ["a.txt", "b.txt"]
    usb.plug()
    assert os.listdir(usb.path("")) == []  # nothing was made at the missing place
    _plan, result = box.service.organize(box.service.document()["sets"][0])
    assert result.done == 2 and box.tree() == ["Sorted/a.txt"]
    assert box.tree(Path(usb.path(""))) == ["Backup/a.txt", "Files/txt/b.txt"]


def test_watched_files_wait_for_their_drive_and_run_once(box, usb, watch):
    box.file("a.pdf")
    box.file("b.pdf")
    box.file("c.txt")
    box.rules(rule([("extension", "is", "pdf")], move(usb.path("PDF"))), rule(ANY, move("Text")), watch=True)
    watch()
    watch(6)
    assert box.tree() == ["Text/c.txt", "a.pdf", "b.pdf"]
    assert box.service.activity.waiting() == [("set1", usb.name, 2)]
    assert watch.events[-1] == ("run", watch.events[-1][1]) and watch.events[-2] == (
        "status", ("set1", f"Watching. 2 files wait until {usb.name} is connected."))
    for _ in range(3):
        watch(1000)
    assert [row["op"] for row in box.service.activity.steps()] == ["move"]  # no failures piling up

    usb.plug()
    assert os.listdir(usb.path("")) == []
    watch(6)
    assert box.tree() == ["Text/c.txt"] and box.tree(Path(usb.path(""))) == ["PDF/a.pdf", "PDF/b.pdf"]
    assert box.service.activity.waiting() == []
    assert watch.watcher.status() == {"set1": "Watching"}
    for _ in range(3):
        watch(1000)
    assert [payload.done for kind, payload in watch.events if kind == "run"] == [1, 2]


def test_a_waiting_file_that_is_taken_away_no_longer_counts(box, usb, watch):
    path = box.file("a.pdf")
    box.rules(rule(ANY, move(usb.path("PDF"))), watch=True, settle=0)
    watch()
    assert box.service.activity.waiting() == [("set1", usb.name, 1)]
    path.unlink()
    watch(6)
    assert box.service.activity.waiting() == []


def test_a_drive_pulled_out_during_a_run_makes_the_file_wait(box, usb, watch, monkeypatch):
    box.file("a.pdf")
    box.rules(rule(ANY, move(usb.path("PDF"))), watch=True, settle=0)
    usb.plug()
    real = fileops.move_file

    def pulled(_src, _dst):
        usb.unplug()
        raise fileops.StepError("the device isn't ready")

    monkeypatch.setattr(fileops, "move_file", pulled)
    watch()
    monkeypatch.setattr(fileops, "move_file", real)
    assert box.tree() == ["a.pdf"] and box.service.activity.waiting() == [("set1", usb.name, 1)]
    assert [row["op"] for row in box.service.activity.steps(run_id=1)] in ([], ["mkdir"])
    usb.plug()
    watch(6)
    assert box.tree(Path(usb.path(""))) == ["PDF/a.pdf"]


@pytest.mark.parametrize(("path", "drive"), [
    ("/media/sam/USB/Photos", "/media/sam/USB"), ("/run/media/sam/USB", "/run/media/sam/USB"),
    ("/Volumes/Backup/a", "/Volumes/Backup"), ("/home/sam/media/x/y", "")])
def test_places_where_other_systems_put_drives(path, drive):
    assert fileops.drive_of(path) == drive
    assert fileops.missing_drive(path) == drive


# Runs that wait for an answer -------------------------------------------------

def held_box(box, files=3, limit=2, **options):
    for number in range(files):
        box.file(f"{number:02}.txt")
    return box.rules(rule(ANY, move("Out")), watch=True, settle=0, limit=limit, **options)


def test_a_big_watched_run_waits_for_an_answer(box, watch):
    held_box(box)
    watch()
    assert box.tree() == ["00.txt", "01.txt", "02.txt"] and box.service.activity.steps() == []
    held = box.service.held_runs()[0]
    assert (held.set_id, held.plan.ruleset["name"], len(held.plan.ready)) == ("set1", "Inbox", 3)
    assert held.plan.files[0].steps[0].dst == str(box.inbox / "Out" / "00.txt")
    assert [kind for kind, _payload in watch.events] == ["status", "held"]
    assert watch.events[0][1][1] == "Watching. 3 files need your OK, see Activity."
    watch(1000)
    watch(1000)
    assert len(watch.events) == 2  # asked once

    result = box.service.answer_held(held, run=True)
    assert result.done == 3 and box.tree() == ["Out/00.txt", "Out/01.txt", "Out/02.txt"]
    assert box.service.held_runs() == []
    watch(1000)
    assert watch.watcher.status() == {"set1": "Watching"} and len(box.service.activity.steps()) == 3
    box.service.undo()
    watch(1000)
    assert box.tree() == ["00.txt", "01.txt", "02.txt"]


@pytest.mark.parametrize(("files", "limit", "waits"), [(25, None, False), (26, None, True), (30, 0, False)])
def test_the_limit_is_25_and_can_be_switched_off(box, watch, files, limit, waits):
    options = {} if limit is None else {"limit": limit}
    for number in range(files):
        box.file(f"{number:02}.txt")
    box.rules(rule(ANY, move("Out")), watch=True, settle=0, **options)
    watch()
    assert bool(box.service.held_runs()) is waits
    assert len(box.tree(box.inbox / "Out")) == (0 if waits else files)


def test_runs_started_by_hand_never_wait(box):
    ruleset = held_box(box)
    _plan, result = box.service.organize(ruleset, trigger="command line")
    assert result.done == 3


def test_a_skipped_run_stays_skipped(box, watch):
    held_box(box)
    watch()
    box.service.answer_held(box.service.held_runs()[0], run=False)
    watch(6)
    watch(1000)
    assert box.tree() == ["00.txt", "01.txt", "02.txt"] and box.service.held_runs() == []
    assert watch.watcher.status() == {"set1": "Watching"}
    box.file("new.txt")
    watch(6)
    assert box.tree() == ["00.txt", "01.txt", "02.txt", "Out/new.txt"]


def test_new_files_do_not_slip_past_a_held_run(box, watch):
    held_box(box)
    watch()
    box.file("one.txt")
    watch(6)
    assert box.tree() == ["00.txt", "01.txt", "02.txt", "Out/one.txt"]  # a small run is still a small run
    first = box.service.held_runs()[0]
    for number in range(10, 13):
        box.file(f"{number}.txt")
    watch(6)
    held = box.service.held_runs()
    assert len(held) == 1 and len(held[0].plan.files) == 6
    assert box.service.answer_held(first, run=True) is None  # an old answer doesn't fit the new list
    assert len(box.tree(box.inbox / "Out")) == 1


def test_a_held_run_follows_its_files(box, watch, monkeypatch):
    monkeypatch.setattr(time, "time", lambda now=time.time(): now)  # Windows only counts in steps of 16 ms
    held_box(box, files=4)
    watch()
    (box.inbox / "00.txt").unlink()
    box.file("01.txt", "longer than before")
    watch(6)
    held = box.service.held_runs()[0]
    assert [os.path.basename(item.path) for item in held.plan.files] == ["01.txt", "02.txt", "03.txt"]
    assert held.plan.files[0].size == len("longer than before")
    assert watch.watcher.status()["set1"].startswith("Watching. 3 files need")
    assert box.service.answer_held(held, run=True).done == 3


def test_new_rules_get_a_new_question(box, watch):
    ruleset = held_box(box)
    watch()
    ruleset["rules"][0]["actions"][0]["folder"] = "Elsewhere"
    box.service.store.save({"sets": [ruleset], "tags": []})
    watch(6)
    held = box.service.held_runs()
    assert len(held) == 1 and "Elsewhere" in held[0].plan.files[0].steps[0].dst
    box.service.store.save({"sets": [{**ruleset, "limit": 0}], "tags": []})
    watch(6)
    assert box.service.held_runs() == [] and len(box.tree(box.inbox / "Elsewhere")) == 3


@pytest.mark.parametrize("run", [True, False])
def test_an_answer_does_not_count_for_other_rules(box, watch, run):
    ruleset = held_box(box)
    watch()
    held = box.service.held_runs()[0]
    ruleset["rules"][0]["actions"][0]["folder"] = "Elsewhere"
    box.service.store.save({"sets": [ruleset], "tags": []})  # the watcher hasn't seen it yet
    assert box.service.answer_held(held, run=run) is None
    assert box.tree() == ["00.txt", "01.txt", "02.txt"]
    [fresh] = box.service.held_runs()
    assert "Elsewhere" in fresh.plan.files[0].steps[0].dst
    watch(1)
    assert box.service.held_runs()[0].at == fresh.at
    assert box.service.answer_held(fresh, run=run).done == (3 if run else 0)
    watch(1000)
    assert len(box.tree(box.inbox / "Elsewhere")) == (3 if run else 0)


def test_an_answer_for_a_folder_that_is_gone_does_nothing(box, watch):
    held_box(box)
    watch()
    held = box.service.held_runs()[0]
    box.service.store.save({"sets": [], "tags": []})
    assert box.service.answer_held(held, run=True) is None
    assert box.service.held_runs() == [] and box.tree() == ["00.txt", "01.txt", "02.txt"]


def test_a_held_run_survives_a_restart_and_a_pause(box, watch):
    ruleset = held_box(box)
    watch()
    at = box.service.held_runs()[0].at
    heard = []
    later = service.FolderWatcher(box.service, lambda kind, payload: heard.append(kind), clock=lambda: 5000.0)
    later.tick()
    assert heard == ["status"] and box.service.held_runs()[0].at == at
    box.service.store.save({"paused": True, "sets": [ruleset], "tags": []})
    watch(6)
    assert box.service.held_runs()[0].at == at
    box.service.store.save({"sets": [{**ruleset, "watch": False}], "tags": []})
    watch(6)
    assert box.service.held_runs() == [] and len(box.tree()) == 3


def test_files_that_left_meanwhile_are_not_held(box):
    ruleset = held_box(box)
    files = planner.scan_files(ruleset)
    for path, _info in files:
        os.remove(path)
    _plan, result = box.service.organize(ruleset, trigger=runner.AUTO, files=files)
    assert result.held == 0 and box.service.held_runs() == []


def test_watcher_thread_starts_and_stops(box, monkeypatch):
    monkeypatch.setattr(service, "POLL_SECONDS", 0.05)
    box.rules(rule(ANY, move("Out")), watch=True, settle=0)
    box.file("a.txt")
    watcher = service.FolderWatcher(box.service)
    watcher.start()
    deadline = time.monotonic() + 20
    while box.tree() != ["Out/a.txt"] and time.monotonic() < deadline:
        time.sleep(0.05)
    watcher.stop()
    assert box.tree() == ["Out/a.txt"]
    assert not watcher.running
