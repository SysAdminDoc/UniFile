"""Similar videos: which ones belong together, and what FFmpeg is asked to do."""
import os
import random
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import Qt, QThread
from PyQt6.QtGui import qGray

from unifile import duplicates, similar_videos
from unifile.duplicate_store import DuplicateStore
from unifile.duplicates import ProgressiveDuplicateDetector, ScanCancelled
from unifile.similar_videos import RATE, Finder, Video, look_at

needs_ffmpeg = pytest.mark.skipif(not similar_videos.find_ffmpeg(), reason="FFmpeg isn't on this PC")
HOLIDAY = "mandelbrot=s=320x180:r=25"
PARTY = "testsrc2=s=320x180:r=25"
GARDEN = "life=s=32x18:r=3:mold=10:life_color=white:death_color=gray:seed=9:random_fill_ratio=0.3,scale=320:180,fps=25"
BLACK = "color=c=black:s=320x180:r=25"


def ffmpeg(*args):
    subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-y", *map(str, args)], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert args[-1].stat().st_size
    return args[-1]


def make(path, *args, codec="mpeg4"):
    """Make a clip. *args* are the input and what's done to it."""
    return ffmpeg(*args, "-c:v", codec, "-q:v", 6, "-pix_fmt", "yuvj420p" if codec == "mjpeg" else "yuv420p", path)


def drawn(source, seconds):
    return ["-f", "lavfi", "-t", seconds, "-i", source]


def black_then(source, seconds):
    return [*drawn(BLACK, 8), *drawn(source, seconds), "-filter_complex", "[0:v][1:v]concat=n=2[v]", "-map", "[v]"]


@pytest.fixture(scope="session")
def clips(tmp_path_factory):
    folder = tmp_path_factory.mktemp("clips")
    holiday = make(folder / "holiday.mp4", *drawn(HOLIDAY, 16))
    make(folder / "holiday small.avi", "-i", holiday, "-vf", "scale=160:90,fps=12", codec="mjpeg")
    make(folder / "holiday without the start and end.mp4", "-ss", "3.3", "-i", holiday, "-t", "9.5")
    make(folder / "holiday with bars.mkv", "-ss", "2", "-i", holiday, "-vf", "scale=320:180,pad=320:240:0:30")
    make(folder / "party.mp4", *drawn(PARTY, 16))
    make(folder / "garden.mp4", *drawn(GARDEN, 16))
    make(folder / "party after black.mp4", *black_then(PARTY, 5))
    make(folder / "garden after black.mp4", *black_then(GARDEN, 5))
    make(folder / "still.mp4", *drawn(f"{BLACK},drawbox=x=40:y=20:w=90:h=80:c=white:t=fill", 12))
    make(folder / "still small.mp4", "-i", folder / "still.mp4", "-vf", "scale=160:90")
    return folder


def look_for_copies(folder, **options):
    files = [(str(path), path.stat().st_size) for path in sorted(folder.iterdir())]
    detector = ProgressiveDuplicateDetector(enable_video=True, **options)
    detector.detect(files)
    return detector


def groups(found):
    by_number = {}
    for path, info in found.items():
        by_number.setdefault(info.group_id, set()).add(os.path.basename(path))
    return sorted(by_number.values(), key=len)


@needs_ffmpeg
def test_other_sizes_formats_and_trimmed_copies_are_one_group_and_nothing_else_is(clips):
    found = look_for_copies(clips).dup_map
    assert groups(found) == [{"holiday.mp4", "holiday small.avi", "holiday without the start and end.mp4",
                              "holiday with bars.mkv"}]
    assert {info.kind for info in found.values()} == {"Video"} and all(info.is_perceptual for info in found.values())
    assert found[str(clips / "holiday.mp4")].pixels == 320 * 180
    assert all(info.bitrate for info in found.values())


