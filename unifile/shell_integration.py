"""UniFile — Windows Shell Integration.

Registers an "Organize with UniFile" right-click context menu entry for
folders in Windows Explorer. All writes go to HKCU (no admin required).

Public API:
    install()         -- register context menu + Send To shortcut
    uninstall()       -- remove all shell integration
    is_installed()    -- check current registration state
    install_sendto()  -- Send To shortcut only
    uninstall_sendto()

The context menu launches:
    python run.py --source "<folder_path>" --show-preview

If running as a frozen exe (PyInstaller), the exe path is used instead.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# ── Helpers ───────────────────────────────────────────────────────────────────

def _exe_and_args() -> tuple[str, str]:
    """Return (executable, extra_args) used to launch UniFile.

    Frozen builds:   ("C:\\...\\UniFile.exe", "")
    Script builds:   ("C:\\...\\python.exe", '"C:\\...\\run.py"')
    """
    if getattr(sys, "frozen", False):
        exe = sys.executable
        return exe, ""
    python = sys.executable
    run_py = Path(__file__).resolve().parent.parent / "run.py"
    return python, f'"{run_py}"'


def _source_arguments(source_token: str, *, show_preview: bool = True) -> str:
    """Return arguments for launching UniFile against an Explorer path token."""
    _exe, extra = _exe_and_args()
    parts = []
    if extra:
        parts.append(extra)
    parts.append(f'--source "{source_token}"')
    if show_preview:
        parts.append("--show-preview")
    return " ".join(parts)


def _ps_string(value: str) -> str:
    """Return a PowerShell single-quoted string literal."""
    return "'" + value.replace("'", "''") + "'"


def _menu_root() -> str:
    return r"Software\Classes\Directory\shell\UniFile"


def _background_root() -> str:
    return r"Software\Classes\Directory\Background\shell\UniFile"


def _icon_path() -> str:
    """Return path to icon.ico for the context menu icon."""
    candidates = [
        Path(__file__).resolve().parent.parent / "icon.ico",
        Path(__file__).resolve().parent.parent / "icon.png",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return ""


def _sendto_dir() -> Path:
    """Return the Windows SendTo directory for the current user."""
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Microsoft" / "Windows" / "SendTo"


def _sendto_lnk() -> Path:
    return _sendto_dir() / "Organize with UniFile.lnk"


# ── Registry helpers (winreg — Windows only) ──────────────────────────────────

def _set_reg_value(key_path: str, name: str, value: str) -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path,
                             0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _delete_reg_tree(key_path: str) -> bool:
    """Delete a registry key and all its subkeys. Returns True if deleted."""
    try:
        import winreg
        winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key_path + r"\command")
    except (OSError, ImportError):
        pass
    try:
        import winreg
        winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key_path)
        return True
    except (OSError, ImportError):
        return False


def _reg_value_exists(key_path: str, name: str) -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.QueryValueEx(key, name)
        return True
    except (OSError, ImportError):
        return False


# ── Send To shortcut ──────────────────────────────────────────────────────────

def _create_shortcut(link: Path, target: str, arguments: str, description: str) -> bool:
    """Create a .lnk with arguments through Windows' own scripting object."""
    import subprocess
    script = (
        f'$ws = New-Object -ComObject WScript.Shell; '
        f'$lnk = $ws.CreateShortcut({_ps_string(str(link))}); '
        f'$lnk.TargetPath = {_ps_string(target)}; '
        f'$lnk.Arguments = {_ps_string(arguments)}; '
        f'$lnk.Description = {_ps_string(description)}; '
        f'$lnk.Save()'
    )
    # PowerShell 7's module path keeps Windows PowerShell from finding its own commands.
    env = {key: value for key, value in os.environ.items() if key.upper() != "PSMODULEPATH"}
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=30,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return link.exists()
    except (OSError, subprocess.SubprocessError):
        return False


def _startup_lnk() -> Path:
    return (Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            / "Startup" / "UniFile.lnk")


def is_startup_installed() -> bool:
    return sys.platform == "win32" and _startup_lnk().exists()


