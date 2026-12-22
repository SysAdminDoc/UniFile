"""Every scan lists files the same way and says what it left alone."""
import ctypes
import os
import time
from collections import Counter

import pytest

from unifile import (
    books,
    cleanup,
    cli_scan,
    cli_watch,
    config,
    convert_photos,
    inbox,
    natural_rules,
    virtual_library,
    walker,
    workers,
)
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
    return list(daemon._seen), daemon.result([])["left_alone"]["counts"]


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


def ebooks(root):
    result = books.scan_book_library(root)
    return [book.path for book in result.books], result.left_alone["counts"]


def the_inbox(root):
    skipped = Skipped()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(inbox, "get_inbox_path", lambda: str(root))
        patch.setattr(inbox, "is_inbox_enabled", lambda: True)
        return inbox.iter_inbox_files(skipped=skipped), skipped.counts


def overlay(root):
    library, skipped = virtual_library.VirtualLibrary(), Skipped()
    library.open(str(root))
    try:
        library.scan_directory(skipped=skipped)
        return [row[0] for row in library._conn.execute("SELECT rel_path FROM files")], skipped.counts
    finally:
        library.close()


def cleaner(scan, **options):
    def run(root):
        skipped = Skipped()
        found = scan(str(root), skipped=skipped, **options)
        assert all(item.category in ("temp_file", "big_file") for item in found)
        return [item.path for item in found] if options else None, skipped.counts
    run.__name__ = scan.__name__
    return run


SCANS = [folder_rules, command_line, watching, pc_files, duplicates, health, photos, plain_words,
         ebooks, the_inbox, overlay,
         cleaner(cleanup.scan_empty_folders), cleaner(cleanup.scan_empty_files), cleaner(cleanup.scan_temp_files),
         cleaner(cleanup.scan_broken_files, check_archives=False) if os.name != "nt" else
         cleaner(cleanup.scan_mismatched_extensions), cleaner(cleanup.scan_big_files, min_size_mb=0),
         cleaner(cleanup.scan_sweep)]


SORT_BY_NAME = [command_line, watching, pc_files, plain_words, overlay]  # what's in the cloud counts as well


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

    assert offered(0) == {"code", "trip"}  # "stuff" holds an app that would stop working
    assert offered(2) == {"code", "trip", "more", "lib"}  # "stuff" was opened, so its folders stand for themselves
    log = []
    assert {path.name for path in workers._collect_scan_folders(tmp_path, 0, log.append)} == {"code", "trip"}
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


def put(root, *names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"something")


@pytest.mark.skipif(os.name != "nt", reason="only Windows has names it can list but not open")
@pytest.mark.parametrize("name", ["notes.", "notes ", "n" * 200 + ".txt"], ids=["dot", "space", "long"])
def test_a_folder_with_a_file_windows_cannot_open_is_not_empty(tmp_path, protect, name):
    folder = tmp_path / "Invoices 2024" / ("d" * 60 if len(name) > 100 else "papers")
    folder.mkdir(parents=True)
    with open(f"\\\\?\\{folder}\\{name}", "wb") as f:
        f.write(b"tax papers")
    for scan in (cleanup.scan_empty_folders, cleanup.scan_sweep):
        assert [item for item in scan(str(tmp_path)) if item.category == "empty_folder"] == []
    if name[-1] in ". ":
        walk = Walk(tmp_path)
        assert list(walk) == [] and walk.skipped.counts == {"unreadable": 1}


