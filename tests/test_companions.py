"""Subtitles, sidecars, Live Photo videos and saved page folders go where their main file goes."""
import errno
import os
from datetime import date
from pathlib import Path

import pytest

from tests.folder_rules_kit import RECYCLE, compress, move, rename, rule
from unifile import action_plan, cli_scan, cli_watch, companions, config, fileops, workers
from unifile.cache import replay_operation_log
from unifile.fileops import NameTaken, StepError
from unifile.folder_rules import runner
from unifile.journal import Journal
from unifile.models import FileItem
from unifile.walker import Skipped, Walk, companions_in

LIVE_VIDEO = b"\0\0\0\x14ftypqt  mdta com.apple.quicktime.content.identifier 8A1D"


@pytest.fixture(autouse=True)
def nothing_protected(monkeypatch):
    """The real list covers the temporary folder the tests work in."""
    monkeypatch.setattr(config, "_cached_protected_paths",
                        {"system": [], "custom": [], "enabled": True, "allowed_projects": []})


def put(root, *names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    return root


def tree(root):
    """Every file under *root* with what's in it, and every empty folder."""
    return {path.relative_to(root).as_posix() + "/" * path.is_dir(): path.read_text(encoding="utf-8", errors="replace")
            if path.is_file() else None for path in root.rglob("*") if path.is_file() or not any(path.iterdir())}


# Which file belongs to which ------------------------------------------------
@pytest.mark.parametrize(("files", "expected"), [
    (["Movie.mkv", "Movie.srt", "Movie.nfo", "Other.srt"], {"Movie.srt": "Movie.mkv", "Movie.nfo": "Movie.mkv"}),
    (["Movie.mkv", "Movie.en.srt", "Movie.pt-BR.forced.srt", "Movie (English).srt", "movie.DE.SUB", "Movie.de.idx"],
     dict.fromkeys(["Movie.en.srt", "Movie.pt-BR.forced.srt", "Movie (English).srt", "movie.DE.SUB", "Movie.de.idx"],
                   "Movie.mkv")),
    # The longest name wins, and a word that's no language belongs to the name.
    (["Alien.mkv", "Alien.Romulus.mkv", "Alien.Romulus.en.srt", "Alien.Covenant.srt"],
     {"Alien.Romulus.en.srt": "Alien.Romulus.mkv"}),
    (["It.mkv", "It.it.srt"], {"It.it.srt": "It.mkv"}),
    (["Song.flac", "Song.lrc", "Song.jpg"], {"Song.lrc": "Song.flac"}),
    # Sidecars are named after the picture with or without its ending. A RAW photo comes before its JPEG.
    (["a.jpg", "a.jpg.xmp", "b.cr2", "b.jpg", "b.xmp", "b.jpg.xmp"],
     {"a.jpg.xmp": "a.jpg", "b.xmp": "b.cr2", "b.jpg.xmp": "b.jpg"}),
    (["IMG_0001.HEIC", "IMG_0001.MOV", "IMG_0001.AAE", "IMG_0002.MOV", "IMG_0002.srt"],
     {"IMG_0001.MOV": "IMG_0001.HEIC", "IMG_0001.AAE": "IMG_0001.HEIC", "IMG_0002.srt": "IMG_0002.MOV"}),
    # The subtitles of a video that's half of a photo itself.
    (["IMG_0003.HEIC", "IMG_0003.MOV", "IMG_0003.MOV.xmp"],
     {"IMG_0003.MOV": "IMG_0003.HEIC", "IMG_0003.MOV.xmp": "IMG_0003.HEIC"}),
    (["IMG_0004.JPG", "IMG_0004.MOV"], {"IMG_0004.MOV": "IMG_0004.JPG"}),
    (["DSC_0004.JPG", "DSC_0004.MOV", "beach.jpg", "beach.mp4"], {}),  # a camera's two unrelated shots
    (["notes.txt", "notes.srt", "report.nfo"], {}),
])
def test_companions_are_told_by_their_names(tmp_path, files, expected):
    assert companions.owners(str(put(tmp_path, *files)), files) == expected


def test_a_jpeg_and_a_video_belong_together_when_the_video_says_so(tmp_path):
    put(tmp_path, "beach.jpg", "beach.mov", "party.jpg", "party.mov")
    (tmp_path / "beach.mov").write_bytes(LIVE_VIDEO)
    names = os.listdir(tmp_path)
    assert companions.owners(str(tmp_path), names) == {"beach.mov": "beach.jpg"}


@pytest.mark.parametrize("folder", ["Recipe_files", "Recipe-Dateien", "recipe_fichiers", "Recipe.files"])
def test_the_folder_of_a_saved_page_belongs_to_the_page(tmp_path, folder):
    assert companions.owners(str(tmp_path), ["Recipe.html", "Recipe.pdf"], [folder, "Recipe", "x_files"]) == {
        folder: "Recipe.html"}


def test_new_names_follow_the_main_file():
    here, there = os.path.join("C:\\in", ""), os.path.join("C:\\out", "")
    assert companions.targets(here + "Movie.mkv", there + "Heat (1995).mkv", [
        here + "Movie.en.srt", here + "movie.nfo", here + "Movie.mkv.xmp"]) == [
        (here + "Movie.en.srt", there + "Heat (1995).en.srt"), (here + "movie.nfo", there + "Heat (1995).nfo"),
        (here + "Movie.mkv.xmp", there + "Heat (1995).mkv.xmp")]


# What a scan makes of them ---------------------------------------------------
def test_a_walk_lists_companions_with_their_main_file(tmp_path):
    put(tmp_path, "Movie.mkv", "Movie.en.srt", "lonely.srt", "Page.html", "Page_files/logo.png", "photo.jpg.xmp")
    together = {found.name: tuple(map(os.path.basename, found.companions))
                for found in Walk(tmp_path, together=lambda _path, _main: True)}
    assert together == {"Movie.mkv": ("Movie.en.srt",), "Page.html": ("Page_files",), "lonely.srt": (),
                        "photo.jpg.xmp": ()}
    assert len(list(Walk(tmp_path))) == 6  # everybody else still sees every file
    assert set(companions_in(str(tmp_path))) == {fileops.path_key(str(tmp_path / name)) for name in
                                                 ("Movie.mkv", "Page.html")}


def test_companions_stay_with_a_main_file_that_is_left_alone(tmp_path):
    put(tmp_path, "Movie.mkv", "Movie.srt", "other.txt", ".unifile_ignore")
    (tmp_path / ".unifile_ignore").write_text("*.mkv\n", encoding="utf-8")
    skipped = Skipped()
    walk = Walk(tmp_path, skipped=skipped, together=lambda _path, _main: True)
    assert [found.name for found in walk] == ["other.txt"]
    assert [(Path(item.path).name, item.detail) for item in skipped.items if item.reason == "ignored"] == [
        ("Movie.mkv", ""), ("Movie.srt", "Stays with Movie.mkv")]


# Moving them -------------------------------------------------------------------
def test_a_set_gets_one_number_and_comes_back_in_one_step(tmp_path, history):
    home, out = put(tmp_path / "in", "Movie.mkv", "Movie.en.srt", "Movie.nfo"), tmp_path / "out"
    put(out, "Film.nfo", "Film (2).en.srt")
    before, taken = tree(home), tree(out)
    with Journal("test", str(home)) as journal:
        moves = journal.move_set(str(home / "Movie.mkv"), str(out / "Film.mkv"),
                                 [str(home / "Movie.en.srt"), str(home / "Movie.nfo"), str(home / "gone.srt")])
    assert [Path(new).name for _old, new in moves] == ["Film (3).mkv", "Film (3).en.srt", "Film (3).nfo"]
    assert tree(out) == {**taken, "Film (3).mkv": "Movie.mkv", "Film (3).en.srt": "Movie.en.srt",
                         "Film (3).nfo": "Movie.nfo"} and tree(home) == {}
    assert replay_operation_log()["restored"] == 3
    assert tree(home) == before and tree(out) == taken


def test_a_set_stays_whole_when_one_file_cannot_go(tmp_path, history, monkeypatch):
    home, out = put(tmp_path / "in", "Movie.mkv", "Movie.en.srt", "Movie.nfo"), tmp_path / "out"
    before, real = tree(home), fileops.move_file

    def stuck(src, dst):
        if src.endswith(".nfo"):
            raise fileops.FileBusy("Movie.nfo is open in another program.")
        real(src, dst)

    monkeypatch.setattr(fileops, "move_file", stuck)
    with Journal("test", str(home)) as journal:
        with pytest.raises(StepError, match="Movie.nfo is open"):
            journal.move_set(str(home / "Movie.mkv"), str(out / "Movie.mkv"),
                             [str(home / "Movie.en.srt"), str(home / "Movie.nfo")])
        assert journal.ops == []
    assert tree(home) == before and not out.exists()


def test_a_saved_page_keeps_its_name(tmp_path, history):
    home, out = put(tmp_path / "in", "Page.html", "Page_files/logo.png"), tmp_path / "out"
    before, along = tree(home), [str(home / "Page_files")]
    with Journal("test", str(home)) as journal:
        journal.move_set(str(home / "Page.html"), str(out / "Recipe.html"), along)
    assert tree(out) == {"Page.html": "Page.html", "Page_files/logo.png": "Page_files/logo.png"}
    assert replay_operation_log()["restored"] == 2
    assert tree(home) == before
    put(out, "Page_files/other.png")
    with Journal("test", str(home)) as journal, pytest.raises(NameTaken, match="Page_files is already there"):
        journal.move_set(str(home / "Page.html"), str(out / "Page.html"), along)
    assert tree(home) == before and tree(out) == {"Page_files/other.png": "Page_files/other.png"}


def test_a_folder_goes_to_another_drive_whole_or_not_at_all(tmp_path, monkeypatch):
    put(tmp_path, "Page_files/a.png", "Page_files/css/b.css", "Page_files/z.png")
    before, real = tree(tmp_path), fileops.move_file
    monkeypatch.setattr(fileops, "_rename_new", lambda src, dst: (_ for _ in ()).throw(OSError(errno.EXDEV, "drives"))
                        if os.path.isdir(src) else os.rename(src, dst))

    def stuck(src, dst):
        if src.endswith("b.css"):
            raise fileops.FileBusy("b.css is open in another program.")
        real(src, dst)

    monkeypatch.setattr(fileops, "move_file", stuck)
    with pytest.raises(fileops.FileBusy):
        fileops.move_folder(str(tmp_path / "Page_files"), str(tmp_path / "out"))
    assert tree(tmp_path) == before
    monkeypatch.setattr(fileops, "move_file", real)
    fileops.move_folder(str(tmp_path / "Page_files"), str(tmp_path / "out"))
    assert tree(tmp_path) == {name.replace("Page_files", "out"): text for name, text in before.items()}


# Every mode ---------------------------------------------------------------------
DOWNLOADS = ("Movie.mkv", "Movie.en.srt", "IMG_0001.HEIC", "IMG_0001.MOV", "IMG_0001.AAE", "Page.html",
             "Page_files/logo.png", "lonely.srt")


def test_the_main_window_sorts_them_together(tmp_path, history, qtbot, monkeypatch):
    from unifile.main_window import UniFile

    home, out = put(tmp_path / "in", *DOWNLOADS), tmp_path / "out"
    window = UniFile()
    qtbot.addWidget(window)
    window.cmb_op.setCurrentIndex(window.OP_FILES)
    monkeypatch.setattr(window, "_pc_dst_for", lambda category: str(out / category))
    window.file_items, window._files_dest_paths = [], {}
    worker = window.worker = workers.ScanFilesWorker(str(home), str(out), window._pc_categories, scan_depth=3,
                                                     include_folders=False)
    log = []
    worker.log.connect(log.append)
    worker.result_ready.connect(window._on_files_result)
    worker.run()
    items = {item.name: item for item in window.file_items}
    assert sorted(items) == ["IMG_0001.HEIC", "Movie.mkv", "Page.html", "lonely.srt"]
    assert "  Kept together: 4 subtitles, sidecars and the like go with their main file" in log
    assert "Goes along: Movie.en.srt" in items["Movie.mkv"].detail
    before = tree(home)
    results = []
    apply = workers.ApplyFilesWorker(list(enumerate(window.file_items)))
    apply.finished.connect(lambda ok, err, _ops: results.append((ok, err)))
    apply.run()
    assert results == [(4, 0)] and tree(home) == {}
    # The usual template puts the date in front, except for a saved page.
    today = f"{date.fromtimestamp((out / 'Code' / 'Page.html').stat().st_mtime):%Y-%m-%d}_"
    assert tree(out) == {
        f"Videos/{today}Movie.mkv": "Movie.mkv", f"Videos/{today}Movie.en.srt": "Movie.en.srt",
        **{f"Images/{today}{name}": name for name in ("IMG_0001.HEIC", "IMG_0001.MOV", "IMG_0001.AAE")},
        "Code/Page.html": "Page.html", "Code/Page_files/logo.png": "Page_files/logo.png",
        "Documents/lonely.srt": "lonely.srt"}
    assert replay_operation_log()["restored"] == 8 and tree(home) == before


def test_a_renamed_item_takes_its_companions_new_names_and_a_raw_pair(tmp_path, history):
    home, out = put(tmp_path / "in", "DSC_1.ARW", "DSC_1.JPG", "DSC_1.xmp", "DSC_1.JPG.xmp"), tmp_path / "out"
    worker = workers.ScanFilesWorker(str(home), "", [], include_folders=False)
    (path, _folder), = worker._collect(home)
    item = FileItem()
    item.name = item.display_name = path.name
    item.full_src, item.full_dst = str(path), str(out / "Beach.ARW")
    item.metadata = {"raw_family_paths": [str(home / "DSC_1.ARW"), str(home / "DSC_1.JPG")]}
    item.companions = worker.companions[str(path)]
    workers.ApplyFilesWorker([(0, item)]).run()
    assert tree(out) == {"Beach.ARW": "DSC_1.ARW", "Beach.JPG": "DSC_1.JPG", "Beach.xmp": "DSC_1.xmp",
                         "Beach.JPG.xmp": "DSC_1.JPG.xmp"}


def test_a_scan_for_subtitles_only_still_finds_them(tmp_path):
    put(tmp_path, "Movie.mkv", "Movie.en.srt")
    worker = workers.ScanFilesWorker(str(tmp_path), "", [], include_folders=False, ext_filter={".srt"})
    assert [path.name for path, _folder in worker._collect(tmp_path)] == ["Movie.en.srt"] and worker.companions == {}


def test_the_command_line_sorts_them_together(tmp_path, history):
    home, out = put(tmp_path / "in", *DOWNLOADS), tmp_path / "out"
    before = tree(home)
    result = cli_scan.scan_directory(home, destination=out)
    planned = {item["name"]: [Path(other["dst"]).name for other in item.get("companions", [])]
               for item in result["items"]}
    assert planned["Movie.mkv"] == ["Movie.en.srt"] and planned["Page.html"] == ["Page_files"]
    assert sorted(planned["IMG_0001.HEIC"]) == ["IMG_0001.AAE", "IMG_0001.MOV"] and tree(home) == before
    cli_scan.scan_directory(home, destination=out, apply_rules=True)
    where = {path.name: path.parent for path in out.rglob("*") if path.is_file()}
    assert where["Movie.en.srt"] == where["Movie.mkv"] and where["IMG_0001.MOV"] == where["IMG_0001.HEIC"]
    assert where["logo.png"] == where["Page.html"] / "Page_files"
    replay_operation_log()
    assert tree(home) == before


def test_an_approved_plan_names_and_moves_every_companion(tmp_path, history):
    home, out = put(tmp_path / "in", "Page.html", "Page_files/logo.png", "Movie.mkv", "Movie.srt"), tmp_path / "out"
    before = tree(home)
    plan = action_plan.action_plan_from_scan_result(cli_scan.scan_directory(home, destination=out))
    reasons = {Path(action["source"]).name: action["reason"] for action in plan["actions"]}
    assert reasons["Page_files"] == "Goes with Page.html" and reasons["Movie.srt"] == "Goes with Movie.mkv"
    result = action_plan.apply_action_plan(plan, approved=True)
    assert result["errors"] == [] and sorted(tree(out).values()) == sorted(before.values())
    replay_operation_log()
    assert tree(home) == before


def test_watching_waits_for_the_subtitles_too(tmp_path, history):
    home, out = tmp_path / "in", tmp_path / "out"
    home.mkdir()
    daemon = cli_watch.WatchDaemon(home, destination=out, apply_rules=True, settle_seconds=5)
    assert daemon.poll_once(100.0) == []
    put(home, "Movie.mkv", "Movie.srt")
    assert daemon.poll_once(101.0) == []
    (home / "Movie.srt").write_text("still being written", encoding="utf-8")
    assert daemon.poll_once(106.5) == []
    assert daemon.poll_once(110.0) == []
    (event,) = daemon.poll_once(112.0)
    assert event["action"] == "moved" and tree(home) == {}
    assert sorted(path.name for path in out.rglob("*.*")) == ["Movie.mkv", "Movie.srt"]


# Folder Rules ---------------------------------------------------------------------
VIDEOS = [("extension", "is", "mkv")]


def test_rules_move_and_rename_a_set_and_undo_it_as_one(box):
    for name in ("Movie.mkv", "Movie.en.srt", "Movie.nfo", "lonely.srt"):
        box.file(name, name)
    before = tree(box.inbox)
    plan, result = box.run(rule(VIDEOS, move("Videos"), rename("Heat")))
    assert [(Path(item.path).name, item.status) for item in plan.files] == [("lonely.srt", "nothing"),
                                                                            ("Movie.mkv", "ready")]
    assert result.summary() == "Inbox: 1 file organized."
    assert tree(box.inbox) == {"Videos/Heat.mkv": "Movie.mkv", "Videos/Heat.en.srt": "Movie.en.srt",
                               "Videos/Heat.nfo": "Movie.nfo", "lonely.srt": "lonely.srt"}
    steps = box.service.activity.steps()
    assert [step["message"] for step in steps] == ["Moved with Movie.mkv.", "Moved with Movie.mkv.", ""]
    undone = box.service.undo(origins={str(box.inbox / "Movie.mkv")})
    assert undone.problems == [] and tree(box.inbox) == before | {"Videos/": None}


def test_a_second_move_takes_them_along_again(box):
    box.file("Movie.mkv"), box.file("Movie.srt")
    box.run(rule(VIDEOS, move("A"), {"type": "copy", "folder": "Backup"}, move("B"), rename("Heat")))
    assert box.tree() == ["B/Heat.mkv", "B/Heat.srt", "Backup/Movie.mkv"]
    box.service.undo()
    assert box.tree() == ["Movie.mkv", "Movie.srt"]


@pytest.mark.parametrize(("clash", "status", "expected"), [
    ("number", "ready", {"Videos/Movie (1).mkv": "new", "Videos/Movie (1).srt": "new", "Videos/Movie.srt": "old"}),
    ("skip", "blocked", {"Movie.mkv": "new", "Movie.srt": "new", "Videos/Movie.srt": "old"}),
    ("replace", "ready", {"Videos/Movie.mkv": "new", "Videos/Movie.srt": "new"}),
])
def test_a_taken_companion_name_counts_like_the_files_own(box, clash, status, expected):
    box.file("Movie.mkv", "new"), box.file("Movie.srt", "new"), box.file("Videos/Movie.srt", "old", days_old=2)
    before = tree(box.inbox)
    plan, _result = box.run(rule(VIDEOS, move("Videos", clash)))
    assert [item.status for item in plan.files] == [status] and tree(box.inbox) == expected
    if status == "blocked":
        assert plan.files[0].message == "Movie.srt is already there."
    else:
        assert box.service.undo().problems == []
    assert tree(box.inbox) == before


def test_a_rule_for_subtitles_gets_them(box):
    for name in ("Movie.mkv", "Movie.srt", "Movie.nfo"):
        box.file(name)
    subtitles = rule([("extension", "one_of", "srt, ass")], move("Subtitles"))
    box.run(rule(VIDEOS, move("Videos")), subtitles)
    assert box.tree() == ["Subtitles/Movie.srt", "Videos/Movie.mkv", "Videos/Movie.nfo"]


def test_a_rule_for_both_and_a_rule_about_the_name_keep_them_together(box):
    for name in ("Movie.mkv", "Movie.srt", "Movie.nfo"):
        box.file(name)
    box.run(rule([("extension", "one_of", "mkv, srt")], rename("{counter} {name}"), move("Videos")),
            rule([("filename", "contains", "movie")], move("Other")))
    assert box.tree() == ["Videos/1 Movie.mkv", "Videos/1 Movie.nfo", "Videos/1 Movie.srt"]


def test_a_live_photo_stays_whole_next_to_a_rule_for_videos(box):
    box.file("IMG_0001.HEIC"), box.file("IMG_0001.MOV"), box.file("IMG_0002.MOV")
    box.run(rule([("extension", "is", "mov")], move("Videos")), rule([("extension", "is", "heic")], move("Photos")))
    assert box.tree() == ["Photos/IMG_0001.HEIC", "Photos/IMG_0001.MOV", "Videos/IMG_0002.MOV"]


def test_a_rule_can_name_the_endings_through_a_shared_list(box):
    box.file("Movie.mkv"), box.file("Movie.srt")
    ruleset = box.rules(rule(VIDEOS, move("Videos")), rule([("extension", "one_of", "{list:subs}")], move("Subtitles")))
    document = box.service.document()
    document["lists"] = [{"name": "subs", "items": "srt"}]
    box.service.store.save(document)
    ruleset = box.service.document()["sets"][0]
    plan, _result = box.service.organize(ruleset)
    assert plan.problems == [] and box.tree() == ["Subtitles/Movie.srt", "Videos/Movie.mkv"]


def test_a_skipped_companion_stays_where_it_is(box):
    for name in ("Movie.mkv", "Movie.srt", "Movie.nfo"):
        box.file(name)
    ruleset = box.rules(rule(VIDEOS, move("Videos")), skip=["*.nfo"])
    path = str(box.inbox / "Movie.mkv")
    for files in (None, [(path, os.lstat(path))]):  # the watcher hands over the files it saw
        (step,) = next(item for item in box.service.preview(ruleset, files=files).files if item.path == path).steps
        assert [Path(entry[0]).name for entry in step.along] == ["Movie.srt"]


def test_rules_keep_the_name_of_a_saved_page(box):
    box.file("Page.html"), box.file("Page_files/logo.png")
    plan, _result = box.run(rule([("extension", "is", "html")], rename("Recipe")))
    assert plan.files[0].message == "A saved page keeps its name, or it would lose the folder with its pictures."
    box.run(rule([("extension", "is", "html")], rename("Recipe"), move("Pages")))
    assert box.tree() == ["Pages/Page.html", "Pages/Page_files/logo.png"]
    box.service.undo()
    assert box.tree() == ["Page.html", "Page_files/logo.png"]
    box.file("Pages/Page_files/other.png")
    plan, _result = box.run(rule([("extension", "is", "html")], move("Pages")), redo=True)
    assert plan.files[0].status == "blocked" and "can't get another name" in plan.files[0].message
    assert box.tree() == ["Page.html", "Page_files/logo.png", "Pages/Page_files/other.png"]


def test_a_rule_moves_nothing_when_a_companion_is_in_use(box, monkeypatch):
    for name in ("Movie.mkv", "Movie.nfo", "Movie.srt"):
        box.file(name)
    real = fileops.move_file

    def stuck(src, dst):
        if src.endswith("Movie.srt"):
            raise fileops.FileBusy("Movie.srt is open in another program.")
        real(src, dst)

    monkeypatch.setattr(runner.fileops, "move_file", stuck)
    _plan, result = box.run(rule(VIDEOS, move("Videos")))
    assert result.busy == [str(box.inbox / "Movie.mkv")] and box.service.activity.steps() == []
    assert box.tree() == ["Movie.mkv", "Movie.nfo", "Movie.srt"]


def test_the_preview_says_what_goes_along(box):
    from unifile.cli_folder_rules import describe_step, plan_report

    for name in ("Movie.mkv", "Movie.srt", "Movie.nfo"):
        box.file(name)
    plan = box.service.preview(box.rules(rule(VIDEOS, move("Videos"))))
    (step,) = plan.ready[0].steps
    assert describe_step(step, str(box.inbox)) == f"move to {os.path.join('Videos', 'Movie.mkv')}, along with " \
                                                  "Movie.nfo and Movie.srt"
    (shown,) = next(item for item in plan_report(plan)["files"] if item["steps"])["steps"]
    assert [Path(entry["to"]).name for entry in shown["companions"]] == ["Movie.nfo", "Movie.srt"]
    box.file("Movie.de.srt"), box.file("Movie.fr.srt")
    (step,) = box.service.preview(plan.ruleset).ready[0].steps
    assert describe_step(step, str(box.inbox)).endswith("along with Movie.de.srt, Movie.fr.srt and 2 more")


def test_a_run_that_waited_for_an_answer_takes_them_along(box):
    from unifile.folder_rules.runner import AUTO

    for name in ("a.mkv", "a.srt", "b.mkv"):
        box.file(name)
    box.run(rule(VIDEOS, move("Videos")), trigger=AUTO, limit=1)
    (held,) = box.service.held_runs()
    box.service.answer_held(held, run=True)
    assert box.tree() == ["Videos/a.mkv", "Videos/a.srt", "Videos/b.mkv"]


def test_a_watched_folder_waits_until_the_subtitles_are_done(box):
    from unifile.folder_rules.service import FolderWatcher

    box.rules(rule(VIDEOS, move("Videos")), watch=True, settle=5, new_only=False)
    now = [100.0]
    watcher = FolderWatcher(box.service, clock=lambda: now[0])

    def after(seconds):
        now[0] += seconds
        watcher.tick()
        return box.tree()

    box.file("Movie.mkv"), box.file("Movie.srt")
    before = after(0)
    (box.inbox / "Movie.srt").write_text("still being written", encoding="utf-8")
    assert after(6) == before and after(3) == before
    assert after(3) == ["Videos/Movie.mkv", "Videos/Movie.srt"]


def test_a_saved_layout_brings_back_a_page_with_its_folder(box):
    box.file("Page.html"), box.file("Page_files/logo.png"), box.file("Movie.mkv"), box.file("Movie.srt")
    before = box.tree()
    away = box.root / "away"
    ruleset = box.rules(rule([("any", "always")], move(str(away))), subfolders=True)
    box.service.save_layout(ruleset)
    box.service.organize(ruleset)
    assert box.tree() == [] and len(box.tree(away)) == 4
    layout = box.service.activity.layouts(ruleset["id"])[0]
    assert box.service.restore_layout(ruleset, layout).problems == [] and box.tree() == before


# A copy that isn't there any more --------------------------------------------------
@pytest.mark.parametrize("action", [{"type": "copy", "folder": "Backup"}, compress("Backup")], ids=["copy", "zip"])
@pytest.mark.parametrize("change", ["gone", "other", "same"])
def test_the_original_is_recycled_only_while_its_copy_is_there(box, action, change):
    source = box.file("notes.txt", "important")
    box.run(rule([("extension", "is", "txt")], action))
    (copy,) = (box.inbox / "Backup").iterdir()
    ruleset = box.rules(rule([("extension", "is", "txt")], action, RECYCLE))
    plan = box.service.preview(ruleset)
    assert [step.op for step in plan.ready[0].steps] == ["recycle"]
    stamp = os.stat(copy)
    if change == "gone":
        copy.unlink()
    elif change == "other":
        copy.write_bytes(b"?" * stamp.st_size)
        os.utime(copy, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    result = box.service.apply(plan)
    assert source.exists() == (change != "same")
    assert (result.changed, [path for path, _why in result.failed], result.done) == {
        "gone": ([str(source)], [], 0), "other": ([], [str(source)], 0), "same": ([], [], 1)}[change]
