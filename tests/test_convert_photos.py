"""Scans leave photos alone, and converting them is an action that can be undone."""
import ctypes
import hashlib
import json
import os
import stat

import pytest
from PIL import Image, ImageOps
from PyQt6.QtCore import Qt

from unifile import cache, fileops
from unifile import convert_photos as module
from unifile.convert_photos import convert_photo, find_photos
from unifile.dialogs.convert_photos import ConvertPhotosDialog
from unifile.fileops import StepError
from unifile.journal import Journal

heif = pytest.importorskip("pillow_heif")
real_bin = pytest.mark.skipif(os.name != "nt", reason="needs the Windows Recycle Bin")


def exif(orientation=1):
    data = Image.Exif()
    data[0x0112] = orientation
    data[0x0132] = "2025:01:02 03:04:05"
    return data.tobytes()


@pytest.fixture
def photos(history, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "is_protected", lambda _path: False)
    folder = tmp_path / "photos"
    folder.mkdir()
    picture = Image.new("RGB", (60, 40), "red")
    picture.save(folder / "IMG_1.heic", exif=exif(6))
    picture.save(folder / "IMG_1.jpg", exif=exif())
    picture.save(folder / "web.webp", exif=exif(), icc_profile=b"profile")
    picture.convert("RGBA").save(folder / "opaque.webp")
    Image.new("RGBA", (20, 20), (255, 0, 0, 90)).save(folder / "see-through.webp")
    picture.save(folder / "moving.webp", save_all=True, append_images=[Image.new("RGB", (60, 40), "blue")])
    (folder / "broken.webp").write_bytes(b"RIFF not really")
    for path in folder.iterdir():
        os.utime(path, (1_700_000_000, 1_700_000_000))
    return folder


def hashes(folder):
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.rglob("*") if path.is_file()}


def test_a_scan_changes_no_image(photos, monkeypatch):
    from unifile import ollama
    from unifile.workers import ScanFilesWorker
    settings = photos.parent / "ollama_settings.json"
    settings.write_text(json.dumps({"convert_heic_to_jpg": True, "convert_webp_to_jpg": True}))
    monkeypatch.setattr(ollama, "_OLLAMA_SETTINGS_FILE", str(settings))
    before = hashes(photos)

    worker = ScanFilesWorker(
        src_dir=str(photos), dst_dir=str(photos.parent / "out"),
        categories=[{"name": "Images", "extensions": ["heic", "webp", "jpg"]}],
        scan_depth=0, check_hashes=False, include_folders=False, include_files=True)
    results = []
    worker.result_ready.connect(results.append)
    worker.run()

    assert len(results) == len(before)
    assert hashes(photos) == before
    assert not {"convert_heic_to_jpg", "convert_webp_to_jpg"} & set(ollama.load_ollama_settings())


@real_bin
def test_converting_keeps_both_names_and_details_and_undo_brings_the_original_back(photos):
    before = hashes(photos)
    with Journal("convert-photos", str(photos)) as journal:
        made = convert_photo(journal, str(photos / "IMG_1.heic"))
        web = convert_photo(journal, str(photos / "web.webp"))
        convert_photo(journal, str(photos / "opaque.webp"))

    assert os.path.basename(made) == "IMG_1 (2).jpg", "the JPG that was there keeps its name"
    assert hashes(photos)["IMG_1.jpg"] == before["IMG_1.jpg"]
    assert not (photos / "IMG_1.heic").exists() and not (photos / "web.webp").exists()
    with Image.open(made) as picture:
        assert picture.size == (40, 60), "it's upright without the rotation mark"
        assert (picture.getexif()[0x0112], picture.getexif()[0x0132]) == (1, "2025:01:02 03:04:05")
    with Image.open(web) as picture:
        assert picture.info["icc_profile"] == b"profile"
    assert os.path.getmtime(made) == 1_700_000_000

    result = cache.replay_operation_log()
    assert (result["restored"], result["problems"]) == (3, [])
    assert hashes(photos) == before


@pytest.mark.parametrize("name, reason", [
    ("see-through.webp", "transparent"), ("moving.webp", "animated"), ("broken.webp", "couldn't be read")])
