"""XMP sidecars that Organize writes next to each file it moves."""
import hashlib
import os
import xml.etree.ElementTree as ET

import pytest
from PIL import Image
from PyQt6.QtCore import QSettings

from unifile import cache
from unifile.dialogs import SidecarSettingsDialog
from unifile.fileops import StepError
from unifile.journal import Journal, recover
from unifile.models import FileItem
from unifile.workers import ApplyFilesWorker
from unifile.xmp_writer import (
    UnreadableSidecar,
    read_sidecar,
    read_sidecar_tags,
    sidecar_with,
    write_sidecar,
    write_sidecar_tags,
)

NAMES = {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "dc": "http://purl.org/dc/elements/1.1/",
         "xmp": "http://ns.adobe.com/xap/1.0/", "crs": "http://ns.adobe.com/camera-raw-settings/1.0/"}
LIGHTROOM = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"
 xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/" xmp:Rating="4" xmp:Label="Red"
 xmp:CreateDate="2024-05-01T10:00:00" crs:Exposure2012="+0.35">
<dc:subject><rdf:Bag><rdf:li>beach</rdf:li></rdf:Bag></dc:subject></rdf:Description></rdf:RDF></x:xmpmeta>
<?xpacket end="w"?>"""


def fields(content, name):
    """Return every value a sidecar holds for a field, whichever way it's written."""
    root = ET.fromstring(content.split(b"?>", 1)[1].rsplit(b"<?", 1)[0])
    prefix, local = name.split(":")
    tag = f"{{{NAMES[prefix]}}}{local}"
    found = [desc.get(tag) for desc in root.iter(f"{{{NAMES['rdf']}}}Description") if desc.get(tag) is not None]
    for element in root.iter(tag):
        found += [item.text for item in element.iter(f"{{{NAMES['rdf']}}}li")] or [element.text]
    return found


def photo(path, color="red"):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (32, 24), color).save(path)
    return path


