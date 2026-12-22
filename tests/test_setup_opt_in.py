import sys

import pytest


def test_bootstrap_does_not_install_without_opt_in(monkeypatch):
    import unifile.bootstrap as bootstrap

    calls = []
    monkeypatch.delenv("UNIFILE_INSTALL_DEPS", raising=False)
    monkeypatch.setattr(bootstrap.importlib.util, "find_spec", lambda _name: None)
    monkeypatch.setattr(bootstrap.subprocess, "check_call", lambda *a, **k: calls.append((a, k)))

    bootstrap._bootstrap()

    assert calls == []


def test_bootstrap_installs_only_when_opted_in(monkeypatch):
    import unifile.bootstrap as bootstrap

    calls = []
    monkeypatch.setenv("UNIFILE_INSTALL_DEPS", "1")
    monkeypatch.setattr(
        bootstrap.importlib.util,
        "find_spec",
        lambda name: None if name == "PyQt6" else object(),
    )
    monkeypatch.setattr(bootstrap.subprocess, "check_call", lambda cmd, **_kwargs: calls.append(cmd) or 0)
    monkeypatch.setattr(bootstrap.importlib_metadata, "version", lambda _name: "99999999")

    bootstrap._bootstrap()

    assert calls == [[sys.executable, "-m", "pip", "install", "PyQt6>=6.5", "-q"]]


def test_scan_files_llm_worker_does_not_auto_pull_missing_model(monkeypatch, tmp_path):
    import unifile.workers as workers

    calls = []
    worker = workers.ScanFilesLLMWorker(str(tmp_path), str(tmp_path), categories=[])
    monkeypatch.setattr(workers, "_is_ollama_server_running", lambda _url: True)
    monkeypatch.setattr(workers, "_ollama_has_model", lambda _model, _url: False)
    monkeypatch.setattr(
        workers,
        "_ollama_pull_model_streaming",
        lambda *a, **k: calls.append((a, k)) or True,
    )

    ok = worker._ensure_ollama_ready({"url": "http://localhost:11434", "model": "missing:model"})

    assert ok is False
    assert calls == []


@pytest.mark.parametrize(("system", "wanted", "unwanted"), [
    ("win32", "winrt-Windows.Media.Ocr", "rapidocr"), ("linux", "rapidocr", "winrt-Windows.Media.Ocr")])
def test_bootstrap_installs_the_text_recognition_of_the_system(monkeypatch, tmp_path, system, wanted, unwanted):
    import unifile.bootstrap as bootstrap

    def find_spec(name):
        if "." in name:  # what Python does when the package around it is missing
            raise ModuleNotFoundError(name)

    calls = []
    monkeypatch.setenv("UNIFILE_INSTALL_DEPS", "1")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(bootstrap.sys, "platform", system)
    monkeypatch.setattr(bootstrap.importlib.util, "find_spec", find_spec)
    monkeypatch.setattr(bootstrap.subprocess, "check_call", lambda command, **_options: calls.append(command[4].partition(">")[0]))
    bootstrap._bootstrap()
    assert wanted in calls and unwanted not in calls and not {"easyocr", "pytesseract"} & set(calls)