def test_pictures_a_jpg_would_spoil_are_left_alone(photos, name, reason):
    before = hashes(photos)
    with Journal("convert-photos") as journal, pytest.raises(StepError, match=reason):
        convert_photo(journal, str(photos / name))
    assert hashes(photos) == before
    assert cache.load_operation_batches() == []


def test_a_drive_without_a_recycle_bin_keeps_the_original_and_no_jpg(photos, monkeypatch):
    def refuse(_path):
        raise StepError("This drive has no Recycle Bin, so the file was left in place.")
    monkeypatch.setattr(fileops, "recycle", refuse)
    before = hashes(photos)
    with Journal("convert-photos") as journal, pytest.raises(StepError, match="no Recycle Bin"):
        convert_photo(journal, str(photos / "web.webp"))
    assert hashes(photos) == before


@real_bin
def test_undo_keeps_an_edited_jpg_and_the_jpg_whose_original_is_gone(photos, monkeypatch):
    with Journal("convert-photos") as journal:
        made = convert_photo(journal, str(photos / "web.webp"))
        lone = convert_photo(journal, str(photos / "opaque.webp"))
    content = open(made, "rb").read()
    with open(made, "ab") as file:
        file.write(b"edited")
    real = fileops.restore_recycled

    def emptied(path, *which):
        if path.endswith("opaque.webp"):
            raise StepError("it isn't in the Recycle Bin any more.")
        real(path, *which)

    monkeypatch.setattr(fileops, "restore_recycled", emptied)
    result = cache.replay_operation_log()
    assert result["restored"] == 0
    assert result["problems"] == ["opaque.webp: it isn't in the Recycle Bin any more.",
                                  "web.webp: web.jpg was changed after it was made, so it was kept."]
    assert os.path.exists(made) and os.path.exists(lone)

    monkeypatch.setattr(fileops, "restore_recycled", real)
    with open(made, "wb") as file:
        file.write(content)
    os.utime(made, (1_700_000_000, 1_700_000_000))
    assert cache.replay_operation_log()["restored"] == 2, "nothing of this is left in the real Recycle Bin"


@pytest.mark.parametrize("name", ["turned.webp", "turned.heic"])
def test_the_camera_details_survive(photos, monkeypatch, name):
    monkeypatch.setattr(fileops, "recycle", os.remove)
    details = Image.Exif()
    details[0x0110] = "Pixel 9"
    details[0x0112] = 6
    Image.new("RGB", (60, 40), "red").save(photos / name, exif=details.tobytes())
    with Journal("convert-photos") as journal:
        made = convert_photo(journal, str(photos / name))
    with Image.open(made) as picture:
        assert picture.getexif()[0x0110] == "Pixel 9"
        upright = ImageOps.exif_transpose(picture)
        assert upright.size == (40, 60)


