"""Put the license text of every bundled package and model next to the packaged app."""
from __future__ import annotations

import fnmatch
import importlib.metadata
import os
import platform
import re
import sys
from collections.abc import Collection, Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LICENSE_FILE = re.compile(r"licen[cs]e|copying|notice|copyright", re.IGNORECASE)
CODE_SUFFIXES = {".py", ".pyc", ".pyi", ".h"}
APACHE = (ROOT / "tools" / "licenses" / "Apache-2.0.txt").read_text(encoding="utf-8")
# These wheels carry no license text. One gets it from a bundled package under the same license.
SAME_LICENSE_AS = {"reverse-geocoder": "py7zr"}
LICENSE_TEXTS = {"tokenizers": APACHE}
# PyPI has only the built files of these, so this is where their source code is.
SOURCE_CODE = {
    "onnxruntime": "https://github.com/microsoft/onnxruntime/tree/v{version}",
    "psd-tools": "https://github.com/psd-tools/psd-tools/tree/v{version}",
    "pyqt6-qt6": "https://download.qt.io/official_releases/qt/{minor}/{version}/",
    "pywin32": "https://github.com/mhammond/pywin32/tree/b{version}",
}
# Parts that come inside a package or Python and aren't named in its license: files, name, license, link, text.
PARTS = [
    ("libcrypto*", "OpenSSL 3", "Apache-2.0", "https://github.com/openssl/openssl", APACHE),
    ("rg_cities1000.csv", "GeoNames cities", "CC BY 4.0", "https://download.geonames.org/export/dump/",
     "The list of cities is from GeoNames (https://www.geonames.org), shortened to the name, region and\n"
     "position of each place by reverse_geocoder. It's under the Creative Commons Attribution 4.0 license:\n"
     "https://creativecommons.org/licenses/by/4.0/\n"),
]
# The two networks behind face recognition, with the name of the license file in unifile/models.
MODELS = (
    ("YuNet", "face detection model, 2026may", "MIT", "face_detection_yunet"),
    ("SFace", "face recognition model, 2021dec", "Apache-2.0", "face_recognition_sface"),
)
README = """UniFile {version}: licenses

UniFile's own source code is under the MIT license. See UniFile-{version}.txt.

This packaged app also contains the software listed below. PyQt6 is under the
GNU General Public License version 3, so the app as a whole is distributed
under that license. Its full text is in GPL-3.0.txt.

UniFile's source code: https://github.com/SysAdminDoc/UniFile/tree/v{version}
The source code of each package is linked beside its name.
Qt's own third-party notices: https://doc.qt.io/qt-6/licenses-used-in-qt.html

"""


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _license_text(distribution: importlib.metadata.Distribution) -> str:
    """Join all license files of one package, each under its own heading."""
    parts = []
    for file in distribution.files or []:
        path = file.as_posix()
        in_license_folder = ".dist-info/licenses/" in path
        if not in_license_folder and (file.suffix.lower() in CODE_SUFFIXES or not LICENSE_FILE.search(file.name)):
            continue
        source = Path(str(distribution.locate_file(file)))
        if source.is_file():
            title = path.partition(".dist-info/")[2] or path
            parts.append(f"==== {title} ====\n\n{source.read_text(encoding='utf-8', errors='replace').strip()}\n")
    return "\n\n".join(parts)


def _license_name(distribution: importlib.metadata.Distribution) -> str:
    metadata = distribution.metadata
    classifiers = [
        value.rpartition(" :: ")[2]
        for value in metadata.get_all("Classifier") or []
        if value.startswith("License :: OSI Approved :: ")
    ]
    raw = (metadata.get("License") or "").strip()
    return (
        metadata.get("License-Expression")
        or ", ".join(classifiers)
        or (raw if raw and "\n" not in raw else "see its license file")
    )


def bundled_distributions(
    sources: Iterable[str], search_path: list[str] | None = None
) -> list[importlib.metadata.Distribution]:
    """Return the installed packages that own at least one of the ``sources`` files."""
    wanted = {os.path.normcase(os.path.abspath(source)) for source in sources if source}
    found = {}
    for distribution in importlib.metadata.distributions(path=search_path or sys.path):
        name = _normalized(distribution.metadata["Name"])
        if name in found or name == "unifile":
            continue
        files = (os.path.normcase(os.path.abspath(distribution.locate_file(f))) for f in distribution.files or [])
        if any(file in wanted for file in files):
            found[name] = distribution
    return [found[name] for name in sorted(found)]


def write_licenses(
    sources: Collection[str], app_dir: Path, version: str, search_path: list[str] | None = None
) -> Path:
    """Write ``licenses/`` into ``app_dir`` for the packages behind the bundled ``sources``."""
    target = Path(app_dir) / "licenses"
    target.mkdir(parents=True, exist_ok=True)
    distributions = bundled_distributions(sources, search_path)
    texts = {_normalized(d.metadata["Name"]): _license_text(d) for d in distributions}
    if "pyqt6" not in texts:
        raise RuntimeError("PyQt6 is not in the bundle, so the GPL v3 text is missing")

    lines = []
    for distribution in distributions:
        name, package_version = distribution.metadata["Name"], distribution.version
        key = _normalized(name)
        text = texts[key] or LICENSE_TEXTS.get(key, "") or texts.get(SAME_LICENSE_AS.get(key, ""), "")
        if not text:
            raise RuntimeError(f"{name} {package_version} is bundled without a license text")
        (target / f"{name}-{package_version}.txt").write_text(text, encoding="utf-8", newline="\n")
        link = SOURCE_CODE.get(key, "https://pypi.org/project/{name}/{version}/").format(
            name=name, version=package_version, minor=package_version.rpartition(".")[0])
        lines.append(f"{name} {package_version} ({_license_name(distribution)})\n    {link}\n")

    for name, description, license_name, folder in MODELS:
        text = (ROOT / "unifile" / "models" / f"{name}-LICENSE.txt").read_text(encoding="utf-8")
        (target / f"{name}.txt").write_text(text, encoding="utf-8", newline="\n")
        lines.append(
            f"{name} ({description}, {license_name})\n"
            f"    https://github.com/opencv/opencv_zoo/tree/main/models/{folder}\n"
        )

    python_version = platform.python_version()
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    (target / f"Python-{python_version}.txt").write_text(
        python_license.read_text(encoding="utf-8", errors="replace"), encoding="utf-8", newline="\n"
    )
    lines.append(f"Python {python_version} (PSF-2.0)\n    https://www.python.org/downloads/source/\n")

    bundled = {os.path.basename(source).lower() for source in sources if source}
    for file, name, license_name, link, text in PARTS:
        if fnmatch.filter(bundled, file):
            (target / f"{name.replace(' ', '-')}.txt").write_text(text, encoding="utf-8", newline="\n")
            lines.append(f"{name} ({license_name})\n    {link}\n")

    (target / "GPL-3.0.txt").write_text(texts["pyqt6"].partition("====\n\n")[2], encoding="utf-8", newline="\n")
    (target / f"UniFile-{version}.txt").write_text(
        (ROOT / "LICENSE").read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
    )
    (target / "README.txt").write_text(
        README.format(version=version) + "\n".join(lines), encoding="utf-8", newline="\n"
    )
    return target
