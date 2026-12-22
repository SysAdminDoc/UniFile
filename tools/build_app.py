"""Build and smoke-test the packaged app in a fresh environment made from requirements-windows.lock."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK_FILE = ROOT / "requirements-windows.lock"
PYTHON_VERSION = "3.12"


def clean_environment(venv: Path) -> dict[str, str]:
    """Return an environment where nothing else installed on this computer can leak into the build."""
    system = os.environ.get("SystemRoot", r"C:\Windows")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
    env["PATH"] = os.pathsep.join([str(venv / "Scripts"), rf"{system}\System32", system])
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONHASHSEED"] = "1"
    return env


def build(work: Path, dist: Path) -> Path:
    """Create the environment, freeze the app into ``dist`` and return the executable."""
    uv = shutil.which("uv")
    if not uv:
        raise RuntimeError("uv is needed to build the app: https://docs.astral.sh/uv/")
    venv = work / "venv"
    python = venv / "Scripts" / "python.exe"
    shutil.rmtree(venv, ignore_errors=True)
    env = clean_environment(venv)
    executable = dist / "UniFile" / "UniFile.exe"
    for command in (
        [uv, "venv", "--python", PYTHON_VERSION, "--python-preference", "system", str(venv)],
        [uv, "pip", "sync", "--python", str(python), "--require-hashes",
         "--build-constraints", str(LOCK_FILE), str(LOCK_FILE)],
        [str(python), "-c", "from unifile import photos; photos.download_sface(photos._MODELS_DIR)"],
        [str(python), "-m", "PyInstaller", "--clean", "--noconfirm",
         "--workpath", str(work / "pyinstaller"), "--distpath", str(dist), str(ROOT / "UniFile.spec")],
        [str(python), str(ROOT / "tools" / "smoke_pyinstaller_build.py"), "--exe", str(executable),
         "--timeout", "120"],
    ):
        subprocess.run(command, cwd=ROOT, env=env, check=True)
    return executable


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=ROOT / "build", help="Folder for the environment and temporary files")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist", help="Folder that receives UniFile/")
    args = parser.parse_args(argv)
    try:
        executable = build(args.work.resolve(), args.dist.resolve())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"app build failed: {exc}", file=sys.stderr)
        return 1
    print(f"app build passed: {executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
