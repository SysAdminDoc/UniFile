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
