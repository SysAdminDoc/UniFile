"""UniFile -- videos that show the same thing, also when one was made smaller, encoded again or trimmed.

A video is looked at four times a second, as small gray pictures without the black bars around them. What's kept of
each one is where it gets brighter and where darker. Two videos belong together when there's one shift in time at which
most of what they share looks alike. FFmpeg does the decoding. It isn't part of UniFile, so without it there's nothing
to compare with.
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import time
import zlib
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from unifile.metadata import _META_VIDEO_EXTS, MetadataExtractor

VIDEO_EXTS = _META_VIDEO_EXTS
RATE = 4           # looks a second
_WHOLE = 300       # seconds. Longer videos are looked at here and there, or one film would take minutes
_MOMENTS = 120     # single looks at a longer one, spread evenly
_STRETCHES = 4     # parts of it that are looked at without a gap, each long enough to hold a moment of any copy
_SIDE = 64         # width and height of the small pictures
_GRID = 8          # parts they're split into, each way
_DARK = 24         # a row or column that never gets brighter than this belongs to a black bar
_STEP = 3          # how much brighter one part has to be than the next to count
_PLAIN = 24        # with fewer steps than this a picture is too plain to go by
_ALIKE = 0.72      # how many of the steps two pictures have to share
_STILL = 0.88      # above this nothing has moved
_SHARED = 0.85     # how many of the compared looks have to be alike
_LOOKS = 8         # how many have to be compared at least
_SIGHTS = 5        # and how many different ones there have to be, or everything that hardly changes would match
_MEET = 3          # sights that have to agree on a shift before it's tried
_CROWD = 2_000     # a look that this many have in common, like a studio logo, says nothing
_HEAD = struct.Struct("<fIII")
_LOOK = struct.Struct("<I14s14s")

Look = tuple[int, int]  # one bit for each step between two parts: which way it goes, and whether it's clear


def find_ffmpeg() -> tuple[str, str] | None:
    """Return FFmpeg and FFprobe when both are on this PC."""
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    return (ffmpeg, ffprobe) if ffmpeg and ffprobe else None


@dataclass
class Video:
    """What's known about a video, and what it looks like at the times that were looked at."""
    seconds: float = 0.0
    width: int = 0
    height: int = 0
    bitrate: int = 0
    looks: dict[int, Look] = field(default_factory=dict)  # by the time, in quarters of a second

    @property
    def quality(self) -> tuple[int, int]:
        return self.width * self.height, self.bitrate

    def pack(self) -> bytes:
        return zlib.compress(_HEAD.pack(self.seconds, self.width, self.height, self.bitrate) + b"".join(
            _LOOK.pack(slot, bits.to_bytes(14, "big"), clear.to_bytes(14, "big"))
            for slot, (bits, clear) in self.looks.items()))

    @classmethod
    def unpack(cls, packed: bytes) -> Video:
        data = zlib.decompress(packed)
        return cls(*_HEAD.unpack_from(data), {
            slot: (int.from_bytes(bits, "big"), int.from_bytes(clear, "big"))
            for slot, bits, clear in _LOOK.iter_unpack(data[_HEAD.size:])})


def grab(path: str, start: float, output: list[str], keep_going: Callable[[], None], seconds: float) -> bytes:
    """Return what FFmpeg makes of a video from *start* on, or what it managed to until something went wrong.

    TimeoutError is raised when it takes longer than *seconds*.
    """
    tools = find_ffmpeg()
    if tools is None:
        return b""
    command = [tools[0], "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-ss", f"{start:.3f}", "-i", path,
               "-map", "0:V:0", *output, "-"]
    quiet = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, creationflags=quiet)
    except OSError:
        return b""
    with process:
        end = time.monotonic() + seconds
        try:
            while True:
                try:
                    return process.communicate(timeout=0.2)[0]
                except subprocess.TimeoutExpired:
                    keep_going()
                    if time.monotonic() > end:
                        raise TimeoutError(f"FFmpeg took too long with {path}") from None
        finally:
            if process.poll() is None:
                process.kill()


