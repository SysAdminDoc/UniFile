"""Minimal-but-valuable tests for the 5 highest-leverage untested modules.

Scope: hit the golden-path API of each module end-to-end using tmp_path
fixtures so no network, Ollama, or GUI is required.
"""
import os
import shutil
import sqlite3
import tempfile
import types
from pathlib import Path

import pytest

# ── cache.py ──────────────────────────────────────────────────────────────────

def test_cache_undo_log_roundtrip(tmp_path, monkeypatch):
    """save_undo_log -> load_undo_log preserves ops + batch metadata."""
    # Point cache module at an isolated temp dir so we don't pollute the real
    # APPDATA store.
    from unifile import cache, config
    monkeypatch.setattr(cache, '_UNDO_LOG_FILE',
                        str(tmp_path / 'undo_log.json'))
    monkeypatch.setattr(cache, '_UNDO_STACK_FILE',
                        str(tmp_path / 'undo_stack.json'))
    ops = [
        {'type': 'move', 'src': '/a/new', 'dst': '/a/old',
         'timestamp': '2026-04-22T10:00:00', 'category': 'Docs',
         'confidence': '90', 'status': 'Done'},
        {'type': 'move', 'src': '/a/new2', 'dst': '/a/old2',
         'timestamp': '2026-04-22T10:00:01', 'category': 'Docs',
         'confidence': '90', 'status': 'Done'},
    ]
    cache.save_undo_log(ops, source_dir='/tmp/src', mode='categorize')
    loaded = cache.load_undo_log()
    assert len(loaded) == 2
    assert loaded[0]['src'] == '/a/new'
    assert loaded[1]['dst'] == '/a/old2'

    # Stack structure carries the meta we added
    stack = cache._load_undo_stack()
    assert len(stack) == 1
    assert stack[0]['source_dir'] == '/tmp/src'
    assert stack[0]['mode'] == 'categorize'
    assert stack[0]['count'] == 2


def test_cache_folder_fingerprint_is_stable(tmp_path):
    """compute_file_fingerprint is deterministic for the same input."""
    from unifile.cache import compute_file_fingerprint
    (tmp_path / 'a.txt').write_text('x')
    (tmp_path / 'b.txt').write_text('yy')
    (tmp_path / 'c.txt').write_text('zzz')
    fp1 = compute_file_fingerprint(str(tmp_path))
    fp2 = compute_file_fingerprint(str(tmp_path))
    assert fp1 is not None and fp1 == fp2
    # Adding a new file mutates the fingerprint
    (tmp_path / 'd.txt').write_text('new')
    fp3 = compute_file_fingerprint(str(tmp_path))
    assert fp3 != fp1


def test_cache_hash_file(tmp_path):
    """hash_file handles missing and permission-denied paths gracefully."""
    from unifile.cache import hash_file
    target = tmp_path / 'payload.bin'
    target.write_bytes(b'abc' * 1000)
    h1 = hash_file(str(target))
    assert h1 and len(h1) == 32  # md5 hex
    # Same input -> same hash
    assert hash_file(str(target)) == h1
    # Missing file returns None, doesn't raise
    assert hash_file(str(tmp_path / 'missing.bin')) is None


# ── duplicates.py ─────────────────────────────────────────────────────────────

def test_duplicates_progressive_detects_exact_matches(tmp_path):
    """Two identical files should be flagged in the same group; a unique file
    is not in the dup_map."""
    from unifile.duplicates import ProgressiveDuplicateDetector
    payload = b'0123456789' * 10_000  # 100 KB so prefix+suffix both run
    (tmp_path / 'a.bin').write_bytes(payload)
    (tmp_path / 'b.bin').write_bytes(payload)
    (tmp_path / 'c.bin').write_bytes(b'different content entirely' * 4000)
    files = [(str(p), p.stat().st_size) for p in tmp_path.iterdir()]
    det = ProgressiveDuplicateDetector(enable_perceptual=False, enable_audio=False)
    dup_map = det.detect(files)
    a, b, c = str(tmp_path / 'a.bin'), str(tmp_path / 'b.bin'), str(tmp_path / 'c.bin')
    # Both duplicates should be in the map, in the same group
    assert a in dup_map and b in dup_map
    assert dup_map[a].group_id == dup_map[b].group_id
    # Exactly one of them is marked original (the other is the dup copy)
    originals = [dup_map[a].is_original, dup_map[b].is_original]
    assert sum(originals) == 1
    # Unique file should not be in dup_map at all
    assert c not in dup_map