@pytest.mark.parametrize("remove", [
    lambda items, tmp_path: cleanup.quarantine_items(items, recovery_dir=str(tmp_path / "recovery"))[:2],
    lambda items, _tmp_path: cleanup.delete_items(items)[:2],
    lambda items, _tmp_path: cleanup.delete_items(items, use_trash=False)[:2],
], ids=["quarantine", "recycle", "delete"])
def test_an_empty_folder_that_got_a_file_since_the_scan_stays(tmp_path, protect, history, monkeypatch, remove):
    root = tmp_path / "root"
    (root / "a" / "b").mkdir(parents=True)
    items = cleanup.scan_empty_folders(str(root))
    assert len(items) == 2
    put(root, "a/b/late.txt")
    monkeypatch.setattr("send2trash.send2trash", lambda path: pytest.fail(f"recycled {path}"))
    monkeypatch.setattr(cleanup, "is_protected", lambda _path: False)
    assert remove(items, tmp_path) == (0, 2)
    assert (root / "a" / "b" / "late.txt").exists()


def test_files_that_were_there_before_watching_stay_when_their_project_stops_being_one(tmp_path, protect, history):
    root = tmp_path / "in"
    put(root, "thesis/chapter.pdf", "thesis/package.json", "loose.pdf")
    daemon = cli_watch.WatchDaemon(root, apply_rules=True, settle_seconds=0, poll_seconds=0.05)
    assert daemon.run_once() == []
    os.remove(root / "thesis" / "package.json")
    put(root, "thesis/new.pdf")
    events = daemon.run_once()
    assert [os.path.basename(event["path"]) for event in events] == ["new.pdf"]
    assert (root / "thesis" / "chapter.pdf").exists() and (root / "loose.pdf").exists()


def test_a_file_that_leaves_and_comes_back_is_new_again(tmp_path, protect):
    root = tmp_path / "in"
    put(root, "a.pdf")
    daemon = cli_watch.WatchDaemon(root, settle_seconds=0, poll_seconds=0.05)
    os.rename(root / "a.pdf", tmp_path / "a.pdf")
    assert daemon.run_once() == []
    os.rename(tmp_path / "a.pdf", root / "a.pdf")
    assert len(daemon.run_once()) == 1


def test_watching_goes_on_when_the_folder_was_away_for_a_moment(tmp_path, protect, history):
    root = tmp_path / "in"
    put(root, "old.pdf")
    daemon = cli_watch.WatchDaemon(root, apply_rules=True, settle_seconds=0, poll_seconds=0.05)
    os.rename(root, tmp_path / "away")
    events = daemon.poll_once() + daemon.poll_once()
    assert [event["status"] for event in events] == ["waiting"]
    assert daemon.result(events)["detected"] == 0
    os.rename(tmp_path / "away", root)
    assert daemon.run_once() == []
    assert (root / "old.pdf").exists()


def test_a_folder_holding_something_left_alone_is_not_offered_as_a_whole(tmp_path, protect):
    root = tmp_path / "in"
    put(root, "work/locked/tax.pdf", "work/movie.mkv.crdownload", "suite/app1/unins000.exe", "suite/app1/run.dat",
        "code/site/package.json", "other/desktop.ini", "deep/er/locked/x.pdf")
    (root / "plain").mkdir()
    protect(root / "work" / "locked", root / "deep" / "er" / "locked")

    def offered(depth):
        found = workers.ScanFilesWorker(str(root), "", [], scan_depth=depth)._collect(root)
        return sorted(os.path.relpath(path, root) for path, is_folder in found if is_folder)

    assert offered(2) == [os.path.join("code", "site"), "other", "plain"]
    assert "work" not in offered(0) and "deep" not in offered(0)
    named = [path.name for path in workers._collect_scan_folders(root)]
    assert "plain" in named and "work" not in named and "deep" not in named


@pytest.mark.parametrize("names, project", [
    (["Uninstall Tool 3.7 Setup.exe", "taxes.pdf"], False),
    (["setup.exe", "d3dx9.dll", "a.pdf", "b.docx", "c.jpg"], False),
    (["Uninstall Slack.exe", "Slack.exe"], True),
    (["uninstall_foo.exe", "foobar.exe"], True),
    (["uninst.exe", "a.pdf"], True),
    (["player.exe", "codec.dll", "manual.pdf"], True),
])
def test_a_download_folder_is_not_an_app(names, project):
    assert (find_project(names) is not None) is project


