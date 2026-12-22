"""Tests for the licenses folder shipped with the packaged app."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def bundler():
    spec = importlib.util.spec_from_file_location("bundle_licenses_test", ROOT / "tools" / "bundle_licenses.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _package(site: Path, name: str, license_text: str | None) -> str:
    """Install a one-file package into ``site`` and return that file's path."""
    code = site / name.lower().replace("-", "_") / "__init__.py"
    info = site / f"{name.replace('-', '_')}-1.0.dist-info"
    code.parent.mkdir(parents=True)
    code.write_text("", encoding="utf-8")
    info.mkdir()
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: {name}\nVersion: 1.0\nLicense-Expression: MIT\n", encoding="utf-8"
    )
    record = [code.relative_to(site).as_posix(), f"{info.name}/METADATA"]
    if license_text is not None:
        (info / "licenses").mkdir()
        (info / "licenses" / "LICENSE").write_text(license_text, encoding="utf-8")
        record.append(f"{info.name}/licenses/LICENSE")
    (info / "RECORD").write_text("".join(f"{line},,\n" for line in record), encoding="utf-8")
    return str(code)


def test_writes_the_license_of_every_bundled_package(bundler, tmp_path):
    site, app = tmp_path / "site", tmp_path / "app"
    sources = [
        _package(site, "PyQt6", "GNU GENERAL PUBLIC LICENSE\nVersion 3\n"),
        _package(site, "Some-Package", "Some license\n"),
    ]
    _package(site, "Build-Tool", "Never bundled\n")

    folder = bundler.write_licenses(sources, app, "1.2.3", [str(site)])

    names = {path.name for path in folder.iterdir()}
    assert {"GPL-3.0.txt", "PyQt6-1.0.txt", "Some-Package-1.0.txt", "UniFile-1.2.3.txt", "README.txt"} <= names
    assert not any(name.startswith("Build-Tool") for name in names)
    assert (folder / "GPL-3.0.txt").read_text(encoding="utf-8").startswith("GNU GENERAL PUBLIC LICENSE")
    assert "Some license" in (folder / "Some-Package-1.0.txt").read_text(encoding="utf-8")
    readme = (folder / "README.txt").read_text(encoding="utf-8")
    assert "Some-Package 1.0 (MIT)" in readme
    assert "YuNet (face detection model, 2026may, MIT)" in readme
    assert "SFace (face recognition model, 2021dec, Apache-2.0)" in readme
    assert "Shiqi Yu" in (folder / "YuNet.txt").read_text(encoding="utf-8")
    assert "Apache License" in (folder / "SFace.txt").read_text(encoding="utf-8")
    assert "Build-Tool" not in readme


def test_names_the_parts_inside_packages_and_where_the_source_code_is(bundler, tmp_path):
    site, app = tmp_path / "site", tmp_path / "app"
    sources = [_package(site, "PyQt6", "GPL"), _package(site, "PyQt6-Qt6", "LGPL"), _package(site, "tokenizers", None),
               str(site / "libcrypto-3.dll"), str(site / "rg_cities1000.csv")]

    folder = bundler.write_licenses(sources, app, "1.2.3", [str(site)])

    readme = (folder / "README.txt").read_text(encoding="utf-8")
    assert "https://download.qt.io/official_releases/qt/1/1.0/" in readme
    assert "https://pypi.org/project/tokenizers/1.0/" in readme and "GeoNames cities (CC BY 4.0)" in readme
    for name in ("tokenizers-1.0.txt", "OpenSSL-3.txt"):
        text = (folder / name).read_text(encoding="utf-8")
        assert "Apache License" in text and "END OF TERMS AND CONDITIONS" in text and "Kenneth Reitz" not in text
    assert "geonames.org" in (folder / "GeoNames-cities.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["libcrypto-3-x64.dll", "libcrypto.so.3", "libcrypto.3.dylib"])
def test_openssl_is_named_whatever_its_file_is_called(bundler, tmp_path, name):
    site = tmp_path / "site"
    folder = bundler.write_licenses(
        [_package(site, "PyQt6", "GPL"), str(site / name)], tmp_path / "app", "1.2.3", [str(site)])
    assert (folder / "OpenSSL-3.txt").is_file()


def test_a_bundled_package_without_a_license_stops_the_build(bundler, tmp_path):
    site = tmp_path / "site"
    sources = [_package(site, "PyQt6", "GPL"), _package(site, "Bare", None)]
    with pytest.raises(RuntimeError, match="Bare 1.0 is bundled without a license text"):
        bundler.write_licenses(sources, tmp_path / "app", "1.2.3", [str(site)])