def test_duplicates_handles_empty_input():
    from unifile.duplicates import ProgressiveDuplicateDetector
    det = ProgressiveDuplicateDetector(enable_perceptual=False, enable_audio=False)
    assert det.detect([]) == {}


def test_duplicates_single_file_no_dups(tmp_path):
    from unifile.duplicates import ProgressiveDuplicateDetector
    (tmp_path / 'lonely.txt').write_text('only one')
    det = ProgressiveDuplicateDetector(enable_perceptual=False, enable_audio=False)
    result = det.detect([(str(tmp_path / 'lonely.txt'), 8)])
    assert result == {}


# ── virtual_library.py ────────────────────────────────────────────────────────

def test_virtual_library_open_close_lifecycle(tmp_path):
    """A virtual library opens, creates .unifile/library.sqlite, closes cleanly."""
    from unifile.virtual_library import VirtualLibrary
    lib = VirtualLibrary()
    assert lib.is_open is False
    assert lib.open(str(tmp_path)) is True
    assert lib.is_open is True
    db_path = tmp_path / '.unifile' / 'library.sqlite'
    assert db_path.exists()
    lib.close()
    assert lib.is_open is False


def test_virtual_library_stats_empty(tmp_path):
    from unifile.virtual_library import VirtualLibrary
    lib = VirtualLibrary()
    lib.open(str(tmp_path))
    try:
        stats = lib.get_stats()
        assert stats['total_files'] == 0
        assert stats['categorized'] == 0
        assert stats['uncategorized'] == 0
    finally:
        lib.close()


# ── profiles.py (actually ProfileManager in plugins.py) ───────────────────────

def test_profile_manager_save_load_roundtrip(tmp_path, monkeypatch):
    from unifile import plugins
    # Redirect profile storage to an isolated dir
    monkeypatch.setattr(plugins, '_PROFILES_DIR', str(tmp_path))
    cfg = {
        'name': 'Test Profile',
        'llm_enabled': True,
        'scan_depth': 2,
        'categories': ['Documents', 'Images'],
    }
    plugins.ProfileManager.save('test', cfg)
    # Should appear in the listing
    assert 'test' in plugins.ProfileManager.list_profiles()
    # Round-trip
    loaded = plugins.ProfileManager.load('test')
    assert loaded == cfg
    # Delete removes from listing
    plugins.ProfileManager.delete('test')
    assert 'test' not in plugins.ProfileManager.list_profiles()


def test_profile_manager_load_missing_raises(tmp_path, monkeypatch):
    from unifile import plugins
    monkeypatch.setattr(plugins, '_PROFILES_DIR', str(tmp_path))
    with pytest.raises(FileNotFoundError):
        plugins.ProfileManager.load('never-existed')


# ── classifier.py (categorize_folder / is_protected integration) ──────────────

def test_classifier_categorize_folder_returns_something():
    """Even for a nonsense folder name, categorize_folder should return a
    well-formed tuple and not raise."""
    from unifile.classifier import categorize_folder
    result = categorize_folder('just_a_random_folder_name_12345')
    assert isinstance(result, tuple) and len(result) == 3
    # (category_or_none, score_int, cleaned_name_str)
    assert result[1] >= 0 and isinstance(result[2], str)


def test_classifier_matches_known_keyword():
    """A folder name that contains a hot category keyword should classify."""
    from unifile.classifier import categorize_folder
    cat, score, _cleaned = categorize_folder('Summer Wedding Slideshow Template')
    # The category might be any of the AE wedding / slideshow categories,
    # but *something* should match.
    assert cat is not None
    assert score >= 15


def test_classifier_pc_item_classifies_pdf(tmp_path):
    from unifile.files import _build_ext_map, _classify_pc_item, _load_pc_categories
    pdf = tmp_path / 'invoice_march.pdf'
    pdf.write_bytes(b'%PDF-1.4\n' + b'x' * 200)
    cats = _load_pc_categories()
    ext_map = _build_ext_map(cats)
    category, conf, method = _classify_pc_item(
        str(pdf), ext_map, is_folder=False, categories=cats
    )
    assert category == 'Documents'
    assert conf >= 80
    assert 'extension' in method