def test_one_picture_that_is_too_big_does_not_stop_the_others(photos, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    before = hashes(photos)
    with Journal("convert-photos") as journal, pytest.raises(StepError, match="too big"):
        convert_photo(journal, str(photos / "web.webp"))
    assert hashes(photos) == before


def test_a_half_made_jpg_from_a_run_that_was_cut_off_is_cleared(photos, monkeypatch):
    monkeypatch.setattr(fileops, "recycle", os.remove)
    left = photos / os.path.basename(fileops.temp_name("x"))
    left.write_bytes(b"half")
    with Journal("convert-photos") as journal:
        convert_photo(journal, str(photos / "web.webp"))
    assert not left.exists()


@pytest.mark.skipif(os.name != "nt", reason="only Windows can set a creation date")
def test_the_jpg_keeps_the_creation_date(photos, monkeypatch):
    monkeypatch.setattr(fileops, "recycle", os.remove)
    made_long_ago = photos / "old.jpg"
    (photos / "IMG_1.jpg").rename(made_long_ago)
    fileops.copy_creation_date(os.environ["SYSTEMROOT"], str(photos / "web.webp"))
    wanted = os.stat(photos / "web.webp").st_ctime
    assert wanted == pytest.approx(os.stat(os.environ["SYSTEMROOT"]).st_ctime)
    with Journal("convert-photos") as journal:
        made = convert_photo(journal, str(photos / "web.webp"))
    assert os.stat(made).st_ctime == pytest.approx(wanted)


@real_bin
def test_undoing_a_conversion_works_with_a_read_only_jpg_and_after_a_cut_off_undo(photos, monkeypatch):
    before = hashes(photos)
    with Journal("convert-photos") as journal:
        locked = convert_photo(journal, str(photos / "web.webp"))
        convert_photo(journal, str(photos / "opaque.webp"))
    os.chmod(locked, stat.S_IREAD)
    real = fileops.delete_file

    def cut_off(path):
        raise StepError("cut off")

    monkeypatch.setattr(fileops, "delete_file", cut_off)
    assert cache.replay_operation_log()["restored"] == 0
    assert (photos / "web.webp").exists(), "the original is back but its JPG is still there"
    monkeypatch.setattr(fileops, "delete_file", real)
    result = cache.replay_operation_log()
    assert (result["restored"], result["problems"]) == (2, [])
    assert hashes(photos) == before


@real_bin
def test_undo_brings_back_the_file_that_run_recycled(photos):
    path, runs = photos / "setup.txt", []
    for text, date in (("one", 1_600_000_000), ("two", 1_650_000_000), ("own", 1_700_000_000)):
        path.write_text(text)
        os.utime(path, (date, date))
        if text == "own":
            fileops.recycle(str(path))  # deleted by hand
            continue
        with Journal("duplicates") as journal:
            journal.recycle(str(path))
        runs.append(journal.batch_id)
    for run, text in zip(runs, ("one", "two"), strict=True):
        assert cache.replay_operation_log(batch_ids=[run])["problems"] == []
        assert path.read_text() == text
        path.unlink()
    fileops.restore_recycled(str(path))
    assert path.read_text() == "own"


@real_bin
def test_a_file_recycled_under_its_short_name_comes_back(photos):
    path = photos / "a photo with a long name.txt"
    path.write_text("text")
    short = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), short, 1024)
    if "~" not in os.path.basename(short.value):
        pytest.skip("this drive makes no short names")
    with Journal("duplicates") as journal:
        journal.recycle(short.value)
    assert cache.replay_operation_log()["problems"] == []
    assert path.read_text() == "text"


@real_bin
def test_the_newest_of_two_files_recycled_from_one_place_comes_back(tmp_path):
    path = tmp_path / "a.txt"
    for text in ("old", "new"):
        path.write_text(text)
        fileops.recycle(str(path))
    for text in ("new", "old"):
        fileops.restore_recycled(str(path), 3)
        assert path.read_text() == text
        path.unlink()
    with pytest.raises(StepError, match="any more"):
        fileops.restore_recycled(str(path), 3)


def test_the_search_stays_out_of_links_and_protected_folders(photos, monkeypatch):
    (photos / "deep").mkdir()
    Image.new("RGB", (4, 4)).save(photos / "deep" / "b.webp")
    (photos / "system").mkdir()
    Image.new("RGB", (4, 4)).save(photos / "system" / "c.webp")
    monkeypatch.setattr(module, "is_protected", lambda path: path.endswith("system"))
    names = sorted(os.path.basename(path) for path in find_photos(str(photos)))
    assert names == ["IMG_1.heic", "b.webp", "broken.webp", "moving.webp", "opaque.webp", "see-through.webp", "web.webp"]
    assert "b.webp" not in [os.path.basename(path) for path in find_photos(str(photos), deep=False)]


@real_bin
def test_the_window_converts_the_ticked_photos_and_explains_the_rest(photos, qtbot):
    before = hashes(photos)
    window = ConvertPhotosDialog(str(photos))
    qtbot.addWidget(window)
    window.show()
    window.btn_find.click()
    qtbot.waitUntil(lambda: window._worker is None and bool(window._rows), timeout=20_000)
    rows = {os.path.basename(path): row for path, row in window._rows.items()}
    assert window.btn_convert.text() == "Convert 6 photos"
    rows["web.webp"].setCheckState(0, Qt.CheckState.Unchecked)
    assert window.btn_convert.text() == "Convert 5 photos"
    window.btn_convert.click()
    qtbot.waitUntil(lambda: window._worker is None, timeout=20_000)
    assert window.lbl_status.text() == "2 photos converted, 3 left as they are."
    assert rows["IMG_1.heic"].text(2) == "IMG_1 (2).jpg"
    assert "animated" in rows["moving.webp"].text(2)
    assert (photos / "web.webp").exists()
    assert window.changed
    cache.replay_operation_log()
    assert hashes(photos) == before
