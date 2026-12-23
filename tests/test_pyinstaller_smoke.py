"""Regression tests for the PyInstaller release-smoke gate."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_runtime_hook_exists_and_configures():
    hook = ROOT / "unifile" / "pyinstaller_runtime.py"
    assert hook.is_file()
    module = _load_module(hook, "pyinstaller_runtime_test")
    assert module.configure_runtime() is True


def test_spec_references_checked_in_runtime_hook():
    spec_text = (ROOT / "UniFile.spec").read_text(encoding="utf-8")
    assert "runtime_hooks=['unifile/pyinstaller_runtime.py']" in spec_text
    assert (ROOT / "unifile" / "pyinstaller_runtime.py").is_file()


def test_make_build_uses_the_locked_build_and_smoke():
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert ".PHONY:" in makefile and "build-smoke" in makefile
    assert "build: clean" in makefile
    assert "$(PY) tools/build_app.py" in makefile
    assert "$(PY) tools/smoke_pyinstaller_build.py" in makefile
    builder = (ROOT / "tools" / "build_app.py").read_text(encoding="utf-8")
    assert '"--require-hashes"' in builder
    assert '"-m", "PyInstaller", "--clean", "--noconfirm"' in builder
    assert '"smoke_pyinstaller_build.py"' in builder


def test_smoke_script_has_expected_checks_and_checksum(tmp_path):
    script = ROOT / "tools" / "smoke_pyinstaller_build.py"
    module = _load_module(script, "smoke_pyinstaller_build_test")
    payload = tmp_path / "UniFile.exe"
    payload.write_bytes(b"frozen-smoke")
    sidecar = module.write_sha256_sidecar(payload)
    digest = hashlib.sha256(b"frozen-smoke").hexdigest()
    assert sidecar.read_text(encoding="utf-8") == f"{digest}  UniFile.exe\n"
    parser = module.build_parser()
    args = parser.parse_args(["--exe", str(payload), "--skip-gui", "--timeout", "5"])
    assert args.exe == payload
    assert args.skip_gui is True
    assert args.timeout == 5


def test_gui_smoke_exit_env_is_wired():
    main_text = (ROOT / "unifile" / "__main__.py").read_text(encoding="utf-8")
    assert "UNIFILE_GUI_SMOKE_EXIT_MS" in main_text
    assert "QTimer.singleShot" in main_text


def test_smoke_json_parser_tolerates_optional_dependency_preamble():
    module = _load_module(ROOT / "tools" / "smoke_pyinstaller_build.py", "smoke_json_parser_test")
    payload = module._extract_json_object(
        'OpenCV bindings requires "numpy" package.\n'
        '{"kind": "file", "category": "Documents"}\n'
    )
    assert payload == {"kind": "file", "category": "Documents"}


@pytest.fixture
def frozen_app(tmp_path):
    app = tmp_path / "UniFile"
    (app / "_internal" / "cv2").mkdir(parents=True)
    (app / "_internal" / "cv2" / "cv2.pyd").write_bytes(b"MZ")
    (app / "_internal" / "winrt" / "windows" / "media" / "ocr").mkdir(parents=True)
    (app / "_internal" / "winrt" / "windows" / "media" / "ocr" / "_table.pywinrt").write_bytes(b"table")
    for name in ("propsys", "shell"):
        (app / "_internal" / "win32com" / name).mkdir(parents=True)
        (app / "_internal" / "win32com" / name / f"{name}.pyd").write_bytes(b"MZ")
    (app / "_internal" / "unifile" / "models").mkdir(parents=True)
    for name in ("face_detection_yunet_2026may.onnx", "face_recognition_sface_2021dec_int8bq.onnx"):
        (app / "_internal" / "unifile" / "models" / name).write_bytes(b"model")
    (app / "licenses").mkdir()
    (app / "licenses" / "GPL-3.0.txt").write_text("GPL", encoding="utf-8")
    return app


def test_bundle_check_accepts_a_clean_app(frozen_app):
    module = _load_module(ROOT / "tools" / "smoke_pyinstaller_build.py", "smoke_contents_clean_test")
    module.check_contents(frozen_app, {"isbnlib", "puremagic.main", "pypdfium2.raw", "win32com.client", "winrt.runtime",
                                      "unifile.media.av"})


@pytest.mark.parametrize(("spoil", "message"), [
    (lambda app: (app / "_internal" / "llvmlite").mkdir(), "llvmlite should not be bundled"),
    (lambda app: (app / "_internal" / "av.libs").mkdir(), "av should not be bundled"),
    (lambda app: (app / "_internal" / "cv2" / "opencv_videoio_ffmpeg4130_64.dll").write_bytes(b"MZ"), "is FFmpeg"),
    (lambda app: (app / "_internal" / "cv2" / "cv2.pyd").write_bytes(b"MZ" + bytes(500) + b"UPX0"), "packed with UPX"),
    (lambda app: (app / "licenses" / "GPL-3.0.txt").unlink(), "licenses folder is missing"),
    (lambda app: (app / "_internal" / "torch").mkdir(), "torch should not be bundled"),
    (lambda app: (app / "_internal/winrt/windows/media/ocr/_table.pywinrt").unlink(), "scans can't be read"),
    (lambda app: (app / "_internal" / "face_recognition_models").mkdir(), "face_recognition_models should not be"),
    (lambda app: next(app.rglob("face_recognition_sface*")).unlink(), "sface_2021dec_int8bq.onnx is missing"),
    (lambda app: next(app.rglob("propsys.pyd")).unlink(), "propsys.pyd is missing"),
])
def test_bundle_check_refuses(frozen_app, spoil, message):
    module = _load_module(ROOT / "tools" / "smoke_pyinstaller_build.py", "smoke_contents_refuse_test")
    spoil(frozen_app)
    with pytest.raises(RuntimeError, match=message):
        module.check_contents(frozen_app, {"isbnlib", "puremagic", "pypdfium2", "win32com", "winrt"})


def test_bundle_check_looks_at_packed_modules(frozen_app):
    module = _load_module(ROOT / "tools" / "smoke_pyinstaller_build.py", "smoke_contents_modules_test")
    with pytest.raises(RuntimeError, match="isbnlib is missing; win32com is missing; winrt is missing; hypothesis should not be bundled"):
        module.check_contents(frozen_app, {"puremagic", "pypdfium2", "hypothesis.core"})
