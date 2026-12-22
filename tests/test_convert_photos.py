"""Scans leave photos alone, and converting them is an action that can be undone."""
import hashlib
import json
import os

import pytest
from PIL import Image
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

    def emptied(path, size=None):
        if path.endswith("opaque.webp"):
            raise StepError("it isn't in the Recycle Bin any more.")
        real(path, size)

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
    names = [os.path.basename(path) for path in find_photos(str(photos))]
    assert names == ["IMG_1.heic", "broken.webp", "moving.webp", "opaque.webp", "see-through.webp", "web.webp", "b.webp"]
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
