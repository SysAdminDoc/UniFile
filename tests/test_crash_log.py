"""Crashes leave a trace in the local log, and the next start says so."""
import os
import subprocess
import sys
import textwrap
import threading
import time
import zipfile

import pytest

from unifile import crash_log, diagnostics

CRASHES = {
    "in a native library": ("faulthandler._sigsegv()", ["def_name_marker", "Extension modules"]),
    "inside Qt": ("""
        # Stop here, or Qt's own abort hands the process to Windows error reporting.
        dump = faulthandler.dump_traceback
        faulthandler.dump_traceback = lambda file: (dump(file), file.flush(), os._exit(3))
        qFatal("QThread: Destroyed while thread is still running")""",
                  ["QThread: Destroyed while thread is still running", "def_name_marker"]),
}


@pytest.fixture(autouse=True)
def own_hooks():
    """Put the hooks back, since start() replaces them for the whole process."""
    before = sys.excepthook, threading.excepthook
    yield
    crash_log.stop()
    sys.excepthook, threading.excepthook = before


def child(folder, body):
    script = textwrap.dedent("""
        import faulthandler, os, sys
        from PyQt6.QtCore import qFatal
        from PyQt6.QtWidgets import QApplication
        from unifile import crash_log
        crash_log.start(sys.argv[1])
        app = QApplication([])
        crash_log.watch_qt()

        def def_name_marker():
        """) + textwrap.indent(textwrap.dedent(body).strip(), "    ") + "\n\ndef_name_marker()\n"
    return subprocess.Popen([sys.executable, "-c", script, str(folder)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


@pytest.mark.parametrize("where", CRASHES)
def test_a_crash_leaves_its_stack_for_the_next_start(tmp_path, where):
    body, expected = CRASHES[where]
    process = child(tmp_path, body)
    process.communicate(timeout=60)
    assert process.returncode != 0

    crashed = crash_log.start(str(tmp_path))

    assert crashed is not None and abs(crashed.timestamp() - time.time()) < 60
    log = (tmp_path / "crash.log").read_text(encoding="utf-8")
    assert "Closed by a crash" in log
    assert all(text in log for text in expected), log
    crash_log.stop()
    assert crash_log.start(str(tmp_path)) is None  # said once


def test_a_normal_exit_leaves_nothing(tmp_path):
    process = child(tmp_path, "crash_log.stop()")
    process.communicate(timeout=60)
    assert process.returncode == 0
    assert list(tmp_path.iterdir()) == []


def test_a_second_window_leaves_the_first_ones_trace_alone(tmp_path):
    process = child(tmp_path, """
        crash_log._trace.write("still running"); crash_log._trace.flush()
        print("ready", flush=True)
        input()
        faulthandler._sigsegv()""")
    try:
        assert process.stdout.readline().strip() == "ready"
        assert crash_log.start(str(tmp_path)) is None
        crash_log.stop()
        process.communicate("go\n", timeout=60)
        assert crash_log.start(str(tmp_path)) is not None
    finally:
        process.kill()
        process.communicate()


def test_a_closed_run_without_a_crash_is_not_reported(tmp_path):
    (tmp_path / "crash-1.trace").write_text("")  # Windows shut down while it was open
    assert crash_log.start(str(tmp_path)) is None
    assert not (tmp_path / "crash-1.trace").exists()


@pytest.mark.parametrize("crashed", [False, True])
def test_only_the_end_of_a_long_trace_is_read(tmp_path, crashed):
    handled = 'Windows fatal exception: code 0xc0000002\n\nCurrent thread 0x1 (most recent call first):\n' + (
        '  File "reader.py", line 1 in read\n' * 8) + '\n'
    end = "Windows fatal exception: access violation\n\nthe crash\n" if crashed else ""
    (tmp_path / "crash-1.trace").write_text(handled * 400 + end, encoding="utf-8")
    assert (crash_log.start(str(tmp_path)) is not None) == crashed
    if crashed:
        log = (tmp_path / "crash.log").read_text(encoding="utf-8")
        assert "the crash" in log and "reader.py" not in log


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_errors_windows_handled_are_not_reported(tmp_path):
    body = '''
        from unifile.win_properties import read_shell_properties
        photo = os.path.join(sys.argv[1], "broken.jpg")
        with open(photo, "wb") as file:
            file.write(b"\\xff\\xd8\\xff\\xe1\\xff\\xff" + bytes(40))
        read_shell_properties(photo)
        crash_log._trace.flush()
        print(os.path.getsize(crash_log._trace.name), flush=True)
        '''
    process = child(tmp_path, body + "os._exit(0)")  # Windows shuts down
    noted, _ = process.communicate(timeout=60)
    assert int(noted) > 0
    assert crash_log.start(str(tmp_path)) is None
    assert not (tmp_path / "crash.log").exists()
    crash_log.stop()

    child(tmp_path, body + "faulthandler._sigsegv()").communicate(timeout=60)
    assert crash_log.start(str(tmp_path)) is not None
    log = (tmp_path / "crash.log").read_text(encoding="utf-8")
    assert "Segmentation fault" in log and "0xc0000002" not in log


def test_errors_in_any_thread_are_logged_and_shown_in_the_window_thread(tmp_path, qapp, monkeypatch):
    from unifile.plain_text import QMessageBox

    shown = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: shown.append((threading.current_thread(), args[2])))
    monkeypatch.setattr(sys, "__excepthook__", lambda *args: None)
    crash_log.start(str(tmp_path))
    crash_log.watch_qt()

    thread = threading.Thread(target=lambda: [][1])
    thread.start()
    thread.join()
    assert shown == []  # not from the worker's own thread
    qapp.processEvents()

    assert [where for where, _ in shown] == [threading.main_thread()]
    assert "IndexError" in shown[0][1]
    assert "Unhandled IndexError" in (tmp_path / "crash.log").read_text(encoding="utf-8")


def test_the_window_says_so_after_a_crash(tmp_path):
    class Window:
        def _log(self, text):
            self.logged = text

        def _show_scan_toast(self, text, duration_ms):
            self.toast = text

    window = Window()
    (tmp_path / "crash-1.trace").write_text("Windows fatal exception: access violation")
    os.utime(tmp_path / "crash-1.trace", (time.mktime((2026, 12, 2, 19, 5, 0, 0, 0, -1)),) * 2)
    crash_log.tell(window, crash_log.start(str(tmp_path)))

    assert "closed unexpectedly on Dec 2 at 7:05 PM" in window.toast
    assert str(tmp_path) in window.logged


def test_the_support_zip_has_the_trace_without_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics, "_APP_DATA_DIR", str(tmp_path))
    (tmp_path / "crash-1.trace").write_text(
        'Windows fatal exception: access violation\n\nCurrent thread 0x1 (most recent call first):\n'
        '  File "C:\\Users\\Alice\\UniFile\\unifile\\photos.py", line 12 in read_photo\n')
    crash_log.start(str(tmp_path))

    with zipfile.ZipFile(diagnostics.export_diagnostics_zip(str(tmp_path / "support.zip"))) as support:
        text = support.read("logs/crash.log").decode("utf-8")
    assert "access violation" in text and "line 12 in read_photo" in text
    assert "Alice" not in text


@pytest.mark.parametrize("cut", range(1, 40))
def test_a_log_cut_in_the_middle_of_a_path_still_hides_it(tmp_path, monkeypatch, cut):
    monkeypatch.setattr(diagnostics, "_APP_DATA_DIR", str(tmp_path))
    line = 'File "C:\\Users\\Alice\\Documents\\taxes.pdf", line 1 in scan\n'
    (tmp_path / "crash.log").write_text(line * 2, encoding="utf-8", newline="\n")

    output = diagnostics.export_diagnostics_zip(str(tmp_path / "support.zip"), max_log_bytes=2 * len(line) - cut)
    with zipfile.ZipFile(output) as support:
        text = support.read("logs/crash.log").decode("utf-8")
    assert "line 1 in scan" in text
    assert "Alice" not in text and "taxes" not in text
