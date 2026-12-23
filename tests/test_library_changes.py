"""Changes to the tag library: all of one or none of it, and the next one works."""
import os
from itertools import pairwise
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QFileDialog, QMessageBox
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from unifile import crash_log
from unifile.dialogs.tag_library import TagLibraryPanel
from unifile.tagging.library import LibraryError, PathTaken, TagLibrary


@pytest.fixture
def library(tmp_path):
    library = TagLibrary(str(tmp_path))
    assert library.open()
    yield library
    library.close()


@pytest.fixture
def tags(library):
    """Tags by name, made when they're first asked for."""
    class Tags(dict):
        def __missing__(self, name):
            self[name] = library.add_tag(name).id
            return self[name]
    return Tags()


def entry(library, name, *tag_ids, **values):
    file = Path(library.library_dir) / name
    file.write_text(name)
    entry_id = library.add_entry(str(file)).id
    library.add_tags_to_entry(entry_id, list(tag_ids))
    for key, value in values.items():
        library.set_entry_field(entry_id, key, value)
    return entry_id


def tag_names(library, entry_id):
    return library.get_entry(entry_id).tag_names


def refuse(monkeypatch, library, reason="database is locked"):
    """The database takes everything until the very end, then says no once."""
    commit = library._session.commit

    def failing():
        library._session.flush()
        monkeypatch.setattr(library._session, "commit", commit)
        raise OperationalError("COMMIT", {}, Exception(reason))
    monkeypatch.setattr(library._session, "commit", failing)


# Merging -------------------------------------------------------------------

def test_a_merge_moves_everything_and_keeps_the_old_name(library, tags):
    library.add_alias(tags["kitty"], "Pussycat")
    library.add_alias(tags["kitty"], "CAT")  # the target is called that already
    library.add_alias(tags["cat"], "feline")
    library.add_tag_implication(tags["kitty"], tags["animal"])
    library.add_tag_implication(tags["siamese"], tags["kitty"])
    library.add_tag_sibling(tags["kitty"], tags["pet"])
    library.add_parent_tag(tags["kitten"], tags["kitty"])
    only, both = entry(library, "a.jpg"), entry(library, "b.jpg")
    # Tagged before there were any rules, so nothing else comes along.
    for entry_id, given in ((only, ["kitty"]), (both, ["kitty", "cat"])):
        library._session.execute(text("DELETE FROM tag_entries WHERE entry_id = :id"), {"id": entry_id})
        for name in given:
            library._session.execute(text("INSERT INTO tag_entries (tag_id, entry_id) VALUES (:tag, :entry)"),
                                     {"tag": tags[name], "entry": entry_id})
    library._session.commit()

    assert library.merge_tags(tags["kitty"], tags["cat"])

    cat = library.get_tag(tags["cat"])
    assert sorted(cat.alias_strings) == ["Pussycat", "feline", "kitty"]
    assert library.get_direct_tag_implication_ids(cat.id) == {tags["animal"]}
    assert library.get_tags_implying(cat.id) == {tags["siamese"]}
    assert library.get_tag_sibling_ids(cat.id) == {tags["pet"]} and library.get_tag_sibling_ids(tags["pet"]) == {cat.id}
    assert library.get_descendant_tag_ids(cat.id) == {tags["kitten"]}
    assert tag_names(library, only) == tag_names(library, both) == ["cat"]
    assert library.get_tag_by_name("kitty") is None
    assert not library._session.execute(text("PRAGMA foreign_key_check")).all()


def test_a_merge_makes_no_circles(library, tags):
    # kitty > cat > animal and animal > organism > kitty can't both be there afterwards.
    library.add_tag_implication(tags["kitty"], tags["cat"])
    library.add_tag_implication(tags["cat"], tags["mammal"])
    library.add_tag_implication(tags["odd"], tags["kitty"])
    library.add_tag_implication(tags["mammal"], tags["being"])
    library.add_tag_sibling(tags["kitty"], tags["cat"])
    assert library.merge_tags(tags["being"], tags["cat"])
    assert library.get_direct_tag_implication_ids(tags["cat"]) == {tags["mammal"]}
    assert library.get_direct_tag_implication_ids(tags["mammal"]) == set()
    assert library.merge_tags(tags["kitty"], tags["cat"])
    assert library.get_tags_implying(tags["cat"]) == {tags["odd"]}
    assert library.get_tag_sibling_ids(tags["cat"]) == set()