@pytest.mark.skipif(os.name != "nt", reason="Windows attributes")
def test_folders_that_only_look_special_are_read(tmp_path, protect):
    put(tmp_path, "photos.cloud/a.jpg", "icons/b.jpg", "hidden/c.jpg")
    set_attributes = ctypes.windll.kernel32.SetFileAttributesW
    assert set_attributes(str(tmp_path / "icons"), 0x4) and set_attributes(str(tmp_path / "hidden"), 0x2)
    walk = Walk(tmp_path)
    assert [found.name for found in walk] == ["b.jpg", "a.jpg"]
    assert walk.skipped.counts == {"hidden": 1}


def test_checking_for_protection_does_not_ask_windows_about_every_file(tmp_path, protect, monkeypatch):
    put(tmp_path, *(f"{n}.txt" for n in range(5)))
    asked = []
    monkeypatch.setattr(os.path, "ismount", lambda path: asked.append(path) or False)
    assert len(list(Walk(tmp_path))) == 5
    assert os.name != "nt" or asked == []
    monkeypatch.undo()


def test_a_whole_drive_is_always_protected():
    root = os.path.abspath(os.sep)
    assert config.is_protected(root)
    assert os.name != "nt" or config.is_protected(root.rstrip(os.sep)) and config.is_protected("\\\\nas\\photos\\")


def test_protected_paths_count_when_the_folder_is_named_through_a_link(tmp_path, protect):
    put(tmp_path, "real/locked/tax.pdf", "real/a.pdf")
    protect(tmp_path / "real" / "locked")
    link(tmp_path / "real", tmp_path / "way in")
    roots = [tmp_path / "way in"]
    if os.name == "nt":
        roots.append(f"\\\\?\\{tmp_path / 'real'}")
    for root in roots:
        walk = Walk(root)
        assert [found.name for found in walk] == ["a.pdf"], root
        assert walk.skipped.counts == {"protected": 1}


def test_the_projects_are_reported_before_a_crowd_of_hidden_files():
    skipped = Skipped()
    for number in range(250):
        skipped.add(f"/x/.{number}", "hidden")
    skipped.add("/x/site", "project", "Node project (package.json)")
    report = skipped.to_dict()
    assert report["items"][0]["path"] == "/x/site"
    assert len(report["items"]) == 200 and report["counts"] == {"project": 1, "hidden": 250}


def test_a_folder_that_cannot_be_read_is_said_so(tmp_path, protect, monkeypatch, qtbot):
    from unifile.dialogs.convert_photos import ConvertPhotosDialog

    def refuse(_path):
        raise PermissionError(13, "Access is denied")

    put(tmp_path, "a.epub")
    monkeypatch.setattr(walker.os, "scandir", refuse)
    result = books.scan_book_library(tmp_path)
    assert result.books == [] and "Access is denied" in result.errors[0]
    dialog = ConvertPhotosDialog(str(tmp_path))
    qtbot.addWidget(dialog)
    dialog._find()
    qtbot.waitUntil(lambda: "Access is denied" in dialog.lbl_status.text(), timeout=5000)


def test_the_virtual_library_scans_in_its_own_thread(tmp_path, protect, qtbot):
    from unifile.dialogs.virtual_library_panel import VirtualLibraryPanel

    put(tmp_path, "a.pdf", "b.pdf", "site/package.json")
    panel = VirtualLibraryPanel()
    qtbot.addWidget(panel)
    panel._lib.open(str(tmp_path))
    panel._scan()
    qtbot.waitUntil(lambda: "Scan complete" in panel.lbl_status.text(), timeout=8000)
    assert "Indexed 2 files" in panel.lbl_status.text()
    assert "Left alone: 1 project or app" in panel.lbl_status.text()
    panel._worker.wait()
    panel._lib.close()


@pytest.fixture
def watch(tmp_path, protect, history):
    """Start watching tmp_path / "in", which holds one old file."""
    put(tmp_path / "in", "old.pdf")

    def watch(**options):
        return cli_watch.WatchDaemon(tmp_path / "in", destination=tmp_path / "Sorted", apply_rules=True,
                                     **{"settle_seconds": 0, "poll_seconds": 0.05, **options})
    return watch


