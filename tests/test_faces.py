"""Finding faces with the real YuNet file and keeping the saved people. The faces are drawn here, nothing is downloaded."""
import base64
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFilter
from PyQt6.QtWidgets import QAbstractItemView, QPushButton, QSlider

from unifile import photos, workers
from unifile.dialogs import settings as dialogs
from unifile.network import NetworkError

ROOT = Path(__file__).resolve().parents[1]
needs_opencv = pytest.mark.skipif(not photos.HAS_FACE_RECOGNITION, reason="needs OpenCV")
LIGHT, DARK = (224, 172, 140), (120, 80, 60)


def draw_face(picture, x, y, r, skin=LIGHT):
    draw = ImageDraw.Draw(picture)
    shade = tuple(int(value * 0.8) for value in skin)

    def oval(cx, cy, w, h, color):
        draw.ellipse([x + (cx - w) * r, y + (cy - h) * r, x + (cx + w) * r, y + (cy + h) * r], fill=color)

    oval(0, 1.75, 1.5, 0.7, (40, 60, 110))
    oval(0, 1.0, 0.38, 0.5, shade)
    oval(0, -0.25, 0.86, 1.0, (60, 40, 30))
    oval(0, 0.05, 0.76, 0.95, skin)
    draw.pieslice([x - 0.76 * r, y - r, x + 0.76 * r, y + 0.1 * r], 180, 360, fill=(60, 40, 30))
    oval(0, -0.12, 0.7, 0.5, skin)
    for side in (-0.33, 0.33):
        oval(side, -0.12, 0.14, 0.065, "white")
        oval(side, -0.12, 0.065, 0.065, (40, 25, 20))
        draw.line([x + (side - 0.17) * r, y - 0.3 * r, x + (side + 0.17) * r, y - 0.3 * r], fill=(60, 40, 30),
                  width=max(1, int(0.06 * r)))
        oval(side / 4, 0.24, 0.05, 0.035, shade)
    oval(0, 0.5, 0.26, 0.085, (170, 80, 80))


def picture_of(*faces, size=(640, 480)):
    picture = Image.new("RGB", size, (120, 135, 150))
    for x, y, r, skin in faces:
        draw_face(picture, x, y, r, skin)
    return picture.filter(ImageFilter.GaussianBlur(size[0] / 640))


def as_text(picture):
    data = io.BytesIO()
    picture.save(data, "JPEG")
    return base64.b64encode(data.getvalue()).decode("ascii")


class Reader:
    """Stands in for SFace, which isn't in the repository: tells the drawn people apart by their skin."""

    def alignCrop(self, img, face):
        return img[int(face[1] + face[3] / 2), int(face[0] + face[2] / 2)]

    def feature(self, pixel):
        import numpy
        return numpy.eye(2, 128, dtype="float32")[[int(pixel[2] > 170)]] * 7


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "face_db.json"
    monkeypatch.setattr(photos, "_FACE_DB_FILE", str(path))
    monkeypatch.setattr(photos, "_APP_DATA_DIR", str(tmp_path))
    return path


@pytest.fixture
def reader(store, monkeypatch):
    monkeypatch.setattr(photos, "sface_file", lambda: "here")
    monkeypatch.setattr(photos, "_face_reader", Reader)


@pytest.fixture
def old_store(store):
    """People saved by dlib: a picture with a face in it, and one without."""
    store.write_text(json.dumps({"tolerance": 0.6, "next_id": 3, "faces": {
        "face_0001": {"label": "Ann", "encodings": [[0.1] * 128] * 3, "sample_count": 3,
                      "thumbnail": as_text(picture_of((48, 40, 38, LIGHT), size=(96, 96)))},
        "face_0002": {"label": "Bob", "encodings": [[0.2] * 128], "sample_count": 1,
                      "thumbnail": as_text(Image.new("RGB", (96, 96), "gray"))},
    }}), "utf-8")
    return store


def people(db):
    return {face["label"]: (face["relearn"], face["matchable"], face["sample_count"]) for face in db.get_all_summaries()}


# ── Finding faces ─────────────────────────────────────────────────────────────

