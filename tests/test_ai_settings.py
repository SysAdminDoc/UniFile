"""The AI settings and the model manager, against a local stand-in for Ollama."""
import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QApplication, QPushButton

from tests.test_ai_status import MODEL, Ollama
from unifile import ollama as ollama_module
from unifile import photos, workers
from unifile.dialogs import common, settings
from unifile.dialogs.settings import ModelManagerDialog, OllamaSettingsDialog

OWN = {"model": "qwen3.5:9b", "temperature": 0.7, "num_predict": 768, "batch_size": 3, "think": True}


@pytest.fixture
def ollama(monkeypatch):
    monkeypatch.setattr(ollama_module, "_STATE_TIMEOUT", 20)  # a busy PC answers late
    server = Ollama().start()
    yield server
    server.stop()
    for job in common._jobs:
        job.wait(5_000)


@pytest.fixture
def saved(ollama, tmp_path, monkeypatch):
    """AI settings that live in a scratch file. Returns a function that reads them back."""
    monkeypatch.setattr(ollama_module, "_ollama_settings_path", lambda _root=None: str(tmp_path / "ollama.json"))
    monkeypatch.setattr(ollama_module, "_OLLAMA_SETTINGS_FILE", str(tmp_path / "ollama.json"))
    monkeypatch.setattr(workers, "_find_ollama_binary", lambda: "ollama")
    monkeypatch.setattr(workers, "_get_ai_backend", lambda: "ollama")
    ollama_module.save_ollama_settings({**ollama_module.load_ollama_settings(), **OWN, "url": ollama.url})
    return ollama_module.load_ollama_settings


def open_settings(qtbot):
    dialog = OllamaSettingsDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog.lbl_status.text().startswith("Checking"), timeout=20_000)
    return dialog


def test_opening_and_saving_keeps_your_own_values(qtbot, saved):
    before = saved()
    dialog = open_settings(qtbot)
    assert dialog.lst_models.currentItem().text().startswith("Qwen3.5 9B")
    dialog._save()
    assert saved() == before


def test_values_the_controls_cannot_show_are_kept_until_you_change_them(qtbot, saved):
    odd = {"temperature": 0.25, "num_predict": 100, "batch_size": 40, "vision_max_pixels": 5000, "content_max_chars": 9000}
    ollama_module.save_ollama_settings({**saved(), **odd})
    before = saved()
    dialog = open_settings(qtbot)
    dialog._save()
    assert saved() == before
    dialog = open_settings(qtbot)
    dialog.spn_batch.setValue(5)
    dialog._save()
    assert saved() == {**before, "batch_size": 5}


def test_the_photo_window_keeps_what_it_cannot_show(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "_PHOTO_SETTINGS_FILE", str(tmp_path / "photo.json"))
    monkeypatch.setattr(settings, "HAS_REVERSE_GEOCODER", False)
    photos.save_photo_settings({**photos.load_photo_settings(), "geocoding_enabled": True, "blur_threshold": 4.5})
    before = photos.load_photo_settings()
    dialog = settings.PhotoSettingsDialog()
    qtbot.addWidget(dialog)
    dialog.chk_scene.setChecked(not before["scene_tagging_enabled"])
    dialog._save_and_close()
    assert photos.load_photo_settings() == {**before, "scene_tagging_enabled": not before["scene_tagging_enabled"]}


def test_picking_a_preset_fills_in_its_settings(qtbot, saved):
    dialog = open_settings(qtbot)
    row = next(row for row in range(dialog.lst_models.count()) if "Qwen3.5 4B" in dialog.lst_models.item(row).text())
    dialog.lst_models.setCurrentRow(row)
    dialog._save()
    entry = ollama_module._MODEL_CATALOG_MAP["qwen3.5:4b"]
    now = saved()
    assert {key: now[key] for key in ("num_predict", "batch_size", "temperature")} == {
        key: entry[key] for key in ("num_predict", "batch_size", "temperature")}
    assert now["model"] == "qwen3.5:4b"


def test_clicking_the_marked_preset_fills_in_its_settings(qtbot, saved):
    dialog = open_settings(qtbot)
    entry = ollama_module._MODEL_CATALOG_MAP["qwen3.5:9b"]
    assert dialog.spn_tokens.value() != entry["num_predict"]
    row = dialog.lst_models.visualItemRect(dialog.lst_models.currentItem())
    qtbot.mouseClick(dialog.lst_models.viewport(), Qt.MouseButton.LeftButton, pos=row.center())
    dialog._save()
    now = saved()
    assert now["model"] == "qwen3.5:9b"
    assert {key: now[key] for key in ("num_predict", "batch_size", "temperature")} == {
        key: entry[key] for key in ("num_predict", "batch_size", "temperature")}


@pytest.mark.parametrize("typed,used", [
    ("localhost:11434/", "http://localhost:11434"),
    (" https://nas.local/ollama/ ", "https://nas.local/ollama"),
    ("", "http://localhost:11434"),
])
def test_an_address_without_a_scheme_or_with_a_slash_works(typed, used):
    assert ollama_module._normalize_ollama_url(typed) == used


def test_the_window_stays_usable_while_the_server_doesnt_answer(qtbot, saved, monkeypatch):
    answer = threading.Event()
    monkeypatch.setattr(workers, "ollama_state", lambda _url, _model: "off" if answer.wait(20) else "late")
    dialog = OllamaSettingsDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.wait(50)
    assert dialog.lbl_status.text().startswith("Checking")
    answer.set()
    qtbot.waitUntil(lambda: "isn't running" in dialog.lbl_status.text(), timeout=20_000)
    assert dialog.btn_get.isVisible() and not dialog.btn_pull.isVisible()