def moved(events):
    return sorted(os.path.basename(event["path"]) for event in events if event["action"] == "moved")


def test_a_drive_that_goes_away_halfway_through_a_look_makes_no_old_file_new(tmp_path, watch, monkeypatch):
    root, away, scandir = tmp_path / "in", tmp_path / "away", os.scandir
    put(root, "sub/a.pdf", "sub/b.pdf")
    daemon = watch()

    def pulled_out(path):
        if os.path.basename(path) == "sub":
            os.rename(root, away)
        return scandir(path)

    with monkeypatch.context() as patched:
        patched.setattr(walker.os, "scandir", pulled_out)
        assert [event["status"] for event in daemon.poll_once()] == ["waiting"]
    os.rename(away, root)
    assert daemon.run_once() == []
    put(root, "sub/new.pdf")
    assert moved(daemon.run_once()) == ["new.pdf"]


def test_an_empty_mount_point_makes_no_old_file_new(tmp_path, watch, monkeypatch):
    daemon = watch()
    os.rename(tmp_path / "in", tmp_path / "away")
    (tmp_path / "in").mkdir()
    with monkeypatch.context() as patched:
        patched.setattr(daemon, "_device", -1)
        assert [event["status"] for event in daemon.poll_once() + daemon.poll_once()] == ["waiting"]
    (tmp_path / "in").rmdir()
    os.rename(tmp_path / "away", tmp_path / "in")
    assert daemon.run_once() == []


def test_files_on_another_drive_in_the_same_place_stay(tmp_path, watch, monkeypatch):
    root = tmp_path / "in"
    daemon = watch()
    os.rename(root, tmp_path / "away")
    put(root, "theirs.pdf")
    with monkeypatch.context() as patched:
        patched.setattr(daemon, "_device", -1)
        events = daemon.run_once()
    assert [event["status"] for event in events] == ["waiting"] and "Another drive" in events[0]["reason"]
    assert (root / "theirs.pdf").exists()


def test_a_drive_that_is_back_before_the_last_look_makes_no_old_file_new(tmp_path, watch, monkeypatch):
    root, away, scandir, real_gone = tmp_path / "in", tmp_path / "away", os.scandir, cli_watch.is_gone
    put(root, "sub/a.pdf", "sub/b.pdf")
    daemon, asked = watch(), []

    def pulled_out(path):
        if os.path.basename(path) == "sub":
            os.rename(root, away)
        return scandir(path)

    def gone(path):
        answer = real_gone(path)
        asked.append(path)
        if len(asked) == 2 and away.exists():
            os.rename(away, root)
        return answer

    with monkeypatch.context() as patched:
        patched.setattr(walker.os, "scandir", pulled_out)
        patched.setattr(cli_watch.WatchDaemon, "_check_drive", lambda _self: None)
        patched.setattr(cli_watch, "is_gone", gone)
        assert daemon.poll_once() == []
    assert daemon.run_once() == []


def test_a_folder_nobody_could_read_is_remembered_while_the_drive_is_away(tmp_path, watch, monkeypatch):
    root, scandir = tmp_path / "in", os.scandir
    put(root, "sub/a.pdf")

    def shut(path):
        if os.path.basename(path) == "sub":
            raise PermissionError(13, "Access is denied")
        return scandir(path)

    with monkeypatch.context() as patched:
        patched.setattr(walker.os, "scandir", shut)
        daemon = watch()
        os.rename(root, tmp_path / "away")
        root.mkdir()
        with monkeypatch.context() as elsewhere:
            elsewhere.setattr(daemon, "_device", -1)
            daemon.poll_once()
        root.rmdir()
        os.rename(tmp_path / "away", root)
    assert daemon.run_once() == []