@needs_ffmpeg
def test_a_trimmed_copy_is_lined_up_with_the_whole_one(clips):
    finder = Finder()
    for name in ("holiday.mp4", "holiday without the start and end.mp4", "holiday with bars.mkv"):
        finder.add(name, look_at(str(clips / name)))
    shifts = {name: shift / RATE for name, (_alike, shift) in finder.matches["holiday.mp4"].items()}
    assert shifts["holiday without the start and end.mp4"] == pytest.approx(3.3, abs=0.3)
    assert shifts["holiday with bars.mkv"] == pytest.approx(2, abs=0.3)


def made_up(seed, seconds, each=2, spot=None):
    """Return the looks of a video with something new every *each* looks, in front of the same *spot* if there's one."""
    chance = random.Random(seed)
    looks = {}
    for slot in range(seconds * RATE):
        if slot % each == 0:
            bits, clear = spot or (chance.getrandbits(112), chance.getrandbits(112) | chance.getrandbits(112))
            for _step in range(12 if spot else 0):
                bits ^= 1 << chance.randrange(112)
        looks[slot] = (bits & clear, clear)
    return looks


def joined(*parts):
    return dict(enumerate(look for looks in parts for look in looks.values()))


def together(*videos):
    """Return which ones of some videos made of *videos*, their looks, match each other."""
    finder = Finder()
    for number, looks in enumerate(videos):
        finder.add(str(number), Video(len(looks) / RATE, 640, 360, 900, looks))
    return {(int(name), int(other)) for name, others in finder.matches.items() for other in others if name < other}


def test_only_videos_that_share_nearly_all_of_it_belong_together():
    film, other = made_up(1, 40), made_up(2, 40)
    begins_alike = joined(made_up(1, 28), made_up(3, 12))  # 70% of it
    nearly_whole = joined(made_up(1, 37), made_up(4, 3))
    ends_there = dict(enumerate(list(film.values())[15 * RATE:]))
    assert together(film, other, begins_alike, nearly_whole, ends_there) == {(0, 3), (0, 4), (3, 4)}


def test_a_short_part_in_common_is_not_enough():
    ending = made_up(5, 15)
    assert together(joined(made_up(6, 30), ending), joined(ending, made_up(7, 30))) == set()


def test_two_recordings_from_the_same_spot_are_two_videos():
    """Everything is alike there, whichever moments are compared. A copy is alike at the right moments only."""
    spot = made_up(8, 1)[0]
    first, second = made_up(9, 40, spot=spot), made_up(10, 40, spot=spot)
    assert min(similar_videos.likeness(first[slot], second[slot]) for slot in first) > 0.6
    assert together(first, second, dict(enumerate(list(first.values())[10 * RATE:]))) == {(0, 2)}


def test_the_same_titles_do_not_make_it_the_same_video():
    titles = made_up(11, 28, each=7 * RATE)  # four of them, seven seconds each
    assert together(joined(titles, made_up(12, 4)), joined(titles, made_up(13, 4))) == set()


@needs_ffmpeg
def test_half_of_a_long_video_is_found_without_going_through_all_of_it(tmp_path, monkeypatch):
    whole = make(tmp_path / "film.mp4", *drawn("mandelbrot=s=160x90:r=5:end_pts=1000", 200))
    half = make(tmp_path / "half of it.mp4", "-ss", "50", "-i", whole, "-t", "105", "-vf", "scale=128:72")
    monkeypatch.setattr(similar_videos, "_WHOLE", 60)
    monkeypatch.setattr(similar_videos, "_MOMENTS", 40)
    looks = {path.name: look_at(str(path)) for path in (whole, half)}
    assert all(len(video.looks) < video.seconds * RATE / 2 for video in looks.values())
    finder = Finder()
    for name, video in looks.items():
        finder.add(name, Video.unpack(video.pack()))
    assert finder.matches["film.mp4"]["half of it.mp4"][1] == pytest.approx(50 * RATE, abs=1)


