"""Folder rules in the app: the command line, the window, the tray and background watching."""
import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest
from PyQt6.QtCore import QObject, QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication, QPushButton

from tests.folder_rules_kit import ANY, UsbDrive, move, rename, rule
from unifile import cli_folder_rules, folder_rules_mixin, shell_integration, widgets
from unifile.dialogs import folder_rules as window_module
from unifile.dialogs.folder_rule_editor import ConditionRow, RuleEditor, choose
from unifile.folder_rules import model, packs, service
from unifile.folder_rules.conditions import FIELDS, NO_VALUE, OPERATORS

PDF = [("extension", "is", "pdf")]


# Command line ---------------------------------------------------------------

def cli(box, *words):
    parser = argparse.ArgumentParser()
    cli_folder_rules.add_parser(parser.add_subparsers(dest="subcommand"))
    return cli_folder_rules.run(parser.parse_args(["folder-rules", *words]), service=box.service)


def test_cli_previews_runs_logs_and_undoes(box, capsys):
    box.file("bill.pdf")
    box.file("note.txt")
    box.rules(rule(PDF, move("Bills")))
    assert cli(box, "preview") == 0
    assert "1 of 2 files would change" in capsys.readouterr().out
    assert box.tree() == ["bill.pdf", "note.txt"]

    assert cli(box, "run", "Inbox") == 0
    assert box.tree() == ["Bills/bill.pdf", "note.txt"]
    assert cli(box, "log", "--json") == 0
    out = capsys.readouterr().out
    assert json.loads(out[out.index("["):])[0]["status"] == "done"

    assert cli(box, "undo") == 0
    assert box.tree() == ["bill.pdf", "note.txt"]
    assert cli(box, "undo") == 2
    assert "nothing to undo" in capsys.readouterr().err


