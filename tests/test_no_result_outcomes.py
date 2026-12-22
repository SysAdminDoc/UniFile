"""Tests for explanatory no-result outcomes in duplicate and cleanup dialogs."""
import pytest


def test_dup_worker_tracks_scan_stats():
    """_DupScanWorker counts what it compared, what was too small and what it left alone."""
    from unifile.dialogs.duplicates import _DupScanWorker
    w = _DupScanWorker("/fake", {"depth": 1, "min_size": 1})
    assert w.total_scanned == 0
    assert w.too_small == 0
    assert not w.skipped.counts


def test_cleanup_panel_tab_labels():
    """CleanupPanel has descriptive labels for each scan tab."""
    from unifile.dialogs.cleanup import CleanupPanel
    labels = CleanupPanel._TAB_LABELS
    assert 0 in labels
    assert "empty" in labels[0].lower()
    assert 3 in labels
    assert "broken" in labels[3].lower() or "corrupt" in labels[3].lower()


def test_dup_no_result_message_names_the_count_and_criteria(qtbot):
    from unifile.dialogs.duplicates import DuplicatePanel, _DupScanWorker
    panel = DuplicatePanel()
    qtbot.addWidget(panel)
    panel._worker = _DupScanWorker("/fake", {})
    panel._worker.total_scanned, panel._worker.too_small = 12, 3
    panel._worker.skipped.add("/fake/tax.pdf", "protected")
    panel.chk_perceptual.setChecked(True)
    panel._on_scan_done({})
    text = panel.lbl_status.text()
    assert "No duplicates found among 12 files" in text
    assert "1 protected, 3 below the minimum size" in text
    assert "SHA-256 content hash, perceptual image hash" in text


def test_cleanup_no_result_message_source():
    """Verify the no-result branch shows a category-specific explanation."""
    import inspect

    from unifile.dialogs.cleanup import CleanupPanel
    src = inspect.getsource(CleanupPanel._on_scan_done)
    assert "_TAB_LABELS" in src
    assert "appears clean" in src