@needs_ffmpeg
def test_a_video_that_did_not_change_is_not_decoded_again(clips, tmp_path, monkeypatch):
    folder = tmp_path / "videos"
    folder.mkdir()
    for name in ("holiday.mp4", "holiday small.avi", "party.mp4"):
        shutil.copy(clips / name, folder / name)
    looked = []
    monkeypatch.setattr(similar_videos, "look_at",
                        lambda path, *rest: looked.append(os.path.basename(path)) or look_at(path, *rest))
    results = []
    for _scan in range(2):
        with DuplicateStore(str(tmp_path / "scans.sqlite3")) as store:
            results.append(groups(look_for_copies(folder, store=store).dup_map))
    assert results == [[{"holiday.mp4", "holiday small.avi"}]] * 2
    assert sorted(looked) == ["holiday small.avi", "holiday.mp4", "party.mp4"]


@needs_ffmpeg
def test_a_scan_that_is_stopped_ends_ffmpeg_and_keeps_what_it_found(clips, tmp_path, monkeypatch):
    folder = tmp_path / "videos"
    folder.mkdir()
    for name in ("holiday.mp4", "holiday small.avi"):
        shutil.copy(clips / name, folder / name)
    shutil.copy(clips / "party.mp4", folder / "z endless.mp4")
    started, stop, real = [], threading.Event(), subprocess.Popen

    def start(command, **options):
        if command[0] == similar_videos.find_ffmpeg()[0] and "z endless.mp4" in command[command.index("-i") + 1]:
            command = [command[0], "-nostdin", "-v", "error", "-re", *drawn(BLACK, "600"), "-f", "null", "-"]
            started.append(real(command, **options))
            stop.set()
            return started[0]
        return real(command, **options)

    monkeypatch.setattr(similar_videos.subprocess, "Popen", start)
    detector = ProgressiveDuplicateDetector(enable_video=True)
    begun = time.monotonic()
    with pytest.raises(ScanCancelled):
        detector.detect([(str(path), path.stat().st_size) for path in sorted(folder.iterdir())], cancel=stop.is_set)
    assert started[0].poll() is not None
    assert time.monotonic() - begun < 60
    assert groups(detector.dup_map) == [{"holiday.mp4", "holiday small.avi"}]


def test_nothing_is_started_without_ffmpeg(tmp_path, monkeypatch):
    for name in ("a.mp4", "b.mp4"):
        (tmp_path / name).write_text(name)
    monkeypatch.setattr(similar_videos.shutil, "which", lambda name: "C:/tools/ffmpeg.exe" if name == "ffmpeg" else None)
    monkeypatch.setattr(similar_videos.subprocess, "Popen", lambda *_args, **_options: pytest.fail("it was started"))
    log = []
    detector = ProgressiveDuplicateDetector(enable_video=True)
    assert detector.detect([(str(tmp_path / name), 5) for name in ("a.mp4", "b.mp4")], log_cb=log.append) == {}
    assert "  [DEDUP] Stage 8: Skipped (FFmpeg isn't on this PC)" in log


def test_ffmpeg_only_reads_the_file_and_opens_no_window(monkeypatch):
    calls = []

    def start(command, **options):
        calls.append((command, options))
        raise OSError("not really")

    monkeypatch.setattr(similar_videos, "find_ffmpeg", lambda: ("ffmpeg", "ffprobe"))
    monkeypatch.setattr(similar_videos.subprocess, "Popen", start)
    assert similar_videos.grab("C:/a & b/%x%.mp4", 2, ["-f", "rawvideo"], lambda: None, 5) == b""
    (command, options), = calls
    assert command[command.index("-i") - 4:command.index("-i") + 2] == [
        "-protocol_whitelist", "file", "-ss", "2.000", "-i", "C:/a & b/%x%.mp4"]
    assert "shell" not in options and options["stdin"] == subprocess.DEVNULL
    if os.name == "nt":
        assert options["creationflags"] & subprocess.CREATE_NO_WINDOW


