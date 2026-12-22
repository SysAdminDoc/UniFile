"""Files that are only in the cloud are sorted by name and date. Nothing downloads them.

The files here are real online-only ones, made by the sync app in ``cloud_provider.py``.
"""
import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from unifile import cleanup, cli_scan, cli_watch, engine, files, metadata, natural_rules, ollama, workers
from unifile.color_extraction import extract_color_palette
from unifile.dialogs.duplicates import _DupScanWorker
from unifile.duplicates import ProgressiveDuplicateDetector
from unifile.file_health import FileHealthMonitor
from unifile.fileops import StepError
from unifile.folder_rules import model, planner
from unifile.journal import Journal
from unifile.media.cover_art import cover_art_status
from unifile.photos import _compute_blur_score, _detect_faces_count_only
from unifile.thumbnail_cache import encode_thumbnail
from unifile.widgets import ThumbnailLoader

pytestmark = pytest.mark.skipif(os.name != "nt", reason="only Windows shows online-only files in the file system")

NAMES = ["IMG_20240611_101500.jpg", "copy of IMG.jpg", "invoice.pdf", "notes.txt", "song.mp3", "clip.mp4", "book.epub",
         "stuff.zip", "sheet.xlsx", "letter.docx", "layers.psd", "no extension"]
INSIDE = ["Album/one.jpg", "Album/two.txt"]


class Cloud:
    def __init__(self, folder: Path, log: Path):
        self.folder, self._log = folder, log

    def __truediv__(self, name: str) -> str:
        return str(self.folder / name)

    @property
    def asked_for(self) -> list[str]:
        """The files something tried to read, in order."""
        return [Path(line).name for line in self._log.read_text("utf-8").splitlines()]


@pytest.fixture
def cloud(tmp_path, monkeypatch, history):
    monkeypatch.setattr("unifile.config._cached_protected_paths", {
        "system": [], "custom": [], "enabled": True, "allowed_projects": []})
    folder, log = tmp_path / "Cloud", tmp_path / "asked.txt"
    folder.mkdir()
    log.touch()
    app = subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("cloud_provider.py")), str(folder), str(log),
         *(f"{name}:60000" for name in NAMES + INSIDE)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        if app.stdout.readline().strip() != "ready":
            pytest.skip(f"this Windows can't show online-only files: {app.communicate()[1][-200:]}")
        yield Cloud(folder, log)
    finally:
        app.communicate(timeout=30)


def test_the_files_really_are_online_only(cloud):
    with pytest.raises(OSError):
        Path(cloud / "notes.txt").read_bytes()
    assert set(cloud.asked_for) == {"notes.txt"}


def pc_files(folder, tmp_path):
    rules = [{"name": "By text", "enabled": True, "logic": "all", "category": "Found it", "confidence": 99,
              "conditions": [{"field": "content", "op": "contains", "value": "total"}]}]
    worker = workers.ScanFilesWorker(folder, str(tmp_path), files._load_pc_categories(), scan_depth=3,
                                     check_hashes=True, include_folders=False)
    results, log = [], []
    worker.result_ready.connect(results.append)
    worker.log.connect(log.append)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(engine.RuleEngine, "load_rules", staticmethod(lambda *_a: rules))
        patch.setattr(workers.PluginManager, "run_classifiers", lambda path, _meta: open(path, "rb").read())
        worker.run()
    assert f"  Cloud only: {len(NAMES + INSIDE)} sorted by name and date, without downloading" in log
    return {row["name"]: row["category"] for row in results}


def test_a_scan_goes_by_names(cloud, tmp_path):
    found = pc_files(cloud / "", tmp_path)
    assert set(found) == {Path(name).name for name in NAMES + INSIDE}
    assert found["notes.txt"] == found["two.txt"] and "Found it" not in found.values()
    assert found["song.mp3"] != found["clip.mp4"]
    assert not cloud.asked_for


def test_the_command_line_and_the_watcher_go_by_names(cloud, tmp_path):
    Path(cloud / ".unifile_rules.json").write_text(json.dumps({"inline": [
        {"name": "By text", "category": "Found it", "confidence": 99,
         "conditions": [{"field": "content", "op": "contains", "value": "total"}]}]}), "utf-8")
    result = cli_scan.scan_directory(cloud / "", destination=tmp_path / "Sorted", apply_rules=True)
    assert result["cloud_only"] == result["count"] == len(NAMES + INSIDE)
    assert not result["moved"] and "sync folder" in result["errors"][0]["error"]
    watcher = cli_watch.WatchDaemon(cloud / "", settle_seconds=0, include_existing=True)
    assert len(watcher.run_once()) == len(NAMES + INSIDE)
    assert not cloud.asked_for


