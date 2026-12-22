"""Every scan lists files the same way and says what it left alone."""
import ctypes
import os
import time
from collections import Counter

import pytest

from unifile import cleanup, cli_scan, cli_watch, config, convert_photos, natural_rules, walker, workers
from unifile.dialogs.duplicates import _DupScanWorker
from unifile.file_health import FileHealthMonitor
from unifile.folder_rules import model, planner
from unifile.walker import Skipped, Walk, find_project

LEFT_ALONE = {"link": 1, "protected": 1, "unfinished": 2, "project": 1}


def link(target, path):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(path))
    else:
        os.symlink(target, path, target_is_directory=True)


@pytest.fixture
def protect(monkeypatch):
    """Protect only what a test names. The real list covers the temporary folder itself."""
    def protect(*paths, allowed=()):
        monkeypatch.setattr(config, "_cached_protected_paths", {
            "system": [], "custom": [str(path) for path in paths], "enabled": True,
            "allowed_projects": [str(path) for path in allowed]})
    protect()
    return protect


@pytest.fixture
def mess(tmp_path, protect):
    """A folder with one ordinary file and everything a scan has to leave alone."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "far.jpg").write_bytes(b"far away")
    root = tmp_path / "mess"
    for name in ("report.pdf", "locked/tax.pdf", "movie.mp4.crdownload", "~$report.docx", "code/main.py",
                 "code/.git/config"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"something")
    link(outside, root / "elsewhere")
    if os.name == "nt":
        away = root / "holiday.jpg"
        away.write_bytes(b"not really here")
        offline = 0x1000  # the one cloud attribute a program may set; the others mean the same to UniFile
        assert ctypes.windll.kernel32.SetFileAttributesW(str(away), offline)
    else:
        (root / "holiday.jpg.placeholder").write_bytes(b"")
    protect(root / "locked")
    return root


def folder_rules(root):
    skipped = Skipped()
    ruleset = model.normalize_set({"id": "s", "name": "n", "folder": str(root), "subfolders": True, "rules": []})
    return [path for path, _info in planner.scan_files(ruleset, skipped=skipped)], skipped.counts


def command_line(root):
    result = cli_scan.scan_directory(root)
    return [item["src"] for item in result["items"]], result["left_alone"]["counts"]


def watching(root):
    daemon = cli_watch.WatchDaemon(root)
    return list(daemon._seen), command_line(root)[1]


def pc_files(root):
    worker = workers.ScanFilesWorker(str(root), "", [], scan_depth=9, include_folders=False)
    log = []
    worker.log.connect(log.append)
    found = [str(path) for path, _is_folder in worker._collect(root)]
    assert "  Cloud only: 1 sorted by name and date, without downloading" in log
    return found, LEFT_ALONE if f"  Left alone: {walker.describe(LEFT_ALONE)}" in log else {"log": log}


def duplicates(root):
    worker = _DupScanWorker(str(root), {"perceptual": False, "audio": False})
    looked_at = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("unifile.duplicates.ProgressiveDuplicateDetector.detect",
                      lambda _self, entries, **_kw: looked_at.extend(path for path, _size in entries) or {})
        worker.run()
    return looked_at, worker.skipped.counts


def health(root):
    monitor = FileHealthMonitor(root)
    report = monitor.verify()
    return [os.path.join(root, name) for name in monitor._load()["files"]], report["left_alone"]


def photos(root):
    skipped = Skipped()
    list(convert_photos.find_photos(str(root), skipped=skipped))
    return None, skipped.counts


def plain_words(root):
    skipped = Skipped()
    return list(natural_rules._iter_rule_files(str(root), skipped)), skipped.counts


def cleaner(scan, **options):
    def run(root):
        skipped = Skipped()
        found = scan(str(root), skipped=skipped, **options)
        assert all(item.category in ("temp_file", "big_file") for item in found)
        return [item.path for item in found] if options else None, skipped.counts
    run.__name__ = scan.__name__
    return run


SCANS = [folder_rules, command_line, watching, pc_files, duplicates, health, photos, plain_words,
         cleaner(cleanup.scan_empty_folders), cleaner(cleanup.scan_empty_files), cleaner(cleanup.scan_temp_files),
         cleaner(cleanup.scan_broken_files, check_archives=False) if os.name != "nt" else
         cleaner(cleanup.scan_mismatched_extensions), cleaner(cleanup.scan_big_files, min_size_mb=0),
         cleaner(cleanup.scan_sweep)]


SORT_BY_NAME = [command_line, watching, pc_files, plain_words]  # what's in the cloud counts as well


@pytest.mark.parametrize("scan", SCANS, ids=lambda scan: scan.__name__)
def test_every_scan_leaves_the_same_things_alone(mess, scan):
    found, counts = scan(mess)
    by_name = scan in SORT_BY_NAME
    assert dict(counts) == (LEFT_ALONE if by_name else {**LEFT_ALONE, "cloud": 1})
    if found is not None:
        in_cloud = [name for name in os.listdir(mess) if name.startswith("holiday.jpg")]
        assert [os.path.basename(path) for path in found] == (in_cloud if by_name else []) + ["report.pdf"]


def test_the_reasons_name_the_paths(mess):
    walk = Walk(mess)
    list(walk)
    away = "holiday.jpg" if os.name == "nt" else "holiday.jpg.placeholder"
    assert {(os.path.basename(item.path), item.reason) for item in walk.skipped.items} == {
        ("elsewhere", "link"), ("locked", "protected"), (away, "cloud"), ("movie.mp4.crdownload", "unfinished"),
        ("~$report.docx", "unfinished"), ("code", "project")}
    assert walk.skipped.summary() == "1 cloud only, 1 project or app, 1 protected, 2 unfinished, 1 link"
    assert walk.skipped.lines()[1].endswith("code - Git project (.git)")


@pytest.mark.parametrize("names, why", [
    ([".git"], "Git"), (["package.json"], "Node"), (["App.SLN"], "Visual Studio"), (["pyproject.toml"], "Python"),
    (["Assets", "ProjectSettings"], "Unity"), (["Game.uproject"], "Unreal"), (["project.godot"], "Godot"),
    (["chair.blend"], "Blender"), (["unins000.exe"], "Installed"), (["Uninstall Foo.exe"], "Installed"),
    (["uninst.exe"], "Installed"), (["tool.exe", "tool.dll"], "App"), (["UnityPlayer.dll"], "Unity"),
])
def test_projects_and_apps_are_recognized(names, why):
    project = find_project(["notes.txt", *names])
    assert project.why.startswith(why)
    assert project.installed == (why == "Installed")


@pytest.mark.parametrize("names", [
    ["photo.jpg", "setup.exe"], ["Assets", "notes.txt"], ["package.json.txt"], ["uninstructed.exe"], ["helper.dll"], []])
def test_ordinary_folders_are_not_projects(names):
    assert find_project(names) is None


def test_a_project_can_be_allowed_and_the_others_stay_whole(mess, protect):
    other = mess / "site"
    other.mkdir()
    (other / "package.json").write_text("{}")
    protect(mess / "locked", allowed=[str(mess / "code").upper() if os.name == "nt" else mess / "code"])
    walk = Walk(mess)
    assert {os.path.basename(found.path) for found in walk} == {"report.pdf", "main.py"}
    assert [os.path.basename(item.path) for item in walk.skipped.items if item.reason == "project"] == ["site"]
    assert walker.kept_whole[str(other)] == "Node project (package.json)"


def test_the_folder_a_scan_starts_in_is_always_read(mess, protect):
    """Someone who picks a project or a protected folder wants to see what's in it."""
    assert [found.name for found in Walk(mess / "code", hidden=True)] == ["main.py", "config"]
    assert [found.name for found in Walk(mess / "locked")] == ["tax.pdf"]
    protect(mess, mess / "locked")
    assert [found.name for found in Walk(mess)] == ["report.pdf"]


