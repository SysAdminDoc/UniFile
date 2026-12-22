"""Files that are only in the cloud are sorted by name and date. Nothing downloads them.

The files here are real online-only ones, made by the sync app in ``cloud_provider.py``.
"""
import ctypes
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from unifile import (
    cleanup,
    cli_scan,
    cli_watch,
    engine,
    files,
    metadata,
    natural_rules,
    ocr,
    ocr_indexer,
    ollama,
    photos,
    project_awareness,
    workers,
    xmp_writer,
)
from unifile.color_extraction import extract_color_palette
from unifile.dialogs.duplicates import _DupScanWorker
from unifile.duplicates import ProgressiveDuplicateDetector
from unifile.file_health import FileHealthMonitor
from unifile.fileops import StepError
from unifile.folder_rules import model, planner
from unifile.journal import Journal
from unifile.media.cover_art import cover_art_status
from unifile.photos import _compute_blur_score, _detect_faces_count_only, _detect_faces_full
from unifile.tagging.library import TagLibrary
from unifile.thumbnail_cache import encode_thumbnail
from unifile.virtualized_view import _ThumbnailLoader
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
    metadata._read_zone_identifier_url, lambda path: _ThumbnailLoader(path, 64).run(),
    lambda path: _detect_faces_full(path, None),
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


class Reader:
    """Stands in for a library that isn't installed here, and reads any file it's given."""
    IMREAD_GRAYSCALE = COLOR_BGR2GRAY = 0

    def __getattr__(self, _name):
        return lambda path, *_a, **_kw: open(path, "rb").read()


def test_the_optional_readers_do_not_download_either(cloud, scans, tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "HAS_CV2", True)
    monkeypatch.setattr(photos, "_cv2", Reader(), raising=False)
    assert photos._compute_blur_score(cloud / NAMES[0]) == -1.0
    monkeypatch.setitem(sys.modules, "pdfminer.high_level", types.SimpleNamespace(extract_text=Reader().read))
    library = TagLibrary(str(tmp_path / "library"))
    library.open()
    results = []
    try:
        library.add_entries_bulk([cloud / NAMES[0], cloud / "invoice.pdf"])
        worker = ocr_indexer.OcrWorker(library)
        worker.ended.connect(results.append)
        worker.run()
    finally:
        library.close()
    assert results[0].in_cloud == 2
    for name in (NAMES[0], "invoice.pdf"):
        with pytest.raises(ocr.OcrError, match="only in the cloud"):
            ocr.file_text(cloud / name)
    assert not cloud.asked_for and not scans.read_pages


def test_the_phone_page_and_the_tag_library_do_not_download(cloud, tmp_path, qtbot):
    from unifile.dialogs.tag_library import TagLibraryPanel
    from unifile.headless import HeadlessService, create_app

    service = HeadlessService(cloud / "")
    for name in (NAMES[0], "notes.txt"):
        service.tag(cloud / name, "favorite")
    app = create_app({"MOBILE_ONLY": True, "MOBILE_TOKEN": "t", "SCHEDULER_FILE": str(tmp_path / "jobs.json")},
                     service=service)
    client = app.test_client()
    token = client.post("/mobile/api/session", headers={"X-Mobile-Bootstrap": "t"}).get_json()["token"]
    for number in (1, 2):
        assert client.get(f"/mobile/api/entries/{number}/preview", headers={"X-API-Key": token}).status_code == 404
    panel = TagLibraryPanel()
    qtbot.addWidget(panel)
    panel._lib = TagLibrary(cloud / "")
    panel._lib.open()
    try:
        panel._refresh_entries()
        assert panel.tbl_entries.rowCount() == 2
        for row in range(2):
            panel.tbl_entries.selectRow(row)
    finally:
        panel._lib.close()
    assert not cloud.asked_for


def test_a_sidecar_in_the_cloud_is_left_there(cloud, tmp_path, monkeypatch):
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"x")
    monkeypatch.setattr(xmp_writer, "_sidecar_path", lambda _path: cloud / "notes.txt")
    assert xmp_writer.read_sidecar_tags(str(photo)) == []
    assert not cloud.asked_for


def test_the_project_audit_says_which_projects_it_could_not_read(cloud, monkeypatch):
    monkeypatch.setitem(project_awareness.PROJECT_APPLICATIONS, ".psd", "Photoshop")
    audit = project_awareness.build_project_audit(cloud / "")
    assert len(audit.projects) == 1 and "only in the cloud" in audit.errors[0]
    assert not cloud.asked_for


def test_merging_two_folders_in_the_cloud_keeps_both_files(cloud):
    os.makedirs(cloud / "Sorted/Album")
    Path(cloud / "Sorted/Album/one.jpg").write_bytes(b"y" * 60000)
    with Journal("test", str(cloud.folder)) as journal:
        merged = journal.merge(cloud / "Album", cloud / "Sorted/Album")
    assert (merged.moved, merged.renamed, merged.identical) == (2, 1, 0)
    assert not cloud.asked_for
    assert sorted(os.listdir(cloud / "Sorted/Album")) == ["one (2).jpg", "one.jpg", "two.txt"]


def download(path: str) -> None:
    """Put the content in place, as the sync app does. Size and date stay what they were."""
    info = os.stat(path)
    os.remove(path)
    Path(path).write_bytes(b"x" * info.st_size)
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))


def test_the_watcher_tries_again_once_a_file_is_downloaded(cloud, tmp_path):
    watcher = cli_watch.WatchDaemon(
        cloud / "", destination=tmp_path / "Sorted", apply_rules=True, settle_seconds=0, include_existing=True)
    events = watcher.run_once()
    assert not any(event["action"] == "moved" for event in events)
    assert watcher.result(events)["cloud_only"] == len(NAMES + INSIDE)
    assert watcher.run_once() == []
    download(cloud / "song.mp3")
    assert [(event["action"], os.path.basename(event["path"])) for event in watcher.run_once()] == [
        ("moved", "song.mp3")]
    assert not cloud.asked_for


def test_the_watcher_leaves_an_old_file_where_it_is_when_it_is_downloaded(cloud, tmp_path):
    watcher = cli_watch.WatchDaemon(cloud / "", destination=tmp_path / "Sorted", apply_rules=True, settle_seconds=0)
    download(cloud / "song.mp3")
    assert watcher.run_once() == []


def test_the_counts_are_about_the_files_that_were_listed(cloud):
    assert cli_scan.scan_directory(cloud / "", limit=1)["cloud_only"] == 1
    log = []
    worker = workers.ScanFilesWorker(cloud / "", "", [], scan_depth=3, include_folders=False, ext_filter={".mp3"})
    worker.log.connect(log.append)
    assert len(worker._collect(Path(cloud / ""))) == 1
    assert "  Cloud only: 1 sorted by name and date, without downloading" in log


def test_a_stopped_scan_does_not_keep_what_it_got_from_the_name(cloud):
    kept = []
    tracker = types.SimpleNamespace(
        enabled=True, scan_id="s", _pending=0, _log=print,
        cache=types.SimpleNamespace(checkpoint_store=lambda _s, key, *_rest: kept.append(key), commit=lambda: None))
    here = Path(cloud / "here.txt")
    here.write_text("on this PC", "utf-8")
    for path in (cloud / "notes.txt", str(here)):
        workers._ScanCheckpointTracker.record(tracker, os.path.basename(path), 0, {"full_src": path})
    assert kept == ["here.txt"]