@needs_opencv
@pytest.mark.parametrize(("size", "faces"), [
    ((3200, 2400), [(800 * i + 400, 700 * j + 400, 40, LIGHT) for i in range(4) for j in range(3)]),
    ((3200, 2400), [(1600, 1100, 650, LIGHT)]),
    ((640, 480), [(160, 200, 60, LIGHT), (460, 200, 110, DARK)]),
    ((640, 480), []),
], ids=["group", "close-up", "two people", "nobody"])
def test_finds_each_face_once(tmp_path, size, faces):
    picture_of(*faces, size=size).save(tmp_path / "photo.png")
    assert photos._detect_faces_count_only(str(tmp_path / "photo.png")) == len(faces)


@needs_opencv
def test_a_photo_lying_on_its_side_is_turned_first(tmp_path):
    path = tmp_path / "Größe 写真.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6
    picture_of((320, 200, 100, LIGHT)).transpose(Image.Transpose.ROTATE_90).save(path, exif=exif.tobytes())
    with Image.open(path) as photo:
        img, (face,) = photos._find_faces(photo)
    assert img.shape == (480, 640, 3)
    assert abs(face[0] + face[2] / 2 - 320) < 20 and abs(face[1] + face[3] / 2 - 200) < 40


@needs_opencv
def test_threads_take_turns_with_the_detector():
    pictures = [picture_of(*[(170 * i + 80, 150, 60, LIGHT) for i in range(n)], size=(170 * n, 300 + 20 * n))
                for n in (1, 2, 3, 4)] * 6
    with ThreadPoolExecutor(8) as pool:
        counts = list(pool.map(lambda picture: len(photos._find_faces(picture)[1]), pictures))
    assert counts == [1, 2, 3, 4] * 6


@needs_opencv
def test_a_photo_that_cannot_be_read_says_so(tmp_path):
    (tmp_path / "broken.jpg").write_bytes(b"not a photo")
    result = photos._detect_faces_full(str(tmp_path / "broken.jpg"), None)
    assert result["face_count"] == -1 and "cannot identify image" in result["error"]
    assert photos._detect_faces_count_only(str(tmp_path / "broken.jpg")) == -1


def test_the_app_starts_without_opencv(tmp_path):
    code = ("import sys; sys.modules['cv2'] = None; from unifile import photos, workers; "
            "print(photos.HAS_FACE_RECOGNITION, photos._detect_faces_count_only(sys.argv[1]))")
    picture_of((320, 200, 100, LIGHT)).save(tmp_path / "photo.png")
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path / "photo.png")], cwd=ROOT, capture_output=True, text=True)
    assert done.stdout.split() == ["False", "-1"], done.stderr


# ── Naming people ─────────────────────────────────────────────────────────────

@needs_opencv
def test_a_scan_names_people_and_saves_them(tmp_path, reader, store, monkeypatch):
    folder = tmp_path / "photos"
    folder.mkdir()
    picture_of((320, 200, 100, LIGHT)).save(folder / "a.png")
    picture_of((160, 200, 60, LIGHT), (460, 200, 110, DARK)).save(folder / "b.png")
    monkeypatch.setattr(workers, "_ScanCache", lambda: photos_cache)
    photos_cache = _Nothing()
    monkeypatch.setattr(workers, "load_ollama_settings", lambda: {
        "url": "http://faces.test", "model": "text", "vision_enabled": False, "content_extraction": False,
        "content_max_chars": 200})
    monkeypatch.setattr(workers.ScanFilesLLMWorker, "_ensure_ollama_ready", lambda *_a: True)
    monkeypatch.setattr(workers, "ollama_test_connection", lambda *_a: (True, "ok", []))
    monkeypatch.setattr(workers, "load_photo_settings", lambda: {"enabled": True, "face_recognition_enabled": True})
    monkeypatch.setattr(workers, "_ollama_generate", lambda *_a, **_kw: json.dumps([
        {"category": "Pictures", "confidence": 90, "reason": "", "suggested_name": name} for name in "ab"]))
    worker = workers.ScanFilesLLMWorker(str(folder), "", [{"name": "Pictures", "extensions": ["png"]}],
                                        include_folders=False, include_files=True)
    found, log = [], []
    worker.result_ready.connect(found.append)
    worker.log.connect(log.append)
    worker.run()

    names = {Path(item["full_src"]).name: item["metadata"]["_photo_face_persons"] for item in found}
    assert names["a.png"] == [names["b.png"][0]] and len(set(names["b.png"])) == 2, log
    assert people(photos.FaceDB()) == {names["a.png"][0]: (False, True, 2), names["b.png"][1]: (False, True, 1)}