def test_an_old_abandoned_download_is_clutter(tmp_path, protect):
    part = tmp_path / "movie.mp4.part"
    part.write_bytes(b"half")
    assert not cleanup.scan_temp_files(str(tmp_path))
    yesterday = time.time() - 86400
    os.utime(part, (yesterday, yesterday))
    assert [item.path for item in cleanup.scan_temp_files(str(tmp_path))] == [str(part)]
    assert not list(Walk(tmp_path))  # but it's never sorted


def test_the_empty_file_firefox_holds_the_name_with_is_unfinished(tmp_path, protect):
    (tmp_path / "movie.mp4").touch()
    (tmp_path / "movie.Xk3jd9s2.mp4.part").write_bytes(b"half")
    (tmp_path / "empty.txt").touch()
    walk = Walk(tmp_path)
    assert [found.name for found in walk] == ["empty.txt"]
    assert walk.skipped.counts == Counter(unfinished=2)


def test_a_folder_holding_something_left_alone_is_not_empty(tmp_path, protect):
    for name in ("empty", "nested/deeper", "waiting", "secret/.hidden"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "waiting" / "a.crdownload").touch()
    found = [os.path.relpath(item.path, tmp_path) for item in cleanup.scan_empty_folders(str(tmp_path))]
    assert sorted(found) == ["empty", "nested", os.path.join("nested", "deeper")]
    assert found.index(os.path.join("nested", "deeper")) < found.index("nested")  # inner ones go first


