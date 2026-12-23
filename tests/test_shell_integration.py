"""Shell integration command contracts."""

import subprocess
import sys

import pytest


def test_source_arguments_quotes_path_token_and_enables_preview(monkeypatch):
    from unifile import shell_integration as si

    monkeypatch.setattr(si, "_exe_and_args", lambda: ("python.exe", '"C:/repo/run.py"'))

    assert si._source_arguments("%1") == '"C:/repo/run.py" --source "%1" --show-preview'
    assert si._source_arguments("%V", show_preview=False) == '"C:/repo/run.py" --source "%V"'


# The straight quotes and every curly one that PowerShell reads as a quote.
QUOTES = "it's \u2018a\u2019 \u201ab\u201b $(1) `n; &"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_shortcut_keeps_names_with_quotes_and_letters_from_every_alphabet(tmp_path, monkeypatch):
    from unifile import cleanup
    from unifile import shell_integration as si

    def no_program(*_args, **_options):
        raise AssertionError("a shortcut must not start another program")

    monkeypatch.setattr(subprocess, "Popen", no_program)
    folder = tmp_path / f"{QUOTES} \u017b\u00f3\u0142\u0107 \u5199\u771f"
    folder.mkdir()
    target = folder / "UniFile.exe"
    target.write_bytes(b"")
    link = folder / "UniFile.lnk"
    assert si._create_shortcut(link, str(target), f'--source "{folder}"', "Start UniFile") is True
    assert cleanup._shortcut_targets(str(link)) == [str(target)]


def test_install_context_menu_registers_preview_commands(monkeypatch):
    from unifile import shell_integration as si

    calls = []
    monkeypatch.setattr(si.sys, "platform", "win32")
    monkeypatch.setattr(si, "_exe_and_args", lambda: ("C:/Python/python.exe", '"C:/repo/run.py"'))
    monkeypatch.setattr(si, "_icon_path", lambda: "C:/repo/icon.ico")
    monkeypatch.setattr(si, "_set_reg_value", lambda key, name, value: calls.append((key, name, value)))

    assert si.install_context_menu() is True

    commands = {key: value for key, name, value in calls if key.endswith(r"\command") and name == ""}
    assert commands[r"Software\Classes\Directory\shell\UniFile\command"] == (
        '"C:/Python/python.exe" "C:/repo/run.py" --source "%1" --show-preview'
    )
    assert commands[r"Software\Classes\Directory\Background\shell\UniFile\command"] == (
        '"C:/Python/python.exe" "C:/repo/run.py" --source "%V" --show-preview'
    )


def test_cli_help_lists_show_preview_flag():
    cp = subprocess.run(
        [sys.executable, "-m", "unifile", "--help"],
        capture_output=True,
        text=True,
    )
    assert cp.returncode == 0
    assert "--show-preview" in cp.stdout