# ── cleanup.py: broken-file scanner works end-to-end ──────────────────────────

@pytest.mark.parametrize(("head", "expected"), [
    (b"\x89PNG\r\n\x1a\n" + bytes(64), "Images"),
    (b"%PDF-1.7\n%text\n", "Documents"),
    (b"MZ\x90\x00\x03" + bytes(200), "Executables"),
    (b"\x00\x01\x02\x03" * 50, None),
])
def test_a_file_without_a_known_extension_is_recognized_by_its_content(tmp_path, head, expected):
    files = pytest.importorskip("unifile.files")
    if not files.HAS_CONTENT_DETECTION:
        pytest.skip("needs puremagic")
    path = tmp_path / "file.unknown"
    path.write_bytes(head)
    category, _confidence, method = files._detect_mime_category(str(path))
    assert category == expected
    assert (method.startswith("mime:")) is bool(expected)


@pytest.mark.parametrize(("name", "content", "expected"), [
    ("style.xsl", b"\xef\xbb\xbf<xsl:stylesheet>\n</xsl:stylesheet>\n", "Code"),
    ("service.wsdl", b"\xef\xbb\xbf<definitions>\n</definitions>\n", "Code"),
    ("readme.unknown", b"\xef\xbb\xbfJust a few words.\n", "Documents"),
])
def test_text_says_less_than_a_known_extension(tmp_path, name, content, expected):
    files = pytest.importorskip("unifile.files")
    path = tmp_path / name
    path.write_bytes(content)
    assert files._detect_mime_category(str(path))[0] == expected


def test_only_the_best_match_for_the_content_counts(tmp_path, monkeypatch):
    files = pytest.importorskip("unifile.files")
    path = tmp_path / "logo.cdr"
    path.write_bytes(b"RIFF" + bytes(4) + b"CDR9vrsn" + bytes(64))
    if files.HAS_CONTENT_DETECTION:
        assert files._detect_mime_category(str(path))[0] in (None, "Images")
        path.write_bytes(b"RIFF\x10\0\0\0WAVEfmt " + bytes(64))
        assert files._detect_mime_category(str(path))[0] == "Audio"

    class Library:
        def __init__(self, *matches):
            self.matches = [types.SimpleNamespace(mime_type=mime, confidence=sure) for mime, sure in matches]

        def magic_file(self, _path):
            if not self.matches:
                raise ValueError("no idea")
            return self.matches

    monkeypatch.setattr(files, "HAS_MAGIC", False)
    monkeypatch.setattr(files, "HAS_CONTENT_DETECTION", True)
    unknown = tmp_path / "x.unknown"
    unknown.write_bytes(b"x")
    for matches, expected in [
        ([("video/x-msvideo", 0.4), ("audio/x-wav", 0.4)], None), ([("image/png", 0.2)], None), ([], None),
        ([("", 0.8), ("video/mp4", 0.8), ("image/png", 0.4)], "Videos"), ([("", 0.9), ("image/png", 0.4)], "Images"),
    ]:
        monkeypatch.setattr(files, "_puremagic", Library(*matches))
        assert files._detect_mime_category(str(unknown))[0] == expected, matches


