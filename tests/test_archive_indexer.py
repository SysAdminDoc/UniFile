"""Archive indexing and safe extraction regression coverage."""

import bz2
import gzip
import io
import lzma
import os
import stat
import struct
import sys
import tarfile
import time
import zipfile
import zlib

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


def _write_rar(path, *members, version=29):
    """Write a RAR of plain, uncompressed members: (name, data) or (name, data, mode)."""
    def block(kind, flags, body):
        head = struct.pack("<BHH", kind, flags, 7 + len(body)) + body
        return struct.pack("<H", zlib.crc32(head) & 0xFFFF) + head

    parts = [b"Rar!\x1a\x07\x00", block(0x73, 0, bytes(6))]
    for name, data, *mode in members:
        name = name.encode()
        parts += [block(0x74, 0x8000, struct.pack(
            "<IIBIIBBHI", len(data), len(data), 3, zlib.crc32(data), (46 << 25) | (1 << 21) | (1 << 16), version, 0x30,
            len(name), *(mode or [stat.S_IFREG | 0o644])) + name), data]
    path.write_bytes(b"".join(parts) + (block(0x7B, 0x4000, b"") if version >= 29 else b""))


def _write_7z(path, *members):
    py7zr = pytest.importorskip("py7zr")
    with py7zr.SevenZipFile(path, "w") as archive:
        for name, data, *mode in members:
            archive.writestr(data, name)
            if mode:
                archive.files.files_list[-1]["attributes"] = 0x8000 | mode[0] << 16


WRITERS = {"rar": _write_rar, "7z": _write_7z}


@pytest.mark.parametrize("kind", ["rar", "7z"])
def test_rar_and_7z_are_listed_and_extracted(isolated_archive_db, kind):
    pytest.importorskip("rarfile" if kind == "rar" else "py7zr")
    path = isolated_archive_db / f"stuff.{kind}"
    WRITERS[kind](path, ("docs/notes.txt", b"notes"), ("b.txt", b"b"))
    result = archive_indexer.scan_file(str(path))
    assert ([entry.inner_path for entry in result.entries], result.error) == (["docs/notes.txt", "b.txt"], "")
    with archive_indexer.extracted_archive(str(path), temp_root=str(isolated_archive_db / "temp")) as root:
        with open(os.path.join(root, "docs", "notes.txt"), "rb") as handle:
            assert handle.read() == b"notes"


@pytest.mark.parametrize("kind", ["rar", "7z"])
def test_rar_and_7z_with_a_link_are_refused(tmp_path, kind):
    pytest.importorskip("rarfile" if kind == "rar" else "py7zr")
    path = tmp_path / f"link.{kind}"
    WRITERS[kind](path, ("a.txt", b"a"), ("link", b"../../secret.txt", stat.S_IFLNK | 0o777))
    with pytest.raises(archive_indexer.ArchiveExtractionError, match="Links"):
        with archive_indexer.extracted_archive(str(path), temp_root=str(tmp_path / "temp")):
            pytest.fail("a link was extracted")


@pytest.mark.parametrize("name", ["bad.rar", "bad.7z", "bad.tar", "bad.tar.gz", "bad.zip"])
def test_a_damaged_archive_is_an_error_and_not_an_empty_one(isolated_archive_db, name):
    path = isolated_archive_db / name
    path.write_bytes(b"this is no archive" * 100)
    for _ in range(2):
        result = archive_indexer.scan_file(str(path))
        assert result.entries == [] and result.error
    assert archive_indexer.index_stats()["errors"] == 1


@pytest.mark.parametrize(("name", "package"), [("a.rar", "rarfile"), ("a.7z", "py7zr")])
def test_a_missing_package_is_an_error_until_it_is_there(isolated_archive_db, monkeypatch, name, package):
    pytest.importorskip(package)
    path = isolated_archive_db / name
    WRITERS[name[2:]](path, ("notes.txt", b"notes"))
    with monkeypatch.context() as without:
        without.setitem(sys.modules, package, None)
        assert package in archive_indexer.scan_file(str(path)).error
    assert [entry.name for entry in archive_indexer.scan_file(str(path)).entries] == ["notes.txt"]