def test_a_file_nobody_could_look_at_when_watching_started_is_old(tmp_path, watch, monkeypatch):
    lstat = os.lstat
    put(tmp_path / "in", "sub/a.pdf")

    def denied(path, *args, **options):
        if os.path.basename(path) == "a.pdf":
            raise PermissionError(13, "Access is denied")
        return lstat(path, *args, **options)

    with monkeypatch.context() as patched:
        patched.setattr(walker.os, "lstat", denied)
        daemon = watch()
        assert daemon.run_once() == []
    assert daemon.run_once() == []
    put(tmp_path / "in", "sub/new.pdf")
    assert moved(daemon.run_once()) == ["new.pdf"]


@pytest.mark.skipif(os.name != "nt", reason="capitals don't matter on Windows")
def test_old_files_stay_old_when_their_folder_gets_a_capital(tmp_path, watch):
    root = tmp_path / "in"
    put(root, "photos/a.pdf")
    daemon = watch()
    os.rename(root / "photos", root / "Photos")
    assert daemon.run_once() == []
    put(root, "Photos/New.pdf")
    assert [event["path"] for event in daemon.run_once()] == [str(root / "Photos" / "New.pdf")]


def test_a_file_stays_when_its_folder_becomes_a_project_while_others_are_moved(tmp_path, watch, monkeypatch):
    root, move = tmp_path / "in", cli_watch.WatchDaemon._move
    daemon = watch()
    put(root, "a-video.mp4", "site/docs/manual.pdf")

    def slowly(self, item):
        move(self, item)
        put(root, "site/package.json")

    monkeypatch.setattr(cli_watch.WatchDaemon, "_move", slowly)
    events = daemon.run_once()
    assert moved(events) == ["a-video.mp4"]
    assert [event["reason"] for event in events if event["action"] == "skipped"] == [
        "It's in a project or app now: Node project (package.json)"]
    (root / "site" / "package.json").unlink()
    monkeypatch.setattr(cli_watch.WatchDaemon, "_move", move)
    assert moved(daemon.run_once()) == ["manual.pdf"]


def test_a_folder_that_can_be_read_later_holds_only_old_files(tmp_path, watch, monkeypatch):
    root, scandir = tmp_path / "in", os.scandir
    put(root, "sub/a.pdf", "sub/deep/b.pdf")

    def shut(path):
        if os.path.basename(path) == "sub":
            raise PermissionError(13, "Access is denied")
        return scandir(path)

    with monkeypatch.context() as patched:
        patched.setattr(walker.os, "scandir", shut)
        daemon = watch()
        assert daemon.run_once() == []
    assert daemon.run_once() == []
    put(root, "sub/deep/new.pdf")
    assert moved(daemon.run_once()) == ["new.pdf"]


def test_a_file_stays_when_its_folder_turns_out_to_be_a_project_before_its_turn(tmp_path, watch):
    root = tmp_path / "in"
    daemon = watch(settle_seconds=1)
    put(root, "site/manual.pdf")
    assert daemon.poll_once(now=0) == []
    put(root, "site/package.json")
    assert daemon.poll_once(now=0.5) + daemon.poll_once(now=5) == []
    (root / "site" / "package.json").unlink()
    assert daemon.poll_once(now=6) == []
    assert moved(daemon.poll_once(now=8)) == ["manual.pdf"]


def test_a_file_that_arrives_while_watching_starts_is_new(tmp_path, watch, monkeypatch):
    def before_the_next_listing(look):
        def look_and_wait(*given):
            listed = look(*given)
            if not (tmp_path / "in" / "arrives.pdf").exists():
                put(tmp_path / "in", "arrives.pdf")
            return listed
        return look_and_wait

    monkeypatch.setattr(cli_watch, "every_file", before_the_next_listing(cli_watch.every_file))
    monkeypatch.setattr(cli_watch.WatchDaemon, "_snapshot", before_the_next_listing(cli_watch.WatchDaemon._snapshot))
    assert moved(watch().run_once()) == ["arrives.pdf"]