def test_ffmpeg_is_given_up_on_when_it_hangs(monkeypatch):
    waits = []

    class Stuck:
        killed = False

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            assert self.killed

        def communicate(self, timeout):
            waits.append(timeout)
            time.sleep(0.01)
            raise subprocess.TimeoutExpired("ffmpeg", timeout)

        def poll(self):
            return 0 if self.killed else None

        def kill(self):
            self.killed = True

    grab = similar_videos.grab
    monkeypatch.setattr(similar_videos, "find_ffmpeg", lambda: ("ffmpeg", "ffprobe"))
    monkeypatch.setattr(similar_videos.subprocess, "Popen", lambda *_args, **_options: Stuck())
    with pytest.raises(TimeoutError):
        similar_videos.grab("a.mp4", 0, [], lambda: None, 0.05)
    assert waits
    monkeypatch.setattr(similar_videos.MetadataExtractor, "_extract_video", lambda _path: {"width": 10, "duration": 9_000})
    monkeypatch.setattr(similar_videos, "grab", lambda *args: waits.append(args) or grab(*args[:4], 0.05))
    waits.clear()
    assert similar_videos.video_of("a.mp4", lambda path, _kind, compute: compute(path)) is None
    assert len([wait for wait in waits if isinstance(wait, tuple)]) == 1  # not once for every look