@pytest.mark.parametrize("between", [(), ("pet",)])
def test_a_tag_above_the_target_takes_the_old_place_in_the_tree(library, tags, between):
    chain = ["nature", "animal", *between, "cat"]
    for parent, child in pairwise(chain):
        library.add_parent_tag(tags[child], tags[parent])
    library.add_parent_tag(tags["dog"], tags["animal"])
    assert library.merge_tags(tags["animal"], tags["cat"])
    assert library.get_tag(tags[chain[2]]).parent_ids == [tags["nature"]]
    assert library.get_ancestor_tag_ids(tags["cat"]) == {tags[name] for name in ("nature", *between)}
    assert library.get_tag(tags["dog"]).parent_ids == [tags["cat"]]


def test_merging_a_tag_with_itself_or_with_nothing_changes_nothing(library, tags):
    photo = entry(library, "a.jpg", tags["cat"])
    assert not library.merge_tags(tags["cat"], tags["cat"])
    assert not library.merge_tags(tags["cat"], 987654)
    assert tag_names(library, photo) == ["cat"]


# Names ---------------------------------------------------------------------

@pytest.mark.parametrize("name, other", [("Été", "ÉTÉ"), ("Ärger", "ärger"), ("Москва", "москва"), ("Cat", "cAT")])
def test_a_tag_is_found_in_every_script_and_case(library, name, other):
    tag = library.add_tag(name)
    assert library.add_tag(name).id == library.add_tag(other).id == tag.id
    assert library.get_tag_by_name(other).id == tag.id
    assert library.add_field_schema(name, "text") and not library.add_field_schema(other, "text")


def test_a_tag_cant_take_the_name_of_another(library, tags):
    tags["cat"], tags["dog"]
    with pytest.raises(LibraryError, match="already a tag called dog"):
        library.update_tag(tags["cat"], name="Dog", color_slug="red")
    assert library.get_tag(tags["cat"]).color_slug is None
    assert library.update_tag(tags["cat"], name="CAT")
    assert library.get_tag_by_name("dog").id == tags["dog"]


def test_two_tags_with_one_name_from_before_dont_stop_the_library(library, tags):
    tags["cat"], tags["dog"]
    library._session.execute(text("UPDATE tags SET name = 'dog' WHERE id = :id"), {"id": tags["cat"]})
    library._session.commit()
    assert library.add_tag("Dog").id == tags["cat"]
    assert library.merge_tags(tags["cat"], tags["dog"])
    assert library.get_tag_by_name("dog").id == tags["dog"] and library.get_tag(tags["dog"]).alias_strings == []


# Deleting ------------------------------------------------------------------

def test_a_tag_goes_after_its_parents_and_aliases_were_shown(library, tags):
    library.add_parent_tag(tags["cat"], tags["animal"])
    library.add_alias(tags["cat"], "kitty")
    shown = library.get_tag(tags["cat"])
    assert shown.parent_ids and shown.alias_strings
    assert library.delete_tag(tags["cat"])
    assert library.add_tag("next") and library.get_tag(tags["animal"])


def test_an_entry_goes_with_everything_about_it(library, tags):
    photo = entry(library, "a.jpg", tags["cat"], notes="mine", date="2026-01-02")
    group = library.create_entry_group("Trip")
    library.add_entries_to_group(group.id, [photo])
    shown = library.get_entry(photo)
    assert shown.tags and shown.groups and shown.text_fields and shown.datetime_fields
    assert library.remove_entry(photo)
    for table in ("entries", "tag_entries", "entry_group_members", "text_fields", "datetime_fields"):
        assert not library._session.execute(text(f"SELECT * FROM {table}")).all()


# Relinking -----------------------------------------------------------------

def test_relinking_to_a_known_file_names_its_entry_and_changes_nothing(library, tags):
    lost, found = entry(library, "old.jpg", tags["cat"]), entry(library, "new.jpg")
    path = library.get_entry(found).path
    with pytest.raises(PathTaken, match="already has an entry") as taken:
        library.relink_entry(lost, str(path))
    assert taken.value.entry_id == found
    assert library.get_entry(lost).filename == "old.jpg"
    assert library.relink_entry(found, str(path))  # its own path isn't taken
    assert library.add_tag("next")