@pytest.mark.skipif(os.name != "nt", reason="Windows attributes")
def test_a_downloaded_file_is_tried_again_after_its_folder_was_a_project_for_a_while(tmp_path, watch):
    set_attributes, root = ctypes.windll.kernel32.SetFileAttributesW, tmp_path / "in"
    daemon = watch()
    put(root, "box/mystery.qqq")
    assert set_attributes(str(root / "box" / "mystery.qqq"), 0x1000)
    assert [event["cloud_only"] for event in daemon.run_once()] == [True]
    put(root, "box/package.json")
    assert daemon.run_once() == []
    (root / "box" / "package.json").unlink()
    assert daemon.run_once() == []
    assert set_attributes(str(root / "box" / "mystery.qqq"), 0x80)
    assert len(daemon.run_once()) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows drive letters")
def test_protected_paths_count_on_a_drive_letter_that_stands_for_their_folder(tmp_path, protect):
    put(tmp_path, "in/locked/tax.pdf", "in/open/a.pdf")
    protect(tmp_path / "in" / "locked")
    letter = next(letter for letter in "QRUVW" if not os.path.exists(f"{letter}:\\"))
    define, root = ctypes.windll.kernel32.DefineDosDeviceW, f"{letter}:\\"
    assert define(8, f"{letter}:", str(tmp_path / "in"))
    try:
        walk = Walk(root)
        assert [found.path for found in walk] == [f"{root}open\\a.pdf"]
        assert walk.skipped.counts == {"protected": 1}
        assert config.is_protected(f"{root}locked\\tax.pdf") and not config.is_protected(f"{root}open\\a.pdf")
        assert config.holds_protected(root)
    finally:
        assert define(2 | 4 | 8, f"{letter}:", str(tmp_path / "in"))


def test_what_a_protected_link_leads_to_is_protected_too(tmp_path, protect):
    put(tmp_path, "real/tax.pdf", "open/a.pdf")
    link(tmp_path / "real", tmp_path / "docs")
    protect(tmp_path / "docs")
    assert [found.name for found in Walk(tmp_path)] == ["a.pdf"]
    assert config.is_protected(str(tmp_path / "real" / "tax.pdf"))


def test_a_protected_link_that_leads_somewhere_else_later(tmp_path, protect, monkeypatch):
    put(tmp_path, "real/tax.pdf", "other/tax.pdf")
    link(tmp_path / "real", tmp_path / "docs")
    protect(tmp_path / "docs")
    assert config.is_protected(str(tmp_path / "real" / "tax.pdf"))
    (os.rmdir if os.name == "nt" else os.unlink)(tmp_path / "docs")
    link(tmp_path / "other", tmp_path / "docs")
    later = config.time.monotonic() + 60
    monkeypatch.setattr(config.time, "monotonic", lambda: later)
    assert config.is_protected(str(tmp_path / "other" / "tax.pdf"))


@pytest.mark.skipif(os.name != "nt", reason="only Windows has short names")
def test_a_protected_folder_counts_by_its_short_name(tmp_path, protect):
    folder = tmp_path / "a folder with a long name"
    put(folder, "tax.pdf")
    protect(folder)
    buffer = ctypes.create_unicode_buffer(1000)
    ctypes.windll.kernel32.GetShortPathNameW(str(folder), buffer, 1000)
    spellings = [f"{folder}."] + [buffer.value] * ("~" in os.path.basename(buffer.value))
    for spelling in spellings:
        assert config.is_protected(spelling) and config.is_protected_itself(spelling), spelling


