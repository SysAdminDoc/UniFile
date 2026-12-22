"""`--dry-run` moves nothing in any mode, and the same run without it does move."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODES = {"aep": 0, "categorize": 1, "smart rename": 2, "pc files": 3}


def tree(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file()}


class Launch:
    """UniFile started the way a scheduled task starts it."""

    def __init__(self, tmp_path: Path, *flags: str):
        env = {**os.environ, "APPDATA": str(tmp_path / "appdata"), "USERPROFILE": str(tmp_path / "profile"),
               "QT_QPA_PLATFORM": "offscreen", "UNIFILE_GUI_SMOKE_EXIT_MS": "90000"}
        self.out = tmp_path / "out.txt"
        with open(self.out, "w", encoding="utf-8") as out:
            self.process = subprocess.Popen(
                [sys.executable, "-X", "utf8", "-m", "unifile", "--profile", "Nightly", "--auto-apply", *flags],
                cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)

    def wait_until(self, done) -> str:
        deadline = time.monotonic() + 85
        while time.monotonic() < deadline and self.process.poll() is None and not done():
            time.sleep(0.2)
        time.sleep(0.5)  # anything still moving gets the chance to show itself
        self.process.kill()
        self.process.wait()
        return self.out.read_text(encoding="utf-8")


@pytest.mark.slow
@pytest.mark.parametrize("mode", MODES)
def test_dry_run_moves_nothing_and_the_real_run_does(tmp_path, mode):
    source, target = tmp_path / "in", tmp_path / "sorted"
    target.mkdir()
    for name in ("Wedding Slideshow Template", "Corporate Logo Reveal"):
        folder = source / name
        folder.mkdir(parents=True)
        (folder / f"{name} v2 final.aep").write_bytes(name.encode() * 500)
    if mode == "pc files":
        (source / "report.pdf").write_bytes(b"report")
    profiles = tmp_path / "appdata" / "UniFile" / "profiles"
    profiles.mkdir(parents=True)
    (profiles / "Nightly.json").write_text(json.dumps({
        "mode": MODES[mode], "src": str(source), "dst": str(target), "inc_folders": True,
        "confidence_tiers": {"auto_apply": 1, "suggest": 0}}), encoding="utf-8")
    before = tree(tmp_path / "in")

    dry = Launch(tmp_path, "--dry-run")
    printed = dry.wait_until(lambda: "nothing was moved" in dry.out.read_text(encoding="utf-8") or tree(source) != before)
    assert tree(source) == before
    assert not list(target.iterdir())
    assert not list((tmp_path / "appdata").rglob("undo*")), "a dry run leaves no undo history"
    planned = [line for line in printed.splitlines() if line.startswith("would ")]
    assert planned and all(str(source) in line and " -> " in line for line in planned), printed
    assert f"Dry run: {len(planned)} planned" in printed

    real = Launch(tmp_path)
    real.wait_until(lambda: tree(source) != before)
    assert tree(source) != before, real.out.read_text(encoding="utf-8")
    assert len(tree(tmp_path)) >= len(before)


def test_a_dry_run_window_never_starts_watching_folders(qtbot):
    from types import SimpleNamespace

    from unifile.folder_rules_mixin import FolderRulesController
    watched = {"paused": False, "sets": [{"id": "1", "enabled": True, "watch": True, "folder": "x"}]}
    controller = FolderRulesController(service=SimpleNamespace(document=lambda: watched), dry_run=True)
    assert controller.sync() is False
    assert not controller.watching