def _pictures(path: str, start: float, length: float, keep_going: Callable[[], None]) -> Iterator[tuple[int, bytes]]:
    """Yield the small gray pictures of a part of a video with their times. A *length* of 0 means one picture."""
    small = f"scale={_SIDE}:{_SIDE}:flags=area,format=gray"
    output = ["-t", f"{length:.3f}", "-vf", f"fps={RATE}:round=up,{small}"] if length else [
        "-frames:v", "1", "-vf", small]
    data = grab(path, start, [*output, "-f", "rawvideo"], keep_going, 60 + 4 * length)
    size = _SIDE * _SIDE
    for number in range(len(data) // size):
        yield round(start * RATE) + number, data[number * size:(number + 1) * size]


def _is_script(path: str) -> bool:
    """Return whether a file that's called like a recording is TypeScript. Recordings have a G every 188 bytes."""
    if not path.lower().endswith((".ts", ".mts")):
        return False
    with open(path, "rb") as file:
        return ord("G") not in file.read(5)[::4]


def look_at(path: str, keep_going: Callable[[], None] = lambda: None) -> Video | None:
    """Return what a video looks like, or None when there's no picture to be had from it."""
    about = {} if _is_script(path) else MetadataExtractor._extract_video(path)
    if not about.get("width"):
        return None
    seconds = about.get("duration", 0.0)
    pictures: dict[int, bytes] = {}
    if seconds <= _WHOLE:  # also when the length isn't known
        pictures.update(_pictures(path, 0, _WHOLE, keep_going))
        seconds = seconds or len(pictures) / RATE
    else:
        length = 2 * seconds / _MOMENTS
        parts = [((number + 0.5) * seconds / _STRETCHES - length / 2, length) for number in range(_STRETCHES)]
        for start, length in parts + [((number + 0.5) * seconds / _MOMENTS, 0) for number in range(_MOMENTS)]:
            keep_going()
            pictures.update(_pictures(path, round(start), length, keep_going))
    if not pictures:
        return None
    columns, rows = _edges(list(pictures.values()))
    bitrate = about.get("video_bitrate") or round(os.path.getsize(path) * 8 / 1000 / max(seconds, 0.1))
    return Video(seconds, about.get("width", 0), about.get("height", 0), bitrate,
                 {slot: _look(picture, columns, rows) for slot, picture in sorted(pictures.items())})


def video_of(path: str, fact: Callable, keep_going: Callable[[], None] = lambda: None) -> Video | None:
    """Return what a video looks like, from what *fact* remembers of it when it hasn't changed since."""
    def compute(path):
        try:
            video = look_at(path, keep_going)
        except OSError:  # it's gone, locked, or FFmpeg got stuck on it
            return b""
        return video.pack() if video else b""

    packed = fact(path, "video", compute)
    return Video.unpack(packed) if packed else None


def _edges(pictures: list[bytes]) -> tuple[list[int], list[int]]:
    """Return where the parts begin and end, across and down, leaving out bars that are black all the time."""
    some = pictures[::max(1, len(pictures) // 40)]
    brightest = bytes(map(max, *some)) if len(some) > 1 else some[0]
    edges = []
    for lines in ([brightest[number::_SIDE] for number in range(_SIDE)],
                  [brightest[number * _SIDE:(number + 1) * _SIDE] for number in range(_SIDE)]):
        lit = [number for number, line in enumerate(lines) if max(line) > _DARK]
        first, last = (lit[0], lit[-1] + 1) if lit else (0, _SIDE)
        if last - first < 2 * _GRID:
            first, last = 0, _SIDE
        edges.append([first + round(number * (last - first) / _GRID) for number in range(_GRID + 1)])
    return edges[0], edges[1]


def _look(picture: bytes, columns: list[int], rows: list[int]) -> Look:
    across = [slice(columns[number], columns[number + 1]) for number in range(_GRID)]
    parts = []
    for top, bottom in zip(rows, rows[1:], strict=False):
        lines = [picture[number * _SIDE:(number + 1) * _SIDE] for number in range(top, bottom)]
        parts.append([sum(sum(line[part]) for line in lines) / ((part.stop - part.start) * len(lines))
                      for part in across])
    steps = [second - first for row in parts for first, second in zip(row, row[1:], strict=False)]
    steps += [below - above for row, following in zip(parts, parts[1:], strict=False)
              for above, below in zip(row, following, strict=True)]
    bits = clear = 0
    for step in steps:
        bits = bits << 1 | (step >= _STEP)
        clear = clear << 1 | (abs(step) >= _STEP)
    return bits, clear


def likeness(first: Look, second: Look) -> float:
    """Return how many of the clear steps two looks share, from 0 to 1. It's 0 when both are too plain to tell."""
    either = (first[1] | second[1]).bit_count()
    if either < _PLAIN:
        return 0.0
    return (first[1] & second[1] & ~(first[0] ^ second[0])).bit_count() / either


def _is_plain(look: Look) -> bool:
    return look[1].bit_count() < _PLAIN


def _sights(video: Video) -> list[tuple[int, int, Look]]:
    """Return what there is to see one after the other: from when, until when, and what."""
    found: list[tuple[int, int, Look]] = []
    for slot, look in video.looks.items():
        if _is_plain(look):
            continue
        if found and found[-1][1] == slot - 1 and likeness(found[-1][2], look) >= _STILL:
            found[-1] = (found[-1][0], slot, found[-1][2])
        else:
            found.append((slot, slot, look))
    return found


def match(first: Video, second: Video, shift: int) -> tuple[float, float]:
    """Return how much of what two videos share looks alike when *second* starts *shift* looks into *first*.

    The second number says how close it is, to find the best of several shifts. Both are 0 when there isn't enough to
    go by.
    """
    begin, end = max(0, shift), min(first.seconds * RATE, second.seconds * RATE + shift)
    if end - begin < min(first.seconds, second.seconds) * RATE / 2:
        return 0.0, 0.0
    compared = alike = sights = 0
    close, last = 0.0, None
    for slot, look in second.looks.items():
        others = [first.looks[near] for near in (slot + shift, slot + shift - 1, slot + shift + 1) if near in first.looks]
        if not others or (_is_plain(look) and _is_plain(others[0])):
            continue
        compared += 1
        found = [likeness(look, other) for other in others]
        close += found[0]
        if max(found) >= _ALIKE:
            alike += 1
            if last is None or likeness(last, look) < _STILL:
                sights += 1
                last = look
    if compared < _LOOKS or sights < _SIGHTS or alike < _SHARED * compared:
        return 0.0, 0.0
    return alike / compared, close / compared


def _best(first: Video, second: Video, spans: list[tuple[int, int]]) -> tuple[float, int]:
    """Return how well two videos match and the shift, going by the shifts at which some of their sights meet."""
    turns = sorted([(low, 1) for low, _high in spans] + [(high + 1, -1) for _low, high in spans])
    level, levels = 0, []
    for number, (shift, change) in enumerate(turns):
        level += change
        if number + 1 < len(turns) and turns[number + 1][0] > shift:
            levels.append((level, (shift + turns[number + 1][0] - 1) // 2))
    likely = [shift for level, shift in sorted(levels, reverse=True)[:8] if level >= _MEET]
    alike, close, best = max(((*match(first, second, shift), shift) for shift in likely), default=(0.0, 0.0, 0))
    for way in (-1, 1) if alike else ():  # when little moves, the ones next to it look alike too
        while (nearer := match(first, second, best + way))[1] > close:
            (alike, close), best = nearer, best + way
    return (alike, best) if alike and close > (1 + _anywhere(first, second)) / 2 else (0.0, 0)


def _anywhere(first: Video, second: Video) -> float:
    """Return how alike two videos are at moments that have nothing to do with each other.

    Everything a camera films from the same spot is much alike, so the right moments have to be clearly closer.
    """
    looks = list(first.looks.values())
    pairs = [(look, looks[(7 * number + len(looks) // 3) % len(looks)])
             for number, look in enumerate(second.looks.values()) if not _is_plain(look)]
    return sum(likeness(*pair) for pair in pairs) / len(pairs)


class Finder:
    """Holds every video against the ones before it."""

    def __init__(self) -> None:
        self.videos: dict[str, Video] = {}
        self.matches: dict[str, dict[str, tuple[float, int]]] = defaultdict(dict)  # how well, and the shift
        self._sights: list[tuple[str, int, int, Look]] = []
        self._index: dict[tuple[int, int], list[int]] = defaultdict(list)

    def add(self, path: str, video: Video, keep_going: Callable[[], None] = lambda: None) -> None:
        sights = _sights(video)
        self.videos[path] = video
        meet: dict[str, dict[tuple[int, int], tuple[int, int]]] = defaultdict(dict)
        for number, (begin, end, look) in enumerate(sights):
            keep_going()
            for other in {other for key in self._keys(look) if len(seen_before := self._index.get(key, ())) < _CROWD
                          for other in seen_before}:
                name, from_, until, seen = self._sights[other]
                if likeness(look, seen) >= _ALIKE:
                    meet[name][number, other] = (from_ - end, until - begin)
        for name, spans in meet.items():
            keep_going()
            alike, shift = _best(self.videos[name], video, list(spans.values()))
            if alike:
                self.matches[name][path], self.matches[path][name] = (alike, shift), (alike, -shift)
        for begin, end, look in sights:
            for key in self._keys(look):
                self._index[key].append(len(self._sights))
            self._sights.append((path, begin, end, look))

    @staticmethod
    def _keys(look: Look) -> list[tuple[int, int]]:
        """Return the parts of a look. Two that are alike have at least one of them in common, nearly always."""
        bits, clear = look
        return [(place, bits >> place & 0xFFFF) for place in range(0, 112, 16)
                if (clear >> place & 0xFFFF).bit_count() > 3]

    def groups(self) -> list[tuple[list[str], float]]:
        """Return the videos that belong together and how well they match. All of them match the longest one."""
        found, taken = [], set()
        for path in sorted(self.matches, key=lambda path: -self.videos[path].seconds):
            others = [other for other in self.matches[path] if other not in taken]
            if path not in taken and others:
                taken.update((path, *others))
                found.append(([path, *others], min(self.matches[path][other][0] for other in others)))
        return found