def test_joining_two_entries_loses_nothing(library, tags):
    lost = entry(library, "old.jpg", tags["cat"], tags["best"], notes="from the lost one", title="Old", date="2020-01-01")
    found = entry(library, "new.jpg", tags["cat"], tags["new"], title="New")
    trip, home = (library.create_entry_group(name).id for name in ("Trip", "Home"))
    library.add_entries_to_group(trip, [lost, found])
    library.add_entries_to_group(home, [lost])
    library.set_entry_rating(lost, 4)
    library.set_entry_source_url(lost, "https://example.com/a")
    library.set_entry_inbox(lost, False)
    first_seen = library.get_entry(lost).date_added

    assert library.join_entries(lost, found)

    joined = library.get_entry(found)
    assert tag_names(library, found) == ["best", "cat", "new"]
    assert {group.id for group in joined.groups} == {trip, home}
    assert library.get_entry_fields(found) == {"notes": "from the lost one", "title": "New", "date": "2020-01-01"}
    assert (joined.rating, joined.source_url, joined.is_inbox) == (4, "https://example.com/a", False)
    assert joined.date_added == first_seen and joined.filename == "new.jpg"
    assert library.get_entry(lost) is None and library.get_entry_count() == 1
    assert not library.join_entries(found, found)


def test_joining_keeps_what_the_file_already_has(library):
    lost, found = entry(library, "old.jpg"), entry(library, "new.jpg")
    library.set_entry_rating(lost, 5)
    library.set_entry_rating(found, 2)
    library.set_entry_source_url(found, "https://example.com/new")
    library.set_entry_source_url(lost, "https://example.com/old")
    assert library.join_entries(lost, found)
    assert library.get_entry(found).rating == 2
    assert library.get_entry(found).source_url == "https://example.com/new"


# Failing -------------------------------------------------------------------

CHANGES = {
    "add_tag": lambda library, tag, other, item: library.add_tag("brand new", parent_id=tag),
    "update_tag": lambda library, tag, other, item: library.update_tag(tag, name="renamed"),
    "delete_tag": lambda library, tag, other, item: library.delete_tag(tag),
    "add_alias": lambda library, tag, other, item: library.add_alias(tag, "alias"),
    "add_parent_tag": lambda library, tag, other, item: library.add_parent_tag(tag, other),
    "add_tag_implication": lambda library, tag, other, item: library.add_tag_implication(tag, other),
    "add_tag_sibling": lambda library, tag, other, item: library.add_tag_sibling(tag, other),
    "merge_tags": lambda library, tag, other, item: library.merge_tags(tag, other),
    "add_entry": lambda library, tag, other, item: library.add_entry(os.path.join(library.library_dir, "new.txt")),
    "add_entries_bulk": lambda library, tag, other, item: library.add_entries_bulk(["C:/x/one.txt", "C:/x/two.txt"]),
    "remove_entry": lambda library, tag, other, item: library.remove_entry(item),
    "add_tags_to_entry": lambda library, tag, other, item: library.add_tags_to_entry(item, [other]),
    "remove_tags_from_entry": lambda library, tag, other, item: library.remove_tags_from_entry(item, [tag]),
    "set_entry_field": lambda library, tag, other, item: library.set_entry_field(item, "notes", "changed"),
    "clear_entry_field": lambda library, tag, other, item: library.clear_entry_field(item, "notes"),
    "set_entry_rating": lambda library, tag, other, item: library.set_entry_rating(item, 5),
    "set_entry_inbox": lambda library, tag, other, item: library.set_entry_inbox(item, False),
    "set_entry_source_url": lambda library, tag, other, item: library.set_entry_source_url(item, "https://x"),
    "relink_entry": lambda library, tag, other, item: library.relink_entry(item, "C:/x/moved.txt"),
    "create_entry_group": lambda library, tag, other, item: library.create_entry_group("Trip"),
    "add_root": lambda library, tag, other, item: library.add_root(os.path.join(library.library_dir, "more")),
    "add_field_schema": lambda library, tag, other, item: library.add_field_schema("Place", "text"),
}


