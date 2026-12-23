"""UniFile -- files that belong to another file and go where it goes.

Subtitles, sidecars, the video half of a Live Photo and the folder of a saved web page
are of no use without their main file. ``owners`` finds these pairs in one folder,
``targets`` says where each one goes when its main file moves.
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterable, Iterator, Sequence

from unifile.cloud_storage import is_placeholder_file
from unifile.raw_photos import RAW_PHOTO_EXTENSIONS

VIDEOS = frozenset(".3gp .asf .avi .divx .f4v .flv .m2ts .m4v .mkv .mov .mp4 .mpeg .mpg .mts .ogm .ogv .rmvb .ts .vob "
                   ".webm .wmv".split())
AUDIO = frozenset(".aac .aif .aiff .alac .ape .dff .dsf .flac .m4a .m4b .mka .mp3 .oga .ogg .opus .tta .wav .wma "
                  ".wv".split())
_HEIC = frozenset({".heic", ".heif"})
_JPEG = frozenset({".jpg", ".jpeg"})
_PHOTOS = _HEIC | _JPEG | {".avif", ".jxl", ".png", ".tif", ".tiff", ".webp"}
_SUBTITLES = ".ass .idx .smi .srt .ssa .sub .sup .vtt".split()

# What each kind of companion can belong to, the likeliest first. None stands for any file.
_MAINS: dict[str, tuple[frozenset[str] | None, ...]] = {
    **dict.fromkeys(_SUBTITLES, (VIDEOS, AUDIO)),
    ".nfo": (VIDEOS, AUDIO),
    ".lrc": (AUDIO, VIDEOS),
    ".xmp": (RAW_PHOTO_EXTENSIONS, _PHOTOS, VIDEOS, AUDIO, None),
    ".aae": (_HEIC, _PHOTOS, VIDEOS),
}
_WITH_LANGUAGE = {*_SUBTITLES, ".lrc"}

# "Movie.en.srt", "Movie.pt-BR.forced.srt" and "Movie (English).srt" all belong to "Movie.mkv".
_LANGUAGES = frozenset(
    "aa ab af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy da de dv dz ee el en eo "
    "es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii ik io is it iu ja jv ka "
    "kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd ne ng "
    "nl nn no nr nv ny oc oj om or os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st su "
    "sv sw ta te tg th ti tk tl tn to tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu "
    "ara baq ben bos bul cat ces chi chs cht cze dan deu dut ell eng est eus fas fil fin fra fre ger glg gre heb hin "
    "hrv hun ice ind isl ita jpn kan kor lav lit mac mal may mkd msa mul nld nob nor per pob pol por ron rum rus slk "
    "slo slv spa srp swe tam tel tgl tha tur ukr und urd vie zho "
    "arabic brazilian bulgarian catalan chinese croatian czech danish deutsch dutch english espanol español estonian "
    "finnish français francais french german greek hebrew hindi hungarian indonesian italian italiano japanese korean "
    "latvian lithuanian malay norwegian persian polish portuguese português romanian russian serbian slovak slovenian "
    "spanish swedish thai turkish ukrainian vietnamese".split())
_KINDS_OF_SUBTITLES = frozenset("cc commentary default forced foreign full hi sdh signs songs".split())
_REGION = re.compile(r"[a-z]{2}|\d{1,3}|hans|hant|latn|cyrl|latam|brazil")
_BETWEEN = re.compile(r"[\s._\-()\[\]]+")

# How Windows and the browsers name the folder of "Page.html", in each language.
_PAGE = {".htm", ".html", ".xhtml"}
_PAGE_FOLDERS = (
    "_files", ".files", "-dateien", "_fichiers", "_bestanden", "_file", "_archivos", "-filer", "_tiedostot", "_pliki",
    "_soubory", "_elemei", "_ficheiros", "_arquivos", "_dosyalar", "_datoteke", "_fitxers", "_failid", "_fails",
    "_bylos", "_fajlovi", "_fitxategiak",
)

_IPHONE_NAME = re.compile(r"img_\d{4}(?!\d)")  # cameras count their videos on their own or call them MVI_1234
_LIVE_MARK = b"com.apple.quicktime.content.identifier"
_LIVE_LONGEST = 64 * 1024 * 1024  # three seconds of video never come close


def owners(folder: str, files: Iterable[str], folders: Iterable[str] = ()) -> dict[str, str]:
    """Return each companion among the names in *folder* with the name of its main file."""
    names: dict[str, str] = {}
    by_stem: dict[str, list[str]] = {}
    companions = []
    for name in sorted(files):
        names[name.lower()] = name
        stem, ext = os.path.splitext(name)
        if ext.lower() in _MAINS:
            companions.append(name)
        else:
            by_stem.setdefault(stem.lower(), []).append(name)

    found = {}
    for name in companions:
        stem, ext = os.path.splitext(name)
        main = names.get(stem.lower()) or _by_stem(stem, ext.lower(), by_stem)
        if main:
            found[name] = main
    for siblings in by_stem.values():
        if len(siblings) > 1:
            found.update(_live_photo(folder, siblings))
    for name in folders:
        page = _page_of(name, by_stem)
        if page:
            found[name] = page
    for name, main in found.items():
        while main in found:  # the subtitles of a video that's half of a photo itself
            main = found[main]
        found[name] = main
    return found


def _by_stem(stem: str, ext: str, by_stem: dict[str, list[str]]) -> str | None:
    """Find the main file of *stem*, also behind a language. The longest name that fits wins."""
    cuts = [len(stem)]
    if ext in _WITH_LANGUAGE:
        cuts += [match.start() for match in reversed(list(_BETWEEN.finditer(stem)))][:6]
    for cut in cuts:
        if not _is_language(stem[cut:]):
            continue
        siblings = [name for name in by_stem.get(stem[:cut].lower(), ()) if len(os.path.splitext(name)[0]) == cut]
        for kinds in _MAINS[ext]:
            for name in siblings:
                if kinds is None or os.path.splitext(name)[1].lower() in kinds:
                    return name
    return None


def _is_language(rest: str) -> bool:
    """Whether *rest* says nothing but the language and kind of subtitles."""
    language = False
    for word in filter(None, _BETWEEN.split(rest.lower())):
        if word in _LANGUAGES:
            language = True
        elif word not in _KINDS_OF_SUBTITLES and not (language and _REGION.fullmatch(word)):
            return False
    return True


def _live_photo(folder: str, siblings: Sequence[str]) -> dict[str, str]:
    """Pair the video of a Live Photo with its picture."""
    def those(kinds: Iterable[str]) -> list[str]:
        return [name for name in siblings if os.path.splitext(name)[1].lower() in kinds]

    videos = those({".mov", ".mp4"})
    if not videos:
        return {}
    if pictures := those(_HEIC):
        return dict.fromkeys(videos, pictures[0])
    # Cameras also give a video and an unrelated picture the same name.
    if pictures := those(_JPEG):
        return {name: pictures[0] for name in videos
                if _IPHONE_NAME.match(name.lower()) or _is_live_video(os.path.join(folder, name))}
    return {}


def _is_live_video(path: str) -> bool:
    try:
        if os.path.getsize(path) > _LIVE_LONGEST or is_placeholder_file(path):
            return False
        with open(path, "rb") as handle:
            return _LIVE_MARK in handle.read()
    except OSError:
        return False


def _page_of(folder_name: str, by_stem: dict[str, list[str]]) -> str | None:
    for ending in _PAGE_FOLDERS:
        if folder_name.lower().endswith(ending):
            for name in by_stem.get(folder_name.lower()[:-len(ending)], ()):
                if os.path.splitext(name)[1].lower() in _PAGE:
                    return name
    return None


def is_sidecar(name: str) -> bool:
    """Whether *name* has an ending only companions have, such as .srt or .xmp."""
    return os.path.splitext(name)[1].lower() in _MAINS


def keeps_name(companions: Iterable[str]) -> bool:
    """Whether the main file can't be renamed. A saved page looks for its pictures in a folder with its name."""
    return any(os.path.isdir(path) for path in companions)


def each_file(src: str, dst: str) -> Iterator[tuple[str, str]]:
    """Return (from, to) for what moved from *src* to *dst*. For a folder, that's every file in it."""
    if not os.path.isdir(dst):
        yield src, dst
    for folder, _folders, files in os.walk(dst):
        for name in files:
            path = os.path.join(folder, name)
            yield src + path[len(dst):], path


def targets(src: str, dst: str, companions: Iterable[str]) -> list[tuple[str, str]]:
    """Return (from, to) for each companion when its main file goes from *src* to *dst*."""
    name, (folder, new) = os.path.basename(src), os.path.split(dst)
    stem, new_stem = os.path.splitext(name)[0], os.path.splitext(new)[0]
    moves = []
    for path in companions:
        own = os.path.basename(path)
        if own.lower().startswith(name.lower()):  # "photo.jpg.xmp" of "photo.jpg"
            own = new + own[len(name):]
        elif own.lower().startswith(stem.lower()):
            own = new_stem + own[len(stem):]
        moves.append((path, os.path.join(folder, own)))
    return moves