def test_typescript_is_not_taken_for_a_recording(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(similar_videos.MetadataExtractor, "_extract_video", lambda path: asked.append(path) or {})
    for name, content in {"app.ts": b"import x from 'y'\n", "short.mts": b"a", "tv.ts": b"G\x40" + bytes(186),
                          "camera.MTS": bytes(4) + b"G" + bytes(187)}.items():
        (tmp_path / name).write_bytes(content)
        assert look_at(str(tmp_path / name)) is None
    assert [os.path.basename(path) for path in asked] == ["tv.ts", "camera.MTS"]


@needs_ffmpeg
def test_the_size_is_that_of_the_video_and_not_of_its_cover(clips, tmp_path):
    cover = ffmpeg(*drawn("color=s=600x900", 1), "-frames:v", 1, tmp_path / "cover.png")
    film = ffmpeg("-i", clips / "party.mp4", "-i", cover, "-map", "0:v", "-map", "1:v", "-c", "copy",
                  "-disposition:v:1", "attached_pic", tmp_path / "film.mp4")
    assert (video := look_at(str(film))) and (video.width, video.height) == (320, 180)


# In the panel


@pytest.fixture
def panel(history, tmp_path, monkeypatch, qtbot):
    from unifile import duplicate_store, keep_rules
    from unifile.dialogs import duplicates
    monkeypatch.setattr(duplicates, "is_protected", lambda _path: False)
    monkeypatch.setattr(keep_rules, "_RULES_FILE", str(tmp_path / "keep_rules.json"))
    monkeypatch.setattr(duplicate_store, "_DB_FILE", str(tmp_path / "scans" / "scans.sqlite3"))
    made = duplicates.DuplicatePanel()
    qtbot.addWidget(made)
    yield made
    made.stop()


def scan(panel, qtbot, folder):
    panel.txt_path.setText(str(folder))
    panel._start_scan()
    qtbot.waitUntil(panel.btn_scan.isEnabled, timeout=60_000)


def boxes(panel):
    """Return the state of every tick box in the list by file name."""
    return {os.path.basename(path): row.checkState(0) == Qt.CheckState.Checked
            for group in panel._all_groups() for row, path, _info in panel._rows(group)}


@needs_ffmpeg
def test_similar_videos_are_only_ticked_by_hand_and_never_linked(clips, tmp_path, panel, qtbot, monkeypatch):
    from unifile.dialogs.duplicates import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    folder = tmp_path / "videos"
    folder.mkdir()
    for name in ("holiday.mp4", "holiday without the start and end.mp4"):
        shutil.copy(clips / name, folder / name)
    for name in ("a.txt", "b.txt"):
        (folder / name).write_text("text" * 500)
    os.utime(folder / "b.txt", (1_700_000_000, 1_700_000_000))  # the newest one is kept
    scan(panel, qtbot, folder)
    assert not any(boxes(panel).values()) and len(boxes(panel)) == 2  # it's off until it's asked for
    assert panel.btn_frames.isHidden()

    panel.chk_video.setChecked(True)
    scan(panel, qtbot, folder)
    assert not any(boxes(panel).values()) and len(boxes(panel)) == 4
    assert not panel.btn_frames.isHidden()
    panel._auto_select()
    assert sorted(name for name, on in boxes(panel).items() if on) == ["b.txt"]
    assert "Similar videos weren't ticked" in panel.lbl_status.text()

    panel.cmb_type_filter.setCurrentIndex(panel.cmb_type_filter.findData("Video"))
    group, = panel._visible_groups()
    trimmed = next(row for row, path, info in panel._rows(group) if not info.is_original)
    trimmed.setCheckState(0, Qt.CheckState.Checked)
    panel.cmb_action.setCurrentIndex(2)
    panel._apply_action()
    qtbot.waitUntil(lambda: panel._action_worker is None, timeout=20_000)
    assert "a link would replace it" in trimmed.text(4)
    assert (folder / "holiday.mp4").stat().st_nlink == 1
    panel.cmb_type_filter.setCurrentIndex(panel.cmb_type_filter.findData("Exact"))
    assert panel.btn_frames.isHidden()


@needs_ffmpeg
def test_the_same_moments_are_shown_and_a_tick_there_is_a_tick_in_the_list(clips, tmp_path, panel, qtbot):
    from unifile.dialogs.video_frames import VideoFramesDialog
    folder = tmp_path / "videos"
    folder.mkdir()
    for name in ("holiday.mp4", "holiday without the start and end.mp4"):
        shutil.copy(clips / name, folder / name)
    panel.chk_video.setChecked(True)
    scan(panel, qtbot, folder)
    group, = panel._video_groups()
    dialog = VideoFramesDialog([(1, panel._rows(group))], 0, panel)
    qtbot.addWidget(dialog)
    pictures = {}
    dialog._worker.frame.connect(lambda place, moment, when, picture: pictures.__setitem__((place, moment), (when, picture)))
    qtbot.waitUntil(lambda: len(pictures) == 12, timeout=60_000)
    names = [os.path.basename(path) for _row, path, _info in panel._rows(group)]
    whole, trimmed = names.index("holiday.mp4"), names.index("holiday without the start and end.mp4")

    def gray(place, moment):
        small = pictures[place, moment][1].scaled(8, 8, transformMode=Qt.TransformationMode.SmoothTransformation)
        return [qGray(small.pixel(x, y)) for x in range(8) for y in range(8)]

    def apart(first, second):
        return sum(abs(a - b) for a, b in zip(gray(*first), gray(*second), strict=True)) / 64

    for moment in range(6):
        assert apart((whole, moment), (trimmed, moment)) < 8
    assert apart((whole, 0), (trimmed, 5)) > 8
    assert "0:03 to 0:13 of the longest one" in dialog._about[trimmed][0].text()
    assert "160 x 90" not in dialog._about[whole][0].text() and "320 x 180" in dialog._about[whole][0].text()

    dialog.boxes[trimmed].setChecked(True)
    assert boxes(panel) == {"holiday.mp4": False, "holiday without the start and end.mp4": True}
    dialog.close()


def test_closing_the_frames_waits_for_what_is_still_being_read(tmp_path, monkeypatch, qtbot):
    from unifile import duplicate_store
    from unifile.dialogs import video_frames
    monkeypatch.setattr(duplicate_store, "_DB_FILE", str(tmp_path / "scans.sqlite3"))
    reading = []

    def read(path, _fact, keep_going):
        reading.append(os.path.basename(path))
        try:
            while True:
                keep_going()
                time.sleep(0.02)
        finally:
            time.sleep(0.5)  # FFmpeg takes a moment to end

    monkeypatch.setattr(video_frames, "video_of", read)
    groups = []
    for number, name in enumerate(("first.mp4", "second.mp4"), start=1):
        (tmp_path / name).write_bytes(b"x")
        groups.append((number, [(None, str(tmp_path / name), SimpleNamespace(stays=True, is_original=True, stamp=None))]))
    dialog = video_frames.VideoFramesDialog(groups)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: reading == ["first.mp4"])
    dialog.btn_next.click()
    qtbot.waitUntil(lambda: reading == ["first.mp4", "second.mp4"])
    workers = dialog.findChildren(QThread)
    dialog.close()
    running = [worker.isRunning() for worker in workers]
    for worker in workers:
        worker.wait(10_000)
    assert running == [False, False]