def _names_in(path):
    """Return what's in an archive, or None when neither listing nor extracting takes it."""
    listed = archive_indexer.scan_file(str(path), force=True)
    try:
        with archive_indexer.extracted_archive(str(path), temp_root=str(path.parent / "temp")) as root:
            names = sorted(os.listdir(root))
    except archive_indexer.ArchiveExtractionError as exc:
        assert str(exc) == "The archive is damaged or part of it is missing"
        assert (listed.entries, listed.error) == ([], str(exc))
        return None
    assert (sorted(entry.inner_path for entry in listed.entries), listed.error) == (names, "")
    return names


THREE = [("0.txt", b"0" * 100), ("1.txt", b"1" * 100), ("2.txt", b"2" * 100)]
THREE_NAMES = ["0.txt", "1.txt", "2.txt"]


def test_a_rar_that_is_not_whole_is_refused(isolated_archive_db):
    pytest.importorskip("rarfile")
    path = isolated_archive_db / "a.rar"
    _write_rar(path, *THREE, version=20)  # these had no end block
    old = path.read_bytes()
    assert _names_in(path) == THREE_NAMES
    _write_rar(path, *THREE)
    data = path.read_bytes()
    assert _names_in(path) == THREE_NAMES
    last = data.index(b"2.txt") - 32
    for broken in (data.replace(b"1.txt", b"X.txt"), data[:last], data[:last + 20], data[:-20], data[:7], old[:-20]):
        path.write_bytes(broken)
        assert _names_in(path) is None, len(broken)


def test_a_rar_with_locked_names_is_not_an_empty_one(tmp_path):
    pytest.importorskip("rarfile")
    path = tmp_path / "locked.rar"
    head = struct.pack("<BHH", 0x73, 0x80, 13) + bytes(6)
    path.write_bytes(b"Rar!\x1a\x07\x00" + struct.pack("<H", zlib.crc32(head) & 0xFFFF) + head + b"x" * 100)
    _refused(path, "locked with a password")


@pytest.mark.parametrize("kind", ["tar", "tar.gz", "tar.bz2", "tar.xz"])
def test_a_tar_that_is_not_whole_is_refused(isolated_archive_db, kind):
    path = isolated_archive_db / f"a.{kind}"
    whole = io.BytesIO()
    with tarfile.open(fileobj=whole, mode="w") as archive:
        for name, data in THREE:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    pack = {"tar": bytes, "tar.gz": gzip.compress, "tar.bz2": bz2.compress, "tar.xz": lzma.compress}[kind]
    data = whole.getvalue()
    end = 3 * 1024  # some programs write one empty block here, or none
    for content in (data, data[:end], data[:end + 512]):
        path.write_bytes(pack(content))
        assert _names_in(path) == THREE_NAMES
    for content in (data.replace(b"1.txt", b"X.txt"), data[:1024] + bytes(512) + data[1536:], data[:1024 + 100],
                    data[:end - 500]):
        path.write_bytes(pack(content))
        assert _names_in(path) is None
    if kind != "tar":
        path.write_bytes(pack(data)[:-5])
        assert _names_in(path) is None
    if kind == "tar.gz":  # its checksum doesn't match what's in it
        path.write_bytes(pack(data)[:-8] + b"\x00\x00\x00\x00" + pack(data)[-4:])
        assert _names_in(path) is None


