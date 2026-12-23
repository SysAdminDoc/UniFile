"""Tests for Windows Property System metadata bridge."""
import os
import subprocess
import sys

import pytest

from unifile.engine import ScheduleManager
from unifile.win_properties import merge_with_metadata, read_shell_properties

# ── merge_with_metadata ──────────────────────────────────────────────────────

def test_merge_adds_new_fields():
    existing = {"width": "1920", "height": "1080"}
    shell = {"title": "My Photo", "rating": "4"}
    merged = merge_with_metadata(existing, shell)
    assert merged["title"] == "My Photo"
    assert merged["rating"] == "4"
    assert merged["width"] == "1920"


def test_merge_prefixes_conflicts():
    existing = {"title": "Original Title", "author": ""}
    shell = {"title": "Shell Title", "author": "Shell Author"}
    merged = merge_with_metadata(existing, shell)
    assert merged["title"] == "Original Title"
    assert merged["_shell_title"] == "Shell Title"
    assert merged["author"] == "Shell Author"


def test_merge_empty_shell_props():
    existing = {"width": "100"}
    assert merge_with_metadata(existing, {}) == existing


def test_merge_empty_existing():
    shell = {"title": "Test", "rating": "3"}
    merged = merge_with_metadata({}, shell)
    assert merged == shell


# ── read_shell_properties ────────────────────────────────────────────────────

def test_read_nonexistent_file():
    result = read_shell_properties("/nonexistent/path/file.txt")
    assert result == {}


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows-only")
def test_read_real_file(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("hello")
    result = read_shell_properties(str(f))
    assert isinstance(result, dict)


@pytest.mark.skipif(sys.platform == 'win32', reason="Non-Windows only")
def test_read_returns_empty_on_non_windows():
    assert read_shell_properties("/some/path.txt") == {}


# ── Module API ───────────────────────────────────────────────────────────────

def test_module_importable():
    from unifile import win_properties
    assert hasattr(win_properties, 'read_shell_properties')
    assert hasattr(win_properties, 'merge_with_metadata')


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows-only")
def test_properties_keep_letters_from_every_alphabet(tmp_path):
    from PIL import Image
    author = "J\u00fcrgen \u0416\u30d2"
    exif = Image.Exif()
    exif[0x9c9d] = (author + "\0").encode("utf-16-le")  # what Explorer calls Authors
    Image.new("RGB", (8, 8)).save(tmp_path / "photo.jpg", exif=exif)
    assert read_shell_properties(str(tmp_path / "photo.jpg")).get("author") == author


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows-only")
def test_scheduled_tasks_with_letters_outside_of_english_are_listed(monkeypatch):
    row = '"\\UniFile\\M\u00fcsik","N/A","Ready"\r\n'.encode("oem")
    run = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda _command, **options: run(
        [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({row!r})"], **options))
    assert [(task["name"], task["status"]) for task in ScheduleManager.list_tasks()] == [("\\M\u00fcsik", "Ready")]


def _photo(path, author="Author", rating=0):
    from PIL import Image
    exif = Image.Exif()
    exif[0x9c9b] = "Title\0".encode("utf-16-le")
    exif[0x9c9c] = "Comment\0".encode("utf-16-le")
    exif[0x9c9d] = (author + "\0").encode("utf-16-le")
    exif[0x9c9e] = "one;two\0".encode("utf-16-le")
    exif[0x9c9f] = "Subject\0".encode("utf-16-le")
    if rating:
        exif[0x4749] = rating
    Image.new("RGB", (8, 8)).save(path, exif=exif)
    return path


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows-only")
@pytest.mark.parametrize("name", [
    "plain", "it's", "\u2018curly\u2019", "\u201alow\u201b", "$(1) `n; & {x}", "[a] %TEMP%", "\u5199\u771f \u0141"])
def test_details_are_the_same_whatever_the_name_holds(tmp_path, monkeypatch, name):
    def no_program(*_args, **_options):
        raise AssertionError("reading details must not start another program")

    monkeypatch.setattr(subprocess, "Popen", no_program)
    folder = tmp_path / name
    folder.mkdir()
    photo = _photo(folder / f"{name}.jpg", rating=99)
    assert read_shell_properties(str(photo)) == {
        "title": "Title", "author": "Author", "subject": "Subject", "comment": "Comment",
        "keywords": "one; two", "rating": "5"}
    photo.rename(folder / "moved.jpg")  # the file isn't held open


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows-only")
@pytest.mark.parametrize("stored, stars", [(1, "1"), (12, "1"), (25, "2"), (50, "3"), (75, "4"), (99, "5")])
def test_rating_is_given_in_stars(tmp_path, stored, stars):
    from unifile.win_properties import _as_text
    assert _as_text("rating", stored) == stars
    assert read_shell_properties(str(_photo(tmp_path / "a.jpg", rating=stored)))["rating"] == stars


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows-only")
def test_details_can_be_read_on_other_threads(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    photos = [str(_photo(tmp_path / f"{number}.jpg", author=f"Author {number}")) for number in range(12)]
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(read_shell_properties, photos))
    assert [props["author"] for props in found] == [f"Author {number}" for number in range(12)]


@pytest.mark.skipif(sys.platform != 'win32', reason="Windows-only")
def test_a_damaged_file_has_no_details(tmp_path):
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"\xff\xd8\xff\xe1\xff\xff" + b"\0" * 40)
    assert read_shell_properties(str(broken)) == {}