def install_startup() -> bool:
    """Start UniFile in the tray at sign-in, with a shortcut in the user's Startup folder."""
    if sys.platform != "win32" or not _startup_lnk().parent.is_dir():
        return False
    exe, extra = _exe_and_args()
    windowless = Path(exe).with_name("pythonw.exe")
    if extra and windowless.exists():  # python.exe would leave a console window open
        exe = str(windowless)
    return _create_shortcut(_startup_lnk(), exe, f"{extra} --tray".strip(), "Start UniFile in the tray")


def uninstall_startup() -> bool:
    """Remove the Startup shortcut. Returns True when it's gone."""
    try:
        _startup_lnk().unlink(missing_ok=True)
        return True
    except OSError:
        return False


def install_sendto() -> bool:
    """Create a .lnk in the Windows 'Send To' folder.

    Returns True on success.
    """
    if sys.platform != "win32":
        return False
    try:
        import winshell  # type: ignore
        exe, _extra = _exe_and_args()
        lnk_path = str(_sendto_lnk())
        with winshell.shortcut(lnk_path) as lnk:
            lnk.path = exe
            lnk.arguments = _source_arguments("%1")
            lnk.description = "Organize selected folder with UniFile"
            icon = _icon_path()
            if icon:
                lnk.icon_location = (icon, 0)
        return True
    except ImportError:
        # winshell not available — create shortcut via PowerShell
        exe, _extra = _exe_and_args()
        return _create_shortcut(_sendto_lnk(), exe, _source_arguments("%1"), "Organize with UniFile")
    except Exception:
        return False


def uninstall_sendto() -> bool:
    """Remove the Send To shortcut. Returns True if removed."""
    lnk = _sendto_lnk()
    if lnk.exists():
        try:
            lnk.unlink()
            return True
        except OSError:
            return False
    return True


def is_sendto_installed() -> bool:
    return _sendto_lnk().exists()


# ── Context menu ──────────────────────────────────────────────────────────────

def install_context_menu() -> bool:
    """Register 'Organize with UniFile' on right-click for folders in Explorer.

    Creates two registry keys in HKCU (no admin required):
      - Directory\\shell\\UniFile         (folder right-click)
      - Directory\\Background\\shell\\UniFile  (background right-click)

    Returns True on success.
    """
    if sys.platform != "win32":
        return False
    try:
        exe, extra = _exe_and_args()
        # Build the command string
        cmd_folder = f'"{exe}" {_source_arguments("%1")}'
        cmd_bg = f'"{exe}" {_source_arguments("%V")}'

        icon = _icon_path()

        for root, cmd in ((_menu_root(), cmd_folder),
                          (_background_root(), cmd_bg)):
            _set_reg_value(root, "", "Organize with UniFile")
            _set_reg_value(root, "Icon", icon)
            _set_reg_value(root + r"\command", "", cmd)

        return True
    except Exception:
        return False


def uninstall_context_menu() -> bool:
    """Remove the context menu entries. Returns True if both removed."""
    ok1 = _delete_reg_tree(_menu_root())
    ok2 = _delete_reg_tree(_background_root())
    return ok1 or ok2


def is_context_menu_installed() -> bool:
    """Return True if the context menu entry exists in the registry."""
    return _reg_value_exists(_menu_root(), "")


# ── Combined helpers ──────────────────────────────────────────────────────────

def install() -> dict[str, bool]:
    """Install both context menu and Send To shortcut.

    Returns {'context_menu': bool, 'sendto': bool}.
    """
    return {
        "context_menu": install_context_menu(),
        "sendto": install_sendto(),
    }


def uninstall() -> dict[str, bool]:
    """Remove both context menu and Send To shortcut."""
    return {
        "context_menu": uninstall_context_menu(),
        "sendto": uninstall_sendto(),
    }


def is_installed() -> dict[str, bool]:
    """Return installation state of each integration point."""
    return {
        "context_menu": is_context_menu_installed(),
        "sendto": is_sendto_installed(),
    }
