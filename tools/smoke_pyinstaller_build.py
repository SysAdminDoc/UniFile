"""Smoke-test a frozen UniFile build and emit a SHA-256 sidecar."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXE = ROOT / "dist" / "UniFile" / ("UniFile.exe" if os.name == "nt" else "UniFile")
GUI_SMOKE_EXIT_ENV = "UNIFILE_GUI_SMOKE_EXIT_MS"
GUI_SMOKE_FOLDER_RULES_ENV = "UNIFILE_GUI_SMOKE_FOLDER_RULES"
# Packages earlier builds picked up from the build machine. Nothing in UniFile uses them, and torch comes with
# closed-source Intel libraries that the GPL doesn't allow in the app.
LEFTOVERS = (
    "IPython", "MySQLdb", "asyncpg", "av", "boto3", "botocore", "dlib", "face_recognition",
    "face_recognition_models", "hypothesis", "imageio_ffmpeg", "llvmlite",
    "matplotlib", "mypy", "numba", "oracledb", "pandas", "psycopg", "psycopg2", "pymysql", "pyodbc", "pytest",
    "sklearn", "torch",
)
FFMPEG_FILE = re.compile(r"ffmpeg|^(avcodec|avformat|avutil|swresample|swscale)\b", re.IGNORECASE)
NEEDED = ("isbnlib", "puremagic", "pypdfium2", "win32com", "winrt")
WINDOWS_PARTS = ("propsys.pyd", "shell.pyd")
FACE_MODELS = ("face_detection_yunet_2026may.onnx", "face_recognition_sface_2021dec_int8bq.onnx")


def default_executable() -> Path:
    """Return the default PyInstaller output path for the current platform."""
    return DEFAULT_EXE


def _run(command: list[str], *, timeout: int, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _assert_ok(name: str, result: subprocess.CompletedProcess) -> None:
    if result.returncode != 0:
        detail = "\n".join(
            part for part in (
                f"{name} failed with exit code {result.returncode}",
                result.stdout.strip(),
                result.stderr.strip(),
            )
            if part
        )
        raise RuntimeError(detail)


def smoke_version(exe: Path, *, timeout: int) -> None:
    result = _run([str(exe), "--version"], timeout=timeout)
    _assert_ok("version smoke", result)
    if "UniFile" not in result.stdout:
        raise RuntimeError(f"version smoke returned unexpected output: {result.stdout!r}")


def smoke_classify(exe: Path, *, timeout: int) -> None:
    with tempfile.TemporaryDirectory(prefix="unifile-smoke-") as temp_dir:
        sample = Path(temp_dir) / "sample.pdf"
        sample.write_bytes(b"%PDF-1.4\n% UniFile smoke fixture\n")
        result = _run([str(exe), "classify", str(sample), "--json"], timeout=timeout)
    _assert_ok("classify smoke", result)
    try:
        payload = _extract_json_object(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"classify smoke returned invalid JSON: {result.stdout!r}") from exc
    if payload.get("kind") != "file" or not payload.get("category"):
        raise RuntimeError(f"classify smoke returned incomplete payload: {payload!r}")


def _extract_json_object(text: str) -> dict:
    """Extract a JSON object after optional dependency diagnostics on stdout."""
    decoder = json.JSONDecoder()
    for index, character in enumerate(text):
        if character != "{":
            continue
        try:
            payload, _end = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    raise json.JSONDecodeError("no JSON object found", text, 0)


def smoke_gui(exe: Path, *, timeout: int) -> None:
    with tempfile.TemporaryDirectory(prefix="unifile-smoke-") as temp_dir:
        picture = Path(temp_dir) / "folder-rules.png"
        env = os.environ.copy()
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        env.setdefault(GUI_SMOKE_EXIT_ENV, "1200")
        env[GUI_SMOKE_FOLDER_RULES_ENV] = str(picture)
        result = _run([str(exe)], timeout=timeout, env=env)
        _assert_ok("GUI startup smoke", result)
        if not picture.is_file():
            raise RuntimeError("GUI startup smoke could not open Folder Rules")


def smoke_isbn(exe: Path, *, timeout: int) -> None:
    with tempfile.TemporaryDirectory(prefix="unifile-smoke-") as temp_dir:
        with zipfile.ZipFile(Path(temp_dir) / "book.epub", "w") as book:
            book.writestr(
                "content.opf",
                '<package xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>Book</dc:title>'
                "<dc:identifier>ISBN 0-306-40615-2</dc:identifier></metadata></package>",
            )
        result = _run([str(exe), "books", "scan", temp_dir, "--json"], timeout=timeout)
    _assert_ok("ISBN smoke", result)
    if "9780306406157" not in result.stdout:
        raise RuntimeError(f"ISBN smoke did not read the ISBN: {result.stdout!r}")


def smoke_scan(exe: Path, *, timeout: int) -> None:
    with tempfile.TemporaryDirectory(prefix="unifile-smoke-") as temp_dir:
        (Path(temp_dir) / "invoice.pdf").write_bytes(b"%PDF-1.4\n")
        (Path(temp_dir) / "song.mp3").write_bytes(b"ID3")
        (Path(temp_dir) / "picture.unknown").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(64))
        result = _run([str(exe), "scan", temp_dir, "--json"], timeout=timeout)
    _assert_ok("scan smoke", result)
    if "invoice.pdf" not in result.stdout or "song.mp3" not in result.stdout:
        raise RuntimeError(f"scan smoke did not list the files: {result.stdout!r}")
    if '"method": "content"' not in result.stdout:
        raise RuntimeError(f"scan smoke did not recognize a picture by its content: {result.stdout!r}")


def bundled_modules(exe: Path) -> set[str]:
    """Return the names of all modules packed into the executable."""
    from PyInstaller.archive.readers import CArchiveReader

    return set(CArchiveReader(str(exe)).open_embedded_archive("PYZ.pyz").toc)


def check_contents(app_dir: Path, modules: set[str]) -> None:
    """Refuse leftovers from the build machine, UPX and missing licenses or face models."""
    problems = []
    packages = {name.partition(".")[0] for name in modules}
    problems += [f"{name} is missing" for name in NEEDED if name not in packages]
    if not (app_dir / "licenses" / "GPL-3.0.txt").is_file():
        problems.append("the licenses folder is missing")
    models = app_dir / "_internal" / "unifile" / "models"
    problems += [f"{name} is missing" for name in FACE_MODELS if not (models / name).is_file()]
    packages.update(path.name.removesuffix(".libs") for path in (app_dir / "_internal").glob("*"))
    if not (app_dir / "_internal" / "winrt" / "windows" / "media" / "ocr" / "_table.pywinrt").is_file():
        problems.append("the table for Windows text recognition is missing, so scans can't be read")
    problems += [f"{name} is missing, so file details or shortcuts won't work" for name in WINDOWS_PARTS
                 if not next((app_dir / "_internal").rglob(name), None)]
    for path in app_dir.rglob("*"):
        if path.suffix.lower() in {".exe", ".dll", ".pyd"}:
            if FFMPEG_FILE.search(path.name):
                problems.append(f"{path.name} is FFmpeg")
            with path.open("rb") as handle:
                if b"UPX0" in handle.read(4096):
                    problems.append(f"{path.name} is packed with UPX")
    problems += [f"{name} should not be bundled" for name in LEFTOVERS if name in packages]
    if problems:
        raise RuntimeError("bundle contents check failed: " + "; ".join(problems))


def write_sha256_sidecar(exe: Path, sidecar: Path | None = None) -> Path:
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    output = sidecar or exe.with_name(f"{exe.name}.sha256")
    output.write_text(f"{digest}  {exe.name}\n", encoding="utf-8")
    return output


def check_qt_binding_isolation() -> None:
    """Fail early if conflicting Qt bindings are importable."""
    conflicts = []
    for pkg in ('PyQt5', 'PySide2', 'PySide6'):
        try:
            __import__(pkg)
            conflicts.append(pkg)
        except ImportError:
            pass
    if conflicts:
        raise RuntimeError(
            f"Conflicting Qt bindings detected: {', '.join(conflicts)}. "
            "PyInstaller will abort if multiple Qt bindings are importable. "
            "Uninstall them or build in an isolated environment.")


def run_smoke(exe: Path, *, timeout: int, skip_gui: bool = False, checksum: Path | None = None) -> Path:
    if not exe.is_file():
        raise FileNotFoundError(f"frozen executable not found: {exe}")
    check_contents(exe.parent, bundled_modules(exe))
    smoke_version(exe, timeout=timeout)
    smoke_classify(exe, timeout=timeout)
    smoke_scan(exe, timeout=timeout)
    smoke_isbn(exe, timeout=timeout)
    if not skip_gui:
        smoke_gui(exe, timeout=timeout)
    return write_sha256_sidecar(exe, checksum)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=default_executable(), help="Frozen UniFile executable path")
    parser.add_argument("--timeout", type=int, default=30, help="Seconds per smoke command")
    parser.add_argument("--skip-gui", action="store_true", help="Skip GUI startup smoke")
    parser.add_argument("--checksum", type=Path, default=None, help="Optional SHA-256 sidecar output path")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        check_qt_binding_isolation()
        with tempfile.TemporaryDirectory(prefix="unifile-smoke-data-") as app_data:
            os.environ["APPDATA"] = app_data  # keeps the real settings and rules out of the test
            sidecar = run_smoke(args.exe, timeout=args.timeout, skip_gui=args.skip_gui, checksum=args.checksum)
    except Exception as exc:
        print(f"build smoke failed: {exc}", file=sys.stderr)
        return 1
    print(f"build smoke passed: {args.exe}")
    print(f"sha256: {sidecar}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