def test_plain_words_and_folder_rules_ask_for_nothing(cloud):
    rule = {"name": "r", "conditions": [{"field": "content", "op": "contains", "value": "x"}], "logic": "all",
            "destination": "Texts"}
    for path in natural_rules._iter_rule_files(cloud / "", natural_rules.Skipped()):
        item = type("Item", (), {"name": os.path.basename(path), "full_src": path, "size": 1, "metadata": {}})()
        assert not engine.RuleEngine.match(item, [rule], metadata={})
    ruleset = model.normalize_set({"id": "s", "name": "n", "folder": cloud / "", "subfolders": True, "rules": [
        {"name": "Text", "conditions": [{"field": "text", "op": "contains", "value": "x"}],
         "actions": [{"type": "move", "value": "Texts"}]}]})
    planner.plan_folder(ruleset, [])
    assert not cloud.asked_for


def test_cleanup_duplicates_and_health_ask_for_nothing(cloud):
    for scan in (cleanup.scan_empty_files, cleanup.scan_broken_files, cleanup.scan_mismatched_extensions,
                 cleanup.scan_sweep, cleanup.scan_temp_files):
        scan(cloud / "")
    _DupScanWorker(cloud / "", {"perceptual": True, "audio": True}).run()
    entries = [(cloud / name, 60000) for name in NAMES]
    assert ProgressiveDuplicateDetector().detect(entries) == {}
    FileHealthMonitor(cloud / "").verify()
    assert not cloud.asked_for


@pytest.mark.parametrize("look", [
    files._content_mime, metadata.MetadataExtractor.extract, metadata.ArchivePeeker.peek, engine.extract_file_text,
    metadata._extract_file_content, metadata.extract_prproj_metadata, metadata.extract_psd_metadata,
    ollama._prepare_image_base64, _compute_blur_score, _detect_faces_count_only, extract_color_palette,
    lambda path: encode_thumbnail(path, 64), lambda path: ThumbnailLoader(path).run(), cover_art_status,
    metadata._read_zone_identifier_url,
], ids=lambda look: look.__qualname__)
def test_looking_at_a_file_does_not_download_it(cloud, look):
    for name in NAMES:
        look(cloud / name)
    assert not cloud.asked_for


def test_looking_into_a_folder_does_not_download_it(cloud, monkeypatch):
    monkeypatch.setattr(ollama.ModelRouter, "get_model", lambda *_a, **_kw: "vision")
    ollama._gather_evidence(cloud / "")
    metadata.extract_folder_metadata(cloud / "")
    assert not cloud.asked_for


def test_moving_inside_the_sync_folder_asks_for_nothing(cloud):
    os.mkdir(cloud / "Sorted")
    with Journal("test", str(cloud.folder)) as journal:
        journal.move(cloud / "notes.txt", cloud / "Sorted/notes.txt")
        journal.move(cloud / "Album", cloud / "Sorted/Album")
    assert ctypes.windll.kernel32.GetFileAttributesW(cloud / "Sorted/Album/one.jpg") & 0x400000
    assert not cloud.asked_for


@pytest.mark.parametrize("name", ["notes.txt", "Album"])
def test_nothing_online_only_leaves_the_sync_folder(cloud, tmp_path, name):
    with Journal("test", str(cloud.folder)) as journal, pytest.raises(StepError, match="only in the cloud"):
        journal.move(cloud / name, str(tmp_path / "Elsewhere" / name))
    assert os.path.exists(cloud / name) and not os.path.exists(tmp_path / "Elsewhere" / name)
    assert not cloud.asked_for


def test_what_is_here_already_may_leave(cloud, tmp_path):
    os.mkdir(cloud / "Mine")
    Path(cloud / "Mine/here.txt").write_text("on this PC", "utf-8")
    with Journal("test", str(cloud.folder)) as journal:
        journal.move(cloud / "Mine", str(tmp_path / "Mine"))
    assert (tmp_path / "Mine/here.txt").read_text("utf-8") == "on this PC"