def snapshot(root):
    """Every file under *root* with a fingerprint of its bytes and when it was written."""
    return {path.relative_to(root).as_posix(): (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
            for path in sorted(root.rglob("*")) if path.is_file()}


def item(src, dst, category="Photos", **metadata):
    made = FileItem()
    made.name = made.display_name = src.name
    made.full_src, made.full_dst, made.category, made.metadata = str(src), str(dst), category, metadata
    return made


def organize(*items, **options):
    lines, results = [], []
    worker = ApplyFilesWorker(list(enumerate(items)), sidecars=True, **options)
    worker.log.connect(lines.append)
    worker.finished.connect(lambda *result: results.append(result))
    worker.run()
    return results[0], lines


# What goes into a sidecar ----------------------------------------------------------

def test_what_lightroom_wrote_stays(tmp_path):
    (tmp_path / "a.jpg.xmp").write_text(LIGHTROOM, encoding="utf-8")
    content = sidecar_with(str(tmp_path / "a.jpg"), "Holidays", ["Ana"])
    assert sorted(fields(content, "dc:subject")) == ["Ana", "Holidays", "beach"]
    for name, value in (("xmp:Rating", "4"), ("xmp:Label", "Red"), ("xmp:CreateDate", "2024-05-01T10:00:00"),
                        ("crs:Exposure2012", "+0.35")):
        assert fields(content, name) == [value], "once, since Adobe's reader rejects a field that's there twice"
    assert content.startswith("<?xpacket begin='\ufeff'".encode())


def test_one_description_for_each_kind_of_field_is_read_too(tmp_path):
    (tmp_path / "a.jpg.xmp").write_text(
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/"><xmp:Rating>5</xmp:Rating>'
        '</rdf:Description><rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:subject>'
        '<rdf:Bag><rdf:li>sea</rdf:li></rdf:Bag></dc:subject></rdf:Description></rdf:RDF></x:xmpmeta>',
        encoding="utf-8")
    content = sidecar_with(str(tmp_path / "a.jpg"), "Photos")
    assert fields(content, "xmp:Rating") == ["5"] and sorted(fields(content, "dc:subject")) == ["Photos", "sea"]


def test_a_new_category_takes_the_place_of_the_old_one(tmp_path):
    path = str(tmp_path / "a.jpg")
    assert write_sidecar(path, "Photos") and write_sidecar_tags(path, ["Ana"])
    assert write_sidecar(path, "Holidays")
    assert read_sidecar(path)["category"] == "Holidays" and read_sidecar_tags(path) == ["Ana"]
    assert sorted(fields((tmp_path / "a.jpg.xmp").read_bytes(), "dc:subject")) == ["Ana", "Holidays"]


def test_no_date_is_made_up_for_the_photo(tmp_path):
    content = sidecar_with(str(tmp_path / "a.jpg"), "Photos")
    assert fields(content, "xmp:CreateDate") == fields(content, "xmp:ModifyDate") == []
    assert len(fields(content, "xmp:MetadataDate")) == 1


@pytest.mark.parametrize("text", ["<x:xmpmeta", "<html><body/></html>"])
def test_one_that_cant_be_read_isnt_replaced(tmp_path, text):
    path = tmp_path / "a.jpg"
    sidecar = tmp_path / "a.jpg.xmp"
    sidecar.write_text(text, encoding="utf-8")
    with pytest.raises(UnreadableSidecar):
        sidecar_with(str(path), "Photos")
    assert not write_sidecar(str(path), "Photos") and not write_sidecar_tags(str(path), ["Ana"])
    assert sidecar.read_text(encoding="utf-8") == text


# Organize --------------------------------------------------------------------------

def test_every_file_gets_one_and_undo_takes_them_back(tmp_path, history):
    home, out = tmp_path / "in", tmp_path / "out"
    images = [photo(home / name, color) for name, color in
              (("a.jpg", "red"), ("b.png", "blue"), ("c.webp", "green"), ("d.tif", "white"))]
    before = snapshot(home)

    (ok, err, ops), lines = organize(*(item(path, out / "Photos" / path.name) for path in images))

    after = snapshot(out / "Photos")
    assert (ok, err, len(ops)) == (4, 0, 4) and "  Sidecars written: 4" in lines
    assert {name: value for name, value in after.items() if not name.endswith(".xmp")} == before, "not a byte changed"
    assert sorted(after) == sorted([*before, *(f"{name}.xmp" for name in before)])
    for path in images:
        content = (out / "Photos" / f"{path.name}.xmp").read_bytes()
        assert read_sidecar(str(out / "Photos" / path.name))["category"] == "Photos"
        assert fields(content, "dc:subject") == ["Photos"]
    [batch] = cache.load_operation_batches()
    assert batch["count"] == cache.operation_log_count() == 4, "a sidecar isn't one more file that was organized"

    result = cache.replay_operation_log()
    assert (result["restored"], result["skipped"], result["errors"], result["problems"]) == (4, 0, 0, [])
    assert snapshot(home) == before and not out.exists()


def test_undoing_the_last_file_leaves_the_others_and_their_sidecars(tmp_path, history):
    images = [photo(tmp_path / "in" / f"{name}.png") for name in "abc"]
    organize(*(item(path, tmp_path / "out" / path.name) for path in images))
    assert cache.replay_operation_log(limit=1)["restored"] == 1
    assert sorted(snapshot(tmp_path / "out")) == ["a.png", "a.png.xmp", "b.png", "b.png.xmp"]
    assert sorted(snapshot(tmp_path / "in")) == ["c.png"]


def test_a_sidecar_that_was_there_goes_along_and_gets_its_old_contents_back(tmp_path, history):
    home, out = tmp_path / "in", tmp_path / "out"
    source = photo(home / "a.jpg")
    # The tag library writes its sidecars after the scan, so the scan doesn't know about this one.
    (home / "a.jpg.xmp").write_text(LIGHTROOM, encoding="utf-8")
    assert write_sidecar_tags(str(source), ["Library"])
    before = snapshot(home)

    organize(item(source, out / "Holidays" / "beach.jpg", "Holidays"))

    assert snapshot(home) == {} and sorted(snapshot(out)) == ["Holidays/beach.jpg", "Holidays/beach.jpg.xmp"]
    content = (out / "Holidays" / "beach.jpg.xmp").read_bytes()
    assert sorted(fields(content, "dc:subject")) == ["Holidays", "Library", "beach"]
    assert fields(content, "crs:Exposure2012") == ["+0.35"]
    result = cache.replay_operation_log()
    assert result["problems"] == [] and snapshot(home) == before


def test_a_raw_photo_and_its_jpeg_each_get_one_but_a_subtitle_doesnt(tmp_path, history):
    home, out = tmp_path / "in", tmp_path / "out"
    jpeg = photo(home / "DSC_1.JPG")
    raw = home / "DSC_1.ARW"
    raw.write_bytes(b"raw")
    alone = home / "lonely.srt"
    alone.write_bytes(b"1")
    organize(item(raw, out / "DSC_1.ARW", raw_family_paths=[str(raw), str(jpeg)]), item(alone, out / "lonely.srt"))
    assert sorted(snapshot(out)) == ["DSC_1.ARW", "DSC_1.ARW.xmp", "DSC_1.JPG", "DSC_1.JPG.xmp", "lonely.srt"]


def test_people_are_only_added_when_asked_and_named(tmp_path, history):
    people = {"_photo_face_persons": ["Ana", "Person_7"]}
    first, second = photo(tmp_path / "in" / "a.png"), photo(tmp_path / "in" / "b.png")
    organize(item(first, tmp_path / "out" / "a.png", **people))
    organize(item(second, tmp_path / "out" / "b.png", **people), people=True)
    assert read_sidecar_tags(str(tmp_path / "out" / "a.png")) == []
    assert read_sidecar_tags(str(tmp_path / "out" / "b.png")) == ["Ana"]


def test_a_damaged_sidecar_is_reported_and_the_file_still_goes(tmp_path, history):
    source = photo(tmp_path / "in" / "a.png")
    (tmp_path / "in" / "a.png.xmp").write_text("<broken", encoding="utf-8")
    (ok, err, _ops), lines = organize(item(source, tmp_path / "out" / "a.png"))
    assert (ok, err) == (1, 0) and "    ⚠ No sidecar for a.png: a.png.xmp is damaged" in lines
    assert (tmp_path / "out" / "a.png.xmp").read_text(encoding="utf-8") == "<broken"


def test_a_dry_run_writes_nothing(tmp_path, history):
    source = photo(tmp_path / "in" / "a.png")
    before = snapshot(tmp_path)
    _result, lines = organize(item(source, tmp_path / "out" / "a.png"), dry_run=True)
    assert "  Sidecars to write: 1" in lines and snapshot(tmp_path) == before


def test_one_somebody_changed_since_is_kept(tmp_path, history):
    source = photo(tmp_path / "in" / "a.png")
    organize(item(source, tmp_path / "out" / "a.png"))
    sidecar = tmp_path / "out" / "a.png.xmp"
    sidecar.write_text(LIGHTROOM, encoding="utf-8")
    result = cache.replay_operation_log()
    assert (result["restored"], result["errors"]) == (1, 1)
    assert result["problems"] == ["a.png.xmp: it was changed after UniFile wrote it, so it was left as it is."]
    assert sidecar.read_text(encoding="utf-8") == LIGHTROOM and source.exists()


def test_two_runs_can_be_undone_in_the_wrong_order(tmp_path, history):
    source = photo(tmp_path / "in" / "a.png")
    before = snapshot(tmp_path / "in")
    first, second = tmp_path / "one" / "a.png", tmp_path / "two" / "a.png"
    organize(item(source, first))
    organize(item(first, second, "Holidays"))
    runs = [batch["operation_batch_id"] for batch in cache.load_operation_batches()]
    result = cache.replay_operation_log(batch_ids=runs[:1])
    assert (result["restored"], result["skipped"], len(result["problems"])) == (0, 1, 1)
    assert cache.replay_operation_log(batch_ids=runs[1:])["problems"] == []
    assert read_sidecar(str(first))["category"] == "Photos"
    assert cache.replay_operation_log(batch_ids=runs[:1])["problems"] == []
    assert snapshot(tmp_path / "in") == before and snapshot(tmp_path / "one") == {}


# Writing and crashes ----------------------------------------------------------------

def crashed(journal):
    """End a run the way a power cut does: whatever was started stays that way in the history."""
    journal._conn.close()
    journal._lock.release(remove=True)
    journal._conn = None


@pytest.mark.parametrize("old", [None, b"before"])
@pytest.mark.parametrize("finished", [True, False])
def test_a_crash_while_writing(tmp_path, history, monkeypatch, old, finished):
    folder = tmp_path / "files"
    folder.mkdir()
    path = folder / "a.xmp"
    if old:
        path.write_bytes(old)
    before = snapshot(folder)
    real = {name: getattr(os, name) for name in ("replace", "rename", "link")}

    class PowerCut(BaseException):
        pass

    def cut(name):
        def step(source, target, **options):
            if os.path.basename(target) != "a.xmp":
                return real[name](source, target, **options)
            if finished:
                real[name](source, target, **options)
            raise PowerCut
        return step

    journal = Journal("files")
    with monkeypatch.context() as patch:
        for name in real:
            patch.setattr(os, name, cut(name))
        with pytest.raises(PowerCut):
            journal.write(str(path), b"after")
    crashed(journal)
    recover()
    if finished:
        assert path.read_bytes() == b"after" and cache.replay_operation_log()["problems"] == []
    assert snapshot(folder) == before, "and no unfinished copy is left"


def test_what_it_wont_write_over(tmp_path, history):
    folder, target = tmp_path / "folder.xmp", tmp_path / "big.xmp"
    folder.mkdir()
    target.write_bytes(b"x" * (4 * 1024 * 1024 + 1))
    with Journal("files") as journal:
        for path in (folder, target):
            with pytest.raises(StepError):
                journal.write(str(path), b"new")
        with pytest.raises(StepError, match="isn't there"):
            journal.write(str(tmp_path / "gone" / "a.xmp"), b"new")
    assert folder.is_dir() and target.stat().st_size > 4 * 1024 * 1024 and cache.load_operation_batches() == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["big.xmp", "folder.xmp", "history"]


def test_a_write_protected_one_is_updated_and_stays_protected(tmp_path, history):
    path = tmp_path / "a.xmp"
    path.write_bytes(b"before")
    path.chmod(0o444)
    with Journal("files") as journal:
        journal.write(str(path), b"after")
    assert path.read_bytes() == b"after" and not os.access(path, os.W_OK)
    assert cache.replay_operation_log()["problems"] == [] and path.read_bytes() == b"before"
    path.chmod(0o644)


# Settings ---------------------------------------------------------------------------

def test_the_window_shows_and_saves_the_choice(tmp_path, qtbot):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    dialog = SidecarSettingsDialog(settings=settings)
    qtbot.addWidget(dialog)
    assert not dialog.chk_auto.isChecked() and not dialog.chk_people.isEnabled()
    dialog.chk_auto.click()
    dialog.chk_people.click()
    dialog._save_settings()
    settings.sync()
    again = SidecarSettingsDialog(settings=QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    qtbot.addWidget(again)
    assert again.chk_auto.isChecked() and again.chk_people.isChecked() and again.chk_people.isEnabled()


@pytest.mark.parametrize("on", [True, False])
def test_the_main_window_passes_it_on(tmp_path, history, qtbot, monkeypatch, on):
    from unifile import apply_mixin
    from unifile.main_window import UniFile

    window = UniFile()
    qtbot.addWidget(window)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("auto_embed", on)
    monkeypatch.setattr(window, "settings", settings)
    monkeypatch.setattr(window, "_disk_space_guard", lambda *_args, **_options: True)
    monkeypatch.setattr(window, "_start_apply_worker", lambda worker: worker.run())
    monkeypatch.setattr(apply_mixin, "append_csv_log", lambda _ops: None)
    source = photo(tmp_path / "in" / "a.png")
    window.file_items = [item(source, tmp_path / "out" / "a.png")]
    window.file_items[0].selected, window.file_items[0].status = True, "Pending"
    window._apply_files(dry_run=False)
    assert (tmp_path / "out" / "a.png").exists() and (tmp_path / "out" / "a.png.xmp").exists() is on
