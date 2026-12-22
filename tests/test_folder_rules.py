"""Folder rules: matching, templates, planning, running, undo and watching."""
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from tests.folder_rules_kit import ANY, move, rename, rule
from unifile.folder_rules import fileops, model, packs, planner, runner, service
from unifile.folder_rules.activity import Activity
from unifile.folder_rules.conditions import condition_problem, matches, parse_size
from unifile.folder_rules.facts import FileFacts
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

    tick.events = events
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
