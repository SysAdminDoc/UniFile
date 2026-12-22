"""Archive indexing and safe extraction regression coverage."""

import io
import os
import tarfile
import time
import zipfile

import pytest

from unifile import archive_indexer, profiles


@pytest.fixture
def isolated_archive_db(tmp_path, monkeypatch):
    old_conn = archive_indexer._db_conn
    if old_conn is not None:
        old_conn.close()
    monkeypatch.setattr(archive_indexer, "_db_conn", None)
    monkeypatch.setattr(archive_indexer, "_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setattr(
        archive_indexer, "_DB_PATH", str(tmp_path / "app" / "archive.sqlite"))
    yield tmp_path
    conn = archive_indexer._db_conn
    if conn is not None:
        conn.close()
    archive_indexer._db_conn = None


def _write_zip(path, members):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)


def test_scan_and_search_archive_entries(isolated_archive_db):
    archive_path = isolated_archive_db / "2024-Invoices.zip"
    _write_zip(archive_path, {"incoming/invoice.pdf": b"pdf", "notes.txt": b"notes"})

    result = archive_indexer.scan_file(str(archive_path), force=True)

    assert {entry.inner_path for entry in result.entries} == {
        "incoming/invoice.pdf", "notes.txt"
    }
    matches = archive_indexer.search("invoice")
    assert len(matches) == 1
    assert archive_indexer.archive_breadcrumb(matches[0]) == (
        "invoice.pdf (inside 2024-Invoices.zip)"
    )


def test_an_online_only_archive_is_indexed_once_it_is_here(isolated_archive_db, monkeypatch):
    archive_path = isolated_archive_db / "stuff.zip"
    _write_zip(archive_path, {"notes.txt": b"notes"})
    with monkeypatch.context() as away:
        away.setattr(archive_indexer, "is_placeholder_file", lambda path: path == str(archive_path))
        away.setattr(archive_indexer, "_read_archive", lambda path: pytest.fail("it was opened"))
        for force in (False, True):
            result = archive_indexer.scan_file(str(archive_path), force=force)
            assert (result.entries, result.error) == ([], "It's only in the cloud.")
    assert [entry.name for entry in archive_indexer.scan_file(str(archive_path)).entries] == ["notes.txt"]


def test_an_archive_that_could_not_be_read_is_tried_again(isolated_archive_db, monkeypatch):
    archive_path = isolated_archive_db / "stuff.zip"
    _write_zip(archive_path, {"notes.txt": b"notes"})
    with monkeypatch.context() as broken:
        broken.setattr(archive_indexer, "_read_archive", lambda path: 1 / 0)
        assert archive_indexer.scan_file(str(archive_path)).error
        assert archive_indexer.scan_file(str(archive_path)).error
    assert [entry.name for entry in archive_indexer.scan_file(str(archive_path)).entries] == ["notes.txt"]


def test_extraction_rejects_traversal_and_cleans_temp(isolated_archive_db):
    archive_path = isolated_archive_db / "unsafe.zip"
    _write_zip(archive_path, {"safe.txt": b"safe", "../escaped.txt": b"nope"})
    temp_root = isolated_archive_db / "temp"

    with pytest.raises(archive_indexer.ArchiveExtractionError, match="traversal"):
        with archive_indexer.extracted_archive(
            str(archive_path), temp_root=str(temp_root)
        ):
            pytest.fail("unsafe archive unexpectedly extracted")

    assert not (isolated_archive_db / "escaped.txt").exists()
    assert list(temp_root.iterdir()) == []


MARK = b"[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=https://www.example.com/\r\n"
on_windows = pytest.mark.skipif(os.name != "nt", reason="NTFS streams and Windows names")


@on_windows
@pytest.mark.parametrize("kind", ["zip", "tar.gz"])
def test_extracted_files_keep_the_download_mark(tmp_path, kind):
    path = tmp_path / f"download.{kind}"
    if kind == "zip":
        _write_zip(path, {"setup.exe": b"MZ", "docs/read me.txt": b"hello"})
    else:
        with tarfile.open(path, "w:gz") as archive:
            for name in ("setup.exe", "docs/read me.txt"):
                archive.addfile(tarfile.TarInfo(name), io.BytesIO())
    with archive_indexer.extracted_archive(str(path), temp_root=str(tmp_path / "temp")) as root:
        assert not os.path.exists(os.path.join(root, "setup.exe:Zone.Identifier"))
    with open(f"{path}:Zone.Identifier", "wb") as handle:
        handle.write(MARK)

    with archive_indexer.extracted_archive(str(path), temp_root=str(tmp_path / "temp")) as root:
        for name in ("setup.exe", "docs/read me.txt"):
            with open(os.path.join(root, name) + ":Zone.Identifier", "rb") as handle:
                assert handle.read() == MARK


@on_windows
def test_extraction_stops_when_the_mark_cannot_be_read(tmp_path, monkeypatch):
    path = tmp_path / "download.zip"
    _write_zip(path, {"setup.exe": b"MZ"})

    def refuse(name):
        return str(tmp_path)  # opening a folder is refused, unlike opening a stream that isn't there

    monkeypatch.setattr(archive_indexer, "_mark_path", refuse)
    with pytest.raises(PermissionError):
        with archive_indexer.extracted_archive(str(path), temp_root=str(tmp_path / "temp")):
            pytest.fail("the files would have lost their mark")
    assert list((tmp_path / "temp").iterdir()) == []