def test_the_option_is_off_and_says_why_without_ffmpeg(history, tmp_path, monkeypatch, qtbot):
    from unifile.dialogs.duplicates import DuplicatePanel
    monkeypatch.setattr(similar_videos, "find_ffmpeg", lambda: None)
    panel = DuplicatePanel()
    qtbot.addWidget(panel)
    assert not panel.chk_video.isEnabled() and not panel.chk_video.isChecked()
    assert panel.chk_video.text() == "Similar videos (needs FFmpeg)"
    assert "it isn't on this PC" in panel.chk_video.toolTip()
    panel.stop()


@needs_ffmpeg
def test_a_video_that_looks_like_one_with_exact_copies_is_mentioned(clips, tmp_path, panel, qtbot):
    trimmed = "holiday without the start and end.mp4"
    folder = tmp_path / "videos"
    folder.mkdir()
    for name in ("holiday.mp4", trimmed, "party.mp4"):
        shutil.copy(clips / name, folder / name)
    shutil.copy(clips / "holiday.mp4", folder / "holiday again.mp4")
    note = ("1 more video looks like one that has exact copies. "
            "Remove those copies and scan again to see it.")
    log = []
    detector = ProgressiveDuplicateDetector(enable_video=True)
    found = detector.detect([(str(path), path.stat().st_size) for path in folder.iterdir()], log_cb=log.append)
    assert groups(found) == [{"holiday.mp4", "holiday again.mp4"}]
    assert [line for line in log if note in line] == [f"  [DEDUP] Stage 8: {note}"]

    panel.chk_video.setChecked(True)
    scan(panel, qtbot, folder)
    assert sorted(boxes(panel)) == ["holiday again.mp4", "holiday.mp4"]
    assert note in panel.lbl_status.text()
    (folder / "holiday again.mp4").unlink()
    scan(panel, qtbot, folder)
    assert sorted(boxes(panel)) == [trimmed, "holiday.mp4"]
    assert "more video" not in panel.lbl_status.text()


@pytest.mark.parametrize("tool", ["ffprobe", "fpcalc"])
def test_tags_that_are_not_proper_text_do_not_stop_a_scan(monkeypatch, tool):
    answer = {"ffprobe": b'{"format": {"tags": {"title": "\x81"}}, "streams": [{"codec_type": "video", "width": 320}]}',
              "fpcalc": b"FILE=\x81\nDURATION=9\nFINGERPRINT=1,2,3\n"}[tool]
    run = subprocess.run
    monkeypatch.setattr(shutil, "which", lambda name: name)
    monkeypatch.setattr(duplicates, "_find_fpcalc", lambda: "fpcalc")
    monkeypatch.setattr(subprocess, "run", lambda _command, **options: run(
        [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({answer!r})"], **options))
    if tool == "ffprobe":
        assert similar_videos.MetadataExtractor._extract_video("a.mp4")["width"] == 320
    else:
        assert duplicates._audio_fingerprint("a.mp3") == (9, [1, 2, 3])
