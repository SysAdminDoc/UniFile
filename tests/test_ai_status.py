"""The main window says whether Ollama is on, checked against a real local server."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unifile import ai_status_mixin, config, workers

MODEL = "qwen2.5:7b"


class Ollama:
    """Answers `/api/tags` and `/api/pull` the way Ollama does, and can be stopped and started on one port."""

    def __init__(self):
        self.models = [MODEL]
        self.pulls = []  # the model names asked for
        self.pull_error = ""
        self.go_on = threading.Event()  # a download waits here, half done
        self.silent = False  # whether it says nothing while it waits
        self.port = 0
        self.server = None

    def start(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"models": [{"name": name} for name in owner.models]}).encode()
                self.send_response(200 if self.path == "/api/tags" else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                name = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["name"]
                owner.pulls.append(name)
                self.send_response(200)
                self.end_headers()

                def say(**line):
                    self.wfile.write(json.dumps(line).encode() + b"\n")

                try:
                    say(status="pulling manifest")
                    if owner.pull_error:
                        return say(error=owner.pull_error)
                    while not owner.go_on.wait(30 if owner.silent else 0.02):
                        say(status="pulling 1a2b", completed=512, total=1024)
                    owner.models.append(name)
                    say(status="success")
                except OSError:
                    pass  # the download was stopped

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.go_on.set()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"


@pytest.fixture
def ollama(monkeypatch):
    monkeypatch.setattr("unifile.ollama._STATE_TIMEOUT", 20)  # a busy PC answers late
    server = Ollama().start()
    yield server
    server.stop()


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.setattr(workers, "_find_ollama_binary", lambda: "ollama")
    monkeypatch.setattr(workers, "_get_ai_backend", lambda: "ollama")


def look(ollama, model=MODEL):
    return workers.OllamaCheckWorker(ollama.url, model).look()


def test_a_running_server_with_the_model_is_ready_without_a_local_ollama(ollama, monkeypatch):
    monkeypatch.setattr(workers, "_find_ollama_binary", lambda: "")
    state, badge, tip = look(ollama)
    assert (state, badge) == ("ready", "AI ready")
    assert MODEL in tip


def test_a_model_name_is_read_the_way_ollama_reads_it(ollama):
    ollama.models = ["qwen2.5:7b", "llama3:latest", "hf.co/someone/Model:latest"]
    assert look(ollama, "qwen2.5")[0] == "no_model"  # Ollama looks for qwen2.5:latest and answers 404
    assert look(ollama, "Qwen2.5:7B")[0] == "ready"
    assert look(ollama, "llama3")[0] == "ready"
    assert look(ollama, "hf.co/someone/model")[0] == "ready"


def test_a_missing_model_says_how_to_get_it(ollama, installed):
    ollama.models = ["llama3.2:3b"]
    state, badge, tip = look(ollama)
    assert (state, badge) == ("no_model", "AI model missing")
    assert f"ollama pull {MODEL}" in tip


def test_a_stopped_server_reads_ai_off_and_says_how_to_start_it(ollama, installed, monkeypatch):
    ollama.stop()
    state, badge, tip = look(ollama)
    assert (state, badge) == ("off", "AI off")
    assert "ollama serve" in tip
    monkeypatch.setattr(workers, "_find_ollama_binary", lambda: "")
    assert "ollama.com" in look(ollama)[2]


def test_a_stopped_server_elsewhere_names_its_address(installed, monkeypatch):
    monkeypatch.setattr(workers, "ollama_state", lambda _url, _model: "off")
    tip = workers.OllamaCheckWorker("http://nas.local:11434", MODEL).look()[2]
    assert "http://nas.local:11434" in tip
    assert "ollama serve" not in tip


@pytest.mark.usefixtures("installed")
def test_an_address_that_makes_no_sense_reads_ai_off():
    state, _badge, tip = workers.OllamaCheckWorker("http://[::1:11434", MODEL).look()
    assert state == "off" and "http://[::1:11434" in tip


def test_a_server_elsewhere_is_reached_the_way_every_other_request_is(monkeypatch):
    from unifile import ollama

    monkeypatch.setattr(ollama.socket, "create_connection", lambda *_a, **_k: pytest.fail("went past the proxy"))
    monkeypatch.setattr(ollama, "request_json", lambda *_a, **_k: {"models": [{"name": MODEL}]})
    assert ollama.ollama_state("http://gpu-box.example:11434", MODEL) == "ready"


def test_another_ai_provider_is_mentioned_when_ollama_is_off(ollama, installed, monkeypatch):
    ollama.stop()
    monkeypatch.setattr(workers, "_get_ai_backend", lambda: "providers")
    state, badge, tip = look(ollama)
    assert (state, badge) == ("off", "Ollama off")
    assert "other AI provider" in tip


def test_an_answer_that_is_not_ollama_counts_as_off(ollama, installed, monkeypatch):
    monkeypatch.setattr("unifile.ollama.request_json", lambda *_a, **_k: ["something else"])
    assert look(ollama)[0] == "off"


@pytest.fixture
def window(qtbot, ollama, installed, monkeypatch):
    from unifile.main_window import UniFile
    chosen = {"url": ollama.url, "model": MODEL}
    monkeypatch.setattr(ai_status_mixin, "load_ollama_settings", lambda: chosen)
    win = UniFile()
    win.chosen = chosen
    qtbot.addWidget(win)
    yield win
    win._exiting = True
    win.close()


def badge(win):
    return win.lbl_workspace_ai.text()


@pytest.mark.slow
def test_the_badge_follows_ollama_within_one_check(window, ollama, qtbot):
    window.show()
    qtbot.waitUntil(lambda: badge(window) == "AI ready", timeout=8000)
    assert window._ollama_ready
    ollama.stop()
    window._ai_timer.timeout.emit()
    qtbot.waitUntil(lambda: badge(window) == "AI off", timeout=8000)
    assert not window._ollama_ready
    assert "ollama serve" in window.lbl_workspace_ai.toolTip()
    assert window.lbl_llm_status.text() == "AI off"
    assert "AI off" in window.lbl_ollama.text()
    assert "AI off" in window.lbl_workspace_meta.text()
    ollama.start()
    window._ai_timer.timeout.emit()
    qtbot.waitUntil(lambda: badge(window) == "AI ready", timeout=8000)


@pytest.mark.slow
def test_the_same_answer_twice_is_logged_once(window, qtbot, monkeypatch):
    window.show()
    qtbot.waitUntil(lambda: badge(window) == "AI ready", timeout=8000)
    lines = []
    monkeypatch.setattr(window, "_log", lines.append)
    qtbot.waitUntil(lambda: not window._ai_worker.isRunning(), timeout=8000)
    with qtbot.waitSignal(_next_check(window), timeout=8000):
        pass
    assert lines == []


def _next_check(win):
    win._check_ai()
    return win._ai_worker.checked


@pytest.mark.slow
def test_a_hidden_window_does_not_keep_asking(window, qtbot):
    qtbot.waitUntil(lambda: badge(window) == "AI ready", timeout=8000)
    before = window._ai_worker
    window._ai_timer.timeout.emit()
    assert window._ai_worker is before


@pytest.mark.slow
def test_settings_changed_during_a_check_are_checked_too(window, qtbot):
    qtbot.waitUntil(lambda: badge(window) == "AI ready", timeout=8000)
    qtbot.waitUntil(lambda: not window._ai_worker.isRunning(), timeout=8000)
    window._check_ai()
    window.chosen["model"] = "llama3.2:3b"
    window._check_ai()
    qtbot.waitUntil(lambda: badge(window) == "AI model missing", timeout=8000)


@pytest.mark.slow
@pytest.mark.parametrize("saved, told", [
    ({"enabled": True, "vision_model": "llava"}, True),
    ({"enabled": False}, False),
])
def test_people_who_used_nexa_are_told_once(window, qtbot, tmp_path, monkeypatch, saved, told):
    monkeypatch.setattr(config, "_APP_DATA_DIR", str(tmp_path))
    settings = tmp_path / "nexa_settings.json"
    settings.write_text(json.dumps(saved), encoding="utf-8")
    lines = []
    monkeypatch.setattr(window, "_log", lines.append)
    window._leave_nexa()
    assert any("Ollama" in line for line in lines) is told
    assert ("Ollama" in window.lbl_toast.text()) is told
    assert not settings.exists()
    lines.clear()
    window._leave_nexa()
    assert lines == []