def test_folders_are_offered_whole_and_installed_apps_are_not(tmp_path, protect):
    for name in ("code/.git/config", "game/unins000.exe", "trip/map.jpg", "stuff/more/a.txt", "stuff/tool/unins000.exe",
                 "stuff/lib/package.json"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def offered(scan_depth):
        worker = workers.ScanFilesWorker(str(tmp_path), "", [], scan_depth=scan_depth, include_files=False)
        return {path.name for path, _is_folder in worker._collect(tmp_path)}

    assert offered(0) == {"code", "trip", "stuff"}
    assert offered(2) == {"code", "trip", "more", "lib"}  # "stuff" was opened, so its folders stand for themselves
    log = []
    assert {path.name for path in workers._collect_scan_folders(tmp_path, 0, log.append)} == {"code", "trip", "stuff"}
    assert "Installed app (unins000.exe)" in log[1]
    # One level down: nothing inside the project or the app is offered.
    assert {path.name for path in workers._collect_scan_folders(tmp_path, 1)} == {"more", "lib"}


def test_a_health_check_does_not_call_a_file_missing_when_it_was_only_left_alone(tmp_path, protect):
    (tmp_path / "code").mkdir()
    for name in ("code/main.py", "gone.txt", "kept.txt"):
        (tmp_path / name).write_text(name)
    monitor = FileHealthMonitor(tmp_path)
    assert monitor.verify()["baselined"] == 3
    (tmp_path / "code" / "package.json").write_text("{}")
    (tmp_path / "gone.txt").unlink()
    report = monitor.verify()
    assert (report["missing"], report["unchanged"], report["left_alone"]) == (1, 1, {"project": 1})
    assert report["diff"][0]["path"] == "gone.txt"
    assert "code/main.py" in monitor._load()["files"]


def test_saving_the_protected_list_keeps_the_allowed_projects(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_PROTECTED_PATHS_FILE", str(tmp_path / "protected.json"))
    monkeypatch.setattr(config, "_cached_protected_paths", None)
    config.save_protected_paths([], allowed_projects=["C:/code"])
    config.save_protected_paths(["D:/private"], enabled=False)
    monkeypatch.setattr(config, "_cached_protected_paths", None)
    assert config.load_allowed_projects() == ["C:/code"]
    assert config.load_protected_paths()["custom"] == ["D:/private"]


def test_a_kept_folder_is_allowed_from_the_protected_paths_window(tmp_path, protect, monkeypatch, qtbot):
    from PyQt6.QtCore import Qt

    from unifile.dialogs.theme import ProtectedPathsDialog
    monkeypatch.setattr(walker, "kept_whole", {})
    monkeypatch.setattr(config, "_PROTECTED_PATHS_FILE", str(tmp_path / "protected_paths.json"))
    root = tmp_path / "root"
    for name in ("app/package.json", "site/package.json"):
        (root / name).parent.mkdir(parents=True)
        (root / name).write_text("{}")

    def found():
        return sorted(os.path.relpath(item.path, root).replace("\\", "/") for item in Walk(root))

    def window():
        made = ProtectedPathsDialog()
        qtbot.addWidget(made)
        return made, [made.list_projects.item(row) for row in range(made.list_projects.count())]

    protect(tmp_path / "kept rule")
    assert window()[1] == []
    assert found() == []
    dialog, items = window()
    assert [(item.toolTip(), item.checkState()) for item in items] == [
        (str(root / name), Qt.CheckState.Unchecked) for name in ("app", "site")]
    assert "package.json" in items[1].text()
    items[1].setCheckState(Qt.CheckState.Checked)
    dialog._save()
    assert found() == ["site/package.json"]
    config._cached_protected_paths = None
    assert config.load_allowed_projects() == [str(root / "site")]
    assert config.load_protected_paths()["custom"] == [str(tmp_path / "kept rule")]

    dialog, items = window()
    assert [item.checkState() for item in items] == [Qt.CheckState.Checked, Qt.CheckState.Unchecked]
    items[0].setCheckState(Qt.CheckState.Unchecked)
    dialog._save()
    assert found() == []


@pytest.mark.parametrize(("depth", "files", "expected"), [
    (0, True, ["Holiday", "Invoices", "z.txt"]),
    (1, True, ["Holiday/x.jpg", "Invoices/a.pdf", "z.txt"]),
    (99, True, ["Holiday/deep/y.jpg", "Holiday/x.jpg", "Invoices/a.pdf", "z.txt"]),
    (99, False, ["Holiday/deep", "Invoices"]),
])
def test_a_folder_is_never_offered_next_to_its_own_contents(qtbot, tmp_path, monkeypatch, depth, files, expected):
    from unifile import workers
    monkeypatch.setattr(workers, "is_protected", lambda _path: False)
    for name in ("Invoices/a.pdf", "Holiday/x.jpg", "Holiday/deep/y.jpg", "z.txt"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    worker = workers.ScanFilesWorker(str(tmp_path), "", [], scan_depth=depth, include_files=files)
    assert sorted(path.relative_to(tmp_path).as_posix() for path, _ in worker._collect(tmp_path)) == expected