@on_windows
@pytest.mark.parametrize("name", ["a.txt:hidden", "docs/a.txt.", "docs/a.txt ", "nul", "docs/CON.txt", "a?.txt"])
def test_extraction_refuses_names_windows_would_change(tmp_path, name):
    path = tmp_path / "odd.zip"
    _write_zip(path, {"a.txt": b"first", name: b"second"})
    with pytest.raises(archive_indexer.ArchiveExtractionError, match="Windows can't use"):
        with archive_indexer.extracted_archive(str(path), temp_root=str(tmp_path / "temp")):
            pytest.fail("unsafe archive unexpectedly extracted")


@pytest.mark.filterwarnings("ignore:Duplicate name")
@pytest.mark.parametrize("second", ["docs/a.txt", pytest.param("DOCS/A.TXT", marks=on_windows)])
def test_extraction_refuses_two_files_with_one_name(tmp_path, second):
    path = tmp_path / "doubles.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("docs/a.txt", b"first")
        archive.writestr(second, b"second")
    with pytest.raises(archive_indexer.ArchiveExtractionError, match="same name"):
        with archive_indexer.extracted_archive(str(path), temp_root=str(tmp_path / "temp")):
            pytest.fail("one file would have replaced the other")


def test_extracted_files_keep_their_dates(tmp_path):
    path = tmp_path / "old.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(zipfile.ZipInfo("a.txt", (2020, 5, 17, 10, 30, 0)), b"old")
        archive.writestr(zipfile.ZipInfo("broken.txt", (2020, 0, 0, 0, 0, 0)), b"no such day")
    with archive_indexer.extracted_archive(str(path), temp_root=str(tmp_path / "temp")) as root:
        assert time.localtime(os.path.getmtime(os.path.join(root, "a.txt")))[:5] == (2020, 5, 17, 10, 30)
        assert os.path.getsize(os.path.join(root, "broken.txt")) == 11


def test_compressed_file_has_the_same_limits_and_cleans_up(tmp_path):
    source = tmp_path / "report.txt"
    source.write_bytes(b"12345")
    temp_root = tmp_path / "temp"
    with archive_indexer.compressed_file(str(source), temp_root=str(temp_root), max_total_size=5) as made:
        with zipfile.ZipFile(made) as archive:
            assert {info.filename: archive.read(info) for info in archive.infolist()} == {"report.txt": b"12345"}
    with pytest.raises(archive_indexer.ArchiveExtractionError, match="safety limit"):
        with archive_indexer.compressed_file(str(source), temp_root=str(temp_root), max_total_size=4):
            pytest.fail("the file is over the limit")
    assert list(temp_root.iterdir()) == []


def test_extract_classify_and_repack_round_trip(isolated_archive_db):
    archive_path = isolated_archive_db / "source.zip"
    _write_zip(archive_path, {"docs/invoice.pdf": b"pdf", "readme.txt": b"readme"})
    temp_root = isolated_archive_db / "temp"
    seen = []

    def classifier(file_path, inner_path):
        assert os.path.isfile(file_path)
        seen.append(inner_path)
        return {"category": "Documents"}

    results = archive_indexer.classify_extracted_archive(
        str(archive_path), classifier, temp_root=str(temp_root)
    )
    assert [item["inner_path"] for item in results] == ["docs/invoice.pdf", "readme.txt"]
    assert seen == ["docs/invoice.pdf", "readme.txt"]
    assert list(temp_root.iterdir()) == []

    with archive_indexer.extracted_archive(str(archive_path), temp_root=str(temp_root)) as root:
        destination = isolated_archive_db / "repacked.zip"
        archive_indexer.repack_archive(root, str(destination))

    with zipfile.ZipFile(destination) as repacked:
        assert {name for name in repacked.namelist() if not name.endswith("/")} == {
            "docs/invoice.pdf", "readme.txt"
        }
    assert list(temp_root.iterdir()) == []


def test_archive_entries_can_feed_semantic_index(isolated_archive_db):
    archive_path = isolated_archive_db / "source.zip"
    _write_zip(archive_path, {"docs/invoice.pdf": b"pdf"})
    entry = archive_indexer.scan_file(str(archive_path), force=True).entries[0]
    captured = []

    class StubSemanticIndex:
        def index_archive_entries(self, payloads):
            captured.extend(payloads)
            return len(payloads)

    count = archive_indexer.index_semantic_entries(
        [entry],
        [{"inner_path": entry.inner_path,
          "classification": {"category": "Documents", "confidence": 92}}],
        semantic_index=StubSemanticIndex(),
    )
    assert count == 1
    assert captured[0]["archive_path"] == str(archive_path)
    assert captured[0]["inner_path"] == "docs/invoice.pdf"
    assert "Documents" in captured[0]["description"]


def test_archive_mode_is_persisted_per_profile(tmp_path, monkeypatch):
    profile_file = tmp_path / "active-profile.json"
    monkeypatch.setattr(profiles, "_PROFILES_FILE", str(profile_file))
    monkeypatch.setattr(profiles, "_active_profile_name", "General Files")

    assert profiles.get_archive_mode() == profiles.ARCHIVE_MODE_INDEX
    assert profiles.set_archive_mode(profiles.ARCHIVE_MODE_EXTRACT)
    assert profiles.get_archive_mode() == profiles.ARCHIVE_MODE_EXTRACT

    profiles.set_active_profile("Design Assets")
    assert profiles.get_archive_mode() == profiles.ARCHIVE_MODE_INDEX
    profiles.set_active_profile("General Files")
    assert profiles.get_archive_mode() == profiles.ARCHIVE_MODE_EXTRACT
