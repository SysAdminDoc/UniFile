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
    assert "Build-Tool" not in readme


def test_a_bundled_package_without_a_license_stops_the_build(bundler, tmp_path):
    site = tmp_path / "site"
    sources = [_package(site, "PyQt6", "GPL"), _package(site, "Bare", None)]
    with pytest.raises(RuntimeError, match="Bare 1.0 is bundled without a license text"):
        bundler.write_licenses(sources, tmp_path / "app", "1.2.3", [str(site)])