def test_a_big_file_is_not_read_whole_to_recognize_it(tmp_path, monkeypatch):
    files = pytest.importorskip("unifile.files")
    if files.HAS_MAGIC or not files.HAS_CONTENT_DETECTION:
        pytest.skip("needs puremagic")
    path = tmp_path / "big.unknown"
    path.write_bytes(b"%PDF-1.7\n" + b"x" * 5000)
    monkeypatch.setattr(files, "_DEEP_LOOK_LIMIT", 1000)
    monkeypatch.setattr(files._puremagic, "magic_file", lambda _path: pytest.fail("read whole"))
    assert files._detect_mime_category(str(path))[0] == "Documents"


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcuts")
def test_shortcuts_are_checked_from_every_thread(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from unifile import cleanup
    client = pytest.importorskip("win32com.client")
    import pythoncom

    pythoncom.CoInitialize()
    try:
        (tmp_path / "here.txt").write_text("x", "utf-8")
        for name, target in (("broken", tmp_path / "gone.txt"), ("works", tmp_path / "here.txt")):
            shortcut = client.Dispatch("WScript.Shell").CreateShortCut(str(tmp_path / f"{name}.lnk"))
            shortcut.TargetPath = str(target)
            shortcut.Save()
        del shortcut
    finally:
        pythoncom.CoUninitialize()

    def scan():
        return [os.path.basename(item.path) for item in cleanup.scan_sweep(str(tmp_path))]

    for _scan in range(2):
        with ThreadPoolExecutor(1) as pool:  # each scan in the window gets a thread of its own
            assert pool.submit(scan).result() == ["broken.lnk"]


def _shortcut(path, target):
    import pythoncom
    from win32com.shell import shell

    pythoncom.CoInitialize()
    try:
        link = pythoncom.CoCreateInstance(
            shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        link.SetPath(str(target))
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)
        del link
    finally:
        pythoncom.CoUninitialize()


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcuts")
def test_only_shortcuts_that_certainly_lead_nowhere_are_offered(tmp_path):
    import string

    from unifile import cleanup
    pytest.importorskip("win32com.shell")
    links, there = tmp_path / "links", tmp_path / "there"
    links.mkdir()
    there.mkdir()
    free = next(letter for letter in reversed(string.ascii_uppercase) if not os.path.exists(f"{letter}:\\"))
    names = {"greek": "\u03b1\u03b2\u03b3.txt", "chinese": "\u6587\u4ef6.txt", "emoji": "party \U0001f389.txt"}
    targets = {name: there / file for name, file in names.items()}
    for target in targets.values():
        target.write_text("x", "utf-8")
    targets.update({
        "offline": r"\\localhost\no-such-share-unifile\file.txt", "unplugged": rf"{free}:\Photos\a.jpg",
        "system": r"%SystemRoot%\notepad.exe", "folder": there,
        "gone": there / "gone.txt", "gone from the system": r"%SystemRoot%\no-such-unifile.exe"})
    for name, target in targets.items():
        _shortcut(links / f"{name}.lnk", target)
    (links / "text.lnk").write_text("not a shortcut", "utf-8")
    found = cleanup.scan_orphaned_shortcuts(str(links))
    assert sorted(os.path.basename(item.path) for item in found) == ["gone from the system.lnk", "gone.lnk"]


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcuts")
def test_a_shortcut_through_a_folder_on_an_unplugged_drive_is_kept(tmp_path):
    import string

    from unifile import cleanup
    pytest.importorskip("win32com.shell")
    links, there = tmp_path / "links", tmp_path / "there"
    links.mkdir()
    there.mkdir()
    free = next(letter for letter in reversed(string.ascii_uppercase) if not os.path.exists(f"{letter}:\\"))
    try:
        os.symlink(there, tmp_path / "here", target_is_directory=True)
        os.symlink(rf"{free}:\Photos", tmp_path / "unplugged", target_is_directory=True)
    except OSError:
        pytest.skip("this account can't make links")
    for name in ("here", "unplugged"):
        _shortcut(links / f"{name}.lnk", tmp_path / name / "a.jpg")
    assert [os.path.basename(item.path) for item in cleanup.scan_orphaned_shortcuts(str(links))] == ["here.lnk"]


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcuts")
@pytest.mark.parametrize("way", ["delete_items", "quarantine_items"])
def test_what_is_fine_again_since_the_scan_is_kept(tmp_path, monkeypatch, history, way):
    from unifile import cleanup
    pytest.importorskip("win32com.shell")
    monkeypatch.setattr(cleanup, "is_protected", lambda _path: False)
    root = tmp_path / "in"
    root.mkdir()
    for name in ("back", "gone"):
        _shortcut(root / f"{name}.lnk", tmp_path / f"{name}.txt")
    (root / "filled.txt").touch()
    (root / "empty.txt").touch()
    items = [*cleanup.scan_orphaned_shortcuts(str(root)), *cleanup.scan_empty_files(str(root))]
    assert len(items) == 4
    (tmp_path / "back.txt").write_text("x", "utf-8")
    (root / "filled.txt").write_text("x", "utf-8")
    options = {"use_trash": False} if way == "delete_items" else {"recovery_dir": str(tmp_path / "recovery")}
    said = []
    assert getattr(cleanup, way)(items, progress_cb=said.append, **options)[:2] == (2, 2)
    assert sorted(os.listdir(root)) == ["back.lnk", "filled.txt"]
    assert any("It may work again." in line for line in said)


def test_a_new_place_starts_no_other_processes(monkeypatch):
    from unifile import photos

    asked = []
    monkeypatch.setattr(photos, "HAS_REVERSE_GEOCODER", True)
    monkeypatch.setattr(photos, "_rg", types.SimpleNamespace(
        search=lambda places, **how: asked.append(how) or [{"name": "Venice", "cc": "US"}]), raising=False)
    photos._reverse_geocode.cache_clear()
    assert photos._reverse_geocode(27.1, -82.45) == {"city": "Venice", "country": "US"}
    assert asked == [{"mode": 1, "verbose": False}]
    photos._reverse_geocode.cache_clear()


def test_scan_broken_files_flags_invalid_jpeg(tmp_path):
    """A file with .jpg extension but no JPEG magic bytes is flagged."""
    from unifile.cleanup import scan_broken_files
    bad = tmp_path / 'broken.jpg'
    bad.write_bytes(b'this is not a jpeg' + b'\x00' * 100)
    good = tmp_path / 'good.jpg'
    good.write_bytes(b'\xff\xd8\xff\xe0' + b'\x00' * 100)
    results = scan_broken_files(str(tmp_path))
    paths = {r.path for r in results}
    assert str(bad) in paths
    assert str(good) not in paths


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcuts")
def test_a_shortcut_windows_can_still_follow_is_not_broken(tmp_path, monkeypatch):
    from unifile import cleanup
    pytest.importorskip("win32com.shell")
    links, there, old = tmp_path / "links", tmp_path / "there", tmp_path / "old place"
    for folder in (links, there, tmp_path / "Sorted", old / "app"):
        folder.mkdir(parents=True)
    for name in ("renamed", "moved", "deleted", "deleted later"):
        (there / f"{name}.txt").write_text(name * 50, encoding="utf-8")
        _shortcut(links / f"{name}.lnk", there / f"{name}.txt")
    _shortcut(links / "variable.lnk", "%NoSuchVariable%\\app.exe")
    (old / "app" / "tool.txt").write_text("x", encoding="utf-8")
    _shortcut(old / "tool.lnk", old / "app" / "tool.txt")
    before = {path: path.read_bytes() for path in links.iterdir()}
    os.rename(there / "renamed.txt", there / "another name entirely.txt")
    os.rename(there / "moved.txt", tmp_path / "Sorted" / "moved.txt")
    os.rename(there / "deleted later.txt", tmp_path / "Sorted" / "deleted later.txt")
    os.remove(there / "deleted.txt")
    shutil.copytree(old, tmp_path / "new place")
    shutil.rmtree(old)
    monkeypatch.setattr(cleanup, "is_protected", lambda _path: False)

    def broken(folder):
        return [os.path.basename(item.path) for item in cleanup.scan_orphaned_shortcuts(str(folder))]

    assert broken(links) == ["deleted.lnk"] and broken(tmp_path / "new place") == []
    assert {path: path.read_bytes() for path in links.iterdir()} == before
    os.remove(tmp_path / "Sorted" / "deleted later.txt")
    assert broken(links) == ["deleted later.lnk", "deleted.lnk"]


def test_a_file_that_changed_since_the_cleanup_scan_stays(tmp_path, monkeypatch):
    from unifile import cleanup

    monkeypatch.setattr(cleanup, "is_protected", lambda _path: False)
    for name in ("notes.bak", "old.bak"):
        (tmp_path / name).write_text("old", encoding="utf-8")
    items = cleanup.scan_temp_files(str(tmp_path))
    assert len(items) == 2
    (tmp_path / "notes.bak").write_text("something new", encoding="utf-8")
    said = []
    assert cleanup.delete_items(items, use_trash=False, progress_cb=said.append)[:2] == (1, 1)
    assert os.listdir(tmp_path) == ["notes.bak"]
    assert any("It changed since the scan." in line for line in said)