def test_a_zip_that_is_cut_off_is_not_taken_for_one_inside_it(isolated_archive_db):
    inner, path = isolated_archive_db / "inner.zip", isolated_archive_db / "a.zip"
    _write_zip(inner, {"inner.txt": b"inner"})
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in [("0.txt", b"0"), ("1.zip", inner.read_bytes()), ("2.txt", b"2" * 100)]:
            archive.writestr(name, data)
    data = path.read_bytes()
    for whole in (data, b"MZ" + bytes(500) + data):  # a program that unpacks itself has the ZIP at its end
        path.write_bytes(whole)
        assert _names_in(path) == ["0.txt", "1.zip", "2.txt"]
    last = data.index(b"2.txt") - 30
    for cut in (last, last + 60):
        path.write_bytes(data[:cut])
        assert _names_in(path) is None


def test_listing_a_tar_stops_at_the_limits(isolated_archive_db, monkeypatch):
    monkeypatch.setattr(archive_indexer, "_DEFAULT_MAX_FILES", 5)
    monkeypatch.setattr(archive_indexer, "_DEFAULT_MAX_TOTAL_SIZE", 100_000)
    path = isolated_archive_db / "a.tar"
    for sizes, after, limit in [([200_000], 0, "100,000-byte"), ([0] * 6, 0, "5-file"), ([1], 200_000, "100,000-byte")]:
        whole = io.BytesIO()
        with tarfile.open(fileobj=whole, mode="w") as archive:
            for number, size in enumerate(sizes):
                member = tarfile.TarInfo(f"{number}.txt")
                member.size = size
                archive.addfile(member, io.BytesIO(bytes(size)))
        data = whole.getvalue() + bytes(after)
        path.write_bytes(gzip.compress(data))
        result = archive_indexer.scan_file(str(path))
        assert result.entries == [] and f"{limit} safety limit" in result.error
        path.write_bytes(data)  # not compressed, it can't hold more than its own size
        assert len(archive_indexer.scan_file(str(path)).entries) == len(sizes)


def _refused(path, match, **limits):
    temp_root = path.parent / "temp"
    with pytest.raises(archive_indexer.ArchiveExtractionError, match=match):
        with archive_indexer.extracted_archive(str(path), temp_root=str(temp_root), **limits):
            pytest.fail("the archive should have been refused")
    assert list(temp_root.iterdir()) == []


def test_a_tar_is_refused_before_the_rest_of_it_is_read(tmp_path):
    whole = io.BytesIO()
    with tarfile.open(fileobj=whole, mode="w:gz") as archive:
        for number in range(12):
            member = tarfile.TarInfo(f"{number}.txt")
            member.size = 1000
            archive.addfile(member, io.BytesIO(os.urandom(1000)))
    path = tmp_path / "many.tar.gz"
    path.write_bytes(whole.getvalue()[:-3000])  # reading on would end in an error
    _refused(path, "5-file safety limit", max_files=5)
    _refused(path, "2,500-byte safety limit", max_total_size=2500)


@pytest.mark.parametrize("kind", [tarfile.GNU_FORMAT, tarfile.PAX_FORMAT])
def test_a_tar_with_an_endless_name_is_refused(isolated_archive_db, kind):
    path = isolated_archive_db / "name.tar.gz"
    with tarfile.open(path, "w:gz", format=kind) as archive:
        archive.addfile(tarfile.TarInfo("a" * 2_000_000))
    _refused(path, "far too long")
    assert "far too long" in archive_indexer.scan_file(str(path)).error


@pytest.mark.parametrize("members", [[f"{number}/" for number in range(6)], ["a/b/c/d/e/f/x.txt"],
                                     [f"{number}/x.txt" for number in range(3)] + [f"{number}/" for number in range(6)]])
def test_folders_count_toward_the_limit(tmp_path, members):
    path = tmp_path / "folders.zip"
    _write_zip(path, dict.fromkeys(members, b""))
    _refused(path, "5-file safety limit", max_files=5)
    with archive_indexer.extracted_archive(str(path), temp_root=str(tmp_path / "temp"), max_files=6):
        pass


def test_folders_nested_too_deep_are_refused(tmp_path):
    path = tmp_path / "deep.zip"
    _write_zip(path, {"d/" * 64 + "x.txt": b""})
    _refused(path, "nested more than 64 deep")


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