@needs_opencv
def test_people_from_the_old_model_are_read_again_once(old_store, reader):
    log = []
    before = json.loads(old_store.read_text("utf-8"))["faces"]
    assert people(photos.FaceDB()) == {"Ann": (True, False, 3), "Bob": (True, False, 1)}

    db = photos.open_face_db(log.append)

    assert people(db) == {"Ann": (False, True, 3), "Bob": (False, False, 1)}
    assert any("Bob" in line for line in log) and not any("Ann" in line for line in log)
    saved = json.loads(old_store.read_text("utf-8"))
    assert saved["model"] == photos._FACE_MODEL and saved["tolerance"] == photos._FACE_TOLERANCE
    assert [face["thumbnail"] for face in saved["faces"].values()] == [face["thumbnail"] for face in before.values()]
    assert db.add_or_update(photos._read_face(*_only_face(LIGHT))) == "Ann"
    assert db.add_or_update(photos._read_face(*_only_face(DARK))) == "Person_3"
    log.clear()
    photos.open_face_db(log.append)
    assert log == []


@needs_opencv
def test_the_name_goes_back_to_someone_who_had_to_be_learned_as_new(old_store, reader):
    db = photos.open_face_db(lambda _line: None)
    db.add_or_update(photos._read_face(*_only_face(DARK)), "new picture")
    db.rename("face_0003", "Bob")
    assert people(db) == {"Ann": (False, True, 3), "Bob": (False, True, 2)}


def test_a_name_never_removes_people_the_next_scan_will_learn_again(old_store):
    saved = json.loads(old_store.read_text("utf-8"))
    saved["faces"]["face_0003"] = {**saved["faces"]["face_0001"], "sample_count": 5}  # another Ann
    old_store.write_text(json.dumps(saved), "utf-8")
    db = photos.FaceDB()
    db.rename("face_0001", "Ann")  # OK without changing anything
    db.rename("face_0002", " Ann ")
    assert [(face["label"], face["sample_count"], face["relearn"]) for face in db.get_all_summaries()] == [
        ("Ann", 3, True), ("Ann", 1, True), ("Ann", 5, True)]


@needs_opencv
def test_two_people_with_the_same_name_stay_apart(store, reader):
    db = photos.FaceDB()
    for skin in (LIGHT, DARK):
        db.add_or_update(photos._read_face(*_only_face(skin)))
    db.rename("face_0001", "Sam")
    db.rename("face_0002", "Sam")
    assert db.face_count() == 2


@needs_opencv
@pytest.mark.skipif(not photos.sface_file(), reason="SFace is downloaded by make build or on first use")
def test_the_real_model_knows_a_face_again(store):
    db = photos.open_face_db(pytest.fail)
    first = photos._read_face(*_only_face(LIGHT))
    assert first.shape == (128,) and abs(float(first @ first) - 1) < 1e-5
    assert db.add_or_update(first) == "Person_1"
    img, (face,) = photos._find_faces(picture_of((250, 230, 60, LIGHT)))
    assert db.match(photos._read_face(img, face)) == "face_0001"


def _only_face(skin):
    img, (face,) = photos._find_faces(picture_of((320, 200, 100, skin)))
    return img, face


class _Nothing:
    """A scan cache that remembers nothing."""

    def __getattr__(self, _name):
        return lambda *_a, **_kw: None


# ── Getting SFace ─────────────────────────────────────────────────────────────