def everything(library):
    tables = library._session.execute(text(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE '%_fts%' AND name NOT LIKE 'sqlite_%'"
    )).scalars().all()
    return {table: sorted(map(repr, library._session.execute(text(f'SELECT * FROM "{table}"')).all())) for table in tables}


@pytest.mark.parametrize("name", CHANGES)
def test_a_change_that_fails_leaves_nothing_and_the_next_one_works(library, tags, monkeypatch, name):
    tag, other = tags["cat"], tags["dog"]
    item = entry(library, "a.txt", tag, notes="mine")
    before = everything(library)
    refuse(monkeypatch, library)
    with pytest.raises(LibraryError, match="Another program is using the tag library") as failed:
        CHANGES[name](library, tag, other, item)
    assert failed.value.for_user
    assert everything(library) == before
    library._session.expire_all()
    assert CHANGES[name](library, tag, other, item)
    assert everything(library) != before


def test_a_change_stopped_by_something_else_is_taken_back_too(library, tags, monkeypatch):
    photo = entry(library, "a.jpg", tags["cat"])

    def stop(*_args):
        raise ZeroDivisionError
    with monkeypatch.context() as patch:
        patch.setattr(library, "get_ancestor_tag_ids", stop)
        library.add_parent_tag(tags["kitten"], tags["cat"])
        with pytest.raises(ZeroDivisionError):
            library.merge_tags(tags["cat"], tags["dog"])
    library.add_tag("next")  # would have saved the half that was done
    assert tag_names(library, photo) == ["cat"]


@pytest.mark.parametrize("text_from_sqlite, told", [
    ("database is locked", "Another program"), ("database or disk is full", "disk with the tag library is full"),
    ("attempt to write a readonly database", "read-only"), ("database disk image is malformed", "damaged"),
    ("something new", "something new")])
def test_the_reason_is_in_plain_words(library, monkeypatch, text_from_sqlite, told):
    refuse(monkeypatch, library, text_from_sqlite)
    with pytest.raises(LibraryError, match=told):
        library.add_tag("cat")


# In the window -------------------------------------------------------------

@pytest.fixture
def panel(qtbot, tmp_path):
    panel = TagLibraryPanel()
    qtbot.addWidget(panel)
    assert panel.open_library(str(tmp_path))
    yield panel
    panel.close_library()


@pytest.mark.parametrize("join", [True, False])
def test_the_window_offers_to_join_the_two(panel, monkeypatch, join):
    library = panel._lib
    lost, found = entry(library, "old.jpg", library.add_tag("cat").id), entry(library, "new.jpg")
    path = str(library.get_entry(found).path)
    os.remove(library.get_entry(lost).path)
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (path, ""))
    monkeypatch.setattr("unifile.plain_text.QMessageBox.question", lambda _parent, title, text, *_buttons: (
        asked.append(text), QMessageBox.StandardButton.Yes if join else QMessageBox.StandardButton.No)[1])
    assert panel.relink(lost) is join
    assert len(asked) == 1 and "new.jpg is already in the library" in asked[0]
    assert tag_names(library, found) == (["cat"] if join else [])
    assert (library.get_entry(lost) is None) is join


def test_a_file_that_isnt_known_is_relinked_without_a_question(panel, monkeypatch, tmp_path):
    lost = entry(panel._lib, "old.jpg")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(tmp_path / "moved.jpg"), ""))
    assert panel.relink(lost)
    assert panel._lib.get_entry(lost).filename == "moved.jpg"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: ("", ""))
    assert not panel.relink(lost)


def test_a_refused_change_is_shown_and_isnt_a_crash(qtbot, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr("unifile.plain_text.QMessageBox.warning", lambda _parent, title, text: shown.append(text))
    monkeypatch.setattr("unifile.plain_text.QMessageBox.critical", lambda _parent, title, text: shown.append("crash"))
    monkeypatch.setattr(crash_log, "record", lambda *_args: shown.append("logged as a crash"))
    monkeypatch.setattr(crash_log, "_error_box", None)
    try:
        crash_log.watch_qt()
        error = LibraryError("The disk with the tag library is full.")
        crash_log._on_error(LibraryError, error, None)
        qtbot.waitUntil(lambda: bool(shown))
    finally:
        crash_log.stop()
    assert shown == ["The disk with the tag library is full."]