def test_a_missing_model_is_downloaded_from_the_server_in_the_box(qtbot, saved, ollama):
    other = Ollama().start()
    other.models = []
    try:
        dialog = open_settings(qtbot)
        dialog.txt_url.setText(other.url.removeprefix("http://"))
        dialog.txt_url.editingFinished.emit()
        qtbot.waitUntil(lambda: dialog.btn_pull.isVisible() and "doesn't have qwen3.5:9b" in dialog.lbl_status.text(), timeout=20_000)
        dialog.btn_pull.click()
        qtbot.waitUntil(lambda: "512 B of 1.0 KB" in dialog.lbl_status.text(), timeout=20_000)
        other.go_on.set()
        qtbot.waitUntil(lambda: "is on and has qwen3.5:9b" in dialog.lbl_status.text(), timeout=20_000)
        assert (other.pulls, ollama.pulls) == (["qwen3.5:9b"], [])
        assert not dialog.btn_pull.isVisible()
    finally:
        other.stop()


def test_a_download_goes_on_after_the_window_closes_and_can_be_stopped_later(qtbot, saved, ollama):
    dialog = open_settings(qtbot)
    dialog.btn_pull.click()
    qtbot.waitUntil(lambda: ollama.pulls == ["qwen3.5:9b"], timeout=20_000)
    dialog.close()
    dialog.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    del dialog
    assert common.running_job(workers.ModelPullWorker) is not None

    manager = ModelManagerDialog(url=ollama.url)
    qtbot.addWidget(manager)
    manager.show()
    assert manager.progress_frame.isVisible() and "qwen3.5:9b" in manager.lbl_pull_name.text()
    again = open_settings(qtbot)
    assert again.btn_pull.text() == "Stop download"
    manager._start_download("llama3.2:3b")
    manager.btn_stop.click()
    qtbot.waitUntil(lambda: "was stopped" in manager.lbl_pull_status.text(), timeout=20_000)
    qtbot.waitUntil(lambda: "was stopped" in again.lbl_status.text(), timeout=20_000)
    assert ollama.pulls == ["qwen3.5:9b"] and ollama.models == [MODEL]
    assert again.btn_pull.text() == "Download model"


def test_a_download_from_a_server_that_went_silent_stops_at_once(qtbot, saved, ollama):
    ollama.silent = True
    dialog = open_settings(qtbot)
    dialog.btn_pull.click()
    qtbot.waitUntil(lambda: ollama.pulls == ["qwen3.5:9b"], timeout=20_000)
    dialog.btn_pull.click()
    qtbot.waitUntil(lambda: "was stopped" in dialog.lbl_status.text(), timeout=3_000)
    qtbot.waitUntil(lambda: common.running_job(workers.ModelPullWorker) is None, timeout=3_000)


def test_the_settings_follow_a_download_started_in_the_model_manager(qtbot, saved, ollama, monkeypatch):
    def use_manager(manager):
        qtbot.addWidget(manager)
        manager._start_download("llama3.2:3b")
        return 0

    monkeypatch.setattr(ModelManagerDialog, "exec", use_manager)
    dialog = open_settings(qtbot)
    dialog._open_model_manager()
    assert dialog.btn_pull.text() == "Stop download"
    assert "Downloading llama3.2:3b" in dialog.lbl_status.text()
    dialog.btn_pull.click()
    qtbot.waitUntil(lambda: "llama3.2:3b was stopped" in dialog.lbl_status.text(), timeout=20_000)


def test_a_late_answer_doesnt_hide_how_a_download_ended(qtbot, saved, ollama):
    dialog = open_settings(qtbot)
    dialog.btn_pull.click()
    qtbot.waitUntil(lambda: ollama.pulls == ["qwen3.5:9b"], timeout=20_000)
    dialog.btn_pull.click()
    qtbot.waitUntil(lambda: "was stopped" in dialog.lbl_status.text(), timeout=20_000)
    dialog._look_worker.found.emit("no_model", "", [MODEL])
    assert "was stopped" in dialog.lbl_status.text()
    dialog.cmb_model.setCurrentText(MODEL)
    dialog.cmb_model.textActivated.emit(MODEL)
    qtbot.waitUntil(lambda: f"has {MODEL}" in dialog.lbl_status.text(), timeout=20_000)


def test_a_failed_download_says_why(qtbot, saved, ollama):
    ollama.pull_error = "file does not exist"
    dialog = open_settings(qtbot)
    dialog.btn_pull.click()
    qtbot.waitUntil(lambda: "failed. file does not exist" in dialog.lbl_status.text(), timeout=20_000)


def test_a_download_that_breaks_off_isnt_a_success(saved, ollama, monkeypatch):
    class Cut:
        lines = [b'{"status": "pulling", "completed": 1, "total": 9}\n']

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read(self, _size):
            line = self.lines[0]
            self.lines[0] = line[1:]
            return line[:1]

    monkeypatch.setattr(ollama_module, "stream_request", lambda *_args, **_kw: Cut())
    assert ollama_module._ollama_pull_model_streaming("x", ollama.url) is False


def test_refreshing_the_model_manager_quickly_is_safe(qtbot, saved, ollama):
    manager = ModelManagerDialog(url=ollama.url)
    qtbot.addWidget(manager)
    for _ in range(8):
        manager._load_models()
    qtbot.waitUntil(lambda: manager.lbl_server.text() == "Connected", timeout=20_000)
    names = [button.accessibleName() for button in manager.tree.findChildren(QPushButton)]
    assert "Download qwen3.5:9b" in names and f"Delete {MODEL}" in names