@pytest.fixture
def download(store, monkeypatch):
    """Answer the download with whatever the test puts into ``content``."""
    class Answer:
        content = b"model"

    monkeypatch.setattr(photos, "_MODELS_DIR", str(store.parent / "nothing here"))
    monkeypatch.setattr(photos, "request_bytes", lambda url, **_kw: Answer if url == photos._SFACE_URL else None)
    return Answer


def test_sface_is_downloaded_into_the_app_data_folder(download, store, monkeypatch):
    monkeypatch.setattr(photos, "_SFACE_SHA256", hashlib.sha256(b"model").hexdigest())
    assert photos.sface_file() == ""
    assert photos.download_sface() == photos.sface_file() == str(store.parent / "models" / photos._SFACE_NAME)
    assert Path(photos.sface_file()).read_bytes() == b"model"


def test_a_damaged_download_is_not_kept(download, store):
    with pytest.raises(NetworkError, match="damaged"):
        photos.download_sface()
    assert not (store.parent / "models").exists()


def test_a_model_that_got_damaged_on_the_disk_is_downloaded_again(download, store, monkeypatch, tmp_path):
    monkeypatch.setattr(photos, "_SFACE_SHA256", hashlib.sha256(b"model").hexdigest())
    monkeypatch.setattr(photos, "_MODELS_DIR", str(tmp_path / "beside the app"))
    kept = tmp_path / "models" / photos._SFACE_NAME
    for path in (kept, tmp_path / "beside the app" / photos._SFACE_NAME):
        path.parent.mkdir()
        path.write_bytes(b"m0del")
    assert photos.sface_file() == ""
    photos.open_face_db(lambda _line: None)
    assert photos.sface_file() == str(kept) and kept.read_bytes() == b"model"


def test_without_sface_faces_are_only_counted_and_people_stay_untouched(download, old_store):
    log, before = [], old_store.read_bytes()
    assert photos.open_face_db(log.append) is None
    assert "Downloading" in log[0] and "can't name people" in log[1]
    assert old_store.read_bytes() == before


# ── What people see ───────────────────────────────────────────────────────────

def test_the_photo_settings_announce_the_download(qtbot, monkeypatch):
    monkeypatch.setattr(dialogs, "HAS_FACE_RECOGNITION", True)
    for path, announced in (("", True), ("here", False)):
        monkeypatch.setattr(dialogs, "sface_file", lambda path=path: path)
        dialog = dialogs.PhotoSettingsDialog()
        qtbot.addWidget(dialog)
        assert ("downloads an 11 MB model" in dialog.chk_face.text()) is announced


def test_the_photo_settings_say_why_faces_are_unavailable(qtbot, monkeypatch):
    monkeypatch.setattr(dialogs, "HAS_FACE_RECOGNITION", False)
    dialog = dialogs.PhotoSettingsDialog()
    qtbot.addWidget(dialog)
    dialog.chk_enabled.setChecked(True)
    assert not dialog.chk_face.isEnabled() and "OpenCV" in dialog.chk_face.toolTip()


def test_the_face_library_says_who_cannot_be_recognized(qtbot, old_store, monkeypatch):
    monkeypatch.setattr(dialogs, "HAS_FACE_RECOGNITION", True)
    data = photos.load_face_db()
    del data["faces"]["face_0002"]["relearn"]
    old_store.write_text(json.dumps(data), "utf-8")
    dialog = dialogs.FaceManagerDialog()
    qtbot.addWidget(dialog)
    ann, bob = (dialog.lst_faces.item(row).text() for row in range(2))
    assert ann.startswith("Ann  (3 samples)") and "next photo scan" in ann
    assert bob.startswith("Bob  (1 samples)") and "Can't be recognized" in bob
    assert "same name" in dialog.lbl_face_summary.text()
    for control in (*dialog.findChildren(QPushButton), *dialog.findChildren(QSlider), *dialog.findChildren(QAbstractItemView)):
        assert control.accessibleName() and control.accessibleDescription()


def test_the_build_checks_for_the_models_the_app_opens():
    spec = importlib.util.spec_from_file_location("smoke_face_models", ROOT / "tools" / "smoke_pyinstaller_build.py")
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    assert smoke.FACE_MODELS == (Path(photos._YUNET_FILE).name, photos._SFACE_NAME)