def test_cli_json_preview_lists_every_step(box, capsys):
    box.file("bill.pdf")
    box.rules(rule(PDF, rename("{name} paid"), move("Bills")))
    assert cli(box, "preview", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report[0]["files"][0]["status"] == "ready"
    assert report[0]["files"][0]["steps"][-1]["to"].endswith(os.path.join("Bills", "bill paid.pdf"))


def test_cli_reports_broken_rules_and_unknown_folders(box, capsys):
    box.file("bill.pdf")
    box.rules(rule(PDF, move("")))
    assert cli(box, "run") == 2
    assert "not run" in capsys.readouterr().err
    assert box.tree() == ["bill.pdf"]
    assert cli(box, "run", "Nowhere") == 2
    assert 'No folder rules match "Nowhere"' in capsys.readouterr().err
    assert cli(box) == 2


def test_cli_import_adds_folders_with_watching_off(box, capsys, tmp_path):
    box.rules(rule(PDF, move("Bills")), watch=True)
    shared = str(tmp_path / "shared.json")
    assert cli(box, "export", shared) == 0
    assert cli(box, "import", shared) == 0
    first, second = box.service.document()["sets"]
    assert (first["watch"], second["watch"]) == (True, False)
    assert first["id"] != second["id"]
    assert cli(box, "import", str(tmp_path / "missing.json")) == 2


def test_cli_watch_needs_a_watched_folder(box, capsys):
    box.rules(rule(PDF, move("Bills")))
    assert cli(box, "watch") == 2
    assert "No folder is set to be watched" in capsys.readouterr().err


def test_main_program_knows_the_command(box, capsys, monkeypatch):
    import unifile.__main__ as program
    import unifile.folder_rules as package
    monkeypatch.setattr(package, "FolderRules", lambda: box.service)
    monkeypatch.setattr(sys, "argv", ["unifile", "folder-rules", "list"])
    box.rules(rule(PDF, move("Bills")))
    with pytest.raises(SystemExit) as done:
        program.main()
    assert done.value.code == 0
    assert "Inbox  [on request, 1 rule]" in capsys.readouterr().out


# The rule editor --------------------------------------------------------------

def every_condition():
    for field, (_label, kind) in FIELDS.items():
        for op in OPERATORS[kind]:
            row = {"field": field, "op": op}
            if op not in NO_VALUE:
                row["value"] = "image" if kind == "kind" else "5"
            if op == "between":
                row["value2"] = "9"
            yield row


def test_editor_gives_back_exactly_what_it_was_given(qtbot):
    editor = RuleEditor()
    qtbot.addWidget(editor)
    rules = [item for name in packs.PACKS for item in packs.pack_rules(name)]
    rules.append(model.normalize_rule({
        "name": "Everything", "match": "any", "continue": True, "conditions": list(every_condition()),
        "except": [{"field": "name", "op": "like", "value": "*.tmp"}],
        "actions": [
            {"type": "copy", "folder": "A", "clash": "skip"}, {"type": "move", "folder": "B", "clash": "replace"},
            {"type": "category", "where": "library", "clash": "number"},
            {"type": "rename", "name": "{name}", "clash": "number"}, {"type": "shortcut", "folder": "C", "clash": "skip"},
            {"type": "run", "program": "C:\\x.exe", "args": "{path}"}, {"type": "notify", "message": "hi"},
            {"type": "compress", "folder": "D"}, {"type": "extract", "folder": "{name}"},
            {"type": "open"}, {"type": "print"}, {"type": "recycle"}, {"type": "ignore"}]}))
    for item in rules:
        editor.load(item, [])
        assert filled(editor.data()) == filled(item), item["name"]


def filled(item):
    """Return a rule without its empty values, which mean the same as missing ones."""
    item = model.normalize_rule(item)
    for part in ("conditions", "except", "actions"):
        item[part] = [{key: value for key, value in row.items() if value != ""} for row in item[part]]
    return item


def test_editor_fits_beside_the_rule_list(qtbot):
    editor = RuleEditor()
    qtbot.addWidget(editor)
    editor.load(model.normalize_rule(rule(
        [("size", "between", "1 MB", "2 MB")], move("A"), {"type": "category", "where": "library", "clash": "number"},
        {"type": "run", "program": "C:\\x.exe", "args": "{path}"}, {"type": "compress", "folder": "A"})), [])
    editor.show()
    assert editor.minimumSizeHint().width() <= 620  # wider than this and the value field is cut off


def test_editor_keeps_a_field_it_does_not_know(qtbot):
    row = ConditionRow({"field": "name", "op": "sounds_like", "value": "x"})
    qtbot.addWidget(row)
    assert row.data() == {"field": "name", "op": "sounds_like", "value": "x"}


def test_scrolling_past_a_list_does_not_change_it(qtbot):
    row = ConditionRow({"field": "name", "op": "contains", "value": "x"})
    qtbot.addWidget(row)
    event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(row.field, event)
    assert row.data()["field"] == "name"


def test_actions_can_be_added_moved_and_removed(qtbot):
    editor = RuleEditor()
    qtbot.addWidget(editor)
    editor.load(model.normalize_rule(rule(PDF, move("A"), rename("B"))), [])
    editor._move_up(editor.rows["actions"][1])
    editor._remove("conditions", editor.rows["conditions"][0])
    editor._add("actions", {"type": "notify", "message": "hello"})
    data = editor.data()
    assert [item["type"] for item in data["actions"]] == ["rename", "move", "notify"]
    assert data["conditions"] == []


def test_compress_and_extract_say_the_original_stays(qtbot):
    editor = RuleEditor()
    qtbot.addWidget(editor)
    editor.load(model.normalize_rule(rule(PDF, move("A"))), [])
    [action] = editor.rows["actions"]
    assert action.lbl_original.isHidden()
    for kind, hint in (("compress", "Zipped"), ("extract", "{name}")):
        choose(action.type, kind)
        assert not action.lbl_original.isHidden() and action.clash.isHidden() and not action.folder.isHidden()
        assert action.folder.line.placeholderText().startswith(hint)
        assert editor.data()["actions"] == [{"type": kind, "folder": "A"}]


# The window -------------------------------------------------------------------

@pytest.fixture
def window(qtbot, box):
    made = []

    def make(**options):
        dialog = window_module.FolderRulesDialog(box.service, **options)
        qtbot.addWidget(dialog)
        made.append(dialog)
        return dialog

    yield make
    for dialog in made:
        dialog.wait()


def names(widget):
    return [widget.item(row).text().strip() for row in range(widget.count())]


def test_window_walks_from_a_new_folder_to_undo(window, qtbot, box):
    box.file("bill.pdf")
    box.file("note.txt")
    dialog = window()
    dialog.add_folder(str(box.inbox))
    dialog.add_rule()
    assert "(needs a look)" in names(dialog.lst_rules)[0]
    dialog.editor.name.setText("Bills")
    condition, action = dialog.editor.rows["conditions"][0], dialog.editor.rows["actions"][0]
    choose(condition.field, "extension")
    choose(condition.op, "is")
    condition.value.setText("pdf")
    action.folder.line.setText("Bills")
    qtbot.waitUntil(lambda: dialog.lbl_test.text() == "Matches 1 of 2 files in the folder", timeout=5000)
    assert names(dialog.lst_test)[0].startswith("✓ bill.pdf")
    assert box.service.document()["sets"] == []  # nothing is live before Save

    assert dialog.save()
    assert box.service.document()["sets"][0]["rules"][0]["name"] == "Bills"
    assert not dialog.btn_save.isEnabled()

    dialog.tabs.setCurrentIndex(1)
    qtbot.waitUntil(dialog.btn_apply.isEnabled, timeout=5000)
    dialog.btn_apply.click()
    qtbot.waitUntil(lambda: box.tree() == ["Bills/bill.pdf", "note.txt"], timeout=5000)
    qtbot.waitUntil(lambda: "undo this under Activity" in dialog.lbl_status.text(), timeout=5000)

    dialog.tabs.setCurrentIndex(2)
    qtbot.waitUntil(lambda: dialog.tbl_activity.rowCount() == 1, timeout=5000)
    dialog.txt_search.setText("nothing like it")
    qtbot.waitUntil(lambda: dialog.tbl_activity.rowCount() == 0, timeout=5000)
    dialog.txt_search.clear()
    qtbot.waitUntil(lambda: dialog.tbl_activity.rowCount() == 1, timeout=5000)
    dialog.tbl_activity.selectRow(0)
    dialog.undo_selected()
    qtbot.waitUntil(lambda: box.tree() == ["bill.pdf", "note.txt"], timeout=5000)
    qtbot.waitUntil(lambda: dialog.lbl_status.text() == "1 change undone.", timeout=5000)


def test_rule_tester_marks_a_file_it_cannot_judge(window, qtbot, box):
    box.file("a.txt", "Date 03/04/2026")
    box.file("b.txt", "March 4, 2026")
    box.rules(rule([("doc_date", "after", "2020-01-01")], move("Dated")))
    dialog = window()
    qtbot.waitUntil(lambda: dialog.lbl_test.text() == "Matches 1 of 2 files in the folder", timeout=5000)
    sure, unsure = (dialog.lst_test.item(row) for row in range(2))
    assert sure.text().startswith("✓ b.txt") and unsure.text().startswith("? a.txt") and "could be" in unsure.text()
    assert unsure.toolTip().startswith("Can't tell: Document date is after 2020-01-01. The date")


def test_window_only_moves_ticked_files(window, qtbot, box):
    box.file("a.pdf")
    box.file("b.pdf")
    box.rules(rule(PDF, move("Out")))
    dialog = window()
    dialog.tabs.setCurrentIndex(1)
    qtbot.waitUntil(dialog.btn_apply.isEnabled, timeout=5000)
    dialog.tbl_preview.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    dialog.apply_preview()
    qtbot.waitUntil(lambda: "undo" in dialog.lbl_status.text(), timeout=5000)
    assert box.tree() == ["Out/b.pdf", "a.pdf"]


def test_activity_says_what_waits_for_a_drive(window, qtbot, box, tmp_path, monkeypatch):
    usb = UsbDrive(tmp_path / "stick", monkeypatch)
    for name in ("a.pdf", "b.pdf"):
        box.file(name)
    box.rules(rule(PDF, move(usb.path("Bills"))), watch=True, settle=0)
    watcher = service.FolderWatcher(box.service)
    watcher.tick()
    dialog = window()
    dialog.tabs.setCurrentIndex(2)
    qtbot.waitUntil(lambda: not dialog.lbl_waiting.isHidden(), timeout=5000)
    assert dialog.lbl_waiting.text().startswith(f"Waiting for {usb.name} (2 files from Inbox).")
    dialog.tabs.setCurrentIndex(1)
    qtbot.waitUntil(lambda: dialog.tbl_preview.rowCount() == 2, timeout=5000)
    assert dialog.lbl_preview.text() == f"0 of 2 files would change. 2 wait until {usb.name} is connected."
    assert dialog.tbl_preview.item(0, 4).text() == "Waiting" and not dialog.btn_apply.isEnabled()


@pytest.mark.parametrize(("button", "tree"), [("btn_run_held", ["Bills/a.pdf", "Bills/b.pdf", "Bills/c.pdf"]),
                                              ("btn_skip_held", ["a.pdf", "b.pdf", "c.pdf"])])
def test_a_held_run_is_answered_in_activity(window, qtbot, box, button, tree):
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        box.file(name)
    box.rules(rule(PDF, move("Bills")), watch=True, settle=0, limit=2)
    watcher = service.FolderWatcher(box.service)
    watcher.tick()
    dialog = window()
    dialog.tabs.setCurrentIndex(2)
    qtbot.waitUntil(lambda: not dialog.box_held.isHidden(), timeout=5000)
    assert "3 files would change" in dialog.lbl_held.text()
    assert [dialog.tbl_held.item(0, column).text() for column in range(3)] == [
        "a.pdf", f"move to {os.path.join('Bills', 'a.pdf')}", "Rule"]
    assert box.tree() == ["a.pdf", "b.pdf", "c.pdf"]
    getattr(dialog, button).click()
    qtbot.waitUntil(lambda: dialog.box_held.isHidden(), timeout=5000)
    assert box.tree() == tree
    assert ("undo" if button == "btn_run_held" else "left alone") in dialog.lbl_status.text()


def test_a_held_run_that_changed_is_shown_again_instead_of_run(window, qtbot, box):
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        box.file(name)
    ruleset = box.rules(rule(PDF, move("Bills")), watch=True, settle=0, limit=2)
    service.FolderWatcher(box.service).tick()
    dialog = window()
    dialog.tabs.setCurrentIndex(2)
    qtbot.waitUntil(lambda: dialog.tbl_held.rowCount() == 3, timeout=5000)
    (box.inbox / "c.pdf").unlink()
    time.sleep(0.05)
    box.service.plan_held_again(ruleset, box.service.document(), [
        (str(box.inbox / name), os.lstat(box.inbox / name)) for name in ("a.pdf", "b.pdf")])
    dialog.btn_run_held.click()
    qtbot.waitUntil(lambda: dialog.tbl_held.rowCount() == 2, timeout=5000)
    assert "here's the new list" in dialog.lbl_status.text()
    assert box.tree() == ["a.pdf", "b.pdf"]


def test_a_closed_window_reads_nothing_until_it_opens_again(window, qtbot, box, monkeypatch):
    box.file("bill.pdf")
    box.rules(rule(PDF, move("Bills")))
    looks = []
    preview = box.service.preview
    monkeypatch.setattr(box.service, "preview", lambda *args, **options: looks.append(1) or preview(*args, **options))
    dialog = window()
    dialog.show()
    dialog.tabs.setCurrentIndex(1)
    qtbot.waitUntil(dialog.btn_apply.isEnabled, timeout=5000)
    dialog.apply_preview()
    dialog.close()
    looks.clear()
    qtbot.waitUntil(lambda: box.tree() == ["Bills/bill.pdf"], timeout=5000)
    dialog.on_watch_event("run", None)
    dialog.set_paused(True)
    qtbot.wait(800)
    assert not looks

    box.file("bill 2.pdf")
    dialog.show()
    qtbot.waitUntil(dialog.btn_apply.isEnabled, timeout=5000)
    qtbot.waitUntil(lambda: len(looks) == 2, timeout=5000)  # the preview and the list of matches


def test_the_activity_tab_is_up_to_date_when_the_window_opens_again(window, qtbot, box):
    box.file("bill.pdf")
    box.rules(rule(PDF, move("Bills")))
    dialog = window()
    dialog.show()
    dialog.tabs.setCurrentIndex(2)
    dialog.close()
    document = box.service.document()
    document["sets"][0]["rules"][0]["actions"] = [move("Paid")]
    assert box.service.store.save(document)  # the command line or another window did this
    box.service.organize(document["sets"][0])
    dialog.show()
    qtbot.waitUntil(lambda: dialog.tbl_activity.rowCount() == 1, timeout=5000)


def test_unsaved_edits_survive_closing_and_can_be_discarded(window, box):
    box.rules(rule(PDF, move("Out")))
    dialog = window()
    dialog.editor.name.setText("Changed")
    dialog.reject()
    again = window()
    assert names(again.lst_rules) == ["1. Changed"]
    assert again.btn_save.isEnabled()
    again.discard()
    assert names(again.lst_rules) == ["1. Rule"]
    assert names(window().lst_rules) == ["1. Rule"]


def test_edits_taken_back_by_hand_leave_no_draft(window, box):
    box.rules(rule(PDF, move("Out")))
    dialog = window()
    dialog.editor.name.setText("Changed")
    dialog.keep_draft()
    dialog.editor.name.setText("Rule")
    dialog.reject()
    assert not os.path.exists(f"{box.service.store.path}.draft")


def test_saving_keeps_folders_added_from_outside(window, box, tmp_path):
    box.rules(rule(PDF, move("Out")))
    dialog = window()
    document = box.service.document()
    document["sets"].append(model.new_set(str(tmp_path / "other")))
    document["lists"].append({"name": "images", "items": "jpg"})
    box.service.store.save(document)
    dialog.editor.name.setText("Changed")
    assert dialog.save()
    saved = box.service.document()
    assert [item["rules"][0]["name"] if item["rules"] else "" for item in saved["sets"]] == ["Changed", ""]
    assert saved["lists"] == [{"name": "images", "items": "jpg"}]


def test_pausing_does_not_save_other_edits(window, box):
    box.rules(rule(PDF, move("Out")))
    dialog = window()
    dialog.editor.name.setText("Changed")
    dialog.chk_pause.setChecked(True)
    document = box.service.document()
    assert document["paused"] and document["sets"][0]["rules"][0]["name"] == "Rule"
    assert dialog.btn_save.isEnabled()


def test_folder_settings_rules_and_tags_edit_the_draft(window, box):
    box.rules(rule(PDF, move("A"), name="One"), rule(PDF, move("B"), name="Two"))
    dialog = window()
    dialog.move_rule(1)
    assert names(dialog.lst_rules) == ["1. Two", "2. One"]
    dialog.duplicate_rule()
    dialog.remove_rule()
    dialog.lst_rules.item(0).setCheckState(Qt.CheckState.Unchecked)
    dialog.chk_subfolders.setChecked(True)
    assert dialog.spn_limit.value() == 25
    dialog.spn_limit.setValue(0)
    assert dialog.spn_limit.text() == "Never ask"
    dialog.txt_skip.setPlainText("*.log\n\n Private/ ")
    dialog.add_tag()
    dialog.tbl_tags.item(0, 0).setText("show")
    dialog.tbl_tags.item(0, 2).setText("^(.*?) Season")
    assert dialog.tbl_tags.item(0, 4).text() == "Cosmos"
    assert dialog.save()
    document = box.service.document()
    saved = document["sets"][0]
    assert [(item["name"], item["enabled"]) for item in saved["rules"]] == [("Two", False), ("One", True)]
    assert saved["subfolders"] and saved["skip"] == ["*.log", "Private/"] and saved["limit"] == 0
    assert document["tags"][0]["name"] == "show"


def test_shared_lists_and_folders_are_edited_in_one_place(window, box, tmp_path):
    box.rules(rule([("extension", "one_of", "jpg")], move("A")), rule(PDF, move("B")))
    dialog = window()
    dialog.add_shared("lists")
    lists, folders = dialog.tbl_shared["lists"], dialog.tbl_shared["folders"]
    assert "at least one item" in dialog.lbl_shared.text()
    lists.item(0, 1).setText("jpg, png")
    dialog.add_shared_folder(str(tmp_path / "My Archive"))
    assert folders.item(0, 0).text() == "my_archive" and dialog.lbl_shared.text() == ""

    condition, action = dialog.editor.rows["conditions"][0], dialog.editor.rows["actions"][0]
    assert not condition.btn_lists.isHidden()
    condition.list_menu().actions()[0].trigger()
    assert condition.value.text() == "jpg, {list:list1}"
    first = action.folder.tag_menu().actions()[0]
    assert first.text().startswith("{my_archive}")
    first.trigger()
    assert action.folder.line.text() == "{my_archive}" + os.sep + "A"
    assert not any("my_archive" in item.text() for item in action.name.tag_menu().actions())
    assert lists.item(0, 2).text() == folders.item(0, 2).text() == "1 rule"

    lists.item(0, 0).setText("Bad name")
    assert lists.item(0, 0).text() == "list1" and "lowercase" in dialog.lbl_status.text()
    lists.item(0, 0).setText("images")
    folders.item(0, 0).setText("archive")
    assert dialog.editor.rows["conditions"][0].value.text() == "jpg, {list:images}"
    assert dialog.save()
    saved = box.service.document()
    assert saved["lists"] == [{"name": "images", "items": "jpg, png"}]
    assert saved["folders"] == [{"name": "archive", "path": str(tmp_path / "My Archive")}]
    assert saved["sets"][0]["rules"][0]["actions"][0]["folder"] == "{archive}" + os.sep + "A"

    lists.selectRow(0)
    lists.setCurrentCell(0, 0)
    dialog.remove_shared("lists")
    folders.setCurrentCell(0, 0)
    dialog.remove_shared("folders")
    kept = dialog.draft["sets"][0]["rules"][0]
    assert kept["conditions"][0]["value"] == "jpg, jpg, png"
    assert kept["actions"][0]["folder"] == str(tmp_path / "My Archive" / "A")
    assert dialog.draft["lists"] == dialog.draft["folders"] == []


def test_replacing_a_folder_shows_the_rules_first_and_can_be_undone(window, box, tmp_path):
    old, new = str(tmp_path / "old"), str(tmp_path / "new")
    box.rules(rule(PDF, move(old), name="Bills"), rule(PDF, move(os.path.join(old, "Scans")), name="Scans"),
              rule(PDF, move("Here"), name="Here"))
    dialog = window()
    assert not dialog.btn_replace.isEnabled()
    dialog.txt_from.setText(old)
    assert dialog.lbl_uses.text() == "2 places with this folder:" and not dialog.btn_replace.isEnabled()
    dialog.txt_to.setText("new")
    assert "full path" in dialog.lbl_uses.text() and not dialog.btn_replace.isEnabled()
    dialog.txt_to.setText(new)
    assert [text.split("\n")[0] for text in names(dialog.lst_uses)] == ["Inbox, Bills", "Inbox, Scans"]
    assert not dialog.dirty
    dialog.btn_replace.click()

    def folders():
        return [item["actions"][0]["folder"] for item in dialog.draft["sets"][0]["rules"]]
    assert folders() == [new, os.path.join(new, "Scans"), "Here"] and dialog.save()
    assert dialog.editor.rows["actions"][0].folder.line.text() == new
    dialog.btn_unreplace.click()
    assert folders() == [old, os.path.join(old, "Scans"), "Here"]
    assert not dialog.btn_unreplace.isEnabled() and dialog.btn_save.isEnabled()


def test_window_export_and_import_carry_shared_entries(window, box, tmp_path):
    ruleset = box.rules(rule([("extension", "one_of", "{list:images}")], move("Out")))
    box.service.store.save({"sets": [ruleset], "lists": [{"name": "images", "items": "jpg"}]})
    dialog, target = window(), str(tmp_path / "rules.json")
    dialog.export_file(target)
    dialog.draft["lists"][0]["items"] = "gif"
    dialog.import_file(target)
    assert [entry["name"] for entry in dialog.draft["lists"]] == ["images", "images_2"]
    assert dialog.draft["sets"][1]["rules"][0]["conditions"][0]["value"] == "{list:images_2}"
    assert '"images_2"' in dialog.lbl_status.text()


def test_layout_can_be_saved_and_put_back(window, qtbot, box):
    box.file("a.pdf")
    box.rules(rule(PDF, move("Out")))
    dialog = window()
    dialog.save_layout()
    qtbot.waitUntil(dialog.btn_restore.isEnabled, timeout=5000)
    box.service.organize(box.service.document()["sets"][0])
    assert box.tree() == ["Out/a.pdf"]
    dialog.restore_layout()
    qtbot.waitUntil(lambda: "1 file put back" in dialog.lbl_status.text(), timeout=5000)
    assert box.tree() == ["a.pdf"]


def test_enter_in_a_field_presses_no_button(window, box):
    box.rules(rule(PDF, move("Out")))
    dialog = window()
    ours = [button for button in dialog.findChildren(QPushButton) if button.text()]
    assert len(ours) > 20
    assert [button.text() for button in ours if button.autoDefault()] == []


def test_startup_box_shows_what_windows_really_did(window, qtbot, box):
    class Startup:
        installed = False

        def is_startup_installed(self):
            return self.installed

        def install_startup(self):
            return False

    dialog = window(startup=Startup())
    dialog.chk_startup.setChecked(True)
    qtbot.waitUntil(lambda: "didn't accept" in dialog.lbl_status.text(), timeout=5000)
    assert not dialog.chk_startup.isChecked()


# Background watching and the tray ---------------------------------------------

class Tray:
    def __init__(self):
        self.visible, self.messages = False, []

    def isVisible(self):
        return self.visible

    def setVisible(self, on):
        self.visible = on

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def showMessage(self, _title, text, *_rest):
        self.messages.append(text)


@pytest.fixture
def app_window(qtbot, box, monkeypatch):
    from unifile.main_window import UniFile
    monkeypatch.setattr(folder_rules_mixin, "FolderRules", lambda: box.service)
    monkeypatch.setattr(service, "POLL_SECONDS", 0.05)
    win = UniFile()
    qtbot.addWidget(win)
    win._tray = Tray()
    win.lines = []
    monkeypatch.setattr(win, "_log", win.lines.append)
    yield win
    if win._folder_rules_dialog is not None:
        win._folder_rules_dialog.wait()
    if win._folder_rules is not None:
        win._folder_rules.shutdown()
    win._exiting = True
    win.close()
    QApplication.instance().setQuitOnLastWindowClosed(True)


@pytest.mark.slow
def test_watched_folder_sorts_itself_and_says_so(app_window, qtbot, box):
    box.rules(rule(PDF, move("Bills")), watch=True, settle=0, notify=True)
    app_window.start_folder_rules()
    assert app_window._tray.visible
    assert app_window._folder_rules_covers(str(box.inbox).upper() if os.name == "nt" else str(box.inbox))
    box.file("bill.pdf")
    qtbot.waitUntil(lambda: box.tree() == ["Bills/bill.pdf"], timeout=8000)
    qtbot.waitUntil(lambda: bool(app_window._tray.messages), timeout=8000)
    assert any("Folder Rules: Inbox" in line for line in app_window.lines)


@pytest.mark.slow
def test_a_held_run_is_announced_in_the_tray(app_window, qtbot, box):
    for name in ("a.pdf", "b.pdf"):
        box.file(name)
    box.rules(rule(PDF, move("Bills")), watch=True, settle=0, limit=1)
    app_window.start_folder_rules()
    qtbot.waitUntil(lambda: bool(app_window._tray.messages), timeout=8000)
    assert app_window._tray.messages[0].startswith("Inbox: The rules want to change 2 files at once.")
    assert box.tree() == ["a.pdf", "b.pdf"]


@pytest.mark.slow
def test_window_creation_alone_never_watches(app_window, box):
    box.rules(rule(PDF, move("Bills")), watch=True, settle=0)
    assert not app_window._folder_rules_watching()
    app_window.close()  # nothing to do in the background, so this really closes
    assert not app_window._in_tray


@pytest.mark.slow
def test_closing_keeps_watching_from_the_tray_until_exit(app_window, qtbot, box, monkeypatch):
    box.rules(rule(PDF, move("Bills")), watch=True, settle=0)
    app_window.start_folder_rules()
    app_window.show()
    app_window.close()
    assert not app_window.isVisible() and app_window._in_tray
    assert not QApplication.instance().quitOnLastWindowClosed()
    app_window._tray_show()
    assert app_window.isVisible() and QApplication.instance().quitOnLastWindowClosed()

    closed = []
    monkeypatch.setattr(QApplication, "quit", lambda *_: closed.append(app_window.close()))
    monkeypatch.setattr(app_window, "_save_settings", lambda: None)
    app_window._tray_exit()
    assert closed == [True]  # the window doesn't hold up the exit


@pytest.mark.slow
def test_saving_in_the_window_starts_and_stops_watching(app_window, qtbot, box):
    box.rules(rule(PDF, move("Bills")))
    app_window._open_folder_rules()
    dialog = app_window._folder_rules_dialog
    assert not app_window._folder_rules_watching()
    dialog.chk_watch.setChecked(True)
    dialog.save()
    assert app_window._folder_rules_watching() and app_window._tray.visible
    qtbot.waitUntil(lambda: "Watching" in names(dialog.lst_sets)[0], timeout=5000)
    app_window._toggle_folder_rules_pause()
    assert box.service.document()["paused"] and dialog.chk_pause.isChecked()
    app_window._toggle_folder_rules_pause()
    assert not box.service.document()["paused"]
    dialog.chk_watch.setChecked(False)
    dialog.save()
    assert not app_window._folder_rules_watching() and not app_window._tray.visible


@pytest.mark.parametrize(("other_program", "pause"), [(False, 0), (True, 0.002)])
def test_saving_and_reading_at_the_same_time_never_loses_rules(box, other_program, pause):
    box.rules(rule(PDF, move("Bills")))
    document, counts, stop = box.service.document(), [], []
    store = model.RuleStore(box.service.store.path) if other_program else box.service.store

    def read():
        while not stop:
            counts.append(len(store.load()["sets"]))
            time.sleep(pause)

    readers = [threading.Thread(target=read) for _ in range(3)]
    for reader in readers:
        reader.start()
    try:
        assert all(box.service.store.save(document) for _ in range(60))
        late = time.monotonic() + 60
        while len(counts) <= 20 and time.monotonic() < late:  # a busy PC gives the readers fewer turns
            assert box.service.store.save(document)
    finally:
        stop.append(True)
        for reader in readers:
            reader.join()
    assert len(counts) > 20 and set(counts) == {1}


def test_a_locked_rules_file_is_an_error_not_an_empty_list(box, monkeypatch):
    monkeypatch.setattr(model, "FILE_WAIT", 0)
    box.rules(rule(PDF, move("Bills")))
    controller = folder_rules_mixin.FolderRulesController(service=box.service)
    heard = []
    controller.event.connect(lambda _kind, payload: heard.append(payload[1]))
    real = open

    def locked(path, *args, **options):
        if str(path) == box.service.store.path:
            raise PermissionError("in use")
        return real(path, *args, **options)

    monkeypatch.setattr("builtins.open", locked)
    with pytest.raises(OSError):
        box.service.document()
    assert controller.sync() is False and "can't be read" in heard[0]
    assert not box.service.store.save({"sets": []})
    monkeypatch.setattr("builtins.open", real)
    assert len(box.service.document()["sets"]) == 1


def test_only_one_watcher_works_at_a_time(box, monkeypatch):
    monkeypatch.setattr(service, "POLL_SECONDS", 0.05)
    box.rules(rule(PDF, move("Bills")), watch=True, settle=0)
    heard = []
    first = service.FolderWatcher(box.service)
    second = service.FolderWatcher(box.service, lambda kind, payload: heard.append((kind, payload)))
    first.start()
    wait_for(lambda: first.status())
    second.start()
    wait_for(lambda: heard)
    assert heard == [("status", ("", "Another copy of UniFile is already watching."))]
    first.stop()
    box.file("bill.pdf")
    wait_for(lambda: box.tree() == ["Bills/bill.pdf"])  # the second one took over
    second.stop()
    assert not second.running


def wait_for(ready, seconds=8):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def test_watching_can_be_switched_back_on_while_the_old_run_finishes(qtbot, box, monkeypatch):
    monkeypatch.setattr(service, "POLL_SECONDS", 0.05)
    controller = folder_rules_mixin.FolderRulesController(service=box.service)
    slow = {"go": False}
    real = service.FolderWatcher.tick

    def tick(self):
        while not slow["go"]:
            time.sleep(0.01)
        return real(self)

    monkeypatch.setattr(service.FolderWatcher, "tick", tick)
    box.rules(rule(PDF, move("Bills")), watch=True, settle=0)
    assert controller.sync()
    box.rules(rule(PDF, move("Bills")), watch=False)
    began = time.monotonic()
    assert not controller.sync()
    assert time.monotonic() - began < 1  # the window isn't held up
    box.rules(rule(PDF, move("Bills")), watch=True, settle=0)
    assert controller.sync()
    slow["go"] = True
    box.file("bill.pdf")
    wait_for(lambda: box.tree() == ["Bills/bill.pdf"])
    controller.shutdown()
    assert not controller.watching


# Watch Mode -------------------------------------------------------------------

class Parent(QObject):
    """The parts of the main window that Watch Mode uses."""

    OP_FILES = 3

    def __init__(self, folder):
        super().__init__()
        self.lines, self.scans, self.applied, self.confident = [], 0, 0, 2
        self._scanning, self.worker, self.apply_worker, self.source = False, None, None, folder
        self.op = 3
        self.cmb_op = self

    def setCurrentIndex(self, index):
        self.op = index

    def currentIndex(self):
        return self.op

    def _log(self, text):
        self.lines.append(text)

    def _on_scan(self):
        self.scans += 1

    def _pc_src_path(self):
        return self.source

    def _prepare_auto_apply(self):
        return self.confident

    def _apply_files(self):
        self.applied += 1


@pytest.fixture
def watch(qtbot, tmp_path, monkeypatch):
    from unifile import watch_jobs
    settings, jobs = {"auto_apply": True}, []
    monkeypatch.setattr(widgets, "_load_watch_settings", lambda: settings)
    monkeypatch.setattr(widgets, "append_watch_event", lambda _event: None)
    monkeypatch.setattr(watch_jobs, "load_jobs", lambda: jobs)
    monkeypatch.setattr(watch_jobs, "save_jobs", lambda new: jobs.__setitem__(slice(None), list(new)))
    parent = Parent(str(tmp_path))
    manager = widgets.WatchModeManager(parent)
    manager.settings_used, manager.jobs = settings, jobs
    yield manager
    manager.stop()


def ready_job(manager, folder, name="a.pdf"):
    from unifile.watch_jobs import add_or_update_job, check_settle
    path = Path(folder) / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("x", encoding="utf-8")
    jobs = add_or_update_job(list(manager.jobs), str(folder), str(path), 0)
    manager.jobs[:] = check_settle(check_settle(jobs, 0), 0)


def test_watch_mode_waits_for_a_running_scan(watch, qtbot, tmp_path):
    watch.start([str(tmp_path)], 0)
    ready_job(watch, tmp_path)
    watch.parent._scanning = True
    watch._poll_settle()
    qtbot.wait(200)
    assert watch.parent.scans == 0  # another press of Scan would have cancelled it
    watch.parent._scanning = False
    watch._poll_settle()
    qtbot.waitUntil(lambda: watch.parent.scans == 1, timeout=3000)


def test_watch_mode_scans_one_folder_at_a_time(watch, qtbot, tmp_path):
    first, second = tmp_path / "one", tmp_path / "two"
    ready_job(watch, first)
    ready_job(watch, second)
    watch.settings_used["auto_apply"] = False
    watch.start([str(first), str(second)], 0)
    watch._poll_settle()
    qtbot.wait(300)
    assert watch.parent.scans == 1
    watch._poll_settle()
    qtbot.waitUntil(lambda: watch.parent.scans == 2, timeout=3000)


@pytest.mark.parametrize(("ticked", "same_folder", "applied"), [(True, True, 1), (False, True, 0), (True, False, 0)])
def test_auto_apply_follows_its_checkbox(watch, qtbot, tmp_path, ticked, same_folder, applied):
    watch.settings_used["auto_apply"] = ticked
    watch.start([str(tmp_path)], 0)
    watch._trigger_scan(str(tmp_path))
    if not same_folder:
        watch.parent.source = str(tmp_path / "elsewhere")
    qtbot.wait(1300)
    assert watch.parent.applied == applied
    assert watch._applying_to == ""


def test_watch_mode_leaves_folders_with_their_own_rules_alone(watch, tmp_path):
    ruled, plain = tmp_path / "ruled", tmp_path / "plain"
    ruled.mkdir()
    plain.mkdir()
    covered = {str(ruled)}
    watch.parent._folder_rules_covers = lambda folder: folder in covered
    watch.start([str(ruled), str(plain)], 0)
    assert [Path(item).name for item in watch._watcher.directories()] == ["plain"]
    covered.add(str(plain))  # rules switched on later count too
    (plain / "new.pdf").write_text("x", encoding="utf-8")
    watch._on_dir_changed(str(plain))
    assert watch.jobs == []


# The other fixes that came with this ------------------------------------------

def test_classification_rule_conditions_can_be_edited(qtbot, monkeypatch):
    from unifile.dialogs import editors
    saved = []
    stored = [{"name": "Old", "enabled": True, "conditions": [{"field": "custom_field", "op": "eq", "value": "1"}],
               "action_category": "Documents", "logic": "all", "priority": 50}]
    monkeypatch.setattr(editors.RuleEngine, "load_rules", staticmethod(lambda: stored))
    monkeypatch.setattr(editors.RuleEngine, "save_rules", staticmethod(saved.append))
    dialog = editors.RuleEditorDialog([{"name": "Documents"}])
    qtbot.addWidget(dialog)
    dialog.lst_rules.setCurrentRow(0)
    dialog.lst_conditions.setCurrentRow(0)
    dialog.txt_cond_value.setText("2")
    dialog._add_condition()
    dialog.cmb_cond_field.setCurrentIndex(dialog.cmb_cond_field.findData("extension"))
    dialog.cmb_cond_op.setCurrentIndex(dialog.cmb_cond_op.findData("in_list"))
    dialog.txt_cond_value.setText("pdf, docx")
    dialog._close_and_save()
    assert saved[-1][0]["conditions"] == [
        {"field": "custom_field", "op": "eq", "value": "2"},
        {"field": "extension", "op": "in_list", "value": "pdf, docx"}]


def test_every_comparison_in_the_rule_editor_works_in_the_engine():
    import inspect

    from unifile.dialogs.editors import RuleEditorDialog
    from unifile.engine import RuleEngine
    code = inspect.getsource(RuleEngine)
    assert [op for op in RuleEditorDialog._OPS if f"'{op}'" not in code and f'"{op}"' not in code] == []


@pytest.mark.slow
def test_command_palette_reaches_every_workspace(app_window, monkeypatch):
    from unifile.dialogs.command_palette import build_commands
    opened = []
    monkeypatch.setattr(app_window, "_on_sidebar_nav", lambda op: opened.append(op))
    monkeypatch.setattr(app_window, "_open_cleanup_tab", lambda **options: opened.append(options["mode"]))
    commands = {item.label: item for item in build_commands(app_window)}
    for label in ("Open Tag Library", "Open Media Lookup", "Virtual Library", "Statistics", "Open Duplicates"):
        commands[label].callback()
    assert opened == [app_window.OP_TAGS, app_window.OP_MEDIA, app_window.OP_VLIB, app_window.OP_STATS, "duplicates"]
    assert {"Folder Rules", "Open Cleanup", "View Undo History"} <= set(commands)


@pytest.mark.skipif(os.name != "nt", reason="Startup shortcuts are a Windows feature")
def test_startup_shortcut_opens_the_tray(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert not shell_integration.install_startup()  # no Startup folder, nothing made up
    link = shell_integration._startup_lnk()
    link.parent.mkdir(parents=True)
    assert shell_integration.install_startup() and shell_integration.is_startup_installed()
    data = link.read_bytes()
    assert "--tray".encode("utf-16-le") in data and "run.py".encode("utf-16-le") in data
    assert "pythonw.exe".encode("utf-16-le") in data
    assert shell_integration.uninstall_startup() and not shell_integration.is_startup_installed()
