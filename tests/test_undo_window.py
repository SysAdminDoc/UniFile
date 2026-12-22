"""The Undo Timeline window: it stays open and says what it left alone."""
from unifile import cache
from unifile.dialogs.tools import UndoTimelineDialog
from unifile.journal import Journal


def test_the_window_stays_open_with_the_reasons(history, tmp_path, qtbot):
    with Journal("files", str(tmp_path)) as journal:
        for name in ("a.txt", "b.txt"):
            (tmp_path / name).write_text(name)
            journal.move(str(tmp_path / name), str(tmp_path / "out" / name))
    (tmp_path / "out" / "a.txt").write_text("edited since then")
    window = UndoTimelineDialog()
    qtbot.addWidget(window)
    window.show()
    window.lst_timeline.setCurrentRow(0)
    assert window.tree_ops.topLevelItemCount() == 2

    window.btn_undo.click()
    assert not window.btn_undo.isEnabled(), "one undo at a time"
    window.reject()
    assert window.isVisible(), "it can't be closed halfway"
    qtbot.waitUntil(lambda: window._worker is None, timeout=20_000)

    assert window.isVisible()
    assert [window.lst_problems.item(i).text() for i in range(window.lst_problems.count())] == [
        "a.txt: it was changed after the move, so it was left where it is."]
    assert window.lst_problems.isVisible()
    assert "1 file put back" in window.lbl_timeline_summary.text()
    assert "Partly undone" in window.lst_timeline.item(0).text()
    assert [operation["dst"] for operation in window.restored] == [str(tmp_path / "b.txt")]
    assert (tmp_path / "b.txt").exists()
    assert cache.load_operation_batches()[-1]["status"] == "partial"
    window.reject()
    assert not window.isVisible()


def test_the_search_for_unfinished_runs_never_holds_up_closing(qtbot, monkeypatch):
    import threading

    from PyQt6 import sip

    from unifile import journal, undo_mixin
    go, crashes, answers = threading.Event(), [], []
    monkeypatch.setattr(threading, "excepthook", crashes.append)
    monkeypatch.setattr(journal, "recover", lambda: go.wait(20) and ["run"])

    search = undo_mixin._Recovery()
    search.found.connect(answers.append)
    search.start()
    go.set()
    qtbot.waitUntil(lambda: answers == [["run"]])

    go.clear()
    search.start()
    [thread] = [item for item in threading.enumerate() if item.name == "unifile-recovery"]
    sip.delete(search)  # the window closed while a drive was slow to answer
    go.set()
    thread.join(20)
    assert not thread.is_alive() and crashes == []