@pytest.mark.skipif(os.name != "nt", reason="only Windows reads one name as another")
def test_a_name_windows_takes_for_another_one_is_left_alone(tmp_path, protect):
    put(tmp_path, "same.txt", "p/foo/.keep")
    (tmp_path / "p" / "foo" / ".keep").unlink()
    exact = f"\\\\?\\{tmp_path}\\"
    os.mkdir(f"{exact}p\\foo.")
    try:
        for name in ("same.txt.", "p\\foo.\\keep.txt"):
            with open(exact + name, "wb") as file:
                file.write(b"something")
        walk = Walk(tmp_path)
        assert [found.path for found in walk] == [str(tmp_path / "same.txt")]
        assert walk.skipped.counts == {"unreadable": 2}
        assert [item.path for item in cleanup.scan_empty_folders(str(tmp_path))] == [str(tmp_path / "p" / "foo")]
        parent = cleanup.CleanupItem(str(tmp_path / "p"), category="empty_folder")
        assert cleanup.quarantine_items([parent], recovery_dir=str(tmp_path / "kept"))[:2] == (0, 1)
        assert os.path.exists(f"{exact}p\\foo.\\keep.txt")
    finally:
        for name in ("same.txt.", "p\\foo.\\keep.txt"):
            os.remove(exact + name)
        os.rmdir(f"{exact}p\\foo.")


def offered(root, depth=0):
    scan = workers.ScanFilesWorker(str(root), "", [], scan_depth=depth)
    named = workers._collect_scan_folders(root, depth)
    whole = [path for path, is_folder in scan._collect(root) if is_folder]
    return [sorted(os.path.relpath(path, root).replace(os.sep, "/") for path in paths) for paths in (named, whole)]


def test_a_folder_with_an_installed_app_anywhere_in_it_is_not_moved(tmp_path, protect):
    put(tmp_path, "suite/app/unins000.exe", "suite/app/run.dat", "a/b/c/app/unins000.exe", "a/b/c/app/run.dat",
        "fine/notes/x.pdf", "code/web/package.json", "tool/tool.exe", "tool/tool.dll", "tool/setup/unins000.exe")
    assert offered(tmp_path) == [["code", "fine"], ["code", "fine"]]
    assert offered(tmp_path, 1)[0] == ["code/web", "fine/notes"]


def test_a_project_file_next_to_an_installed_app_does_not_hide_it(tmp_path, protect):
    put(tmp_path, "stuff/house.blend", "stuff/Slicer/unins000.exe", "game/UnityPlayer.dll", "game/x/unins000.exe",
        "site/package.json", "site/node_modules/tool/uninstall.exe")
    assert offered(tmp_path)[0] == ["site"]


def test_a_folder_with_something_unreadable_in_it_is_not_moved(tmp_path, protect, monkeypatch):
    put(tmp_path, "stuff/App/unins000.exe", "fine/a.pdf")
    scandir = os.scandir

    def shut(path):
        if os.path.basename(path) == "App":
            raise PermissionError(13, "Access is denied")
        return scandir(path)

    monkeypatch.setattr(walker.os, "scandir", shut)
    assert walker.stays_put(str(tmp_path / "stuff")) == ("unreadable", "Nobody can tell what's in App")
    assert walker.stays_put(str(tmp_path / "fine")) is None


@pytest.mark.skipif(os.name != "nt", reason="only Windows has names it can list but not open")
def test_a_folder_windows_cannot_open_keeps_the_one_around_it_in_place(tmp_path, protect):
    put(tmp_path, "stuff/x.pdf")
    exact = f"\\\\?\\{tmp_path}\\stuff\\App."
    os.mkdir(exact)
    try:
        assert offered(tmp_path) == [[], []]
    finally:
        os.rmdir(exact)


@pytest.mark.parametrize("through_a_link", [False, True])
def test_a_folder_with_something_the_user_protected_in_it_is_not_moved(tmp_path, protect, through_a_link):
    root = tmp_path / "real"
    put(root, "deep/er/locked/x.pdf", "name/d/Keep/y.pdf", "fine/desktop.ini", "fine/.git/config")
    protect(root / "deep" / "er" / "locked", "keep")
    config._cached_protected_paths["system"] = [".git", "desktop.ini"]
    if through_a_link:
        link(root, tmp_path / "way in")
        root = tmp_path / "way in"
    assert offered(root)[0] == ["fine"]
